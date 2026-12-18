"""Agent pieces that do not need a server: step limit, classifiers, eval scoring."""
from types import SimpleNamespace

import anyio
import pytest

from agent.classifier import (CATEGORIES, LLMClassifier, OpenAICompatClassifier, RulesClassifier,
                              parse_chat_body)
from agent.run import StepLimitExceeded, ToolCallError, ToolRunner, triage
from evals.run_eval import HERE, load_tickets, score


class FakeSession:
    """Stands in for an MCP ClientSession. Records calls, returns canned results."""

    def __init__(self, category="unclassified", fail=False):
        self.calls, self.category, self.fail = [], category, fail

    async def call_tool(self, name, arguments):
        self.calls.append(name)
        data = {
            "read_ticket": {"id": "T-1", "subject": "Charged twice", "body": "Please refund me.",
                            "category": self.category},
            "search_tickets": {"results": [{"id": "T-1"}, {"id": "T-2"}]},
        }.get(name, {"status": "pending_approval", "pending_action_id": len(self.calls)})
        text = "unknown ticket 'T-1'" if self.fail else ""
        return SimpleNamespace(is_error=self.fail, structured_content=data,
                               content=[SimpleNamespace(text=text)])


def test_step_limit_triggers_with_clear_error():
    session = FakeSession()
    with pytest.raises(StepLimitExceeded, match="step limit of 2 tool calls reached"):
        anyio.run(triage, session, "T-1", RulesClassifier(), 2)
    assert session.calls == ["read_ticket", "search_tickets"]  # the third call was never sent


def test_triage_makes_four_calls_and_skips_category_change_when_correct():
    session = FakeSession()
    summary = anyio.run(triage, session, "T-1", RulesClassifier())
    assert session.calls == ["read_ticket", "search_tickets", "change_category", "add_note"]
    assert summary["proposed_category"] == "billing" and summary["similar_tickets"] == ["T-2"]

    session = FakeSession(category="billing")
    anyio.run(triage, session, "T-1", RulesClassifier())
    assert "change_category" not in session.calls


def test_tool_error_is_raised_not_swallowed():
    runner = ToolRunner(FakeSession(fail=True))
    with pytest.raises(ToolCallError, match="unknown ticket"):
        anyio.run(runner.call, "read_ticket", {"ticket_id": "T-1"})


def test_rules_classifier_basics():
    rules = RulesClassifier()
    assert rules.classify("Refund please", "I was charged twice").category == "billing"
    assert rules.classify("Hello", "Good morning").category == "general"  # no keyword: default
    draft = rules.draft_reply({"subject": "Refund please"}, "billing", [{"id": "T-2"}])
    assert "Refund please" in draft and "Review before sending" in draft and len(draft) < 2000


class FakeAnthropic:
    """Mimics the response shape of anthropic.Anthropic().messages.create. Not the real API."""

    def __init__(self, text):
        self.text, self.requests = text, []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=self.text)])


def test_llm_adapter_parsing_with_fake_client(monkeypatch):
    monkeypatch.delenv("MODEL", raising=False)
    client = FakeAnthropic('Here you go: {"category": "Outage", "reason": "503 for all users"}')
    llm = LLMClassifier(client=client)
    result = llm.classify("Down", "503 everywhere")
    assert result.category == "outage" and result.reason == "503 for all users"
    assert client.requests[0]["model"] == "claude-haiku-5-5"

    for bad in ('{"category": "refunds"}', "I think it is billing", "{broken"):
        fallback = LLMClassifier(client=FakeAnthropic(bad)).classify("s", "b")
        assert fallback.category == "general" and fallback.confidence == 0.0


def test_llm_adapter_refuses_to_start_without_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        LLMClassifier()


def test_eval_dataset_and_scoring():
    tickets = load_tickets(HERE / "tickets.jsonl")
    assert len(tickets) >= 40 and len({t["id"] for t in tickets}) == len(tickets)
    assert {t["gold"] for t in tickets} == set(CATEGORIES)
    assert {t["split"] for t in tickets} == {"dev", "heldout"}

    result = score([("billing", "billing"), ("billing", "outage"), ("outage", "outage")])
    assert result["accuracy"] == 0.667
    assert result["per_category"]["billing"] == {"precision": 1.0, "recall": 0.5, "support": 2}
    assert result["per_category"]["outage"]["precision"] == 0.5
    assert result["confusion_matrix"]["billing"]["outage"] == 1


def test_compat_adapter_sends_chat_request_and_parses_reply(monkeypatch):
    sent = []

    def post(payload):
        sent.append(payload)
        return {"choices": [{"message": {"content": '{"category": "billing", "reason": "charged twice"}'}}]}

    compat = OpenAICompatClassifier(post=post, model="some-model")
    result = compat.classify("Charged twice", "I was billed two times this month.")
    assert result.category == "billing"
    assert sent[0]["model"] == "some-model"
    assert [m["role"] for m in sent[0]["messages"]] == ["system", "user"]
    assert OpenAICompatClassifier(post=lambda p: {"error": "bad"}, model="m").classify("s", "b").category == "general"
    for name in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RuntimeError):
        OpenAICompatClassifier()


def test_parse_chat_body_handles_json_and_event_streams():
    plain = '{"choices": [{"message": {"content": "hello"}}]}'
    assert parse_chat_body(plain)["choices"][0]["message"]["content"] == "hello"
    stream = (
        'data: {"choices": [{"delta": {"role": "assistant"}}]}\n\n'
        'data: {"choices": [{"delta": {"content": "{\\"category\\": "}}]}\n\n'
        'data: {"choices": [{"delta": {"content": "\\"outage\\"}"}}]}\n\n'
        'data: [DONE]\n'
    )
    assert parse_chat_body(stream)["choices"][0]["message"]["content"] == '{"category": "outage"}'
    with pytest.raises(RuntimeError):
        parse_chat_body("<html>blocked</html>")

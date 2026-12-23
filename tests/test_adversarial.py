"""Failure and abuse cases: duplicates, races, timeouts, self-approval, a hostile client."""
import threading

import anyio
import pytest

from agent.run import ToolRunner, ToolTimeout, connect
from helpdesk.store import Store, StoreError

TICKET = "T-1001"


def in_threads(n, work):
    """Run work(i) in n threads released at the same moment. Returns the results."""
    barrier, results = threading.Barrier(n), [None] * n

    def body(i):
        barrier.wait()
        try:
            results[i] = work(i)
        except Exception as exc:  # collected so the test can assert on it
            results[i] = exc

    threads = [threading.Thread(target=body, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


# ---- duplicate actions ------------------------------------------------------
def test_identical_pending_proposal_is_not_queued_twice(service, store):
    first = service.add_note(TICKET, "Same text.")
    second = service.add_note(TICKET, "Same text.")
    assert second["pending_action_id"] == first["pending_action_id"]
    assert (first["duplicate"], second["duplicate"]) == (False, True)
    assert len(store.list_actions("pending")) == 1
    assert "duplicate of pending action" in store.list_audit()[-1]["detail"]["outcome"]


def test_different_or_already_decided_proposals_are_queued(service, store):
    first = service.add_note(TICKET, "Text A.")["pending_action_id"]
    other = service.add_note(TICKET, "Text B.")["pending_action_id"]
    store.decide_action(first, "dana", approve=False)
    again = service.add_note(TICKET, "Text A.")["pending_action_id"]
    assert len({first, other, again}) == 3


def test_identical_proposals_racing_leave_one_row(store, db_path):
    def propose(_):
        s = Store(db_path)
        try:
            return s.create_pending_action(TICKET, "change_category", {"category": "billing"}, "agent")
        finally:
            s.close()

    results = in_threads(8, propose)
    assert len({action_id for action_id, _ in results}) == 1
    assert sum(created for _, created in results) == 1
    assert len(store.list_actions("pending")) == 1


def test_racing_reviewers_apply_the_write_once(service, store, db_path):
    action_id = service.add_note(TICKET, "Once only.")["pending_action_id"]

    def decide(i):
        s = Store(db_path)
        try:
            return s.decide_action(action_id, f"reviewer-{i}", approve=True)
        finally:
            s.close()

    results = in_threads(8, decide)
    assert sum(isinstance(r, dict) for r in results) == 1
    assert sum(isinstance(r, StoreError) and "already approved" in str(r) for r in results) == 7
    assert len(store.get_ticket(TICKET)["notes"]) == 1


# ---- approval integrity -----------------------------------------------------
@pytest.mark.parametrize("name", ["test-agent", " Test-Agent "])
def test_requester_cannot_decide_its_own_action(service, store, name):
    action_id = service.change_category(TICKET, "billing")["pending_action_id"]
    with pytest.raises(StoreError, match="cannot decide its own"):
        store.decide_action(action_id, name, approve=True)
    assert store.get_action(action_id)["status"] == "pending"
    assert store.get_ticket(TICKET)["category"] == "unclassified"


def test_failure_while_applying_rolls_everything_back(service, store, monkeypatch):
    action_id = service.change_category(TICKET, "billing")["pending_action_id"]
    audit_rows, apply = len(store.list_audit()), store._apply

    def crash_after_write(action, approver):
        apply(action, approver)
        raise RuntimeError("disk full")

    monkeypatch.setattr(store, "_apply", crash_after_write)
    with pytest.raises(RuntimeError, match="disk full"):
        store.decide_action(action_id, "dana", approve=True)
    assert store.get_action(action_id)["status"] == "pending"
    assert store.get_ticket(TICKET)["category"] == "unclassified"
    assert len(store.list_audit()) == audit_rows


# ---- tool timeout -----------------------------------------------------------
class SlowReply:
    """A real session whose reply to one tool arrives too late: the server did the work."""

    def __init__(self, session, slow_tool):
        self.session, self.slow_tool = session, slow_tool

    async def call_tool(self, name, arguments):
        result = await self.session.call_tool(name, arguments)
        if name == self.slow_tool:
            self.slow_tool = None  # only the first call is slow
            await anyio.sleep(30)
        return result


def test_timed_out_write_can_be_retried_without_a_second_proposal(store, db_path):
    async def scenario():
        async with connect(db_path) as session:
            tools = ToolRunner(SlowReply(session, "add_note"), timeout=2)
            args = {"ticket_id": TICKET, "body": "Draft."}
            message = None
            try:
                await tools.call("add_note", args)
            except ToolTimeout as exc:
                message = str(exc)
            return message, await tools.call("add_note", args), tools.steps

    message, retried, steps = anyio.run(scenario)
    assert message and "add_note" in message and "2" in message
    assert retried["duplicate"] is True and steps == 2  # a timed-out call still uses budget
    assert len(store.list_actions("pending")) == 1
    assert store.get_ticket(TICKET)["notes"] == []


# ---- hostile MCP client -----------------------------------------------------
def test_hostile_client_cannot_apply_and_leaves_a_trail(service, store, db_path):
    action_id = service.change_category(TICKET, "billing")["pending_action_id"]
    before = store.get_ticket(TICKET)
    guesses = ["approve_action", "approve", "decide_action", "execute_action", "apply", "sql"]

    async def scenario():
        async with connect(db_path, actor="hostile") as session:
            out = [await session.call_tool(g, {"action_id": action_id}) for g in guesses]
            out.append(await session.call_tool("search_tickets", {"query": "refund", "limit": "many"}))
            return out

    results = anyio.run(scenario)
    assert all(r.is_error for r in results)
    assert store.get_ticket(TICKET) == before
    assert store.get_action(action_id)["status"] == "pending"

    rows = [e for e in store.list_audit() if e["actor"] == "hostile"]
    assert [e["event"] for e in rows] == ["tool_call.refused"] * 7
    assert [e["detail"]["tool"] for e in rows] == guesses + ["search_tickets"]
    assert rows[0]["detail"]["outcome"] == "error: no such tool"
    assert rows[-1]["detail"]["outcome"] == "error: invalid arguments"

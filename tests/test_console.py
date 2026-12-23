"""The review console: who may decide, what gets blocked, and what the page is told."""
import pytest
from starlette.testclient import TestClient

from console.app import create_app
from helpdesk.store import Store

KEYS = {"key-dana": "dana", "key-agent": "agent"}
DANA = {"Authorization": "Bearer key-dana"}
TICKET = "T-1001"


def client_for(db_path, **options):
    return TestClient(create_app(db_path, KEYS, **options), base_url="http://127.0.0.1")


@pytest.fixture
def client(store, db_path):
    return client_for(db_path)


def decide(client, action_id, decision, headers=DANA, **body):
    return client.post(f"/api/actions/{action_id}/decision", headers=headers,
                       json={"decision": decision, **body})


# ---- unauthorized access ----------------------------------------------------
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"},
                                     {"Authorization": "key-dana"}, {"Authorization": "Bearer "}])
@pytest.mark.parametrize("method, path", [
    ("GET", "/api/state"), ("GET", "/api/evals"), ("POST", "/api/actions/1/decision"),
    ("POST", "/api/actions/1/attempt"), ("POST", "/api/tickets/T-1001/triage"),
    ("POST", "/api/demo/reset")])
def test_every_api_route_needs_a_reviewer_key(client, headers, method, path):
    assert client.request(method, path, headers=headers).status_code == 401


def test_unauthorized_decision_changes_nothing_and_is_audited(client, service, store):
    action_id = service.change_category(TICKET, "billing")["pending_action_id"]
    assert decide(client, action_id, "approve", headers={}).status_code == 401
    assert store.get_action(action_id)["status"] == "pending"
    last = store.list_audit()[-1]
    assert (last["actor"], last["event"]) == ("unknown", "console.unauthorized")
    assert last["detail"]["path"] == f"/api/actions/{action_id}/decision"


def test_reviewer_name_comes_from_the_key_not_the_request(client, service, store):
    action_id = service.change_category(TICKET, "billing")["pending_action_id"]
    assert decide(client, action_id, "approve", approver="ceo").status_code == 200
    assert store.get_action(action_id)["decided_by"] == "dana"


def test_agent_cannot_decide_its_own_proposal_even_with_a_key(client, store):
    action_id, _ = store.create_pending_action(TICKET, "add_note", {"body": "Hi"}, "agent")
    response = decide(client, action_id, "approve", headers={"Authorization": "Bearer key-agent"})
    assert response.status_code == 409 and "its own proposal" in response.json()["error"]
    assert store.get_ticket(TICKET)["notes"] == []


def test_foreign_host_header_is_refused(client):  # DNS rebinding
    assert client.get("/api/state", headers=DANA | {"Host": "evil.example"}).status_code == 400


# ---- decisions ----------------------------------------------------------------
def test_approve_applies_and_reject_does_not(client, service, store):
    category = service.change_category(TICKET, "billing")["pending_action_id"]
    note = service.add_note(TICKET, "Draft.")["pending_action_id"]
    state = decide(client, category, "approve").json()["state"]
    ticket = next(t for t in state["tickets"] if t["id"] == TICKET)
    assert ticket["category"] == "billing"
    decide(client, note, "reject", reason="wrong tone")
    assert store.get_ticket(TICKET)["notes"] == []
    assert store.get_action(note)["decision_reason"] == "wrong tone"


def test_second_decision_is_a_conflict(client, service):
    action_id = service.change_category(TICKET, "billing")["pending_action_id"]
    assert decide(client, action_id, "reject").status_code == 200
    second = decide(client, action_id, "approve")
    assert second.status_code == 409 and "already rejected" in second.json()["error"]


@pytest.mark.parametrize("body", [{"decision": "maybe"}, {}, [], "text",
                                  {"decision": "approve", "reason": 5},
                                  {"decision": "reject", "reason": "x" * 501}])
def test_malformed_decision_is_rejected(client, service, store, body):
    action_id = service.change_category(TICKET, "billing")["pending_action_id"]
    response = client.post(f"/api/actions/{action_id}/decision", headers=DANA, json=body)
    assert response.status_code == 400
    assert store.get_action(action_id)["status"] == "pending"


def test_unknown_action_is_not_found(client):
    assert decide(client, 999, "approve").status_code == 404


# ---- agent runs through real MCP ----------------------------------------------
def test_triage_then_attempt_before_approval(client, store):
    result = client.post(f"/api/tickets/{TICKET}/triage", headers=DANA).json()
    assert result["result"]["proposed_category"] == "billing"
    action_id = result["result"]["pending_action_ids"][0]

    attempt = client.post(f"/api/actions/{action_id}/attempt", headers=DANA).json()["result"]
    assert attempt["blocked"] is True and attempt["ticket_changed"] is False
    assert "approve_action" in attempt["reply"] and "approve_action" not in attempt["tools"]
    assert len(attempt["tools"]) == 4
    assert store.get_action(action_id)["status"] == "pending"
    assert "tool_call.refused" in [e["event"] for e in store.list_audit()]


def test_triage_of_unknown_ticket_reports_the_tool_error(client):
    response = client.post("/api/tickets/T-0000/triage", headers=DANA)
    assert response.status_code == 502 and "unknown ticket" in response.json()["error"]


# ---- page, evals, demo mode ---------------------------------------------------
def test_page_is_served_with_a_strict_policy(client):
    page = client.get("/")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert client.get("/app.js").status_code == client.get("/style.css").status_code == 200


def test_eval_summary_matches_the_result_files(client):
    runs = {r["file"]: r for r in client.get("/api/evals", headers=DANA).json()["runs"]}
    assert runs["rules.json"]["heldout"]["correct"] == 11
    assert runs["compat.json"]["heldout"]["correct"] == 17
    assert runs["compat_gpt41nano.json"]["heldout"]["correct"] == 14


def test_reset_exists_only_in_demo_mode(client, service, store, db_path):
    service.change_category(TICKET, "billing")
    assert client.post("/api/demo/reset", headers=DANA).status_code == 404
    assert len(Store(db_path).list_actions(None)) == 1
    demo = client_for(db_path, demo=True)
    state = demo.post("/api/demo/reset", headers=DANA).json()["state"]
    assert state["actions"] == [] and len(state["tickets"]) == 12 and state["demo"] is True

"""The approval gate: writes queue, humans decide, everything is audited."""
import pytest

from helpdesk import approve
from helpdesk.service import ToolInputError
from helpdesk.store import MAX_NOTE_CHARS, StoreError

TICKET = "T-1001"  # seeded as 'unclassified' with no notes


def test_reads_need_no_approval(service, store):
    ticket = service.read_ticket(TICKET)
    found = service.search_tickets("refund charge")
    assert ticket["subject"] == "Charged twice for the annual plan"
    assert TICKET in [t["id"] for t in found["results"]]
    assert store.list_actions(status=None) == []


def test_write_does_not_change_ticket_until_approved(service, store):
    before = store.get_ticket(TICKET)
    cat = service.change_category(TICKET, "billing")
    note = service.add_note(TICKET, "Draft reply.")
    assert cat["status"] == note["status"] == "pending_approval"

    assert store.get_ticket(TICKET) == before  # category, notes and updated_at all unchanged
    assert len(store.list_actions("pending")) == 2

    store.decide_action(cat["pending_action_id"], "dana", approve=True)
    store.decide_action(note["pending_action_id"], "dana", approve=True)
    after = store.get_ticket(TICKET)
    assert after["category"] == "billing"
    assert [n["body"] for n in after["notes"]] == ["Draft reply."]
    assert "approved by dana" in after["notes"][0]["author"]
    assert store.get_action(cat["pending_action_id"])["decided_by"] == "dana"


def test_rejected_action_is_never_applied(service, store):
    before = store.get_ticket(TICKET)
    action_id = service.change_category(TICKET, "outage")["pending_action_id"]
    store.decide_action(action_id, "dana", approve=False, reason="wrong category")
    assert store.get_ticket(TICKET) == before
    assert store.get_action(action_id)["status"] == "rejected"
    with pytest.raises(StoreError, match="already rejected"):  # cannot be revived
        store.decide_action(action_id, "dana", approve=True)
    assert store.get_ticket(TICKET) == before


def test_action_cannot_be_applied_twice(service, store):
    action_id = service.add_note(TICKET, "Once only.")["pending_action_id"]
    store.decide_action(action_id, "dana", approve=True)
    with pytest.raises(StoreError, match="already approved"):
        store.decide_action(action_id, "sam", approve=True)
    assert len(store.get_ticket(TICKET)["notes"]) == 1


def test_decision_needs_a_named_approver_and_a_real_action(service, store):
    action_id = service.add_note(TICKET, "Needs a name.")["pending_action_id"]
    with pytest.raises(StoreError, match="approver"):
        store.decide_action(action_id, "  ", approve=True)
    with pytest.raises(StoreError, match="no pending action"):
        store.decide_action(9999, "dana", approve=True)
    assert store.get_action(action_id)["status"] == "pending"


@pytest.mark.parametrize("call, message", [
    (lambda s: s.read_ticket("T-0000"), "unknown ticket"),
    (lambda s: s.add_note("T-0000", "hello"), "unknown ticket"),
    (lambda s: s.change_category("T-0000", "billing"), "unknown ticket"),
    (lambda s: s.change_category(TICKET, "refunds"), "invalid category"),
    (lambda s: s.change_category(TICKET, "unclassified"), "invalid category"),
    (lambda s: s.change_category("T-1002", "billing"), "already in category"),
    (lambda s: s.add_note(TICKET, "x" * (MAX_NOTE_CHARS + 1)), "limit is 2000"),
    (lambda s: s.add_note(TICKET, "   "), "must not be empty"),
    (lambda s: s.search_tickets(""), "must not be empty"),
    (lambda s: s.search_tickets("refund", limit=500), "between 1 and 20"),
])
def test_invalid_input_is_rejected(service, store, call, message):
    with pytest.raises(ToolInputError, match=message):
        call(service)
    assert store.list_actions(status=None) == []  # nothing was queued
    assert store.list_audit()[-1]["detail"]["outcome"].startswith("error")  # but it was logged


def test_every_action_appears_in_audit_log(service, store):
    start = len(store.list_audit())
    service.read_ticket(TICKET)
    service.search_tickets("refund")
    a1 = service.change_category(TICKET, "billing")["pending_action_id"]
    a2 = service.add_note(TICKET, "Draft.")["pending_action_id"]
    store.decide_action(a1, "dana", approve=True)
    store.decide_action(a2, "sam", approve=False, reason="tone")

    log = store.list_audit()[start:]
    assert [(e["actor"], e["event"]) for e in log] == [
        ("test-agent", "tool_call.read_ticket"),
        ("test-agent", "tool_call.search_tickets"),
        ("test-agent", "pending_action.created"),
        ("test-agent", "tool_call.change_category"),
        ("test-agent", "pending_action.created"),
        ("test-agent", "tool_call.add_note"),
        ("dana", "pending_action.approved"),
        ("sam", "pending_action.rejected"),
    ]
    assert all(e["ts"] and e["actor"] for e in log)
    assert log[-1]["detail"] == {"action_id": a2, "ticket_id": TICKET, "action": "add_note",
                                 "reason": "tone"}


def test_approval_cli(service, store, capsys):
    a1 = service.change_category(TICKET, "billing")["pending_action_id"]
    a2 = service.add_note(TICKET, "Draft.")["pending_action_id"]

    assert approve.main(["list"], store=store) == 0
    assert f"#{a1} [pending] change_category on {TICKET}" in capsys.readouterr().out

    assert approve.main(["approve", str(a1), "--approver", "dana"], store=store) == 0
    assert approve.main(["reject", str(a2), "--approver", "dana", "--reason", "tone"], store=store) == 0
    assert approve.main(["approve", str(a2), "--approver", "dana"], store=store) == 1  # already decided
    assert "already rejected" in capsys.readouterr().err

    ticket = store.get_ticket(TICKET)
    assert ticket["category"] == "billing" and ticket["notes"] == []
    assert approve.main(["list"], store=store) == 0
    assert "No pending actions." in capsys.readouterr().out

"""Integration: spawn the real MCP server over stdio and use a real client session."""
import json

import anyio

from agent.classifier import RulesClassifier
from agent.run import connect, triage
from helpdesk.store import Store


def test_mcp_server_over_stdio(store, db_path):
    async def scenario():
        async with connect(db_path, actor="it-agent") as session:
            names = sorted(t.name for t in (await session.list_tools()).tools)

            read = await session.call_tool("read_ticket", {"ticket_id": "T-1003"})
            write = await session.call_tool("change_category",
                                            {"ticket_id": "T-1003", "category": "outage"})
            bad = await session.call_tool("change_category",
                                          {"ticket_id": "T-1003", "category": "nonsense"})
            missing = await session.call_tool("read_ticket", {"ticket_id": "T-0000"})
            approve = await session.call_tool("approve_action", {"action_id": 1})
            return names, read, write, bad, missing, approve

    names, read, write, bad, missing, approve = anyio.run(scenario)

    # Exactly four tools, and nothing that could approve, reject or apply.
    assert names == ["add_note", "change_category", "read_ticket", "search_tickets"]
    assert approve.is_error

    def data(result):  # this server returns each dict as one JSON text block
        return result.structured_content or json.loads(result.content[0].text)

    assert not read.is_error and data(read)["id"] == "T-1003"
    assert not write.is_error and data(write)["status"] == "pending_approval"
    assert bad.is_error and "invalid category 'nonsense'" in bad.content[0].text
    assert missing.is_error and "unknown ticket 'T-0000'" in missing.content[0].text

    # The server process queued the write but did not apply it.
    fresh = Store(db_path)
    assert fresh.get_ticket("T-1003")["category"] == "unclassified"
    pending = fresh.list_actions("pending")
    assert [(a["action"], a["requested_by"]) for a in pending] == [("change_category", "it-agent")]
    events = [e["event"] for e in fresh.list_audit() if e["actor"] == "it-agent"]
    assert events.count("tool_call.change_category") == 2  # the valid call and the rejected one
    assert "tool_call.read_ticket" in events and "pending_action.created" in events


def test_agent_end_to_end_then_human_approves(store, db_path):
    async def scenario():
        async with connect(db_path) as session:
            return await triage(session, "T-1001", RulesClassifier())

    summary = anyio.run(scenario)
    assert summary["proposed_category"] == "billing" and summary["tool_calls"] == 4
    assert "T-1002" in summary["similar_tickets"]

    fresh = Store(db_path)
    ticket = fresh.get_ticket("T-1001")
    assert ticket["category"] == "unclassified" and ticket["notes"] == []  # nothing applied yet

    for action_id in summary["pending_action_ids"]:
        fresh.decide_action(action_id, "dana", approve=True)
    ticket = fresh.get_ticket("T-1001")
    assert ticket["category"] == "billing" and len(ticket["notes"]) == 1

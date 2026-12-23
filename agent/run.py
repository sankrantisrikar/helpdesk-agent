"""Triage agent. Talks to the helpdesk only through MCP over stdio.

  python -m agent.run T-1001
  python -m agent.run --all --classifier rules --max-steps 8

The agent can read and propose. It cannot approve: the server has no such tool.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters, stdio_client

from .classifier import Classifier, get_classifier

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MAX_STEPS = 8
DEFAULT_TOOL_TIMEOUT = 30.0  # seconds


class StepLimitExceeded(RuntimeError):
    """The agent tried to make more tool calls than its budget allows."""


class ToolCallError(RuntimeError):
    """The server rejected a tool call (bad input, unknown ticket and so on)."""


class ToolTimeout(RuntimeError):
    """A tool call got no reply in time. The server may still have done the work."""


AGENT_ERRORS = (StepLimitExceeded, ToolCallError, ToolTimeout)


class ToolRunner:
    """Wraps an MCP session. Enforces a tool call limit and a timeout on each call."""

    def __init__(self, session, max_steps: int = DEFAULT_MAX_STEPS,
                 timeout: float = DEFAULT_TOOL_TIMEOUT):
        self.session, self.max_steps, self.timeout, self.steps = session, max_steps, timeout, 0

    async def call(self, name: str, arguments: dict) -> dict:
        if self.steps >= self.max_steps:
            raise StepLimitExceeded(
                f"step limit of {self.max_steps} tool calls reached; refused to call '{name}'")
        self.steps += 1
        try:
            with anyio.fail_after(self.timeout):
                result = await self.session.call_tool(name, arguments)
        except TimeoutError:
            raise ToolTimeout(f"{name} gave no reply within {self.timeout:g} seconds; "
                              "a proposal may already be queued, and retrying is safe") from None
        text = "".join(getattr(c, "text", "") for c in result.content)
        if result.is_error:
            raise ToolCallError(f"{name} failed: {text}")
        if result.structured_content is not None:
            return result.structured_content
        return json.loads(text)


@asynccontextmanager
async def connect(db_path: str | None = None, actor: str = "agent"):
    """Spawn the helpdesk MCP server as a subprocess and yield a client session."""
    env = dict(os.environ, HELPDESK_ACTOR=actor)
    if db_path:
        env["HELPDESK_DB"] = str(db_path)
    params = StdioServerParameters(command=sys.executable, args=["-m", "helpdesk.server"],
                                   env=env, cwd=str(ROOT))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


async def triage(session, ticket_id: str, classifier: Classifier,
                 max_steps: int = DEFAULT_MAX_STEPS) -> dict:
    """Read, search, classify, then propose a category change and a draft note."""
    tools = ToolRunner(session, max_steps)
    ticket = await tools.call("read_ticket", {"ticket_id": ticket_id})

    found = await tools.call("search_tickets", {"query": ticket["subject"], "limit": 5})
    similar = [t for t in found["results"] if t["id"] != ticket_id]

    result = classifier.classify(ticket["subject"], ticket["body"])
    pending: list[int] = []
    if result.category != ticket["category"]:
        proposal = await tools.call("change_category",
                                    {"ticket_id": ticket_id, "category": result.category})
        pending.append(proposal["pending_action_id"])

    draft = classifier.draft_reply(ticket, result.category, similar)
    proposal = await tools.call("add_note", {"ticket_id": ticket_id, "body": draft})
    pending.append(proposal["pending_action_id"])

    return {"ticket_id": ticket_id, "current_category": ticket["category"],
            "proposed_category": result.category, "confidence": result.confidence,
            "reason": result.reason, "similar_tickets": [t["id"] for t in similar],
            "pending_action_ids": pending, "tool_calls": tools.steps}


async def run(ticket_ids: list[str], classifier_name: str, max_steps: int,
              db_path: str | None = None) -> list[dict]:
    classifier = get_classifier(classifier_name)
    summaries, error = [], None
    async with connect(db_path) as session:
        try:
            for ticket_id in ticket_ids:  # the step budget is per ticket
                summaries.append(await triage(session, ticket_id, classifier, max_steps))
        except AGENT_ERRORS as exc:
            error = exc  # re-raised below, outside the task groups, so callers see it unwrapped
    if error:
        raise error
    return summaries


def main() -> int:
    parser = argparse.ArgumentParser(description="Triage tickets through the helpdesk MCP server.")
    parser.add_argument("ticket_ids", nargs="*")
    parser.add_argument("--all", action="store_true", help="triage every unclassified ticket")
    parser.add_argument("--classifier", choices=["rules", "llm", "compat"], default="rules")
    parser.add_argument("--max-steps", type=int, default=DEFAULT_MAX_STEPS)
    parser.add_argument("--db", help="database path (default: HELPDESK_DB or helpdesk.db)")
    args = parser.parse_args()
    ids = list(args.ticket_ids)
    if args.all:
        from helpdesk.store import UNCLASSIFIED, Store  # local read to pick the work list only
        store = Store(args.db)
        ids = [r["id"] for r in store.conn.execute(
            "SELECT id FROM tickets WHERE category = ? ORDER BY id", (UNCLASSIFIED,))]
    if not ids:
        parser.error("give at least one ticket id, or --all")
    try:
        summaries = anyio.run(run, ids, args.classifier, args.max_steps, args.db)
    except AGENT_ERRORS as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summaries, indent=2))
    print("Nothing was applied. Review with: python -m helpdesk.approve list", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

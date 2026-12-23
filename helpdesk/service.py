"""Tool logic: validation, audit logging and the pending-action rule.

The MCP server is a thin wrapper around these functions, so the same rules
can be unit tested without starting a server. There is no approve function
here on purpose. Approval lives in helpdesk/approve.py and is never exposed
over MCP.
"""
from __future__ import annotations

from .store import CATEGORIES, MAX_NOTE_CHARS, Store


class ToolInputError(ValueError):
    """The caller sent bad input. The message is safe to show to the agent."""


class HelpdeskService:
    def __init__(self, store: Store, actor: str = "agent"):
        self.store = store
        self.actor = actor

    def _log(self, tool: str, args: dict, outcome: str) -> None:
        self.store.audit(self.actor, f"tool_call.{tool}", {"args": args, "outcome": outcome})

    def log_refused(self, tool: str, args: dict, why: str) -> None:
        """Record a call that never reached a tool. Names and argument keys only, both cut short,
        because everything here is chosen by the caller."""
        self.store.audit(self.actor, "tool_call.refused",
                         {"tool": str(tool)[:80], "arg_names": [str(k)[:40] for k in list(args)[:10]],
                          "outcome": f"error: {why}"})

    def _fail(self, tool: str, args: dict, message: str):
        self._log(tool, args, f"error: {message}")
        raise ToolInputError(message)

    def _require_ticket(self, tool: str, args: dict, ticket_id: str) -> dict:
        ticket = self.store.get_ticket(ticket_id) if isinstance(ticket_id, str) else None
        if ticket is None:
            self._fail(tool, args, f"unknown ticket '{ticket_id}'")
        return ticket

    # ---- reads: run freely ----------------------------------------------
    def search_tickets(self, query: str, limit: int = 5) -> dict:
        args = {"query": query, "limit": limit}
        if not isinstance(query, str) or not query.strip():
            self._fail("search_tickets", args, "query must not be empty")
        if len(query) > 200:
            self._fail("search_tickets", args, "query must be 200 characters or fewer")
        if not isinstance(limit, int) or not 1 <= limit <= 20:
            self._fail("search_tickets", args, "limit must be between 1 and 20")
        results = self.store.search_tickets(query, limit)
        self._log("search_tickets", args, f"ok: {len(results)} results")
        return {"results": results}

    def read_ticket(self, ticket_id: str) -> dict:
        args = {"ticket_id": ticket_id}
        ticket = self._require_ticket("read_ticket", args, ticket_id)
        self._log("read_ticket", args, "ok")
        return ticket

    # ---- writes: never applied here, only queued ---------------------------
    def add_note(self, ticket_id: str, body: str) -> dict:
        args = {"ticket_id": ticket_id, "body_chars": len(body) if isinstance(body, str) else None}
        self._require_ticket("add_note", args, ticket_id)
        if not isinstance(body, str) or not body.strip():
            self._fail("add_note", args, "note body must not be empty")
        if len(body) > MAX_NOTE_CHARS:
            self._fail("add_note", args,
                       f"note is {len(body)} characters; the limit is {MAX_NOTE_CHARS}")
        return self._queue("add_note", args, ticket_id, {"body": body})

    def change_category(self, ticket_id: str, category: str) -> dict:
        args = {"ticket_id": ticket_id, "category": category}
        ticket = self._require_ticket("change_category", args, ticket_id)
        if category not in CATEGORIES:
            self._fail("change_category", args,
                       f"invalid category '{category}'; valid: {', '.join(CATEGORIES)}")
        if ticket["category"] == category:
            self._fail("change_category", args, f"ticket is already in category '{category}'")
        return self._queue("change_category", args, ticket_id, {"category": category})

    def _queue(self, tool: str, args: dict, ticket_id: str, payload: dict) -> dict:
        action_id, created = self.store.create_pending_action(ticket_id, tool, payload, self.actor)
        self._log(tool, args, f"ok: pending action {action_id}" if created
                  else f"ok: duplicate of pending action {action_id}")
        return {"status": "pending_approval", "pending_action_id": action_id,
                "duplicate": not created,
                "message": "Not applied. A human must approve this action."}

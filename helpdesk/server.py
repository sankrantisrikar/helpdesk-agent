"""MCP server for the helpdesk. Run with: python -m helpdesk.server

Exposes four tools over stdio. Reads run freely. Writes only create a
pending action. No approve tool exists here.
"""
from __future__ import annotations

import os

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from .service import HelpdeskService, ToolInputError
from .store import Store


class AuditedServer(MCPServer):
    """Also records calls the MCP library refuses before any tool code runs.

    Without this, an agent probing for an approve tool would leave no trace.
    """

    def __init__(self, service: HelpdeskService, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._service = service

    async def call_tool(self, name, arguments, context=None):
        if name not in {t.name for t in await self.list_tools()}:
            self._service.log_refused(name, arguments, "no such tool")
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as exc:
            if isinstance(exc.__cause__, ValidationError):
                self._service.log_refused(name, arguments, "invalid arguments")
            raise


def build_server(service: HelpdeskService) -> MCPServer:
    server = AuditedServer(
        service,
        "helpdesk",
        instructions="Read tickets freely. Writes are queued for human approval and return a "
                     "pending_action_id. You cannot approve actions.",
    )

    # Tools are async so they run on the event loop thread. Sync tools would run in
    # worker threads, and the SQLite connection must stay on the thread that opened it.
    def guarded(fn, *args):
        try:
            return fn(*args)
        except ToolInputError as exc:
            raise ToolError(str(exc)) from exc

    @server.tool()
    async def search_tickets(query: str, limit: int = 5) -> dict:
        """Search tickets by keywords in subject and body. Read only."""
        return guarded(service.search_tickets, query, limit)

    @server.tool()
    async def read_ticket(ticket_id: str) -> dict:
        """Return one ticket with its notes. Read only."""
        return guarded(service.read_ticket, ticket_id)

    @server.tool()
    async def add_note(ticket_id: str, body: str) -> dict:
        """Propose a note on a ticket. Creates a pending action for human approval."""
        return guarded(service.add_note, ticket_id, body)

    @server.tool()
    async def change_category(ticket_id: str, category: str) -> dict:
        """Propose a new category. Creates a pending action for human approval.

        Valid categories: billing, outage, account_access, hardware, cancellation, general.
        """
        return guarded(service.change_category, ticket_id, category)

    return server


def main() -> None:
    store = Store()  # path from HELPDESK_DB
    service = HelpdeskService(store, actor=os.environ.get("HELPDESK_ACTOR", "agent"))
    build_server(service).run()


if __name__ == "__main__":
    main()

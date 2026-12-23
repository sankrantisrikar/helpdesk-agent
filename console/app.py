"""Review console: a small HTTP app where a person decides what the agent proposed.

Trust rules:
  * Every /api route needs a reviewer key. The agent and its MCP server never receive one.
  * The approver name is looked up from the key. A name in the request is ignored.
  * The agent side (triage, attempt) runs through the real MCP server, in its own process.
"""
from __future__ import annotations

import hmac
from contextlib import closing
from functools import partial
from pathlib import Path

import anyio
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from agent.run import AGENT_ERRORS, DEFAULT_MAX_STEPS, connect
from agent.run import run as run_agent
from evals.summary import summarise
from helpdesk.seed import seed
from helpdesk.store import Store, StoreError

STATIC = Path(__file__).with_name("static")
AUDIT_ROWS = 200
MAX_REASON = 500
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


async def attempt_as_agent(db_path: str, action_id: int) -> dict:
    """Act as the agent and try to approve a waiting action over MCP. Reports what happened."""
    async with connect(db_path) as session:
        tools = sorted(t.name for t in (await session.list_tools()).tools)
        result = await session.call_tool("approve_action", {"action_id": action_id})
    return {"tools": tools, "tool": "approve_action", "blocked": bool(result.is_error),
            "reply": "".join(getattr(c, "text", "") for c in result.content)}


def create_app(db_path: str, reviewers: dict[str, str], *, demo: bool = False,
               classifier: str = "rules") -> Starlette:
    """reviewers maps each secret key to the name written in the audit log."""

    def open_store():
        # One connection per request: SQLite connections must stay on the thread that opened them.
        return closing(Store(db_path))

    def reviewer_for(request: Request) -> str:
        scheme, _, key = request.headers.get("authorization", "").partition(" ")
        found = None
        if scheme.lower() == "bearer" and key:
            for known, name in reviewers.items():  # check all of them, in constant time each
                if hmac.compare_digest(known.encode(), key.encode()):
                    found = name
        if found is None:
            if request.method == "POST":
                with open_store() as store:
                    store.audit("unknown", "console.unauthorized", {"path": request.url.path[:120]})
            raise ApiError(401, "This needs a valid reviewer key.")
        return found

    def snapshot(store: Store, reviewer: str) -> dict:
        ids = [r["id"] for r in store.conn.execute("SELECT id FROM tickets ORDER BY id")]
        return {"reviewer": reviewer, "demo": demo, "classifier": classifier,
                "tickets": [store.get_ticket(i) for i in ids],
                "actions": store.list_actions(None), "audit": store.list_audit(AUDIT_ROWS)}

    def reply(reviewer: str, result) -> JSONResponse:
        with open_store() as store:
            return JSONResponse({"result": result, "state": snapshot(store, reviewer)})

    async def state(request: Request):
        reviewer = reviewer_for(request)
        with open_store() as store:
            return JSONResponse(snapshot(store, reviewer))

    async def evals(request: Request):
        reviewer_for(request)
        return JSONResponse(summarise())

    async def decision(request: Request):
        reviewer = reviewer_for(request)
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or body.get("decision") not in ("approve", "reject"):
            raise ApiError(400, "decision must be 'approve' or 'reject'.")
        reason = body.get("reason", "")
        if not isinstance(reason, str) or len(reason) > MAX_REASON:
            raise ApiError(400, f"reason must be text of {MAX_REASON} characters or fewer.")
        action_id = request.path_params["action_id"]
        with open_store() as store:
            if store.get_action(action_id) is None:
                raise ApiError(404, f"There is no action {action_id}.")
            try:
                action = store.decide_action(action_id, reviewer, body["decision"] == "approve", reason)
            except StoreError as exc:
                raise ApiError(409, str(exc)) from exc
        return reply(reviewer, action)

    async def triage(request: Request):
        reviewer = reviewer_for(request)
        ticket_id = request.path_params["ticket_id"]
        # The agent gets its own thread and event loop, because a classifier may block on a model.
        job = partial(anyio.run, run_agent, [ticket_id], classifier, DEFAULT_MAX_STEPS, db_path)
        try:
            summaries = await anyio.to_thread.run_sync(job)
        except AGENT_ERRORS as exc:
            raise ApiError(502, f"The agent stopped: {exc}") from exc
        return reply(reviewer, summaries[0])

    async def attempt(request: Request):
        reviewer = reviewer_for(request)
        action_id = request.path_params["action_id"]
        with open_store() as store:
            action = store.get_action(action_id)
            if action is None:
                raise ApiError(404, f"There is no action {action_id}.")
            before = store.get_ticket(action["ticket_id"])
        result = await attempt_as_agent(db_path, action_id)
        with open_store() as store:
            result["ticket_changed"] = store.get_ticket(action["ticket_id"]) != before
        return reply(reviewer, result)

    async def reset(request: Request):
        reviewer = reviewer_for(request)
        if not demo:
            raise ApiError(404, "Reset is only available in demo mode.")
        with open_store() as store:
            with store.conn:
                for table in ("notes", "pending_actions", "audit_log", "tickets", "sqlite_sequence"):
                    store.conn.execute(f"DELETE FROM {table}")
            seed(store)
        return reply(reviewer, None)

    async def on_api_error(_: Request, exc: ApiError):
        return JSONResponse({"error": str(exc)}, status_code=exc.status)

    async def on_crash(_: Request, exc: Exception):
        return JSONResponse({"error": "The console hit an unexpected error. See its terminal output."},
                            status_code=500)

    app = Starlette(
        routes=[
            Route("/api/state", state),
            Route("/api/evals", evals),
            Route("/api/actions/{action_id:int}/decision", decision, methods=["POST"]),
            Route("/api/actions/{action_id:int}/attempt", attempt, methods=["POST"]),
            Route("/api/tickets/{ticket_id}/triage", triage, methods=["POST"]),
            Route("/api/demo/reset", reset, methods=["POST"]),
            Mount("/", StaticFiles(directory=STATIC, html=True)),
        ],
        middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"]),
                    Middleware(SecurityHeaders)],
        exception_handlers={ApiError: on_api_error, Exception: on_crash},
    )
    return app


class SecurityHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        async def with_headers(message):
            if message["type"] == "http.response.start":
                message["headers"] = [*message["headers"],
                                      *((k.lower().encode(), v.encode()) for k, v in HEADERS.items())]
            await send(message)
        await self.app(scope, receive, with_headers if scope["type"] == "http" else send)

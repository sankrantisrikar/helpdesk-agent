"""All storage for the helpdesk lives in this module.

Everything else (MCP server, approval CLI, tests) talks to a `Store` object.
To move to Postgres or Jira, write another class with the same public methods.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone

CATEGORIES = ("billing", "outage", "account_access", "hardware", "cancellation", "general")
UNCLASSIFIED = "unclassified"  # intake default; not a valid target for change_category
MAX_NOTE_CHARS = 2000
WRITE_ACTIONS = ("add_note", "change_category")
STOPWORDS = frozenset("the for and our you your with not has have was are this that from will "
                      "how can please does its after all get".split())

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    requester TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'unclassified',
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id TEXT NOT NULL REFERENCES tickets(id),
    author TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pending_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id TEXT NOT NULL REFERENCES tickets(id),
    action TEXT NOT NULL,
    payload TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    decided_by TEXT,
    decision_reason TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor TEXT NOT NULL,
    event TEXT NOT NULL,
    detail TEXT NOT NULL
);
"""


class StoreError(Exception):
    """Raised for invalid operations, such as deciding an action twice."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_db_path() -> str:
    return os.environ.get("HELPDESK_DB", "helpdesk.db")


class Store:
    """SQLite implementation of the helpdesk system of record."""

    def __init__(self, path: str | None = None):
        self.path = path or default_db_path()
        self.conn = sqlite3.connect(self.path, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---- tickets (reads) -------------------------------------------------
    def create_ticket(self, id: str, subject: str, body: str, requester: str,
                      category: str = UNCLASSIFIED) -> None:
        ts = now()
        with self.conn:
            self.conn.execute(
                "INSERT INTO tickets (id, subject, body, requester, category, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (id, subject, body, requester, category, ts, ts),
            )

    def get_ticket(self, ticket_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if row is None:
            return None
        ticket = dict(row)
        notes = self.conn.execute(
            "SELECT author, body, created_at FROM notes WHERE ticket_id = ? ORDER BY id", (ticket_id,)
        ).fetchall()
        ticket["notes"] = [dict(n) for n in notes]
        return ticket

    def count_tickets(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]

    def search_tickets(self, query: str, limit: int = 5) -> list[dict]:
        """Rank tickets by how many query terms appear in subject or body."""
        words = re.findall(r"[a-z0-9]+", query.lower())
        terms = [w for w in dict.fromkeys(words) if len(w) > 2 and w not in STOPWORDS][:8]
        if not terms:
            return []
        score = " + ".join(["(lower(subject || ' ' || body) LIKE ?)"] * len(terms))
        rows = self.conn.execute(
            f"SELECT id, subject, category, status, ({score}) AS score FROM tickets"
            " WHERE score > 0 ORDER BY score DESC, id LIMIT ?",
            [f"%{t}%" for t in terms] + [limit],
        ).fetchall()
        return [dict(r) for r in rows]

    # ---- pending actions (the only write path) ---------------------------
    def create_pending_action(self, ticket_id: str, action: str, payload: dict,
                              requested_by: str) -> tuple[int, bool]:
        """Queue one proposal. Returns (action id, created).

        If the same requester already has an identical proposal waiting, that one is
        returned and created is False. This makes a retry after a lost reply safe.
        """
        if action not in WRITE_ACTIONS:
            raise StoreError(f"unknown action '{action}'")
        body = json.dumps(payload, sort_keys=True)
        with self.conn:
            # Take the write lock before looking, so two identical proposals cannot both miss.
            self.conn.execute("BEGIN IMMEDIATE")
            waiting = self.conn.execute(
                "SELECT id FROM pending_actions WHERE status = 'pending' AND ticket_id = ?"
                " AND action = ? AND payload = ? AND requested_by = ?",
                (ticket_id, action, body, requested_by)).fetchone()
            if waiting:
                return waiting["id"], False
            cur = self.conn.execute(
                "INSERT INTO pending_actions (ticket_id, action, payload, requested_by, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (ticket_id, action, body, requested_by, now()),
            )
            action_id = cur.lastrowid
            self._audit(requested_by, "pending_action.created",
                        {"action_id": action_id, "ticket_id": ticket_id, "action": action,
                         "payload": payload})
        return action_id, True

    def get_action(self, action_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM pending_actions WHERE id = ?", (action_id,)).fetchone()
        return self._action(row) if row else None

    def list_actions(self, status: str | None = "pending") -> list[dict]:
        sql, args = "SELECT * FROM pending_actions", []
        if status:
            sql, args = sql + " WHERE status = ?", [status]
        return [self._action(r) for r in self.conn.execute(sql + " ORDER BY id", args)]

    def decide_action(self, action_id: int, approver: str, approve: bool, reason: str = "") -> dict:
        """Approve or reject one pending action. Approval applies the write.

        The decision, the write and the audit row commit in one transaction.
        """
        if not approver or not approver.strip():
            raise StoreError("an approver name is required")
        with self.conn:
            # Claim the row first, so two approvers cannot both apply it.
            cur = self.conn.execute(
                "UPDATE pending_actions SET status = ?, decided_by = ?, decision_reason = ?,"
                " decided_at = ? WHERE id = ? AND status = 'pending'",
                ("approved" if approve else "rejected", approver, reason, now(), action_id),
            )
            if cur.rowcount == 0:
                existing = self.get_action(action_id)
                if existing is None:
                    raise StoreError(f"no pending action with id {action_id}")
                raise StoreError(f"action {action_id} was already {existing['status']}")
            action = self.get_action(action_id)
            if approver.strip().lower() == action["requested_by"].strip().lower():
                raise StoreError(f"{approver.strip()} cannot decide its own proposal")  # rolls back
            if approve:
                self._apply(action, approver)
            self._audit(approver, "pending_action.approved" if approve else "pending_action.rejected",
                        {"action_id": action_id, "ticket_id": action["ticket_id"],
                         "action": action["action"], "reason": reason})
        return action

    def _apply(self, action: dict, approver: str) -> None:
        ticket_id, payload, ts = action["ticket_id"], action["payload"], now()
        if action["action"] == "add_note":
            author = f"{action['requested_by']} (approved by {approver})"
            self.conn.execute(
                "INSERT INTO notes (ticket_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                (ticket_id, author, payload["body"], ts),
            )
        elif action["action"] == "change_category":
            self.conn.execute("UPDATE tickets SET category = ? WHERE id = ?",
                              (payload["category"], ticket_id))
        self.conn.execute("UPDATE tickets SET updated_at = ? WHERE id = ?", (ts, ticket_id))

    @staticmethod
    def _action(row: sqlite3.Row) -> dict:
        action = dict(row)
        action["payload"] = json.loads(action["payload"])
        return action

    # ---- audit log -------------------------------------------------------
    def _audit(self, actor: str, event: str, detail: dict) -> None:
        self.conn.execute("INSERT INTO audit_log (ts, actor, event, detail) VALUES (?, ?, ?, ?)",
                          (now(), actor, event, json.dumps(detail)))

    def audit(self, actor: str, event: str, detail: dict) -> None:
        with self.conn:
            self._audit(actor, event, detail)

    def list_audit(self, limit: int | None = None) -> list[dict]:
        sql = "SELECT * FROM audit_log ORDER BY id"
        rows = self.conn.execute(sql).fetchall()
        out = [dict(r) | {"detail": json.loads(r["detail"])} for r in rows]
        return out[-limit:] if limit else out

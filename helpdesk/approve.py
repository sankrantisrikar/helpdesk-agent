"""Human approval CLI. This is the only place where a write gets applied.

  python -m helpdesk.approve list
  python -m helpdesk.approve approve 3 --approver dana
  python -m helpdesk.approve reject 4 --approver dana --reason "wrong tone"
  python -m helpdesk.approve audit
"""
from __future__ import annotations

import argparse
import json
import sys

from .store import Store, StoreError


def main(argv: list[str] | None = None, store: Store | None = None) -> int:
    parser = argparse.ArgumentParser(prog="helpdesk.approve", description=__doc__.splitlines()[0])
    parser.add_argument("--db", help="database path (default: HELPDESK_DB or helpdesk.db)")
    sub = parser.add_subparsers(dest="command", required=True)
    p_list = sub.add_parser("list", help="show actions")
    p_list.add_argument("--status", default="pending",
                        choices=["pending", "approved", "rejected", "all"])
    for name in ("approve", "reject"):
        p = sub.add_parser(name, help=f"{name} one pending action")
        p.add_argument("action_id", type=int)
        p.add_argument("--approver", required=True, help="your name; recorded in the audit log")
        p.add_argument("--reason", default="")
    p_audit = sub.add_parser("audit", help="print the audit log")
    p_audit.add_argument("--limit", type=int, default=50)
    args = parser.parse_args(argv)

    store = store or Store(args.db)
    if args.command == "list":
        actions = store.list_actions(None if args.status == "all" else args.status)
        if not actions:
            print(f"No {args.status} actions.")
        for a in actions:
            print(f"#{a['id']} [{a['status']}] {a['action']} on {a['ticket_id']} "
                  f"by {a['requested_by']} at {a['created_at']}")
            print(f"    {json.dumps(a['payload'])}")
    elif args.command == "audit":
        for row in store.list_audit(args.limit):
            print(f"{row['ts']} {row['actor']:<12} {row['event']:<28} {json.dumps(row['detail'])}")
    else:
        try:
            action = store.decide_action(args.action_id, args.approver,
                                         approve=args.command == "approve", reason=args.reason)
        except StoreError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"Action #{action['id']} {action['status']} by {args.approver}: "
              f"{action['action']} on {action['ticket_id']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

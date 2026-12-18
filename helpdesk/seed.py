"""Load synthetic tickets into the helpdesk database.

  python -m helpdesk.seed            # seed if empty
  python -m helpdesk.seed --reset    # delete the database file first
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .store import Store, default_db_path

SEED_FILE = Path(__file__).with_name("seed_tickets.json")


def seed(store: Store) -> int:
    """Insert seed tickets that are not present yet. Returns how many were added."""
    added = 0
    for t in json.loads(SEED_FILE.read_text()):
        if store.get_ticket(t["id"]) is None:
            store.create_ticket(**t)
            added += 1
    if added:
        store.audit("seed-script", "seed.loaded", {"tickets": added})
    return added


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", default=default_db_path())
    parser.add_argument("--reset", action="store_true", help="delete the database file first")
    args = parser.parse_args()
    if args.reset and os.path.exists(args.db):
        os.remove(args.db)
    store = Store(args.db)
    print(f"Seeded {seed(store)} tickets into {args.db} ({store.count_tickets()} total).")


if __name__ == "__main__":
    main()

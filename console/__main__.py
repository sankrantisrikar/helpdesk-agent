"""Start the review console on this computer.

  python -m console --demo                      # throwaway synthetic data, opens the browser
  python -m console --reviewer dana             # your HELPDESK_DB database
  python -m console --reviewer dana --reviewer sam
"""
from __future__ import annotations

import argparse
import secrets
import tempfile
import threading
import webbrowser
from pathlib import Path

import uvicorn

from helpdesk.seed import seed
from helpdesk.store import Store, default_db_path

from .app import create_app

HOST = "127.0.0.1"  # local only: keys travel over plain HTTP


def serve(db_path: str, args: argparse.Namespace) -> None:
    keys = {secrets.token_urlsafe(24): name for name in dict.fromkeys(args.reviewer or ["dana"])}
    print("Review console. Each link signs in one reviewer, so share it only with that person.")
    links = []
    for key, name in keys.items():
        # The part after # stays in the browser. It is never sent to a server or logged.
        links.append(f"http://{HOST}:{args.port}/#key={key}")
        print(f"  {name}: {links[-1]}", flush=True)
    if not args.no_open:
        threading.Timer(1.0, webbrowser.open, [links[0]]).start()
    app = create_app(db_path, keys, demo=args.demo, classifier=args.classifier)
    uvicorn.run(app, host=HOST, port=args.port, log_level="warning")


def main() -> None:
    parser = argparse.ArgumentParser(prog="console", description=__doc__.splitlines()[0])
    parser.add_argument("--db", help="database path (default: HELPDESK_DB or helpdesk.db)")
    parser.add_argument("--reviewer", action="append", type=str.strip, metavar="NAME",
                        help="who may decide; repeat for more people (default: dana)")
    parser.add_argument("--port", type=int, default=8017)
    parser.add_argument("--classifier", choices=["rules", "llm", "compat"], default="rules")
    parser.add_argument("--demo", action="store_true", help="use throwaway synthetic data")
    parser.add_argument("--no-open", action="store_true", help="do not open a browser")
    args = parser.parse_args()
    if args.demo and args.db:
        parser.error("--demo always uses a throwaway database, so it cannot be combined with --db")
    if not all(args.reviewer or ["dana"]):
        parser.error("a reviewer name must not be empty")
    if not args.demo:
        return serve(args.db or default_db_path(), args)
    with tempfile.TemporaryDirectory(prefix="helpdesk-demo-") as folder:
        path = str(Path(folder) / "demo.db")
        store = Store(path)
        seed(store)
        store.close()
        serve(path, args)


if __name__ == "__main__":
    main()

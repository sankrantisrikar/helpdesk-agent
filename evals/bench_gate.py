"""What does the approval gate cost in time? Takes a few seconds.

  python -m evals.bench_gate      # writes evals/results/gate_latency.json

Compares a direct write (no gate) with proposing and approving the same write. Times are
for this machine only. Human review time is not included, and it is the real cost.
"""
from __future__ import annotations

import json
import platform
import statistics
import tempfile
import time
from datetime import datetime, timezone
from itertools import cycle
from pathlib import Path

import anyio

from agent.classifier import RulesClassifier
from agent.run import connect, triage
from helpdesk.seed import seed
from helpdesk.service import HelpdeskService
from helpdesk.store import CATEGORIES, Store

OUT = Path(__file__).resolve().parent / "results" / "gate_latency.json"
WARMUP, N, N_TRIAGE = 20, 500, 60
TICKET = "T-1001"


def spread(samples: list[float]) -> dict:
    ms = sorted(s * 1000 for s in samples)
    return {"n": len(ms), "median_ms": round(statistics.median(ms), 3),
            "p95_ms": round(ms[int(len(ms) * 0.95)], 3)}


def timed(fn, n: int) -> list[float]:
    out = []
    for i in range(WARMUP + n):
        start = time.perf_counter()
        fn(i)
        if i >= WARMUP:
            out.append(time.perf_counter() - start)
    return out


async def over_mcp(path: str) -> tuple[list[float], list[float]]:
    calls, runs = [], []
    async with connect(path) as session:
        for i in range(WARMUP + N):
            start = time.perf_counter()
            await session.call_tool("add_note", {"ticket_id": TICKET, "body": f"note {i}"})
            if i >= WARMUP:
                calls.append(time.perf_counter() - start)
        store = Store(path)
        for _ in range(N_TRIAGE):
            # Clear the last run's proposals, or this would only time the duplicate check.
            for action in store.list_actions("pending"):
                if action["ticket_id"] == "T-1003":
                    store.decide_action(action["id"], "dana", approve=False)
            start = time.perf_counter()
            await triage(session, "T-1003", RulesClassifier())
            runs.append(time.perf_counter() - start)
        store.close()
    return calls, runs


def main() -> None:
    results = {}
    with tempfile.TemporaryDirectory() as folder:
        def fresh(name: str) -> Store:
            store = Store(str(Path(folder) / name))
            seed(store)
            return store

        store, names = fresh("direct.db"), cycle(CATEGORIES)

        def direct(_):
            with store.conn:
                store._apply({"ticket_id": TICKET, "action": "change_category", "requested_by": "agent",
                              "payload": {"category": next(names)}}, "nobody")
        results["direct_write_no_gate"] = spread(timed(direct, N))

        gated, names2 = fresh("gated.db"), cycle(CATEGORIES)
        service = HelpdeskService(gated)

        def propose_and_approve(_):
            action = service.change_category(TICKET, next(names2))
            gated.decide_action(action["pending_action_id"], "dana", approve=True)
        results["propose_and_approve_in_process"] = spread(timed(propose_and_approve, N))

        fresh("mcp.db").close()
        calls, runs = anyio.run(over_mcp, str(Path(folder) / "mcp.db"))
        results["propose_over_mcp_stdio"] = spread(calls)
        results["full_triage_rules_over_mcp"] = spread(runs)

    report = {"measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "python": platform.python_version(), "platform": platform.platform(),
              "machine": platform.machine(), "results": results}
    OUT.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{'operation':<34}{'n':>5}{'median ms':>11}{'p95 ms':>9}")
    for name, r in results.items():
        print(f"{name:<34}{r['n']:>5}{r['median_ms']:>11}{r['p95_ms']:>9}")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()

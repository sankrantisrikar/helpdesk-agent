"""Compare the saved eval runs. Reads evals/results/*.json and never calls a model.

  python -m evals.summary     # prints the tables used in docs/benchmarks.md
"""
from __future__ import annotations

import json
from math import comb, sqrt
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"
RUNS = {  # file -> display name; anything else in the folder is ignored
    "rules.json": "Keyword rules (baseline)",
    "compat_gpt41nano.json": "GPT-4.1 nano",
    "compat.json": "Claude Haiku 4.5",
}


def wilson(correct: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a proportion. Behaves sensibly for small n, unlike p +/- z*se."""
    p, z2 = correct / n, z * z
    middle = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = z * sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return max(0.0, middle - half), min(1.0, middle + half)


def exact_mcnemar(fixed: int, broke: int) -> float:
    """Two-sided exact p-value for paired results, from the tickets where two runs disagree."""
    n = fixed + broke
    if n == 0:
        return 1.0
    tail = sum(comb(n, k) for k in range(min(fixed, broke) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def _split(predictions: list[dict], split: str) -> dict:
    rows = [p for p in predictions if p["split"] == split]
    correct = sum(p["correct"] for p in rows)
    low, high = wilson(correct, len(rows))
    return {"n": len(rows), "correct": correct, "accuracy": round(correct / len(rows), 3),
            "low": round(low, 3), "high": round(high, 3)}


def summarise(results_dir: Path = RESULTS) -> dict:
    loaded = {f: json.loads((results_dir / f).read_text())
              for f in RUNS if (results_dir / f).exists()}
    heldout = {f: {p["id"]: p for p in d["predictions"] if p["split"] == "heldout"}
               for f, d in loaded.items()}
    base = heldout.get("rules.json")

    runs = []
    for f, data in loaded.items():
        versus = None
        if base and f != "rules.json":
            fixed = sum(heldout[f][i]["correct"] and not base[i]["correct"] for i in base)
            broke = sum(base[i]["correct"] and not heldout[f][i]["correct"] for i in base)
            versus = {"fixed": fixed, "broke": broke, "p": round(exact_mcnemar(fixed, broke), 3)}
        runs.append({"file": f, "name": RUNS[f], "dev": _split(data["predictions"], "dev"),
                     "heldout": _split(data["predictions"], "heldout"), "vs_rules": versus})

    ids = sorted({i for rows in heldout.values() for i, p in rows.items() if not p["correct"]})
    tickets = [json.loads(line) for line in (results_dir.parent / "tickets.jsonl").read_text().splitlines()
               if line.strip()]
    subjects = {t["id"]: t["subject"] for t in tickets}
    misses = [{"id": i, "subject": subjects[i], "gold": next(iter(heldout.values()))[i]["gold"],
               "predicted": {f: rows[i]["predicted"] for f, rows in heldout.items()}} for i in ids]
    return {"runs": runs, "heldout_misses": misses}


def main() -> None:
    data = summarise()
    print("| Classifier | Dev | Held-out | Held-out 95% interval | Against rules, held-out |")
    print("|---|---|---|---|---|")
    for r in data["runs"]:
        d, h, v = r["dev"], r["heldout"], r["vs_rules"]
        versus = f"fixed {v['fixed']}, broke {v['broke']}, p = {v['p']}" if v else "baseline"
        print(f"| {r['name']} | {d['correct']}/{d['n']} ({d['accuracy']:.3f}) "
              f"| {h['correct']}/{h['n']} ({h['accuracy']:.3f}) | {h['low']:.2f} to {h['high']:.2f} | {versus} |")
    print("\n| Held-out ticket | Correct | " + " | ".join(r["name"] for r in data["runs"]) + " |")
    print("|---|---|" + "---|" * len(data["runs"]))
    for m in data["heldout_misses"]:
        cells = ["correct" if m["predicted"][r["file"]] == m["gold"] else m["predicted"][r["file"]]
                 for r in data["runs"]]
        print(f"| {m['id']} {m['subject']} | {m['gold']} | " + " | ".join(cells) + " |")


if __name__ == "__main__":
    main()

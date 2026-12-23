"""Evaluate a classifier on the synthetic ticket set.

  python -m evals.run_eval                      # rules baseline, all splits
  python -m evals.run_eval --split dev          # use this split when changing the rules
  python -m evals.run_eval --classifier llm     # needs ANTHROPIC_API_KEY; not yet run against the real API
  python -m evals.run_eval --classifier compat  # any OpenAI-compatible API: LLM_API_KEY, LLM_BASE_URL, LLM_MODEL

Prints accuracy, per-category precision and recall, and a confusion matrix.
Writes the same numbers to evals/results/<classifier>.json.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from agent.classifier import CATEGORIES, get_classifier

HERE = Path(__file__).resolve().parent


def load_tickets(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def score(rows: list[tuple[str, str]]) -> dict:
    """rows are (gold, predicted) pairs."""
    matrix = {g: {p: 0 for p in CATEGORIES} for g in CATEGORIES}
    for gold, pred in rows:
        matrix[gold][pred] += 1
    per_category = {}
    for c in CATEGORIES:
        tp = matrix[c][c]
        predicted = sum(matrix[g][c] for g in CATEGORIES)
        actual = sum(matrix[c].values())
        per_category[c] = {
            "precision": round(tp / predicted, 3) if predicted else None,
            "recall": round(tp / actual, 3) if actual else None,
            "support": actual,
        }
    correct = sum(matrix[c][c] for c in CATEGORIES)
    return {"n": len(rows), "correct": correct,
            "accuracy": round(correct / len(rows), 3) if rows else None,
            "per_category": per_category, "confusion_matrix": matrix}


def print_report(title: str, result: dict) -> None:
    print(f"\n== {title}: accuracy {result['accuracy']} ({result['correct']}/{result['n']}) ==")
    print(f"{'category':<16}{'precision':>10}{'recall':>8}{'support':>9}")
    for c, m in result["per_category"].items():
        fmt = lambda v: "n/a" if v is None else f"{v:.3f}"
        print(f"{c:<16}{fmt(m['precision']):>10}{fmt(m['recall']):>8}{m['support']:>9}")
    short = [c[:7] for c in CATEGORIES]
    print("confusion matrix (rows = gold, columns = predicted)")
    print(" " * 16 + "".join(f"{s:>9}" for s in short))
    for g in CATEGORIES:
        print(f"{g:<16}" + "".join(f"{result['confusion_matrix'][g][p]:>9}" for p in CATEGORIES))


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate ticket classification.")
    parser.add_argument("--classifier", choices=["rules", "llm", "compat"], default="rules")
    parser.add_argument("--split", choices=["all", "dev", "heldout"], default="all")
    parser.add_argument("--data", default=str(HERE / "tickets.jsonl"))
    parser.add_argument("--out", help="result file (default: evals/results/<classifier>.json)")
    parser.add_argument("--show-errors", action="store_true", help="print misclassified ticket ids")
    args = parser.parse_args()

    classifier = get_classifier(args.classifier)
    tickets = load_tickets(Path(args.data))
    if args.split != "all":
        tickets = [t for t in tickets if t["split"] == args.split]

    predictions = []
    for t in tickets:
        pred = classifier.classify(t["subject"], t["body"])
        predictions.append({"id": t["id"], "split": t["split"], "hard": t["hard"],
                            "gold": t["gold"], "predicted": pred.category,
                            "correct": pred.category == t["gold"], "reason": pred.reason})

    def subset(**where) -> dict:
        rows = [(p["gold"], p["predicted"]) for p in predictions
                if all(p[k] == v for k, v in where.items())]
        return score(rows)

    results = {"classifier": args.classifier,
               "model": getattr(classifier, "model", None),
               "data": Path(args.data).name, "overall": subset()}
    for split in sorted({p["split"] for p in predictions}):
        results[split] = subset(split=split)
    results["by_difficulty"] = {
        f"{split}_{'hard' if hard else 'easy'}": {k: v for k, v in subset(split=split, hard=hard).items()
                                                 if k in ("n", "correct", "accuracy")}
        for split in sorted({p["split"] for p in predictions}) for hard in (False, True)}
    results["predictions"] = predictions

    keys = ("overall", "dev", "heldout") if args.split == "all" else (args.split,)
    for key in keys:
        print_report(f"{args.classifier} / {key}", results[key])
    print("\naccuracy by difficulty:")
    for key, m in results["by_difficulty"].items():
        print(f"  {key:<14} {m['accuracy']} ({m['correct']}/{m['n']})")
    if args.show_errors:
        print("\nerrors:")
        for p in predictions:
            if not p["correct"]:
                print(f"  {p['id']} gold={p['gold']} predicted={p['predicted']} ({p['reason']})")

    suffix = "" if args.split == "all" else f"_{args.split}"
    out = Path(args.out) if args.out else HERE / "results" / f"{args.classifier}{suffix}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2) + "\n")
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()

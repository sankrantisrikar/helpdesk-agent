import pytest

from evals.summary import exact_mcnemar, summarise, wilson


def test_wilson_interval_known_values():
    assert wilson(17, 18) == pytest.approx((0.742, 0.990), abs=0.001)
    assert wilson(0, 10)[0] == 0.0 and wilson(10, 10)[1] == 1.0


def test_exact_mcnemar_uses_only_the_disagreements():
    assert exact_mcnemar(6, 0) == pytest.approx(0.03125)
    assert exact_mcnemar(5, 2) == pytest.approx(0.453125)
    assert exact_mcnemar(0, 0) == 1.0


def test_summary_compares_each_model_with_the_rules_on_heldout():
    data = summarise()
    runs = {r["file"]: r for r in data["runs"]}
    assert runs["rules.json"]["vs_rules"] is None
    assert runs["compat.json"]["vs_rules"] == {"fixed": 6, "broke": 0, "p": 0.031}
    assert runs["compat_gpt41nano.json"]["vs_rules"] == {"fixed": 5, "broke": 2, "p": 0.453}
    missed = {m["id"]: m for m in data["heldout_misses"]}
    assert set(missed["E08"]["predicted"].values()) == {"account_access"}  # missed by all three

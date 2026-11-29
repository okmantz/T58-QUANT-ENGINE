"""Verdict and score invariants that hold for EVERY combination of gate results (not just the handful in the scorecard examples).

A failure beats missing evidence; missing evidence beats a pass; the 0-100 T58 score is capped by the verdict (FAIL <= 59, INSUFFICIENT <= 74,
PASS >= 75) and never turns a FAIL into a pass; within one verdict a better gate set or a stronger primary metric never scores lower.
"""
from __future__ import annotations

import itertools
import random

import pytest

from app.objective_engine import scorecard as S

STATUSES = (S.PASS, S.FAIL, S.INSUF, S.NA)


def gate(status: str, kind: str = "hard") -> dict:
    return S._g("g", "gate", status, kind=kind)


@pytest.mark.parametrize("combo", list(itertools.product(STATUSES, repeat=3)))
def test_verdict_precedence_over_all_three_gate_combinations(combo):
    gates = [gate(s) for s in combo]
    v = S._verdict(gates, [])
    if S.FAIL in combo:
        assert v == S.V_FAIL
    elif S.INSUF in combo:
        assert v == S.V_INSUF
    else:
        assert v == S.V_PASS


def test_a_disqualifier_forces_fail_even_when_every_gate_passes():
    assert S._verdict([gate(S.PASS)] * 4, [{"id": "x"}]) == S.V_FAIL


def test_soft_gates_never_change_the_verdict():
    assert S._verdict([gate(S.PASS), gate(S.FAIL, kind="soft")], []) == S.V_PASS


def test_score_is_capped_by_the_verdict_and_always_in_range():
    rng = random.Random(11)
    for _ in range(2_000):
        gates = [gate(rng.choice(STATUSES)) for _ in range(rng.randint(1, 9))]
        strength = rng.uniform(-0.5, 1.8)
        v = S._verdict(gates, [])
        sc = S.t58_score(gates, strength, v)
        assert 0 <= sc <= 100
        if v == S.V_FAIL:
            assert sc <= 59
        elif v == S.V_INSUF:
            assert sc <= 74
        else:
            assert sc >= 75


def test_a_better_primary_metric_never_lowers_the_score():
    gates = [gate(S.PASS), gate(S.PASS), gate(S.INSUF)]
    v = S._verdict(gates, [])
    scores = [S.t58_score(gates, x / 20.0, v) for x in range(-4, 30)]
    assert scores == sorted(scores)


def test_more_passing_gates_never_lower_the_score_inside_one_verdict():
    base = [gate(S.PASS), gate(S.INSUF), gate(S.INSUF), gate(S.INSUF)]
    better = [gate(S.PASS), gate(S.PASS), gate(S.INSUF), gate(S.INSUF)]
    v = S._verdict(base, [])
    assert v == S._verdict(better, []) == S.V_INSUF
    assert S.t58_score(better, 0.4, v) >= S.t58_score(base, 0.4, v)


def test_a_gate_set_with_no_hard_gates_has_zero_coverage_not_an_error():
    assert S._coverage([]) == 0.0
    assert S._coverage([gate(S.NA)]) == 0.0

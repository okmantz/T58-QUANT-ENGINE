"""Standard Monte Carlo of the document (section 2): a DAY-BLOCK bootstrap.

* Blocks of 5 consecutive trading days are resampled with their full intraday records (never individual trades).
* A POINT estimate uses M >= 10,000 paths.
* Every LOWER BOUND used in a gate comes from a TWO-LAYER bootstrap: >= 200 OUTER resamples of the historical days (uncertainty about the
  strategy's true edge) and >= 2,000 INNER paths per resample (path randomness). The gate uses the 5th percentile of the outer results.
  A plain Wilson interval measures simulation noise only and is never used for a gate.
* Seeds and path counts are stored with every result so any number can be reproduced (section 11, step 5).

``Effort`` presets keep the full document standard for qualification and offer a clearly labelled SCREENING mode for optimisers that call
the simulator thousands of times; a screening result can never produce a PASS verdict (``Effort.qualifies``).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Callable, Optional, Sequence

import numpy as np

BLOCK_DAYS = 5


@dataclass(frozen=True)
class Effort:
    name: str
    paths: int            # M for a point estimate
    outer: int            # outer resamples for a lower bound
    inner: int            # inner paths per outer resample
    qualifies: bool       # True only for the document standard

    def to_dict(self) -> dict:
        return asdict(self)


EFFORT_FULL = Effort("full", 10_000, 200, 2_000, True)
EFFORT_STANDARD = Effort("standard", 10_000, 200, 2_000, True)
EFFORT_FAST = Effort("fast", 4_000, 60, 800, False)           # interactive previews
EFFORT_SCREEN = Effort("screening", 1_500, 24, 300, False)    # optimisers / discovery ranking
EFFORTS = {"full": EFFORT_FULL, "standard": EFFORT_STANDARD, "fast": EFFORT_FAST, "screening": EFFORT_SCREEN}


def get_effort(e) -> Effort:
    if isinstance(e, Effort):
        return e
    return EFFORTS.get(str(e or "full").lower(), EFFORT_FULL)


def rng_for(seed: int, *stream) -> np.random.Generator:
    """Independent, reproducible generator for (seed, stream...). Different streams never share draws."""
    ss = np.random.SeedSequence([int(seed)] + [int(x) & 0xFFFFFFFF for x in stream])
    return np.random.default_rng(ss)


def draw_block_indices(rng: np.random.Generator, n_days: int, length: int, paths: int, block: int = BLOCK_DAYS,
                       start_pool: Optional[np.ndarray] = None) -> np.ndarray:
    """(paths, length) day indices: consecutive ``block``-day runs started at random positions, concatenated and truncated to ``length``.
    ``start_pool`` restricts the block START days (regime-conditional resampling)."""
    n_days = int(n_days)
    if n_days <= 0:
        raise ValueError("no days to resample")
    b = max(1, min(int(block), n_days))
    nb = -(-int(length) // b)
    if start_pool is not None and len(start_pool):
        pool = np.asarray(start_pool, dtype=np.int64)
        pool = pool[pool <= n_days - b]
        if pool.size == 0:
            pool = np.arange(0, n_days - b + 1)
        starts = pool[rng.integers(0, pool.size, size=(paths, nb))]
    else:
        starts = rng.integers(0, n_days - b + 1, size=(paths, nb))
    idx = (starts[:, :, None] + np.arange(b)[None, None, :]).reshape(paths, nb * b)[:, :length]
    return idx


def two_layer(n_days: int, length: int, stat_fn: Callable[[np.ndarray], dict], *, outer: int, inner: int, seed: int, stream: int = 0,
              block: int = BLOCK_DAYS, start_pool: Optional[np.ndarray] = None, q: float = 0.05) -> dict:
    """Two-layer bootstrap. ``stat_fn(idx)`` receives an ``(inner, length)`` matrix of day indices into the ORIGINAL records and returns a
    dict of scalar statistics. For each outer replicate the history is first resampled in day blocks (a synthetic history of the same
    length), then ``inner`` paths are drawn from it; the indices are composed so no data is copied.

    Returns ``{"values": {stat: np.array(outer)}, "lower": {stat: q-quantile}, "upper": {stat: (1-q)-quantile}, "median": {...}}``."""
    vals: dict = {}
    for o in range(int(outer)):
        r = rng_for(seed, stream, o)
        hist = draw_block_indices(r, n_days, n_days, 1, block, start_pool)[0]            # layer 1: resample the historical days
        sub = draw_block_indices(r, n_days, length, inner, block)                         # layer 2: paths from the resampled history
        out = stat_fn(hist[sub])
        for k, v in out.items():
            vals.setdefault(k, []).append(float(v))
    arr = {k: np.array(v, dtype=float) for k, v in vals.items()}
    ok = lambda a: a[np.isfinite(a)] if a.size else a  # noqa: E731
    return {"values": arr, "outer": int(outer), "inner": int(inner), "q": q, "seed": int(seed), "block": int(block),
            "lower": {k: float(np.quantile(ok(a), q)) if ok(a).size else float("nan") for k, a in arr.items()},
            "upper": {k: float(np.quantile(ok(a), 1.0 - q)) if ok(a).size else float("nan") for k, a in arr.items()},
            "median": {k: float(np.median(ok(a))) if ok(a).size else float("nan") for k, a in arr.items()}}


def bootstrap_mean_lower(x: Sequence[float], *, one_sided: float = 0.95, reps: int = 4000, block: int = BLOCK_DAYS, seed: int = 11) -> dict:
    """One-sided lower bound of the MEAN of a daily series by a day-block bootstrap (document: 'the gate uses the lower bound of a day-block
    bootstrap on mean daily net P&L'). Returns the mean, the lower bound at ``one_sided`` confidence and the share of replicates > 0."""
    a = np.asarray(x, dtype=float)
    n = a.size
    if n < 2:
        return {"mean": float(a.mean()) if n else 0.0, "lower": float("-inf"), "p_positive": 0.0, "n": n, "reps": 0}
    rng = rng_for(seed, 99)
    idx = draw_block_indices(rng, n, n, reps, block)
    means = a[idx].mean(axis=1)
    return {"mean": float(a.mean()), "lower": float(np.quantile(means, 1.0 - one_sided)), "p_positive": float((means > 0).mean()), "n": n, "reps": int(reps)}


def wilson(successes: int, n: int, z: float = 1.96) -> tuple:
    """Wilson interval: SIMULATION noise only. Reported for transparency, never used for a gate."""
    if n <= 0:
        return 0.0, 0.0
    p = successes / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, c - h), min(1.0, c + h)

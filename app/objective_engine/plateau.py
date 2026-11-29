"""Parameter-plateau test (document 9.2, "Parameter sensitivity").

Move each key parameter by +/-20% ONE AT A TIME and test the two-parameter CORNER points. The primary metric (P_pass, ENP_H or OOS Calmar)
must stay at or above 0.8 x base at EVERY single-parameter point and at 80% of the corner points. A narrow peak means the result is a fit to
noise. ``metric_fn`` is any callable ``params -> float`` (the caller decides how a neighbour is evaluated: a re-run of the backtest and a
screening-effort objective evaluation is the usual choice).
"""
from __future__ import annotations

import itertools
from typing import Callable, Dict, Optional, Sequence

PLATEAU_RETENTION = 0.8
STEP = 0.20
CORNER_SHARE = 0.80


def _bump(v, frac):
    nv = v * (1.0 + frac)
    return int(round(nv)) if isinstance(v, int) and not isinstance(v, bool) else nv


def plateau_test(metric_fn: Callable[[dict], float], base_params: Dict[str, float], *, keys: Optional[Sequence[str]] = None, step: float = STEP,
                 retention: float = PLATEAU_RETENTION, corner_share: float = CORNER_SHARE, max_corner_keys: int = 4) -> dict:
    keys = [k for k in (keys or base_params) if isinstance(base_params.get(k), (int, float)) and not isinstance(base_params.get(k), bool) and base_params[k] != 0]
    base = float(metric_fn(dict(base_params)))
    if not keys:
        return {"status": "INSUFFICIENT", "reason": "no numeric parameters to move", "base": base, "single": [], "corners": []}
    if base <= 0:
        return {"status": "FAIL", "reason": "the base metric is not positive", "base": base, "single": [], "corners": []}
    single = []
    for k in keys:
        for f in (-step, step):
            p = dict(base_params); p[k] = _bump(base_params[k], f)
            if p[k] == base_params[k]:
                continue
            m = float(metric_fn(p))
            single.append({"param": k, "move": f, "metric": m, "ratio": m / base, "ok": m >= retention * base})
    corners = []
    ck = keys[:max_corner_keys]
    for a, b in itertools.combinations(ck, 2):
        for fa, fb in itertools.product((-step, step), repeat=2):
            p = dict(base_params); p[a] = _bump(base_params[a], fa); p[b] = _bump(base_params[b], fb)
            m = float(metric_fn(p))
            corners.append({"params": [a, b], "moves": [fa, fb], "metric": m, "ratio": m / base, "ok": m >= retention * base})
    single_ok = all(s["ok"] for s in single) if single else True
    corner_ok = (sum(c["ok"] for c in corners) / len(corners) >= corner_share) if corners else True
    worst = min([s["ratio"] for s in single] + [c["ratio"] for c in corners] + [1.0])
    return {"status": "PASS" if (single_ok and corner_ok) else "FAIL", "base": base, "single": single, "corners": corners, "worst_ratio": worst,
            "single_ok": single_ok, "corner_share_ok": (sum(c["ok"] for c in corners) / len(corners)) if corners else None, "retention": retention,
            "reason": "" if (single_ok and corner_ok) else "an isolated peak: a neighbour falls below %.0f%% of the base" % (retention * 100)}


def plateau_from_robustness_grid(values: Sequence[float], base_index: int, retention: float = PLATEAU_RETENTION) -> dict:
    """Adapter for an existing one-dimensional sensitivity sweep (a list of metric values with the base at ``base_index``)."""
    base = float(values[base_index])
    if base <= 0:
        return {"status": "FAIL", "reason": "the base metric is not positive"}
    neigh = [float(values[i]) for i in (base_index - 1, base_index + 1) if 0 <= i < len(values)]
    ok = all(v >= retention * base for v in neigh)
    return {"status": "PASS" if ok else "FAIL", "base": base, "neighbours": neigh, "retention": retention}

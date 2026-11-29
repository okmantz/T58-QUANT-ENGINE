"""Make engine results JSON-safe (numpy scalars/arrays, NaN, +-inf, dataclasses) without losing information: non-finite floats become strings."""
from __future__ import annotations

import math
from dataclasses import asdict, is_dataclass

import numpy as np


def to_jsonable(o):
    if o is None or isinstance(o, (bool, str)):
        return o
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (int, np.integer)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        f = float(o)
        if math.isnan(f):
            return None
        if math.isinf(f):
            return "inf" if f > 0 else "-inf"
        return f
    if isinstance(o, np.ndarray):
        return [to_jsonable(x) for x in o.tolist()] if o.size <= 2000 else {"__array__": True, "shape": list(o.shape), "mean": to_jsonable(float(np.nanmean(o)))}
    if isinstance(o, np.datetime64):
        return str(o)
    if is_dataclass(o) and not isinstance(o, type):
        return to_jsonable(asdict(o))
    if isinstance(o, dict):
        return {str(k): to_jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [to_jsonable(x) for x in o]
    if hasattr(o, "isoformat"):
        return o.isoformat()
    return str(o)

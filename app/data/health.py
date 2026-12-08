"""Data Center: per-file and per-instrument health analysis for everything
stored under data/raw/ -- timeframe availability, coverage gaps,
duplicate timestamps, timezone, session-hour coverage, and bar counts.

Reuses app.data.importer.import_csv (the same parser every upload/fetch
path already goes through) rather than re-implementing CSV/parquet
parsing, so a file's health report is always consistent with how the
backtest engine would actually read it.

Deliberately read-only and best-effort: a single corrupt/locked file must
never blank out the health report for every other dataset on disk (same
defensive posture as app.data.storage.list_datasets_by_instrument, which
this module is the deeper-diagnostic sibling of).
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd

from app.data.importer import import_csv
from app.data.storage import get_raw_data_dir, list_stored_datasets
from app.data.timeframe_resample import infer_timeframe_label


@dataclass
class FileHealth:
    name: str            # path relative to data/raw/, e.g. "ES/ES1_5m.csv"
    instrument: str
    size_bytes: int
    ok: bool
    error: Optional[str] = None
    timeframe: Optional[str] = None
    bar_count: int = 0
    start: Optional[str] = None
    end: Optional[str] = None
    timezone: Optional[str] = None
    duplicate_count: int = 0
    gap_count: int = 0
    largest_gap: Optional[str] = None
    session_hours: list[int] = field(default_factory=list)
    session_coverage_pct: float = 0.0
    issues: list[str] = field(default_factory=list)
    pending: bool = False   # not checked yet (the web page does the first scan of large files in the background)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "instrument": self.instrument, "size_bytes": self.size_bytes,
            "ok": self.ok, "error": self.error, "timeframe": self.timeframe,
            "bar_count": self.bar_count, "start": self.start, "end": self.end,
            "timezone": self.timezone, "duplicate_count": self.duplicate_count,
            "gap_count": self.gap_count, "largest_gap": self.largest_gap,
            "session_hours": self.session_hours, "session_coverage_pct": self.session_coverage_pct,
            "issues": self.issues, "pending": self.pending,
            "healthy": self.ok and not self.pending and self.duplicate_count == 0 and self.gap_count == 0 and not self.issues,
        }


# A gap wider than this multiple of the file's own median bar spacing is
# flagged -- 3x tolerates the ordinary weekend/holiday gap every intraday
# futures/forex file has without flooding the report with expected,
# harmless breaks; only a genuinely unusual hole in the data trips this.
GAP_MULTIPLE = 3.0
# Below this many bars, gap statistics are too noisy to mean anything
# (e.g. a 5-row smoke-test file where every diff looks like an "outlier").
MIN_BARS_FOR_GAP_CHECK = 20


def compute_file_health(path: Path, relative_name: str) -> FileHealth:
    instrument = relative_name.split("/")[0] if "/" in relative_name else "(ungrouped)"
    size_bytes = path.stat().st_size if path.exists() else 0
    fh = FileHealth(name=relative_name, instrument=instrument, size_bytes=size_bytes, ok=False)

    try:
        result = import_csv(path)
    except Exception as exc:  # noqa: BLE001 -- never let one bad file break the report
        fh.error = f"Could not read file: {exc}"
        return fh

    if not result.is_valid or result.dataframe is None:
        fh.error = "; ".join(result.errors) or "Could not parse as OHLCV data."
        return fh

    df = result.dataframe
    fh.ok = True
    fh.bar_count = len(df)

    # NOTE: import_csv() already drops duplicate timestamps from
    # `df` itself (sort + drop_duplicates, keep first) as part of its own
    # cleaning, and records how many it removed as a "Removed N duplicate
    # timestamp row(s)" warning -- so duplicate detection has to read that
    # warning rather than re-counting df.duplicated(), which is always 0
    # by the time we see it here.
    for w in result.warnings:
        m = re.search(r"Removed (\d+) duplicate", w)
        if m:
            fh.duplicate_count = int(m.group(1))
            fh.issues.append(f"{fh.duplicate_count} duplicate timestamp(s) (kept first, duplicates dropped on read)")
            break

    ts = pd.to_datetime(df["timestamp"], errors="coerce")
    ts = ts.dropna().sort_values()
    if ts.empty:
        fh.error = "No valid timestamps after parsing."
        fh.ok = False
        return fh

    fh.start = str(ts.iloc[0])
    fh.end = str(ts.iloc[-1])
    tz = getattr(ts.dt, "tz", None)
    fh.timezone = str(tz) if tz is not None else "naive (no timezone info in file)"

    try:
        fh.timeframe = infer_timeframe_label(df)
    except Exception:
        fh.timeframe = None

    hours = sorted(set(int(h) for h in ts.dt.hour))
    fh.session_hours = hours
    fh.session_coverage_pct = round(100.0 * len(hours) / 24.0, 1)

    # Surface the importer's own data-quality findings (OHLC rows removed, clock/timezone checks) -- they used
    # to be visible only on the upload path, so the Data Center showed a file with a wrong clock or dropped bars as "healthy".
    for w in result.warnings:
        if re.search(r"time gap\(s\) larger than", w):
            continue                                   # replaced by the session-aware gap check below
        if re.search(r"Removed \d+ duplicate", w):
            continue                                   # already reported above
        if re.search(r"OHLC|Session clock|Timestamp check|Exchange-clock", w):
            fh.issues.append(w[:300])

    _futures = (getattr(df, "attrs", {}) or {}).get("session_kind") in ("equity_index", "us_future")
    if _futures and len(ts) >= MIN_BARS_FOR_GAP_CHECK and ts.diff().median() <= pd.Timedelta(minutes=5):
        # CME futures: every weekday has a scheduled 17:00-18:00 ET halt and a weekend close, so the generic "3x median spacing" rule
        # below flags ~1,300 harmless breaks per 6 years and the file can never be "healthy" (while real holes are lost in the noise).
        # Count only UNSCHEDULED holes: >= 30 minutes that do not end at the 18:00 ET (re)open.
        _t = pd.DatetimeIndex(ts)
        _t = _t.tz_localize("UTC") if _t.tz is None else _t
        _et = _t.tz_convert("America/New_York")
        _dt = np.diff(_t.tz_convert("UTC").tz_localize(None).values.astype("datetime64[ns]").astype("int64")) / 6e10   # minutes between bars
        _end_min = (_et.hour * 60 + _et.minute).to_numpy()[1:]
        _unsched = (_dt >= 30) & (_end_min != 18 * 60)
        fh.gap_count = int(_unsched.sum())
        if fh.gap_count:
            _worst = float(_dt[_unsched].max())
            fh.largest_gap = str(pd.Timedelta(minutes=_worst))
            fh.issues.append(f"{fh.gap_count} unscheduled hole(s) >= 30 min inside the trading week (largest {fh.largest_gap}); "
                             f"{int(_dt[_unsched].sum()):,} minutes missing in total")
    elif len(ts) >= MIN_BARS_FOR_GAP_CHECK:
        diffs = ts.diff().dropna()
        positive = diffs[diffs > pd.Timedelta(0)]
        if not positive.empty:
            median_diff = positive.median()
            if median_diff > pd.Timedelta(0):
                gaps = positive[positive > median_diff * GAP_MULTIPLE]
                fh.gap_count = int(len(gaps))
                if fh.gap_count:
                    fh.largest_gap = str(gaps.max())
                    fh.issues.append(f"{fh.gap_count} coverage gap(s) (largest {fh.largest_gap})")

    if size_bytes <= 32:
        fh.issues.append("File is empty or a placeholder (<=32 bytes)")

    return fh


_HEALTH_CACHE_NAME = "data_health_cache.json"


def _health_cache_path() -> Path:
    from app.data.storage import get_app_base_dir
    return get_app_base_dir() / "data" / "config" / _HEALTH_CACHE_NAME


def _load_health_cache() -> dict[str, Any]:
    try:
        import json
        raw = json.loads(_health_cache_path().read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}  # missing/corrupt cache just means a one-time full scan


def _save_health_cache(cache: dict[str, Any]) -> None:
    try:
        import json
        path = _health_cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        pass  # best-effort


def _health_from_dict(d: dict[str, Any]) -> FileHealth:
    from dataclasses import fields
    names = {f.name for f in fields(FileHealth)}
    return FileHealth(**{k: v for k, v in d.items() if k in names})


_SCAN_LOCK = threading.Lock()


def _scan_in_background() -> None:
    """Finish the first-time check of the remaining files without holding a page open. One scan at a time."""
    if not _SCAN_LOCK.acquire(blocking=False):
        return

    def run() -> None:
        try:
            compute_data_center()
            from app.orchestration.memory_hygiene import release_memory
            release_memory("data health scan finished")        # parsing large files leaves a big heap behind
        finally:
            _SCAN_LOCK.release()

    threading.Thread(target=run, daemon=True, name="t58-data-health").start()


def compute_data_center(budget_seconds: Optional[float] = None) -> dict[str, Any]:
    """Full Data Center report: every stored dataset's health, grouped by
    instrument, plus per-instrument timeframe-availability and an overall
    summary. Read-only -- never modifies anything on disk."""
    raw_dir = get_raw_data_dir()
    files_by_health: list[FileHealth] = []
    cache = _load_health_cache()
    cache_dirty = False
    started = time.monotonic()
    pending = 0
    for ds in list_stored_datasets():
        try:
            # PERF: a file's health only changes if the file changes, so reuse the
            # last result while (size, mtime) are unchanged -- re-scanning hundreds
            # of MB of CSV with pandas on every visit is what made this tab slow.
            st = ds.path.stat()
            key = [st.st_size, st.st_mtime_ns]
            hit = cache.get(ds.name)
            if hit and hit.get("key") == key:
                files_by_health.append(_health_from_dict(hit["health"]))
                continue
            if budget_seconds is not None and time.monotonic() - started >= budget_seconds:
                pending += 1
                files_by_health.append(FileHealth(name=ds.name, instrument=ds.name.split("/")[0] if "/" in ds.name else "(ungrouped)",
                                                  size_bytes=st.st_size, ok=False, pending=True))
                continue
            fh = compute_file_health(ds.path, ds.name)
            files_by_health.append(fh)
            cache[ds.name] = {"key": key, "health": fh.to_dict()}
            cache_dirty = True
        except Exception as exc:  # noqa: BLE001 -- one bad file must not blank the whole report
            files_by_health.append(FileHealth(
                name=ds.name, instrument=ds.name.split("/")[0] if "/" in ds.name else "(ungrouped)",
                size_bytes=ds.size_bytes, ok=False, error=f"Unexpected error: {exc}",
            ))

    if cache_dirty:
        _save_health_cache(cache)
    if pending:
        _scan_in_background()
    groups: dict[str, list[FileHealth]] = {}
    for fh in files_by_health:
        groups.setdefault(fh.instrument, []).append(fh)

    instruments = []
    for instrument in sorted(groups.keys()):
        group_files = groups[instrument]
        timeframes = sorted({f.timeframe for f in group_files if f.timeframe})
        total_bars = sum(f.bar_count for f in group_files)
        unhealthy = [f for f in group_files if not f.pending and not f.to_dict()["healthy"]]
        instruments.append({
            "instrument": instrument,
            "files": [f.to_dict() for f in sorted(group_files, key=lambda x: x.name)],
            "file_count": len(group_files),
            "timeframes_available": timeframes,
            "total_bars": total_bars,
            "unhealthy_count": len(unhealthy),
        })

    return {
        "instruments": instruments,
        "total_files": len(files_by_health),
        "total_unhealthy": sum(1 for f in files_by_health if not f.pending and not f.to_dict()["healthy"]),
        "pending": pending,
        "total_bars": sum(f.bar_count for f in files_by_health),
        "raw_dir": str(raw_dir),
    }

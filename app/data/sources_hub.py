"""Every outside data source in one list, with when it last worked (2026-12-23).

``SOURCES`` drives the Data sources page. A fetch saves its series under ``data/macro`` and records the attempt in
``data/macro/_source_status.json``, so a source that quietly stops answering shows up as failing or stale instead of going unnoticed.

Two new feeds are dated so that nothing is visible before it was public:
  * ALFRED first releases are dated on the day the number was FIRST PUBLISHED (not the month it describes, and never a later revision).
  * CFTC positioning is dated on the report's Tuesday; ``macro_data.EXT_FEEDS["cot_net_spec"]`` delays it until after Friday's release.
GDELT news volume is shown as a caution flag only: no strategy has been tested on it, so nothing trades on it.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

import pandas as pd

from app.data import macro_data as md

CFTC_URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"
CFTC_CODES = {"NQ": "209742", "ES": "13874A", "GC": "088691", "YM": "124603", "RTY": "239742", "CL": "067651"}
FIRST_RELEASE = {"PAYEMS": "Nonfarm payrolls", "CPIAUCSL": "CPI", "PCEPILFE": "Core PCE prices", "UNRATE": "Unemployment rate",
                 "ICSA": "Initial jobless claims", "RSAFS": "Retail sales", "GDPC1": "Real GDP"}
NEWS_TOPICS = {"fed": '"federal reserve"', "tariffs": "tariffs", "war": "(war OR missile OR invasion)", "bank_stress": '("bank failure" OR "bank run")'}
NEWS_SPIKE_Z = 2.5


def _get(url: str, params: Optional[dict] = None, timeout: int = 30):
    import requests
    r = requests.get(url, params=params, timeout=timeout)
    r.raise_for_status()
    return r


def _save(name: str, s: pd.Series) -> tuple[int, Optional[str]]:
    s = s.dropna()
    if not len(s):
        raise ValueError("the source answered with no rows")
    md.save_series(name, s)
    return int(len(s)), str(pd.Timestamp(s.index.max()).date())


# ------------------------------------------------------------------------------------------------------------------------ fetchers
def fetch_cftc(symbol: str) -> pd.Series:
    """Net non-commercial (speculator) futures position, dated at the report date."""
    rows = _get(CFTC_URL, {"cftc_contract_market_code": CFTC_CODES[symbol], "$order": "report_date_as_yyyy_mm_dd DESC", "$limit": 1500}).json()
    vals = {pd.Timestamp(r["report_date_as_yyyy_mm_dd"]).normalize():
            float(r["noncomm_positions_long_all"]) - float(r["noncomm_positions_short_all"]) for r in rows}
    return pd.Series(vals, dtype=float).sort_index()


def parse_first_releases(payload: dict) -> pd.Series:
    """FRED ``output_type=4`` observations as a series dated by publication day (the newest period wins when two share a day)."""
    vals: dict = {}
    for o in sorted(payload.get("observations", []), key=lambda o: o["date"]):
        v = pd.to_numeric(o.get("value"), errors="coerce")
        if pd.notna(v):
            vals[pd.Timestamp(o["realtime_start"]).normalize()] = float(v)
    return pd.Series(vals, dtype=float).sort_index()


def fetch_first_release(series_id: str) -> pd.Series:
    from app.accounts.api_keys import load_settings
    key = load_settings().fred_api_key
    if not key:
        raise ValueError("needs a free FRED API key (Settings, API keys)")
    try:
        r = _get("https://api.stlouisfed.org/fred/series/observations", {"series_id": series_id, "api_key": key, "file_type": "json", "output_type": 4,
                                                                           "realtime_start": "1776-07-04", "realtime_end": "9999-12-31"})
    except Exception as exc:  # noqa: BLE001 -- the error text of a failed request carries the URL, and the URL carries the key
        raise ValueError(str(exc).replace(key, "***")) from None
    return parse_first_releases(r.json())


def parse_gdelt_timeline(payload: dict) -> pd.Series:
    data = (payload.get("timeline") or [{}])[0].get("data") or []
    vals = {pd.Timestamp(d["date"]).tz_localize(None).normalize() if pd.Timestamp(d["date"]).tzinfo else pd.Timestamp(d["date"]).normalize():
            float(d["value"]) for d in data}
    return pd.Series(vals, dtype=float).sort_index()


def fetch_gdelt(topic: str) -> pd.Series:
    r = _get("https://api.gdeltproject.org/api/v2/doc/doc", {"query": f"{NEWS_TOPICS[topic]} sourcelang:english", "mode": "timelinevol",
                                                             "format": "json", "timespan": "3months"})
    return parse_gdelt_timeline(r.json())


def spike_z(s: pd.Series, window: int = 30) -> Optional[float]:
    """How unusual the newest day is against the ``window`` days before it."""
    if s is None or len(s) < window // 2 + 1:
        return None
    base = s.iloc[-window - 1:-1]
    sd = float(base.std())
    return None if not sd > 0 else float((s.iloc[-1] - base.mean()) / sd)


# ------------------------------------------------------------------------------------------------------------------------ registry
@dataclass(frozen=True)
class Source:
    id: str
    group: str
    name: str
    used_for: str
    max_age_days: int                                   # newest value older than this = stale
    fetch: Optional[Callable[[], tuple[int, Optional[str]]]] = None


def _build() -> list:
    out: list = []
    cboe_use = {"VIX": "Live entry filters on the shipped bots", "VIX3M": "Live entry filters on the shipped bots"}
    for n in md.CBOE_URLS:
        out.append(Source(f"cboe_{n}", "CBOE volatility", n, cboe_use.get(n, "Regime research and builder indicators"), 5,
                          lambda n=n: _save(n, md.fetch_cboe(n))))
    for sid, label in md.FRED_SERIES.items():
        out.append(Source(f"fred_{sid}", "FRED", f"{label} ({sid})", "Macro context", 7, lambda s=sid: _save(s, md.fetch_fred(s))))
    for name, spec in md.EXT_FEEDS.items():
        if spec.fetch_id and name not in ("vvix", "skew"):
            out.append(Source(f"ext_{name}", "FRED", f"{name} ({spec.fetch_id})", "Builder external indicators", 7,
                              lambda n=name, i=spec.fetch_id: _save(n, md.fetch_fred(i))))
    out.append(Source("cboe_putcall", "CBOE volatility", "Put/call ratio", "Builder external indicators", 7, lambda: _save("putcall", md.fetch_cboe_putcall())))
    out.append(Source("binance_funding", "Crypto (Binance)", "BTCUSDT funding rate", "Crypto external indicators", 2,
                      lambda: _save("funding_rate_btcusdt", md.fetch_binance_funding())))
    for sid, label in FIRST_RELEASE.items():
        max_age = 130 if sid == "GDPC1" else 45
        out.append(Source(f"alfred_{sid}", "ALFRED first releases", f"{label} ({sid})", "Economic data as first published", max_age,
                          lambda s=sid: _save(f"alfred_{s}", fetch_first_release(s))))
    for sym in CFTC_CODES:
        out.append(Source(f"cftc_{sym}", "CFTC positioning", f"{sym} speculator net", "Builder positioning indicators", 12,
                          lambda s=sym: _save(f"cot_net_spec_{s}", fetch_cftc(s))))
    for topic in NEWS_TOPICS:
        out.append(Source(f"gdelt_{topic}", "GDELT news volume", topic.replace("_", " "), "News spike caution flag", 3,
                          lambda t=topic: _save(f"gdelt_{t}", fetch_gdelt(t))))
    return out


SOURCES: list = _build()
_BY_ID = {s.id: s for s in SOURCES}
_LOCK = threading.Lock()


def _status_path():
    return md.MACRO_DIR / "_source_status.json"


def load_status() -> dict:
    try:
        return json.loads(_status_path().read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _record(source_id: str, **fields) -> None:
    with _LOCK:
        st = load_status()
        st[source_id] = {**st.get(source_id, {}), **fields}
        md.MACRO_DIR.mkdir(parents=True, exist_ok=True)
        _status_path().write_text(json.dumps(st, indent=1), encoding="utf-8")


def refresh(source_id: str) -> bool:
    src = _BY_ID[source_id]
    try:
        rows, last = src.fetch()
    except Exception as exc:  # noqa: BLE001
        _record(source_id, attempted=time.time(), error=f"{type(exc).__name__}: {exc}"[:200])
        return False
    _record(source_id, attempted=time.time(), ok=time.time(), error="", rows=rows, last=last)
    return True


_RUNNING = threading.Event()


def refresh_in_background(*, stale_after_s: float = 20 * 3600.0, ids: Optional[list] = None) -> bool:
    """Refresh (off the calling thread) every source not tried for ``stale_after_s``. False when a refresh is already running."""
    if _RUNNING.is_set():
        return False
    st, now = load_status(), time.time()
    todo = [s.id for s in SOURCES if (ids is None or s.id in ids) and now - float(st.get(s.id, {}).get("attempted", 0)) >= stale_after_s]
    if not todo:
        return False
    _RUNNING.set()

    def run():
        try:
            for i in todo:
                refresh(i)
        finally:
            _RUNNING.clear()

    threading.Thread(target=run, daemon=True, name="t58-sources").start()
    return True


def is_refreshing() -> bool:
    return _RUNNING.is_set()


def health(now: Optional[pd.Timestamp] = None) -> list:
    """One row per source: state is ok / stale / failing / never."""
    now = (pd.Timestamp.now() if now is None else now).normalize()
    st, out = load_status(), []
    for s in SOURCES:
        r = st.get(s.id, {})
        last = r.get("last")
        age = int((now - pd.Timestamp(last)).days) if last else None
        state = "never" if not r else "failing" if r.get("error") else "stale" if age is None or age > s.max_age_days else "ok"
        note = ""
        if s.id.startswith("gdelt_") and last:
            z = spike_z(md.load_series(s.id))
            if z is not None:
                note = f"News spike: {z:.1f} standard deviations above normal." if z >= NEWS_SPIKE_Z else "Normal news volume."
        out.append({"id": s.id, "group": s.group, "name": s.name, "used_for": s.used_for, "state": state, "last": last, "age_days": age,
                    "rows": r.get("rows"), "error": r.get("error", ""), "note": note,
                    "tried": pd.Timestamp(r["attempted"], unit="s").strftime("%Y-%m-%d %H:%M UTC") if r.get("attempted") else None})
    return out


def vendor_health() -> list:
    """Sources that need the user's own key: whether one is saved (Settings has the live connection test)."""
    out: list = []
    try:
        from app.accounts.api_keys import load_settings
        k = load_settings()
        for field, name in (("fred_api_key", "FRED / ALFRED"), ("polygon_api_key", "Polygon"), ("databento_api_key", "Databento"), ("tiingo_api_key", "Tiingo"),
                            ("twelve_data_api_key", "Twelve Data"), ("alpha_vantage_api_key", "Alpha Vantage"), ("london_strategic_edge_key", "London Strategic Edge"),
                            ("x_bearer_token", "X (Twitter)")):
            out.append({"name": name, "configured": bool(getattr(k, field, ""))})
    except Exception:  # noqa: BLE001
        pass
    return out


def live_feed_health() -> list:
    """The inputs a running bot depends on right now: the entry-filter files and pushed price alerts."""
    out: list = []
    try:
        from app.bots import entry_filters
        for feed in entry_filters.FEEDS:
            s = entry_filters.daily_series(feed)
            last = None if not len(s) else str(s.index.max().date())
            age = None if last is None else int((pd.Timestamp.now().normalize() - s.index.max()).days)
            out.append({"name": f"{feed} daily close", "last": last, "state": "never" if last is None else "stale" if age > 5 else "ok",
                        "note": "A live bot skips entries on legs that need this when it is old."})
    except Exception as exc:  # noqa: BLE001
        out.append({"name": "Entry filter files", "last": None, "state": "failing", "note": str(exc)[:200]})
    return out

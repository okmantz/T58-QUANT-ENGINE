"""The three shipped bots, one per objective (app/objectives.py ENGINE DIRECTIVE: each has its own book, sizing and risk governor).

  Objective A  Evaluation Passer      T58 round-9 BOT-A (2026-11-29, candidate AR1-0005_r450): fund a Lucid Pro 50K account in the fewest trading days. Seven legs on NQ / ES / GC
                                      (Context Drive Long, 15m ORB after a compressed day on NQ and ES, Ind Rule, Open Drive, Prior-day break GC x0.25, 10:30 time-of-day momentum x0.25),
                                      $450 risked a trade, stop for the day once it is down $450. docs/T58_FINAL_BOTS_ROUND9_2026-11-29.md
  Objective B  Payout Hunter          T58 round-9 BOT-B (candidate BR1-0002_r250): expected net payouts over 120 days on a Lucid Pro 50K account. Six legs, one open position per
                                      instrument, $250 a trade, day stop -$450, day profit lock +$800. docs/T58_FINAL_BOTS_ROUND9_2026-11-29.md
  Objective C  Net Profit Compounder  T58 round-9 BOT-C (candidate C9b-hi-EG-none-l0.6-g0.0_s2000): five high-profit-factor intraday legs weighted by shrunk inverse covariance
                                      plus the Gate 27 swing sleeve (ES + GC), at scale 2.0 on a $100,000 rule-free base (one weight unit = $2,000 risked a trade).

Every sizing number and entry filter is kept in ``T58_PICKS`` exactly as the research engine froze it (research/t58_final_bots/round9/BOT-A|B|C/params.json).
``research_governor`` turns the sizing policy of A and B into the runtime governor term for term (parity-tested); the runtime applies the entry filters
(``T58_ENTRY_FILTERS``, app/bots/entry_filters.py), but it holds one position per instrument where the research book may hold several, so its trade list is not the research trade list.
Only strategy files that exist in strategies/ may be used here (tests/bots/test_presets.py checks it)."""
from __future__ import annotations

from app.bots.models import AccountLink, BotConfig, BotLeg
from app.bots.risk_governor import GovernorConfig

PRESET_REV = 10    # bump when a shipped bot's legs or governor change: stopped, untouched copies in the bots database are refreshed (store._seed)

# ---------------------------------------------------------------------------------------------------- objectives A and B (T58 final bots)
T58_PICKS = {
  "A": {
    "round": 9, "cid": "AR1-0005_r450",
    "plan": "lucid_50k",
    "max_open": 2,
    "spec": {"one_per_inst": False, "hedge_guard": True, "max_per_day": 6, "day_stop": 450, "day_lock": None},
    "legs": {"CDL_NQ": 1, "ORB15C_NQ": 1, "ORB15C_ES": 1, "IR_NQ": 1, "OD_NQ": 1, "PDLB_GC": 0.25, "TOD10_NQ": 0.25},
    "policy": {"r_eval": 450, "r_fund": 450, "f_cush": None, "k_need": None, "day_stop": 450, "fund_day_stop": 450, "day_room": False, "floor_cush": None},
    "cap_micros": 40,
    "fspec": {"CDL_NQ": [["vix_chg5", "skip_low", 0.9581]], "CDL_ES": [["vix_term", "skip_low", 0.8354]], "ORB15C_NQ": [["tick_dir", "skip_low", -113.0]],
              "ORB15C_ES": [["va_dir", "skip_with", 1.0]], "OD_NQ": [["gap_abs", "skip_low", 0.1944]]},
  },
  "B": {
    "round": 9, "cid": "BR1-0002_r250",
    "plan": "lucid_50k",
    "max_open": 2,
    "spec": {"one_per_inst": True, "hedge_guard": True, "max_per_day": 6, "day_stop": 450, "day_lock": 800},
    "legs": {"CDL_NQ": 1, "ORB15C_NQ": 1, "ORB15C_ES": 1, "IR_NQ": 1, "OD_NQ": 1, "PDLB_GC": 0.25},
    "policy": {"r_eval": 250, "r_fund": 250, "f_cush": None, "k_need": None, "day_stop": 450, "fund_day_stop": 450, "eval_day_cap": 800, "fund_day_cap": 800,
               "day_room": False, "floor_cush": None},
    "cap_micros": 40,
    "fspec": {"CDL_NQ": [["vix_chg5", "skip_low", 0.9581]], "CDL_ES": [["vix_term", "skip_low", 0.8354]], "ORB15C_NQ": [["tick_dir", "skip_low", -113.0]],
              "ORB15C_ES": [["va_dir", "skip_with", 1.0]], "OD_NQ": [["gap_abs", "skip_low", 0.1944]]},
  },
  "C": {
    "round": 9, "cid": "C9b-hi-EG-none-l0.6-g0.0_s2000",
    "plan": "rule_free_100k",
    "K": 100_000.0, "scale": 2.0, "cap_micros": 400,
    "max_open": 50, "max_per_day": 50, "one_per_inst": False,
    # weight units BEFORE the scale; the runtime weight of a leg is unit x scale (percent of the K base risked a trade, so IR_NQ 1.0 x 2.0 = 2% = $2,000)
    "legs": {"CDL_NQ": 0.196, "ORB15C_NQ": 0.321, "CDLB_NQ": 0.235, "OD_NQ": 0.282, "IR_NQ": 1.0},
    "filtered": ["CDL_NQ", "ORB15C_NQ", "OD_NQ"],          # the round-6 prior-day entry filters (A's fspec) are on for these three legs in the research book
    "g27": {"params": {"sma": 150, "vol": 40, "tgt_pct": 1.0, "lev": 5.0, "phase": 3}, "w": {"ES": 0.108, "GC": 0.108}},
    "policy": {},
  },
}
T58_POLICY = {k: v["policy"] for k, v in T58_PICKS.items()}                 # exact sizing used in research (research/t58_final_bots/engine/policy.py)
T58_FILTERS = {k: v.get("spec") for k, v in T58_PICKS.items()}              # round 9: one position per instrument, the day stop and the day profit lock (no crash filter)
T58_REGIME = {k: v.get("rspec") for k, v in T58_PICKS.items()}              # per-leg causal regime filter (none in round 9; earlier rounds used it)
T58_ENTRY_FILTERS = {k: v.get("fspec") for k, v in T58_PICKS.items()}       # (input, side, threshold) per leg: skip_low = skip when input <= threshold

# leg key -> (strategy file, label, symbol, warm-up days, note)
LEG_FILES = {
    "CDL_NQ": ["python/ContextDriveLong_NQ_1m_v2.py", "Context Drive Long", "NQ", 500, "Drive aligned with higher-timeframe context, long side only."],
    "CDL_ES": ["python/ContextDriveLong_NQ_1m_v2.py", "Context Drive Long ES", "ES", 500, "The same strategy on the S&P 500 future."],
    "IR_NQ": ["python/IndRule_NQ_15m_v1.py", "Ind Rule", "NQ", 15, "Trend rule on 15m; also trades Globex."],
    "OD_NQ": ["python/OpenDrive_NQ_5m_v1.py", "Open Drive", "NQ", 45, "Opening-drive continuation, one shot a day."],
    "OD_ES": ["python/OpenDrive_NQ_5m_v1.py", "Open Drive ES", "ES", 45, "Opening-drive continuation on the S&P 500 future."],
    "CORB_ES": ["python/CompressionORB_ES_5m_v1.py", "Compression ORB", "ES", 30, "S&P 500 opening-range breakout after a quiet day."],
    "ORB15C_NQ": ["python/ORB15Compression_NQ_1m_v1.py", "ORB15 compression NQ", "NQ", 30, "15m ORB after a compressed day, 3R."],
    "ORB15C_ES": ["python/ORB15Compression_ES_1m_v1.py", "ORB15 compression ES", "ES", 30, "15m ORB after a compressed day, 2R."],
    "ORB30T_NQ": ["python/ORB30Trend_NQ_1m_v1.py", "ORB30 with trend NQ", "NQ", 45, "30m ORB with the 20-day trend, 3R."],
    "VWPB_NQ": ["python/VWAPPullback_NQ_1m_v1.py", "VWAP pullback NQ", "NQ", 45, "VWAP pullback in the daily trend, 2.35R."],
    "GAP_GC": ["python/GapTrend_GC_1m_v1.py", "Gap with trend GC", "GC", 45, "Opening gap with the 20-day trend, 3R."],
    "PDLB_GC": ["python/PriorDayBreak_GC_1m_v1.py", "Prior-day break GC", "GC", 200, "Prior-day break in a quiet regime, 3R."],
    # round 9
    "TOD10_NQ": ["python/TimeOfDayMomentum_NQ_1m_v1.py", "Time-of-day momentum NQ", "NQ", 30, "Direction of the 09:30 to 10:30 move, held to 15:55; stop 0.2 ATR."],
    "CDLB_NQ": ["python/ContextDriveLongBracket_NQ_1m_v1.py", "Context Drive Long Bracket", "NQ", 500, "Context Drive long-only with a 0.2 ATR stop and a 3x target."],
}
# Legs of earlier rounds (CDL_ES, OD_ES, CORB_ES, ORB30T_NQ, VWPB_NQ, GAP_GC) stay listed so a bot saved from an older preset still resolves its strategy files.


def _legs(obj: str) -> list:
    out = []
    for prio, (k, w) in enumerate(T58_PICKS[obj]["legs"].items()):
        if w <= 0:
            continue
        path, label, sym, look, note = LEG_FILES[k]
        out.append(BotLeg(path, label, sym, float(w), prio, int(look), note, entry_filters=_filters(obj, k)))
    return out


def _filters(obj: str, key: str) -> list:
    """The entry filters a leg was researched with. Bot C names the legs and uses bot A's rules."""
    pick = T58_PICKS[obj]
    spec = pick.get("fspec") or ({k: T58_PICKS["A"]["fspec"][k] for k in pick.get("filtered", [])})
    return [list(rule) for rule in spec.get(key, [])]


# ---------------------------------------------------------------------------------------------------- objective C (round-9 BOT-C)
GATE27_TUNED = {"sma_window": 150, "vol_window": 40, "daily_vol_target_pct": 1.0, "leverage_cap": 5.0, "phase_in_days": 3}


def _gate27(w: float, prio: int, params: dict | None = None) -> list:
    note = "Monthly trend gate on US500 and Gold, volatility-sized, held overnight (rule-free accounts only)."
    return [BotLeg("builtin/Gate 27 swing basket (US500 + Gold)", "Gate 27 US500", "ES", w, prio, 400, note, kind="gate27", params=dict(params or {})),
            BotLeg("builtin/Gate 27 swing basket (US500 + Gold)", "Gate 27 Gold", "GC", w, prio, 400, note, kind="gate27", params=dict(params or {}))]


def _net_legs() -> list:
    """Objective C intraday book in the research order (earlier legs keep a contested slot). A leg's runtime weight is its research weight x the scale (2.0), the percent of the
    $100,000 base risked a trade: IR_NQ 2.0 = $2,000, CDLB_NQ 0.47 = $470."""
    c = T58_PICKS["C"]
    out = []
    for prio, (k, w) in enumerate(c["legs"].items()):
        path, label, sym, look, note = LEG_FILES[k]
        out.append(BotLeg(path, label, sym, round(float(w) * c["scale"], 6), prio, int(look), note, entry_filters=_filters("C", k)))
    return out


def _acct_live() -> AccountLink:
    """A sandbox account with no prop-firm rules, on the research base K = $100,000: the net-profit bot has nothing to pass, so Gate 27's overnight holds are allowed."""
    return AccountLink(venue="paper", account_id="t58-paper", size=float(T58_PICKS["C"]["K"]), broker_symbol="MNQ", preset_key="")


def research_governor(obj: str, policy: dict | None = None) -> GovernorConfig:
    """The runtime governor set to the research policy of bot ``obj`` ("A" or "B"), term for term. Round 9 sizes a FIXED dollar risk a trade ($450 for A, $250 for B, the same funded),
    stops the day on a realised dollar loss, and (B) stands down once the day is up $800; it has no cushion cap, need taper, ladder or pace term, so those keys are None / absent and
    ``day_room`` is False (a day governor blocks new entries only). The older round-4 / round-6 policies (cushion share, need taper, day room, drawdown throttle ...) still build here.
    tests/bots/test_governor_parity.py checks decide_risk against an independent transcription of the policy, so a change to either side fails a test.
    Not ported: the Pro funded consistency guard, the per-leg regime filter and the crash filter; docs/OBJECTIVES.md lists them."""
    p = policy if policy is not None else T58_POLICY[obj]
    return GovernorConfig(
        objective=obj, base_risk_pct=100.0 * p["r_eval"] / 50_000, cushion_risk_frac=p.get("f_cush"), need_risk_mult=p.get("k_need"),
        need_min_risk=p.get("r_min", 150.0), funded_mult=p.get("r_fund", p["r_eval"]) / p["r_eval"], fund_cushion_frac=p.get("fund_f_cush"),
        day_stop_dollars=p["day_stop"], fund_day_stop_dollars=p.get("fund_day_stop"), eval_day_cap_dollars=p.get("eval_day_cap"), fund_day_cap_dollars=p.get("fund_day_cap"),
        day_room=p.get("day_room", True), cush_exp=p.get("cush_a", 0.0), prog_press=p.get("prog_b", 0.0), pace_exp=p.get("pace_c", 0.0),
        eq_dd_lvl=p.get("dd_lvl"), eq_dd_mult=p.get("dd_k", 0.5), micro_floor_cush=p.get("floor_cush", 0.35), micro_floor_x=p.get("floor_x"),
        early_mult=1.0, mid_mult=1.0, late_mult=1.0, low_cushion_mult=1.0, crit_cushion_mult=1.0, min_risk_dollars=1.0)


def net_governor() -> GovernorConfig:
    """BOT-C's sizing as the research scored it: a fixed dollar base (the K = $100,000 account size x the leg weight in percent), no compounding, no drawdown throttle, no streak or
    pace terms. ``dd_throttle_tol_pct`` is set so large that the throttle never bites; turn ``compounding`` on to let size follow equity (not what round 9 measured)."""
    return GovernorConfig(objective="NET", base_risk_pct=1.0, compounding=False, dd_throttle_tol_pct=1e9, min_risk_dollars=1.0)


def preset_configs() -> list[BotConfig]:
    gov_a, gov_b, gov_n = research_governor("A"), research_governor("B"), net_governor()
    c = T58_PICKS["C"]
    g27 = _gate27(1.0, len(c["legs"]), GATE27_TUNED)
    g27[0].weight, g27[1].weight = (round(c["g27"]["w"][k] * c["scale"], 6) for k in ("ES", "GC"))
    return [
        BotConfig(id="bot-pass", name="Evaluation Passer", objective="A", preset_key="pass",
                  tagline="Objective A: get a Lucid 50K Pro account funded in the fewest trading days (T58 round-9 BOT-A, 2026-11-29).",
                  description="Seven legs on Nasdaq-100, the S&P 500 and Gold (Context Drive Long, 15m opening-range breakouts after a compressed day on both indices, Ind Rule, Open Drive, "
                              "prior-day Gold break and a 10:30 time-of-day momentum leg at a quarter weight), $450 risked a trade, no new entry once the day is down $450. Research: "
                              "32.4 expected trading days to funded (the best earlier legs: 38.1), median 15 days to pass, P(pass) 51%, holdout retention 0.805 against a 0.8 gate. "
                              "See docs/T58_FINAL_BOTS_ROUND9_2026-11-29.md. The research sizing and the five prior-day entry filters live in app/bots/presets.py (T58_POLICY, "
                              "T58_ENTRY_FILTERS); this runtime applies the sizing and the filters, but holds one position per instrument, so its results will still differ from the research numbers.",
                  legs=_legs("A"), governor=gov_a.to_dict(), max_open_positions=int(T58_PICKS["A"]["max_open"]), max_trades_per_day=6,
                  hedge_guard=bool(T58_PICKS["A"]["spec"]["hedge_guard"]),
                  account=AccountLink(venue="demo", account_id="t58-demo", size=50_000.0, broker_symbol="MNQ", preset_key="lucid_50k"), preset_rev=PRESET_REV),
        BotConfig(id="bot-payout", name="Payout Hunter", objective="B", preset_key="payout",
                  tagline="Objective B: the most expected net payouts over 120 days on a Lucid 50K Pro account (T58 round-9 BOT-B, 2026-11-29).",
                  description="Six legs on Nasdaq-100, the S&P 500 and Gold (Context Drive Long, 15m opening-range breakouts after a compressed day, Ind Rule, Open Drive, prior-day Gold break "
                              "at a quarter weight), one position per instrument, $250 risked a trade, no new entry once the day is down $450 or up $800. Research: expected net payouts over "
                              "120 days $1,460 (the best earlier legs: $1,220), P(first payout) 75%, median 47 days to it, ruin 17% on the holdout. Scored on the Lucid Pro 50K rule set "
                              "(lucid_50k); on LucidFlex 50K it earns $1,019 but fails four B gates. It fails the plateau gate if trade size counts as a parameter. "
                              "See docs/T58_FINAL_BOTS_ROUND9_2026-11-29.md. The entry filters live in app/bots/presets.py (T58_ENTRY_FILTERS) and are applied at run time (app/bots/entry_filters.py).",
                  legs=_legs("B"), governor=gov_b.to_dict(), max_open_positions=int(T58_PICKS["B"]["max_open"]), max_trades_per_day=6,
                  hedge_guard=bool(T58_PICKS["B"]["spec"]["hedge_guard"]),
                  account=AccountLink(venue="demo", account_id="t58-demo", size=50_000.0, broker_symbol="MNQ", preset_key="lucid_50k"), preset_rev=PRESET_REV),
        BotConfig(id="bot-profit", name="Net Profit Compounder", objective="NET", preset_key="profit",
                  tagline="Objective C: the most net profit per unit of drawdown on a rule-free account (T58 round-9 BOT-C, 2026-11-29).",
                  description="Five intraday legs on Nasdaq-100 (Ind Rule, 15m ORB after a compressed day, Open Drive, Context Drive Long and its 3x bracket version) weighted by shrunk inverse "
                              "covariance, plus the Gate 27 US500 + Gold swing basket (150-day trend, 40-day volatility, 1% a day, held overnight, a small share of the book). Sized as scored: "
                              "a fixed dollar base of $100,000 with Ind Rule risking $2,000 a trade, no compounding and no drawdown throttle. Research (2016-2026, in-sample): $351,395 net, 15.9% CAGR, "
                              "95th-percentile drawdown 15.4% of the base, holdout Calmar 2.47, holdout profit factor 1.51 (1.42 at double costs). Runs on a sandbox account with no prop-firm limits. "
                              "See docs/T58_FINAL_BOTS_ROUND9_2026-11-29.md. The prior-day entry filters on three legs are applied at run time; this runtime holds one position per instrument.",
                  legs=_net_legs() + g27, governor=gov_n.to_dict(), account=_acct_live(),
                  max_open_positions=int(c["max_open"]), max_trades_per_day=int(c["max_per_day"]), preset_rev=PRESET_REV),
    ]

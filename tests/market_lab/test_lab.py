import numpy as np
import pandas as pd
import pytest

from app.market_lab import adversarial, independence, router
from app.market_lab.analysis import benjamini_hochberg
from app.market_lab.features import prepare
from app.market_lab.lab import run_discovery
from tests.market_lab.synth import make_bars


@pytest.fixture(scope="module")
def planted():
    return run_discovery(make_bars(900, 1, True), "SYNTH", cost_points=0.25, record=False)


@pytest.fixture(scope="module")
def null():
    return run_discovery(make_bars(900, 2, False), "NULL", cost_points=0.25, record=False)


def test_planted_gap_continuation_is_found(planted):
    f = {x["behavior"]: x for x in planted["findings"]}["gap_up_follow"]
    assert f["verdict"] in ("LEAD", "PROMISING")
    assert f["discovery"]["mean"] > 0


def test_null_market_yields_no_leads(null):
    assert null["counts"]["LEAD"] == 0        # BH-FDR + sealed holdout: pure noise must not produce a lead


def test_bh_fdr_monotone():
    p = np.array([0.001, 0.01, 0.03, 0.2, 0.9])
    q = benjamini_hochberg(p)
    assert (np.diff(q[np.argsort(p)]) >= -1e-12).all() and (q >= p).all()


def test_regimes_use_prior_information_only():
    P = prepare(make_bars(300, 3))
    s = P.sessions
    assert (s["vol_regime"].iloc[:5] == -1).all()          # warm-up days carry no regime


def test_departments_that_need_data_say_so(planted):
    assert "cross_market" in planted["skipped_departments"] and "needs" in planted["skipped_departments"]["cross_market"]


def test_independence_flags_identical_streams():
    d = pd.date_range("2020-01-01", periods=300)
    a = pd.Series(np.random.default_rng(0).normal(0, 1, 300), index=d)
    assert independence.pair(a, a * 2)["independent"] is False
    b = pd.Series(np.random.default_rng(5).normal(0, 1, 300), index=d)
    assert independence.pair(a, b)["independent"] is True


def test_adversarial_kills_a_one_year_wonder():
    d = pd.bdate_range("2018-01-01", periods=1000)
    x = pd.Series(np.random.default_rng(0).normal(-2, 30, 1000), index=d)
    x[x.index.year == 2019] += 40
    r = adversarial.attack(x)
    assert r["survived"] is False


def test_knowledge_base_records_rejections(tmp_path, planted):
    from app.market_lab import knowledge_base as KB
    p = tmp_path / "kb.json"
    KB.record_run(planted, path=p)
    s = KB.summary(p)
    assert s["n_records"] == len(planted["findings"]) and s["n_runs"] == 1
    assert KB.already_rejected("SYNTH", next(f["behavior"] for f in planted["findings"] if f["verdict"] == "REJECTED"), path=p)

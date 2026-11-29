"""Objective Lab routes: the page, the firm presets, the three-scorecard run and the per-objective size sweep."""
from __future__ import annotations

import io

import numpy as np
import pytest

from app.web.server import app


def _daily_csv(n=420, mu=30.0, sd=140.0, seed=2) -> bytes:
    rng = np.random.default_rng(seed)
    rows, day, made = ["date,pnl"], np.datetime64("2021-01-04"), 0
    while made < n:
        if (day.astype("datetime64[D]").astype(int) + 4) % 7 < 5:
            rows.append(f"{day},{rng.normal(mu, sd):.2f}")
            made += 1
        day += np.timedelta64(1, "D")
    return ("\n".join(rows)).encode()


@pytest.fixture()
def client():
    return app.test_client()


def _post(client, url, csv, **fields):
    data = {"file": (io.BytesIO(csv), "t.csv"), **{k: str(v) for k, v in fields.items()}}
    return client.post(url, data=data, content_type="multipart/form-data")


def test_page_renders_with_the_three_objectives_and_the_size_button(client):
    r = client.get("/objective-lab")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    for needle in ("EVALUATION PASS", "FUNDED PAYOUT", "NET PROFIT", "Find the best position size", "firm_preset"):
        assert needle in html


def test_firm_presets_endpoint_lists_every_preset_with_a_valid_profile(client):
    j = client.get("/api/objectives/firms").get_json()
    assert j["ok"] and len(j["firms"]) >= 40
    keys = {f["key"] for f in j["firms"]}
    assert {"ftmo_100k", "apex_50k_eod", "topstep_50k", "lucid_50k"} <= keys
    for f in j["firms"]:
        p = f["profile"]
        assert p["start_balance"] > 0 and p["profit_target"] > 0 and p["drawdown"] > 0


def test_run_returns_three_scorecards_and_a_verdict_strip(client):
    r = _post(client, "/api/objectives/run", _daily_csv(), effort="screening")
    j = r.get_json()
    assert r.status_code == 200 and j["ok"]
    assert set(j["report"]["objectives"]) == {"A", "B", "C"}
    for o in j["report"]["objectives"].values():
        assert o["verdict"] in ("PASS", "FAIL", "INSUFFICIENT EVIDENCE") and 0 <= o["score"] <= 100
    assert "ob-strip" in j["html"] and "Objective A" in j["html"]


def test_a_firm_preset_changes_the_rules_the_engine_scores_against(client):
    base = _post(client, "/api/objectives/run", _daily_csv(), effort="screening").get_json()
    ftmo = _post(client, "/api/objectives/run", _daily_csv(), effort="screening", firm_preset="ftmo_100k").get_json()
    assert base["ok"] and ftmo["ok"]
    assert base["report"]["meta"]["firm_profile_id"] != ftmo["report"]["meta"]["firm_profile_id"]


def test_user_edit_overrides_the_preset(client):
    j = _post(client, "/api/objectives/run", _daily_csv(), effort="screening", firm_preset="ftmo_100k", profit_target=1234).get_json()
    assert j["ok"]
    j2 = _post(client, "/api/objectives/run", _daily_csv(), effort="screening", firm_preset="ftmo_100k").get_json()
    assert j["report"]["meta"]["firm_profile_id"] != j2["report"]["meta"]["firm_profile_id"]


def test_size_endpoint_returns_a_size_per_objective(client):
    r = _post(client, "/api/objectives/size", _daily_csv(), capital=50000)
    j = r.get_json()
    assert r.status_code == 200 and j["ok"]
    sizing = j["sizing"]
    assert set(sizing["meta"]["best_sizes"]) == {"A", "B", "C"}
    assert "sz-row" in j["html"]


@pytest.mark.parametrize("url", ["/api/objectives/run", "/api/objectives/size"])
def test_bad_inputs_are_400_with_a_readable_message(client, url):
    assert client.post(url, data={}).status_code == 400                                     # no file
    r = _post(client, url, b"date,pnl\n2021-01-04,10\n2021-01-05,x\n")                       # non-numeric P&L
    assert r.status_code == 400 and "numeric" in r.get_json()["error"]
    r = _post(client, url, _daily_csv(20))                                                   # too short
    assert r.status_code == 400 and "60" in r.get_json()["error"]
    r = _post(client, url, _daily_csv(), firm_preset="no_such_firm")
    assert r.status_code == 400 and "unknown firm preset" in r.get_json()["error"]
    r = _post(client, url, _daily_csv(), profit_target="abc")
    assert r.status_code == 400

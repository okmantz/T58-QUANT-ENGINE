"""Create-page tabs, sidebar naming, and the multi-goal Optimize form (check AND uncheck, several goals at once)."""
from __future__ import annotations

import re

import pytest

from app.web.server import OPTIMIZE_GOALS, _goal_keys, _merge_goals, app


@pytest.fixture()
def client():
    app.config["TESTING"] = True
    return app.test_client()


def _html(client, url: str) -> str:
    r = client.get(url)
    assert r.status_code == 200, url
    return r.get_data(as_text=True)


# ------------------------------------------------------------------------------------------------------------ goals
def test_goal_keys_keeps_valid_unique_goals_in_canonical_order():
    assert _goal_keys(["profit", "eval", "eval", "nonsense", " risk "]) == ["eval", "risk", "profit"]
    assert _goal_keys([]) == [] and _goal_keys(None) == []


def test_merging_goals_unions_the_engines_and_picks_the_first_tuning_metric():
    engines, metric = _merge_goals(["eval", "timefilter"])
    assert engines == ["quick_optimize", "risk_sweep", "time_filter"] and metric == OPTIMIZE_GOALS["eval"]["metric"]
    engines, metric = _merge_goals(["timefilter"])
    assert engines == ["time_filter"] and metric == OPTIMIZE_GOALS["timefilter"]["metric"]      # nothing tunes settings: its own metric
    engines, metric = _merge_goals(["risk", "profit"])
    assert engines == ["risk_sweep", "quick_optimize"] and metric == OPTIMIZE_GOALS["profit"]["metric"]   # the first goal that tunes settings decides
    assert _merge_goals([]) == ([], None)


def test_optimize_form_offers_checkboxes_not_radio_buttons(client):
    h = _html(client, "/optimize-simple")
    assert not re.search(r'type="radio"[^>]*name="goal"|name="goal"[^>]*type="radio"', h), "radio buttons cannot be unchecked"
    boxes = re.findall(r'<input[^>]*type="checkbox"[^>]*name="goal"[^>]*>', h)
    assert {re.search(r'value="([a-z]+)"', b).group(1) for b in boxes} == set(OPTIMIZE_GOALS)


def test_optimize_form_keeps_every_ticked_goal_when_it_is_reopened(client):
    h = _html(client, "/optimize-simple?goal=eval&goal=risk")
    checked = {re.search(r'value="([a-z]+)"', b).group(1) for b in re.findall(r'<input[^>]*name="goal"[^>]*>', h) if " checked" in b}
    assert checked == {"eval", "risk"}


# ------------------------------------------------------------------------------------------------------------ create tabs and sidebar
@pytest.mark.parametrize("url,active", [("/start-here/create", "Create"), ("/market-lab", "Market Lab"), ("/objective-lab", "Objective Lab")])
def test_create_page_and_both_labs_share_one_tab_row_with_the_right_tab_active(client, url, active):
    h = _html(client, url)
    nav = re.search(r'<nav class="t58-ptabs".*?</nav>', h, re.S)
    assert nav, "tab row missing"
    links = re.findall(r'<a href="([^"]+)"([^>]*)>(?:<svg.*?</svg>)?([^<]+)</a>', nav.group(0), re.S)
    assert [l[0] for l in links] == ["/start-here/create", "/market-lab", "/objective-lab"]
    assert [l[2].strip() for l in links if 'aria-current="page"' in l[1]] == [active]


def test_sidebar_says_test_and_no_longer_lists_the_labs(client):
    h = _html(client, "/start-here/create")
    side = re.search(r'<aside.*?</aside>|<nav[^>]*t58-side.*?</nav>', h, re.S)
    scope = side.group(0) if side else h[: h.find("t58-main")]
    assert "Test Engine" not in scope and ">Test<" in re.sub(r"\s+", "", scope).replace("> <", "><") or re.search(r">\s*Test\s*<", scope)
    assert 'href="/market-lab"' not in scope and 'href="/objective-lab"' not in scope

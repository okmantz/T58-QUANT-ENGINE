"""The whole live loop, end to end: new 1-minute bar -> strategy signal -> a real order with a stop (broker) or a ticket (Signal desk)."""
import time
from types import SimpleNamespace

import pandas as pd
import pytest

from app.bots import price_push, runner, signal_desk, store
from app.bots.models import AccountLink, BotConfig, BotLeg
from tests.bots.fakebroker import FakeBroker


START = pd.Timestamp("2026-12-01 15:00", tz="UTC")       # a Tuesday, 10:00 New York: entries are allowed


class LongFromStart:
    """Flat, then long from the second new minute on: one fresh entry signal."""
    TIMEFRAME = "1m"

    def generate(self, df):
        long = (pd.to_datetime(df["timestamp"], utc=True) > START + pd.Timedelta(minutes=1)).astype(int)
        ones = pd.Series(1.0, index=df.index)
        return SimpleNamespace(signals=long, stop_loss_distance=ones * 20.0, take_profit_distance=ones * 40.0)


def _bars(end: pd.Timestamp, n: int) -> pd.DataFrame:
    ts = pd.date_range(end=end, periods=n, freq="1min")
    return pd.DataFrame({"timestamp": ts, "open": 20_000.0, "high": 20_002.0, "low": 19_998.0, "close": 20_000.0, "volume": 100.0})


class Ticking(FakeBroker):
    """Hands the feed loop one more finished minute on every poll."""
    def __init__(self):
        super().__init__()
        self.end = START
        self.warm = False

    def fetch_completed_bars(self, symbol, timeframe_minutes, count):
        if timeframe_minutes != 1:
            return pd.DataFrame()
        if self.warm:
            self.end += pd.Timedelta(minutes=1)
        self.warm = True
        return _bars(self.end, 600)


def _bot(account: AccountLink) -> str:
    cfg = BotConfig.from_dict(store.get_bot("bot-pass")["config"])
    cfg.legs = [BotLeg(strategy="python/AlwaysLong.py", label="Always long", symbol="NQ", lookback_days=0)]
    cfg.account = account
    store.reset_bot("bot-pass")
    store.update_bot("bot-pass", lambda r: r.update(config=cfg.to_dict()))
    return "bot-pass"


def _wait(done, seconds=45):
    deadline = time.time() + seconds
    while time.time() < deadline and not done():
        time.sleep(0.25)
    rec = store.get_bot("bot-pass")
    assert done(), (rec["runtime"].get("status"), rec["runtime"].get("next_decision"), rec["runtime"].get("message"), rec["events"][-6:])


@pytest.fixture(autouse=True)
def _fake_strategy(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "load_strategy", lambda _p: LongFromStart())
    monkeypatch.setattr(price_push, "_path", lambda: tmp_path / "live_bars.sqlite")
    monkeypatch.setattr(signal_desk, "get_app_base_dir", lambda: tmp_path, raising=False)
    monkeypatch.setattr(runner, "_next_poll_delay", lambda *_a, **_k: 0.2)
    # The simulated bars are a Tuesday 10:00 New York; the engine's session clock must agree with them, not with the machine the test runs on
    # (on a weekend or after 16:45 ET the real clock is a flatten zone and the bot would flatten and re-enter on every bar).
    monkeypatch.setattr(runner, "_wall_now", lambda: START + pd.Timedelta(minutes=30))
    yield
    runner.stop_bot("bot-pass")


def test_a_broker_bot_sends_an_order_with_a_stop():
    broker = Ticking()
    bot = _bot(AccountLink(venue="broker", account_id="demo-1", preset_key="", size=50_000, broker_symbol="MNQ"))
    res = runner.start_feed(bot, broker, live_ok=True, poll_seconds=0.2)
    assert res["ok"], res
    _wait(lambda: broker.orders_sent)
    order = broker.orders_sent[0]
    assert order["direction"] == 1 and order["volume"] >= 1 and order["symbol"].startswith("MNQ")
    assert order["sl"] == pytest.approx(19_980.0, abs=1.0) and order["tp"] == pytest.approx(20_040.0, abs=1.0)
    time.sleep(1.0)
    assert len(broker.orders_sent) == 1                      # holding: no second order for the same signal


def test_a_signal_desk_bot_writes_a_readable_ticket():
    feed = Ticking()
    bot = _bot(AccountLink(venue="signal", account_id="Alpha 50K #1", preset_key="alpha_zero_50k", size=50_000))
    res = runner.start_feed(bot, feed, live_ok=False, poll_seconds=0.2)
    assert res["ok"], res
    _wait(lambda: signal_desk.list_tickets(limit=5))
    t = signal_desk.list_tickets(limit=5)[0]
    assert t["side"] == "long" and t["qty"] >= 1 and t["contract"]
    assert t["stop"] < t["model_entry"] <= t["chase_limit"] < t["target"]
    assert not feed.orders_sent                              # the desk never sends an order


def test_a_broker_feed_that_returns_many_missed_bars_does_not_enter_on_an_old_signal(monkeypatch):
    class OneBar(LongFromStart):
        def generate(self, df):
            out = super().generate(df)
            out.signals = (pd.to_datetime(df["timestamp"], utc=True) == START + pd.Timedelta(minutes=3)).astype(int)
            return out
    monkeypatch.setattr(runner, "load_strategy", lambda _p: OneBar())

    class CatchUp(Ticking):
        def fetch_completed_bars(self, symbol, timeframe_minutes, count):
            if timeframe_minutes != 1:
                return pd.DataFrame()
            if self.warm:
                self.end = START + pd.Timedelta(minutes=12)         # everything since the outage arrives in one answer
            self.warm = True
            return _bars(self.end, 600)

    broker = CatchUp()
    bot = _bot(AccountLink(venue="broker", account_id="demo-1", preset_key="", size=50_000, broker_symbol="MNQ"))
    assert runner.start_feed(bot, broker, live_ok=True, poll_seconds=0.2)["ok"]
    _wait(lambda: str(store.get_bot(bot)["runtime"].get("last_bar_time", "")) >= "2026-12-01T15:12")
    assert not broker.orders_sent                       # the signal was 9 minutes old


def test_a_traderspost_bot_posts_one_order_with_stop_and_target_then_exits_on_stop(monkeypatch):
    from app.bots import traderspost as tp
    sent = []
    monkeypatch.setattr(tp, "load_settings", lambda: tp.TradersPostSettings(
        url="https://webhooks.traderspost.io/trading/webhook/a/b", firm="Lucid Trading", override_on=True))
    monkeypatch.setattr(tp, "_default_post", lambda url, p: sent.append(p) or (200, {"success": True, "id": "1"}))
    bot = _bot(AccountLink(venue="traderspost", account_id="traderspost", preset_key="lucid_50k", size=50_000))
    assert not runner.start_simulation(bot)["ok"] and not sent          # a replay must never send real orders
    assert not runner.start_feed(bot, Ticking(), live_ok=False)["ok"]   # locked until Deploy Live
    feed = Ticking()
    res = runner.start_feed(bot, feed, live_ok=True, poll_seconds=0.2)
    assert res["ok"], res
    _wait(lambda: sent)
    o = sent[0]
    assert o["action"] == "buy" and o["quantity"] >= 1 and o["ticker"].startswith(("MNQ", "NQ"))
    assert o["stopLoss"]["stopPrice"] == pytest.approx(19_980.0, abs=1.0) and o["takeProfit"]["limitPrice"] == pytest.approx(20_040.0, abs=1.0)
    time.sleep(1.0)
    assert len(sent) == 1
    runner.stop_bot(bot)
    assert [p["action"] for p in sent[1:]] and all(p["action"] == "exit" and p["cancel"] for p in sent[1:])

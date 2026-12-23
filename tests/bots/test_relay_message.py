"""The message a person gets for an accepted TradingView alert."""
from app.webhook_relay.engine import signal_message
from app.webhook_relay.signals import parse_alert


class _Relay:
    name = "Desk"


def test_entry_message_has_entry_stop_and_target():
    s = parse_alert('{"ticker":"MNQ1!","action":"buy","price":"21000.25","sl":"20980","tp":"21040"}')
    subject, text = signal_message(_Relay(), s, "MNQ", 1)
    assert subject.startswith("BUY 1 MNQ @ 21,000.25")
    assert "20,980.00" in text and "21,040.00" in text


def test_missing_levels_are_said_not_invented():
    s = parse_alert('{"ticker":"MNQ1!","action":"sell","price":21000}')
    assert "STOP    not in this alert" in signal_message(_Relay(), s, "MNQ", 2)[1]
    x = parse_alert('{"ticker":"MNQ1!","action":"exit"}')
    assert signal_message(_Relay(), x, "MNQ", 0)[0] == "EXIT MNQ"

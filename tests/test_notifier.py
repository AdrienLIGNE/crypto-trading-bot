from datetime import datetime, timezone

import requests

from trading_bot.models import Position, Trade
from trading_bot.notifier import TelegramNotifier


def test_notifier_disabled_without_credentials():
    n = TelegramNotifier(bot_token="", chat_id="")
    assert n.enabled is False
    ok, reason = n.send_test()
    assert ok is False
    assert reason == "telegram_not_configured"


def test_notifier_formats_open_and_close_messages(monkeypatch):
    sent_payloads = []

    class FakeResp:
        ok = True
        status_code = 200
        text = '{"ok": true}'

    def fake_post(url, json=None, timeout=None):
        sent_payloads.append((url, json))
        return FakeResp()

    monkeypatch.setattr(requests, "post", fake_post)

    notifier = TelegramNotifier(bot_token="123:ABC", chat_id="99999")
    assert notifier.enabled is True

    pos = Position(
        symbol="SOLUSDT",
        side="LONG",
        entry_time=datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc),
        entry_price=75.0,
        quantity=10.0,
        stop_loss=72.0,
        take_profit=None,
        initial_risk_per_unit=3.0,
        entry_fee=0.75,
        entry_reason="asym_donchian30_long",
    )
    ok_open, _ = notifier.notify_open(pos, equity=10_000.0, mode="paper")
    assert ok_open is True
    assert "SOLUSDT" in sent_payloads[0][1]["text"]
    assert "Trailing ATR" in sent_payloads[0][1]["text"]

    trade = Trade(
        symbol="SOLUSDT",
        side="LONG",
        entry_time=pos.entry_time,
        exit_time=datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc),
        entry_price=75.0,
        exit_price=82.5,
        quantity=10.0,
        gross_pnl=75.0,
        fees=1.5,
        net_pnl=73.5,
        r_multiple=2.45,
        exit_reason="TRAILING_STOP",
    )
    ok_close, _ = notifier.notify_close(trade, equity=10_073.5, daily_pnl=73.5, mode="paper")
    assert ok_close is True
    assert "TRAILING_STOP" in sent_payloads[1][1]["text"]
    assert "+2.45R" in sent_payloads[1][1]["text"]


def test_notifier_handles_network_error_gracefully(monkeypatch):
    def fake_post(url, json=None, timeout=None):
        raise requests.ConnectionError("network down")

    monkeypatch.setattr(requests, "post", fake_post)
    notifier = TelegramNotifier(bot_token="123:ABC", chat_id="99999")
    ok, reason = notifier.send_test()
    assert ok is False
    assert "network down" in reason

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient

from trading_bot.dashboard import app as dashboard_module
from trading_bot.models import BotConfig, DailySetups


def _fake_htf_df(rows: int = 80) -> pd.DataFrame:
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    closes = [100.0 + i * 0.5 for i in range(rows)]
    return pd.DataFrame(
        {
            "timestamp": [start + timedelta(hours=4 * i) for i in range(rows)],
            "close_time": [start + timedelta(hours=4 * (i + 1)) for i in range(rows)],
            "open": [c - 0.2 for c in closes],
            "high": [c + 0.5 for c in closes],
            "low": [c - 0.5 for c in closes],
            "close": closes,
            "volume": [100.0] * rows,
        }
    )


def test_dashboard_routes_and_toggle(tmp_path: Path, monkeypatch):
    cfg_path = tmp_path / "bot_config.json"
    stp_path = tmp_path / "daily_setups.json"
    data_dir = tmp_path / "data"
    logs_dir = tmp_path / "logs"

    cfg_path.write_text(json.dumps(BotConfig().model_dump()), encoding="utf-8")
    stp_path.write_text(json.dumps(DailySetups().model_dump()), encoding="utf-8")

    monkeypatch.setattr(
        dashboard_module,
        "fetch_24h_tickers",
        lambda symbols: {
            "BTCUSDT": {
                "symbol": "BTCUSDT",
                "price": 61000.0,
                "change_pct_24h": 1.25,
                "high_24h": 62000.0,
                "low_24h": 59500.0,
                "quote_volume_24h": 1_000_000.0,
            }
        },
    )
    monkeypatch.setattr(
        dashboard_module,
        "fetch_recent_closed_klines",
        lambda symbol, timeframe, limit: _fake_htf_df(80),
    )

    api = dashboard_module.create_app(
        config_path=cfg_path,
        setups_path=stp_path,
        data_dir=data_dir,
        logs_dir=logs_dir,
    )
    client = TestClient(api)

    res_html = client.get("/")
    assert res_html.status_code == 200
    assert "CryptoBot" in res_html.text

    res_health = client.get("/healthz")
    assert res_health.status_code == 200
    assert res_health.json()["status"] == "ok"

    res_overview = client.get("/api/overview")
    assert res_overview.status_code == 200
    payload = res_overview.json()
    assert payload["mode"] == "paper"
    assert payload["account"]["equity"] == 10000.0
    assert payload["tickers"]["BTCUSDT"]["price"] == 61000.0
    assert payload["htf_status"]["BTCUSDT"]["regime"] == "BULL"
    assert payload["htf_status"]["BTCUSDT"]["adx"] >= 0.0

    res_bt = client.get("/api/backtests")
    assert res_bt.status_code == 200
    assert res_bt.json()["history"] == []

    res_toggle = client.post("/api/setups/toggle-trading")
    assert res_toggle.status_code == 200
    assert res_toggle.json()["trading_enabled"] is False

    # Telegram is not configured in test env -> returns 400 cleanly
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    res_tg = client.post("/api/notifications/test")
    assert res_tg.status_code == 400

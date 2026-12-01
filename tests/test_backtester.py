from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from trading_bot.backtester import run_backtest
from trading_bot.models import BotConfig, DailySetups, SymbolSetup


def _make_trending_pullback_df(rows: int = 350) -> pd.DataFrame:
    """Create a synthetic uptrend with periodic pullbacks and volume spikes."""
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    timestamps = [start + timedelta(minutes=15 * i) for i in range(rows)]

    prices = [100.0]
    for i in range(1, rows):
        # Smooth upward trend with small periodic dips every 25 candles
        cycle = i % 25
        if cycle in (18, 19, 20):
            step = -0.35
        elif cycle == 21:
            step = 0.9
        else:
            step = 0.25
        prices.append(prices[-1] + step)

    closes = np.array(prices, dtype=float)
    opens = np.concatenate([[closes[0] - 0.1], closes[:-1]])
    highs = np.maximum(opens, closes) + 0.35
    lows = np.minimum(opens, closes) - 0.35
    volumes = np.where((np.arange(rows) % 25) == 21, 300.0, 100.0)

    return pd.DataFrame(
        {
            "timestamp": timestamps,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
        }
    )


def test_backtester_accounting_conservation():
    df = _make_trending_pullback_df(350)
    cfg = BotConfig(initial_capital=10_000.0, fee_rate_bps=10.0, slippage_bps=5.0)
    res = run_backtest(df=df, symbol="BTCUSDT", bot_cfg=cfg)

    assert len(res.equity_curve) == len(df)
    total_trade_pnl = sum(t.net_pnl for t in res.trades)
    assert res.final_equity == pytest.approx(cfg.initial_capital + total_trade_pnl, abs=1e-4)
    assert res.metrics["total_trades"] == float(len(res.trades))


def test_backtester_respects_daily_setups_flat():
    df = _make_trending_pullback_df(350)
    cfg = BotConfig(initial_capital=10_000.0)
    setups = DailySetups(
        trading_enabled=True,
        symbols={"BTCUSDT": SymbolSetup(enabled=True, bias="flat")},
    )
    res = run_backtest(df=df, symbol="BTCUSDT", bot_cfg=cfg, daily_setups=setups)
    assert len(res.trades) == 0
    assert res.final_equity == pytest.approx(10_000.0)

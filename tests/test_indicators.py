from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from trading_bot.indicators import add_indicators
from trading_bot.models import StrategyConfig


def _make_sample_df(rows: int = 260) -> pd.DataFrame:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    timestamps = [start + timedelta(minutes=15 * i) for i in range(rows)]
    rng = np.random.default_rng(42)
    closes = 100.0 + np.cumsum(rng.normal(0.05, 0.5, size=rows))
    opens = np.concatenate([[100.0], closes[:-1]])
    highs = np.maximum(opens, closes) + rng.uniform(0.1, 0.6, size=rows)
    lows = np.minimum(opens, closes) - rng.uniform(0.1, 0.6, size=rows)
    volumes = rng.uniform(50.0, 200.0, size=rows)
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


def test_add_indicators_bounds_and_columns():
    df = _make_sample_df(260)
    enriched = add_indicators(df, StrategyConfig())

    expected = {"ema_fast", "ema_slow", "ema_trend", "rsi", "atr", "adx", "volume_sma", "volume_ratio"}
    assert expected.issubset(set(enriched.columns))

    tail = enriched.iloc[-1]
    assert 0.0 <= tail["rsi"] <= 100.0
    assert tail["atr"] > 0.0
    assert tail["adx"] >= 0.0
    assert tail["volume_ratio"] > 0.0

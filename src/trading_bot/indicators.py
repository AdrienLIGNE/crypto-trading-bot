from __future__ import annotations

import numpy as np
import pandas as pd

from trading_bot.models import StrategyConfig


def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    result = 100.0 - (100.0 / (1.0 + rs))
    return result.fillna(100.0).where(~(avg_gain.isna() & avg_loss.isna()))


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high = df["high"]
    low = df["low"]
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()


def adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high = df["high"]
    low = df["low"]
    prev_high = high.shift(1)
    prev_low = low.shift(1)
    prev_close = df["close"].shift(1)

    up_move = high - prev_high
    down_move = prev_low - low

    plus_dm = pd.Series(
        np.where((up_move > down_move) & (up_move > 0.0), up_move, 0.0),
        index=df.index,
    )
    minus_dm = pd.Series(
        np.where((down_move > up_move) & (down_move > 0.0), down_move, 0.0),
        index=df.index,
    )

    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)

    smoothed_tr = tr.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    smoothed_plus_dm = plus_dm.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
    smoothed_minus_dm = minus_dm.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()

    plus_di = 100.0 * (smoothed_plus_dm / smoothed_tr.replace(0.0, np.nan))
    minus_di = 100.0 * (smoothed_minus_dm / smoothed_tr.replace(0.0, np.nan))
    dx = 100.0 * ((plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan))
    return dx.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()


def add_indicators(
    df: pd.DataFrame,
    cfg: StrategyConfig,
    htf_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Return a copy of OHLCV dataframe enriched with deterministic technical indicators.

    When `htf_df` is provided, merges closed higher-timeframe trend indicators via
    `merge_asof(..., left_on="timestamp", right_on="close_time", direction="backward")`
    so higher-timeframe candles are only visible strictly AFTER they close (zero look-ahead).
    """
    out = df.copy()
    out["ema_fast"] = ema(out["close"], cfg.ema_fast)
    out["ema_slow"] = ema(out["close"], cfg.ema_slow)
    out["ema_trend"] = ema(out["close"], cfg.ema_trend)
    out["rsi"] = rsi(out["close"], cfg.rsi_period)
    out["atr"] = atr(out, cfg.atr_period)
    out["adx"] = adx(out, cfg.adx_period)
    out["volume_sma"] = out["volume"].rolling(window=cfg.volume_sma_period).mean()
    out["volume_ratio"] = out["volume"] / out["volume_sma"].replace(0.0, np.nan)
    out["donchian_high"] = out["high"].rolling(window=cfg.donchian_period).max().shift(1)
    out["donchian_low"] = out["low"].rolling(window=cfg.donchian_period).min().shift(1)

    if htf_df is not None and not htf_df.empty:
        htf = htf_df.copy()
        htf["htf_ema_fast"] = ema(htf["close"], cfg.htf_ema_fast)
        htf["htf_ema_slow"] = ema(htf["close"], cfg.htf_ema_slow)
        htf["htf_ema_trend"] = ema(htf["close"], cfg.htf_ema_trend)
        htf["htf_adx"] = adx(htf, cfg.adx_period)
        merge_key = "close_time" if "close_time" in htf.columns else "timestamp"
        htf_cols = htf[[merge_key, "close", "htf_ema_fast", "htf_ema_slow", "htf_ema_trend", "htf_adx"]].rename(
            columns={"close": "htf_close", merge_key: "_htf_merge_time"}
        )
        out = pd.merge_asof(
            out.sort_values("timestamp"),
            htf_cols.sort_values("_htf_merge_time"),
            left_on="timestamp",
            right_on="_htf_merge_time",
            direction="backward",
        ).drop(columns=["_htf_merge_time"])

    return out

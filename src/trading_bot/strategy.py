from __future__ import annotations

from typing import Optional

import pandas as pd

from trading_bot.models import BotConfig, DailySetups, Signal


def _check_htf_filter(
    row: pd.Series,
    side: str,
    htf_adx_min: float,
    require_full_bull_stack: bool = False,
) -> bool:
    """Validate alignment with closed higher-timeframe (e.g. 4h) trend if columns exist."""
    if "htf_ema_fast" not in row.index or "htf_ema_slow" not in row.index:
        return True
    if pd.isna(row["htf_ema_fast"]) or pd.isna(row["htf_ema_slow"]) or pd.isna(row.get("htf_adx")):
        return False
    if float(row["htf_adx"]) < htf_adx_min:
        return False

    htf_fast = float(row["htf_ema_fast"])
    htf_slow = float(row["htf_ema_slow"])
    htf_close = float(row["htf_close"])
    if side == "LONG":
        if require_full_bull_stack and "htf_ema_trend" in row.index and not pd.isna(row["htf_ema_trend"]):
            htf_trend = float(row["htf_ema_trend"])
            return htf_fast > htf_slow > htf_trend and htf_close > htf_fast
        return htf_fast > htf_slow and htf_close > htf_slow
    return htf_fast < htf_slow and htf_close < htf_slow


def _build_gated_signal(
    row: pd.Series,
    symbol: str,
    side: str,
    reason: str,
    daily_setups: Optional[DailySetups],
) -> Optional[Signal]:
    close = float(row["close"])
    atr_val = float(row["atr"])
    risk_mult = 1.0
    setup_notes = ""

    if daily_setups is not None:
        allowed, _ = daily_setups.allows(symbol=symbol, side=side, price=close)
        if not allowed:
            return None
        risk_mult = daily_setups.effective_risk_multiplier(symbol)
        setup_notes = daily_setups.get_symbol_setup(symbol).notes

    return Signal(
        timestamp=row["timestamp"].to_pydatetime(),
        symbol=symbol,
        side=side,  # type: ignore[arg-type]
        reference_price=close,
        atr=atr_val,
        reason=reason,
        risk_multiplier=risk_mult,
        setup_notes=setup_notes,
    )


def evaluate_signal(
    df: pd.DataFrame,
    idx: int,
    symbol: str,
    bot_cfg: BotConfig,
    daily_setups: Optional[DailySetups] = None,
) -> Optional[Signal]:
    """Evaluate deterministic strategy rules on closed candle `idx`.

    Strictly reads candles `<= idx` to guarantee zero look-ahead bias.
    Supports:
    - `donchian_breakout`: Donchian channel breakout + 4h HTF trend + ADX + volume confirmation
    - `ema_pullback`: EMA trend pullback + RSI momentum + ADX + volume confirmation
    """
    cfg = bot_cfg.strategy
    min_warmup = max(
        cfg.ema_trend if cfg.mode in ("ema_pullback", "asymmetric") else cfg.ema_slow,
        cfg.donchian_period + 2,
        cfg.volume_sma_period,
        cfg.adx_period * 2,
        cfg.pullback_lookback + 1,
    )
    if idx < min_warmup or idx >= len(df):
        return None

    row = df.iloc[idx]
    prev = df.iloc[idx - 1]

    required_cols = ("ema_fast", "ema_slow", "atr", "adx", "volume_ratio")
    if any(pd.isna(row[c]) for c in required_cols):
        return None

    close = float(row["close"])
    open_price = float(row["open"])
    ema_fast = float(row["ema_fast"])
    ema_slow = float(row["ema_slow"])
    atr_val = float(row["atr"])
    adx_val = float(row["adx"])
    vol_ratio = float(row["volume_ratio"])

    if atr_val <= 0.0:
        return None

    # --- MODE 0: Asymmetric Crypto Strategy (Long Macro Donchian Breakout + Short Bear Relief-Bounce Fade) ---
    if cfg.mode == "asymmetric":
        # LONG leg: Donchian breakout in confirmed full 4h bull trend + 1h EMA200 + ADX + volume
        if (
            adx_val >= cfg.adx_min
            and vol_ratio >= cfg.volume_min_ratio
            and not pd.isna(row.get("donchian_high"))
            and not pd.isna(row.get("ema_trend"))
            and close > float(row["donchian_high"])
            and close > float(row["ema_trend"])
            and close > open_price
            and ema_fast > ema_slow
            and _check_htf_filter(
                row,
                "LONG",
                cfg.htf_adx_min,
                require_full_bull_stack=cfg.long_require_full_htf_stack,
            )
        ):
            return _build_gated_signal(
                row=row,
                symbol=symbol,
                side="LONG",
                reason=f"asym_donchian{cfg.donchian_period}_long(ADX={adx_val:.1f},Vol={vol_ratio:.2f}x)",
                daily_setups=daily_setups,
            )

        # SHORT leg: Fade exhausted relief bounce (prev RSI >= threshold -> rolls over) in strong 4h bear trend
        if (
            bot_cfg.allow_short
            and not pd.isna(row.get("ema_trend"))
            and not pd.isna(row.get("rsi"))
            and not pd.isna(prev.get("rsi"))
            and close < float(row["ema_trend"])
            and _check_htf_filter(row, "SHORT", cfg.short_htf_adx_min)
            and float(prev["rsi"]) >= cfg.short_relief_rsi_min
            and float(row["rsi"]) < float(prev["rsi"])
            and close < open_price
        ):
            return _build_gated_signal(
                row=row,
                symbol=symbol,
                side="SHORT",
                reason=f"asym_relief_fade_short(prevRSI={float(prev['rsi']):.1f},RSI={float(row['rsi']):.1f})",
                daily_setups=daily_setups,
            )
        return None

    # 1. Trend strength & volume participation filters (shared by symmetric modes)
    if adx_val < cfg.adx_min or vol_ratio < cfg.volume_min_ratio:
        return None

    # --- MODE A: Donchian Breakout + 4h HTF Trend ---
    if cfg.mode == "donchian_breakout":
        if pd.isna(row.get("donchian_high")) or pd.isna(row.get("donchian_low")):
            return None
        don_hi = float(row["donchian_high"])
        don_lo = float(row["donchian_low"])

        if (
            close > don_hi
            and close > open_price
            and ema_fast > ema_slow
            and _check_htf_filter(row, "LONG", cfg.htf_adx_min)
        ):
            return _build_gated_signal(
                row=row,
                symbol=symbol,
                side="LONG",
                reason=f"donchian{cfg.donchian_period}_long(ADX={adx_val:.1f},Vol={vol_ratio:.2f}x)",
                daily_setups=daily_setups,
            )

        if (
            bot_cfg.allow_short
            and close < don_lo
            and close < open_price
            and ema_fast < ema_slow
            and _check_htf_filter(row, "SHORT", cfg.htf_adx_min)
        ):
            return _build_gated_signal(
                row=row,
                symbol=symbol,
                side="SHORT",
                reason=f"donchian{cfg.donchian_period}_short(ADX={adx_val:.1f},Vol={vol_ratio:.2f}x)",
                daily_setups=daily_setups,
            )
        return None

    # --- MODE B: EMA Pullback + RSI Momentum ---
    if pd.isna(row.get("ema_trend")) or pd.isna(row.get("rsi")) or pd.isna(prev.get("rsi")):
        return None

    ema_trend = float(row["ema_trend"])
    rsi_val = float(row["rsi"])
    prev_rsi = float(prev["rsi"])
    recent_window = df.iloc[max(0, idx - cfg.pullback_lookback) : idx + 1]
    tolerance = cfg.pullback_tolerance_atr * atr_val

    is_uptrend = close > ema_trend and ema_fast > ema_slow and _check_htf_filter(row, "LONG", cfg.htf_adx_min)
    pulled_back_long = bool((recent_window["low"] <= recent_window["ema_fast"] + tolerance).any())
    bullish_trigger = (
        close > open_price
        and close > ema_fast
        and cfg.rsi_long_min <= rsi_val <= cfg.rsi_long_max
        and rsi_val > prev_rsi
    )

    if is_uptrend and pulled_back_long and bullish_trigger:
        return _build_gated_signal(
            row=row,
            symbol=symbol,
            side="LONG",
            reason=f"uptrend_pullback_long(ADX={adx_val:.1f},RSI={rsi_val:.1f},Vol={vol_ratio:.2f}x)",
            daily_setups=daily_setups,
        )

    if not bot_cfg.allow_short:
        return None

    is_downtrend = close < ema_trend and ema_fast < ema_slow and _check_htf_filter(row, "SHORT", cfg.htf_adx_min)
    pulled_back_short = bool((recent_window["high"] >= recent_window["ema_fast"] - tolerance).any())
    bearish_trigger = (
        close < open_price
        and close < ema_fast
        and cfg.rsi_short_min <= rsi_val <= cfg.rsi_short_max
        and rsi_val < prev_rsi
    )

    if is_downtrend and pulled_back_short and bearish_trigger:
        return _build_gated_signal(
            row=row,
            symbol=symbol,
            side="SHORT",
            reason=f"downtrend_pullback_short(ADX={adx_val:.1f},RSI={rsi_val:.1f},Vol={vol_ratio:.2f}x)",
            daily_setups=daily_setups,
        )

    return None

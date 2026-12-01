from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional

from trading_bot.models import Position, RiskConfig, Side


def calculate_sl_tp(
    side: Side,
    entry_price: float,
    atr: float,
    cfg: RiskConfig,
) -> tuple[float, Optional[float], float]:
    """Return (stop_loss, take_profit_or_None, initial_risk_per_unit)."""
    if atr <= 0.0 or entry_price <= 0.0:
        raise ValueError("entry_price and atr must be strictly positive")

    min_stop_dist = entry_price * (cfg.min_stop_pct / 100.0)
    sl_mult = (
        cfg.short_atr_sl_multiplier
        if (side == "SHORT" and cfg.short_atr_sl_multiplier is not None)
        else cfg.atr_sl_multiplier
    )
    risk_per_unit = max(atr * sl_mult, min_stop_dist)

    if side == "LONG":
        stop_loss = entry_price - risk_per_unit
        take_profit = (entry_price + risk_per_unit * cfg.reward_risk_ratio) if cfg.use_take_profit else None
    else:
        stop_loss = entry_price + risk_per_unit
        use_short_tp = cfg.short_use_take_profit or cfg.use_take_profit
        short_rr = cfg.short_reward_risk_ratio if cfg.short_use_take_profit else cfg.reward_risk_ratio
        take_profit = (entry_price - risk_per_unit * short_rr) if use_short_tp else None

    return stop_loss, take_profit, risk_per_unit


def calculate_position_size(
    equity: float,
    available_cash: float,
    entry_price: float,
    stop_loss: float,
    fee_rate: float,
    cfg: RiskConfig,
    risk_multiplier: float = 1.0,
) -> float:
    """Size position by fixed % equity risk, capped by max position % and available cash."""
    if equity <= 0.0 or available_cash <= 0.0 or entry_price <= 0.0 or risk_multiplier <= 0.0:
        return 0.0

    risk_per_unit = abs(entry_price - stop_loss)
    if risk_per_unit <= 0.0:
        return 0.0

    risk_budget = equity * (cfg.risk_per_trade_pct / 100.0) * risk_multiplier
    qty_by_risk = risk_budget / risk_per_unit

    max_notional_equity = equity * (cfg.max_position_pct / 100.0)
    max_notional_cash = available_cash / (1.0 + fee_rate)
    max_notional = min(max_notional_equity, max_notional_cash)
    if max_notional <= 0.0:
        return 0.0

    qty_by_cap = max_notional / entry_price
    return max(0.0, min(qty_by_risk, qty_by_cap))


def update_trailing_stop(
    position: Position,
    candle_high: float,
    candle_low: float,
    current_atr: float,
    cfg: RiskConfig,
) -> bool:
    """Activate and ratchet an ATR trailing stop after a closed candle reaches trailing_trigger_r.

    Called AFTER evaluating intra-candle SL/TP hits so the new stop only takes effect
    starting from the next candle (conservative, zero intra-bar ordering bias).
    """
    if not cfg.enable_trailing_stop or current_atr <= 0.0:
        return False

    best = position.best_price if position.best_price is not None else position.entry_price
    trigger_dist = position.initial_risk_per_unit * cfg.trailing_trigger_r
    moved = False

    if position.side == "LONG":
        best = max(best, candle_high)
        position.best_price = best
        if best >= position.entry_price + trigger_dist:
            position.trailing_active = True
        if position.trailing_active:
            candidate = best - current_atr * cfg.trailing_atr_multiplier
            if candidate > position.stop_loss:
                position.stop_loss = candidate
                moved = True
    else:
        best = min(best, candle_low)
        position.best_price = best
        if best <= position.entry_price - trigger_dist:
            position.trailing_active = True
        if position.trailing_active:
            trail_mult = (
                cfg.short_trailing_atr_multiplier
                if cfg.short_trailing_atr_multiplier is not None
                else cfg.trailing_atr_multiplier
            )
            candidate = best + current_atr * trail_mult
            if candidate < position.stop_loss:
                position.stop_loss = candidate
                moved = True

    return moved


def update_breakeven_stop(
    position: Position,
    candle_high: float,
    candle_low: float,
    fee_rate: float,
    cfg: RiskConfig,
) -> bool:
    """Move stop-loss to breakeven (+ fees buffer) after a closed candle reaches trigger R.

    Called AFTER evaluating intra-candle SL/TP hits so the new stop only takes effect
    starting from the next candle (conservative, avoids intra-bar ordering bias).
    """
    if not cfg.enable_breakeven or position.breakeven_moved:
        return False

    trigger_dist = position.initial_risk_per_unit * cfg.breakeven_trigger_r
    fee_buffer = position.entry_price * (2.0 * fee_rate + 0.0005)

    if position.side == "LONG":
        if candle_high >= position.entry_price + trigger_dist:
            be_price = position.entry_price + fee_buffer
            if be_price > position.stop_loss:
                position.stop_loss = be_price
                position.breakeven_moved = True
                return True
    else:
        if candle_low <= position.entry_price - trigger_dist:
            be_price = position.entry_price - fee_buffer
            if be_price < position.stop_loss:
                position.stop_loss = be_price
                position.breakeven_moved = True
                return True

    return False


@dataclass
class DailyRiskTracker:
    cfg: RiskConfig
    current_day: Optional[date] = None
    day_start_equity: float = 0.0
    realized_pnl_today: float = 0.0
    trades_opened_today: int = 0

    def sync_day(self, now: datetime, equity: float) -> None:
        day = now.date()
        if self.current_day != day:
            self.current_day = day
            self.day_start_equity = equity
            self.realized_pnl_today = 0.0
            self.trades_opened_today = 0

    def can_open_trade(
        self,
        now: datetime,
        equity: float,
        open_positions_count: int,
        cooldown_remaining: int = 0,
    ) -> tuple[bool, str]:
        self.sync_day(now, equity)

        if open_positions_count >= self.cfg.max_open_positions:
            return False, "max_open_positions_reached"
        if cooldown_remaining > 0:
            return False, "post_loss_cooldown_active"
        if self.trades_opened_today >= self.cfg.max_trades_per_day:
            return False, "max_trades_per_day_reached"

        daily_loss_limit = -(self.day_start_equity * (self.cfg.max_daily_loss_pct / 100.0))
        if self.realized_pnl_today <= daily_loss_limit:
            return False, "max_daily_loss_reached"

        return True, "ok"

    def record_trade_opened(self, now: datetime, equity: float) -> None:
        self.sync_day(now, equity)
        self.trades_opened_today += 1

    def record_trade_closed(self, now: datetime, equity: float, net_pnl: float) -> None:
        self.sync_day(now, equity)
        self.realized_pnl_today += net_pnl

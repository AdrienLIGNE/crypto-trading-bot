from __future__ import annotations

import math
from datetime import datetime
from typing import List, Optional

import numpy as np
import pandas as pd

from trading_bot.indicators import add_indicators
from trading_bot.models import BacktestResult, BotConfig, DailySetups, Position, Trade
from trading_bot.risk import (
    DailyRiskTracker,
    calculate_position_size,
    calculate_sl_tp,
    update_breakeven_stop,
    update_trailing_stop,
)
from trading_bot.strategy import evaluate_signal


def _apply_entry_slippage(price: float, side: str, slippage_rate: float) -> float:
    return price * (1.0 + slippage_rate) if side == "LONG" else price * (1.0 - slippage_rate)


def _apply_exit_slippage(price: float, side: str, slippage_rate: float) -> float:
    return price * (1.0 - slippage_rate) if side == "LONG" else price * (1.0 + slippage_rate)


def _mark_to_market(cash: float, position: Optional[Position], close_price: float) -> float:
    if position is None:
        return cash
    if position.side == "LONG":
        return cash + position.quantity * close_price
    return cash + position.notional + (position.entry_price - close_price) * position.quantity


def _close_position(
    position: Position,
    exit_time: datetime,
    raw_exit_price: float,
    exit_reason: str,
    fee_rate: float,
    slippage_rate: float,
    apply_slippage: bool,
) -> tuple[Trade, float]:
    exit_price = (
        _apply_exit_slippage(raw_exit_price, position.side, slippage_rate)
        if apply_slippage
        else raw_exit_price
    )
    exit_fee = exit_price * position.quantity * fee_rate
    if position.side == "LONG":
        gross_pnl = (exit_price - position.entry_price) * position.quantity
        cash_return = exit_price * position.quantity - exit_fee
    else:
        gross_pnl = (position.entry_price - exit_price) * position.quantity
        cash_return = position.notional + gross_pnl - exit_fee

    total_fees = position.entry_fee + exit_fee
    net_pnl = gross_pnl - total_fees
    initial_risk_total = position.initial_risk_per_unit * position.quantity
    r_multiple = net_pnl / initial_risk_total if initial_risk_total > 0.0 else 0.0

    trade = Trade(
        symbol=position.symbol,
        side=position.side,
        entry_time=position.entry_time,
        exit_time=exit_time,
        entry_price=position.entry_price,
        exit_price=exit_price,
        quantity=position.quantity,
        gross_pnl=gross_pnl,
        fees=total_fees,
        net_pnl=net_pnl,
        r_multiple=r_multiple,
        exit_reason=exit_reason,
        entry_reason=position.entry_reason,
        setup_notes=position.setup_notes,
    )
    return trade, cash_return


def compute_metrics(
    initial_capital: float,
    final_equity: float,
    trades: List[Trade],
    equity_curve: List[tuple[datetime, float]],
) -> dict[str, float]:
    total_return_pct = ((final_equity - initial_capital) / initial_capital) * 100.0
    total_trades = len(trades)
    wins = [t for t in trades if t.net_pnl > 0.0]
    losses = [t for t in trades if t.net_pnl <= 0.0]

    win_rate_pct = (len(wins) / total_trades * 100.0) if total_trades > 0 else 0.0
    gross_profit = sum(t.net_pnl for t in wins)
    gross_loss = abs(sum(t.net_pnl for t in losses))
    if gross_loss > 0.0:
        profit_factor = gross_profit / gross_loss
    elif gross_profit > 0.0:
        profit_factor = float("inf")
    else:
        profit_factor = 0.0

    avg_win = (gross_profit / len(wins)) if wins else 0.0
    avg_loss = (sum(t.net_pnl for t in losses) / len(losses)) if losses else 0.0
    expectancy_usdt = (sum(t.net_pnl for t in trades) / total_trades) if total_trades > 0 else 0.0
    expectancy_r = (sum(t.r_multiple for t in trades) / total_trades) if total_trades > 0 else 0.0
    total_fees = sum(t.fees for t in trades)

    # Max drawdown on equity curve
    max_dd_pct = 0.0
    if equity_curve:
        equities = np.array([e for _, e in equity_curve], dtype=float)
        running_max = np.maximum.accumulate(equities)
        drawdowns = (equities - running_max) / np.where(running_max > 0.0, running_max, 1.0)
        max_dd_pct = float(abs(drawdowns.min()) * 100.0)

    # Daily-resampled Sharpe ratio (annualized 365 days for crypto)
    sharpe = 0.0
    if len(equity_curve) >= 2:
        eq_series = pd.Series(
            [e for _, e in equity_curve],
            index=pd.DatetimeIndex([ts for ts, _ in equity_curve]),
        )
        daily_returns = eq_series.resample("1D").last().dropna().pct_change().dropna()
        if len(daily_returns) >= 2 and daily_returns.std() > 0.0:
            sharpe = float((daily_returns.mean() / daily_returns.std()) * math.sqrt(365.0))

    return {
        "total_trades": float(total_trades),
        "wins": float(len(wins)),
        "losses": float(len(losses)),
        "win_rate_pct": round(win_rate_pct, 2),
        "total_return_pct": round(total_return_pct, 2),
        "net_pnl": round(final_equity - initial_capital, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "profit_factor": round(profit_factor, 3) if math.isfinite(profit_factor) else 999.0,
        "expectancy_usdt": round(expectancy_usdt, 2),
        "expectancy_r": round(expectancy_r, 3),
        "avg_win_usdt": round(avg_win, 2),
        "avg_loss_usdt": round(avg_loss, 2),
        "total_fees_usdt": round(total_fees, 2),
        "sharpe_ratio": round(sharpe, 2),
    }


def run_backtest(
    df: pd.DataFrame,
    symbol: str,
    bot_cfg: BotConfig,
    daily_setups: Optional[DailySetups] = None,
    htf_df: Optional[pd.DataFrame] = None,
) -> BacktestResult:
    """Run a realistic single-symbol backtest without look-ahead bias.

    - Signals are computed on closed candle `i`.
    - Entries execute on the open of candle `i + 1` with slippage and fees.
    - If both SL and TP fall inside the same candle, SL is assumed hit first (conservative).
    """
    enriched = add_indicators(df, bot_cfg.strategy, htf_df=htf_df)

    cash = bot_cfg.initial_capital
    position: Optional[Position] = None
    trades: List[Trade] = []
    equity_curve: List[tuple[datetime, float]] = []
    risk_tracker = DailyRiskTracker(cfg=bot_cfg.risk)
    cooldown_remaining = 0

    pending_signal = None
    n = len(enriched)

    for i in range(n):
        row = enriched.iloc[i]
        ts = row["timestamp"].to_pydatetime()
        open_p = float(row["open"])
        high_p = float(row["high"])
        low_p = float(row["low"])
        close_p = float(row["close"])

        # 1. Execute pending signal from previous closed candle at current candle open
        if pending_signal is not None and position is None:
            current_equity = cash
            can_open, _ = risk_tracker.can_open_trade(
                now=ts,
                equity=current_equity,
                open_positions_count=0,
                cooldown_remaining=cooldown_remaining,
            )
            if can_open:
                entry_price = _apply_entry_slippage(open_p, pending_signal.side, bot_cfg.slippage_rate)
                sl, tp, risk_per_unit = calculate_sl_tp(
                    side=pending_signal.side,
                    entry_price=entry_price,
                    atr=pending_signal.atr,
                    cfg=bot_cfg.risk,
                )
                qty = calculate_position_size(
                    equity=current_equity,
                    available_cash=cash,
                    entry_price=entry_price,
                    stop_loss=sl,
                    fee_rate=bot_cfg.fee_rate,
                    cfg=bot_cfg.risk,
                    risk_multiplier=pending_signal.risk_multiplier,
                )
                if qty > 0.0:
                    entry_fee = entry_price * qty * bot_cfg.fee_rate
                    cash -= entry_price * qty + entry_fee
                    position = Position(
                        symbol=symbol,
                        side=pending_signal.side,
                        entry_time=ts,
                        entry_price=entry_price,
                        quantity=qty,
                        stop_loss=sl,
                        take_profit=tp,
                        initial_risk_per_unit=risk_per_unit,
                        entry_fee=entry_fee,
                        entry_reason=pending_signal.reason,
                        setup_notes=pending_signal.setup_notes,
                    )
                    risk_tracker.record_trade_opened(ts, current_equity)
            pending_signal = None

        # 2. Check intra-candle SL / TP exits (conservative: SL evaluated before TP)
        just_entered_cooldown = False
        if position is not None:
            exited = False
            if position.side == "LONG":
                sl_hit = low_p <= position.stop_loss
                tp_hit = position.take_profit is not None and high_p >= position.take_profit
                if sl_hit:
                    raw_exit = min(open_p, position.stop_loss)
                    if position.trailing_active:
                        reason = "TRAILING_STOP"
                    elif position.breakeven_moved:
                        reason = "BREAKEVEN_STOP"
                    else:
                        reason = "STOP_LOSS"
                    trade, cash_back = _close_position(
                        position, ts, raw_exit, reason, bot_cfg.fee_rate, bot_cfg.slippage_rate, True
                    )
                    cash += cash_back
                    trades.append(trade)
                    risk_tracker.record_trade_closed(ts, cash, trade.net_pnl)
                    if trade.net_pnl < 0.0:
                        cooldown_remaining = bot_cfg.risk.cooldown_candles_after_loss
                        just_entered_cooldown = True
                    position = None
                    exited = True
                elif tp_hit and position.take_profit is not None:
                    raw_exit = max(open_p, position.take_profit)
                    trade, cash_back = _close_position(
                        position, ts, raw_exit, "TAKE_PROFIT", bot_cfg.fee_rate, bot_cfg.slippage_rate, False
                    )
                    cash += cash_back
                    trades.append(trade)
                    risk_tracker.record_trade_closed(ts, cash, trade.net_pnl)
                    position = None
                    exited = True
            else:
                sl_hit = high_p >= position.stop_loss
                tp_hit = position.take_profit is not None and low_p <= position.take_profit
                if sl_hit:
                    raw_exit = max(open_p, position.stop_loss)
                    if position.trailing_active:
                        reason = "TRAILING_STOP"
                    elif position.breakeven_moved:
                        reason = "BREAKEVEN_STOP"
                    else:
                        reason = "STOP_LOSS"
                    trade, cash_back = _close_position(
                        position, ts, raw_exit, reason, bot_cfg.fee_rate, bot_cfg.slippage_rate, True
                    )
                    cash += cash_back
                    trades.append(trade)
                    risk_tracker.record_trade_closed(ts, cash, trade.net_pnl)
                    if trade.net_pnl < 0.0:
                        cooldown_remaining = bot_cfg.risk.cooldown_candles_after_loss
                        just_entered_cooldown = True
                    position = None
                    exited = True
                elif tp_hit and position.take_profit is not None:
                    raw_exit = min(open_p, position.take_profit)
                    trade, cash_back = _close_position(
                        position, ts, raw_exit, "TAKE_PROFIT", bot_cfg.fee_rate, bot_cfg.slippage_rate, False
                    )
                    cash += cash_back
                    trades.append(trade)
                    risk_tracker.record_trade_closed(ts, cash, trade.net_pnl)
                    position = None
                    exited = True

            # 3. Update trailing / breakeven stop after candle closes (effective next candle)
            if not exited and position is not None:
                cur_atr = float(row["atr"]) if not pd.isna(row["atr"]) else position.initial_risk_per_unit
                update_trailing_stop(position, high_p, low_p, cur_atr, bot_cfg.risk)
                update_breakeven_stop(position, high_p, low_p, bot_cfg.fee_rate, bot_cfg.risk)

        # 4. Decrement cooldown only when flat and not freshly triggered on this candle
        if position is None and cooldown_remaining > 0 and not just_entered_cooldown:
            cooldown_remaining -= 1

        # 5. Evaluate new signal at candle close (to execute at i+1 open)
        if position is None and i < n - 1:
            pending_signal = evaluate_signal(
                df=enriched,
                idx=i,
                symbol=symbol,
                bot_cfg=bot_cfg,
                daily_setups=daily_setups,
            )

        # 6. Record mark-to-market equity
        equity_curve.append((ts, _mark_to_market(cash, position, close_p)))

    # Close any open position at end of data
    if position is not None and n > 0:
        last_row = enriched.iloc[-1]
        last_ts = last_row["timestamp"].to_pydatetime()
        last_close = float(last_row["close"])
        trade, cash_back = _close_position(
            position, last_ts, last_close, "END_OF_DATA", bot_cfg.fee_rate, bot_cfg.slippage_rate, True
        )
        cash += cash_back
        trades.append(trade)
        equity_curve[-1] = (last_ts, cash)

    final_equity = cash
    metrics = compute_metrics(
        initial_capital=bot_cfg.initial_capital,
        final_equity=final_equity,
        trades=trades,
        equity_curve=equity_curve,
    )
    return BacktestResult(
        symbol=symbol,
        timeframe=bot_cfg.timeframe,
        initial_capital=bot_cfg.initial_capital,
        final_equity=final_equity,
        trades=trades,
        equity_curve=equity_curve,
        metrics=metrics,
    )

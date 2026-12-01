from __future__ import annotations

import csv
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

from trading_bot.backtester import _apply_entry_slippage, _close_position
from trading_bot.data_loader import fetch_recent_closed_klines
from trading_bot.indicators import add_indicators
from trading_bot.models import BotConfig, DailySetups, Position, Trade
from trading_bot.notifier import TelegramNotifier
from trading_bot.risk import (
    DailyRiskTracker,
    calculate_position_size,
    calculate_sl_tp,
    update_breakeven_stop,
    update_trailing_stop,
)
from trading_bot.strategy import evaluate_signal

logger = logging.getLogger("trading_bot.paper")


class PaperTradingEngine:
    """Deterministic live paper-trading engine using Binance public market data.

    Hot-reloads `daily_setups.json` on every cycle so Antigravity (or the user) can
    update biases, price zones, risk multipliers, or pause trading without restarting.
    """

    def __init__(
        self,
        bot_cfg: BotConfig,
        setups_path: str | Path = "config/daily_setups.json",
        logs_dir: str | Path = "logs",
        notifier: Optional[TelegramNotifier] = None,
    ) -> None:
        self.bot_cfg = bot_cfg
        self.setups_path = Path(setups_path)
        self.logs_dir = Path(logs_dir)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

        self.state_path = self.logs_dir / "paper_state.json"
        self.trades_csv = self.logs_dir / "paper_trades.csv"

        self.cash: float = bot_cfg.initial_capital
        self.positions: Dict[str, Position] = {}
        self.last_processed_ts: Dict[str, str] = {}
        self.cooldown_remaining: Dict[str, int] = {s: 0 for s in bot_cfg.symbols}
        self.risk_tracker = DailyRiskTracker(cfg=bot_cfg.risk)
        self.circuit_breaker_notified_day: Optional[str] = None
        self.notifier = notifier if notifier is not None else TelegramNotifier.from_env()

        self._load_state()

    def _load_daily_setups(self) -> Optional[DailySetups]:
        if not self.setups_path.exists():
            return None
        try:
            return DailySetups.from_file(self.setups_path)
        except Exception as exc:
            logger.warning("Impossible de charger %s (%s) — utilisation des valeurs par défaut.", self.setups_path, exc)
            return None

    def _load_state(self) -> None:
        if not self.state_path.exists():
            return
        data = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.cash = float(data.get("cash", self.bot_cfg.initial_capital))
        self.last_processed_ts = dict(data.get("last_processed_ts", {}))
        self.cooldown_remaining.update({k: int(v) for k, v in data.get("cooldown_remaining", {}).items()})

        day_str = data.get("current_day")
        if day_str:
            self.risk_tracker.current_day = datetime.fromisoformat(day_str).date()
        self.risk_tracker.day_start_equity = float(data.get("day_start_equity", self.cash))
        self.risk_tracker.realized_pnl_today = float(data.get("realized_pnl_today", 0.0))
        self.risk_tracker.trades_opened_today = int(data.get("trades_opened_today", 0))
        self.circuit_breaker_notified_day = data.get("circuit_breaker_notified_day")

        self.positions = {}
        for sym, p in data.get("positions", {}).items():
            self.positions[sym] = Position(
                symbol=p["symbol"],
                side=p["side"],
                entry_time=datetime.fromisoformat(p["entry_time"]),
                entry_price=float(p["entry_price"]),
                quantity=float(p["quantity"]),
                stop_loss=float(p["stop_loss"]),
                take_profit=float(p["take_profit"]) if p.get("take_profit") is not None else None,
                initial_risk_per_unit=float(p["initial_risk_per_unit"]),
                entry_fee=float(p["entry_fee"]),
                breakeven_moved=bool(p.get("breakeven_moved", False)),
                trailing_active=bool(p.get("trailing_active", False)),
                best_price=float(p["best_price"]) if p.get("best_price") is not None else float(p["entry_price"]),
                entry_reason=p.get("entry_reason", ""),
                setup_notes=p.get("setup_notes", ""),
            )

    def _save_state(self) -> None:
        payload = {
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "cash": round(self.cash, 4),
            "current_day": self.risk_tracker.current_day.isoformat() if self.risk_tracker.current_day else None,
            "day_start_equity": round(self.risk_tracker.day_start_equity, 4),
            "realized_pnl_today": round(self.risk_tracker.realized_pnl_today, 4),
            "trades_opened_today": self.risk_tracker.trades_opened_today,
            "circuit_breaker_notified_day": self.circuit_breaker_notified_day,
            "last_processed_ts": self.last_processed_ts,
            "cooldown_remaining": self.cooldown_remaining,
            "positions": {
                sym: {
                    "symbol": pos.symbol,
                    "side": pos.side,
                    "entry_time": pos.entry_time.isoformat(),
                    "entry_price": pos.entry_price,
                    "quantity": pos.quantity,
                    "stop_loss": pos.stop_loss,
                    "take_profit": pos.take_profit,
                    "initial_risk_per_unit": pos.initial_risk_per_unit,
                    "entry_fee": pos.entry_fee,
                    "breakeven_moved": pos.breakeven_moved,
                    "trailing_active": pos.trailing_active,
                    "best_price": pos.best_price,
                    "entry_reason": pos.entry_reason,
                    "setup_notes": pos.setup_notes,
                }
                for sym, pos in self.positions.items()
            },
        }
        self.state_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def _append_trade(self, trade: Trade) -> None:
        row = trade.to_dict()
        file_exists = self.trades_csv.exists() and self.trades_csv.stat().st_size > 0
        with self.trades_csv.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(row.keys()))
            if not file_exists:
                writer.writeheader()
            writer.writerow(row)

    def _total_equity(self, latest_prices: Dict[str, float]) -> float:
        equity = self.cash
        for sym, pos in self.positions.items():
            px = latest_prices.get(sym, pos.entry_price)
            if pos.side == "LONG":
                equity += pos.quantity * px
            else:
                equity += pos.notional + (pos.entry_price - px) * pos.quantity
        return equity

    def step_once(self) -> dict:
        """Run one full check across all configured symbols on the latest closed candles."""
        daily_setups = self._load_daily_setups()
        now_utc = datetime.now(timezone.utc)
        latest_prices: Dict[str, float] = {}
        events: list[str] = []

        # Fetch latest closed candles for each symbol (+ HTF if configured)
        market_frames = {}
        htf_tf = self.bot_cfg.strategy.htf_timeframe
        for symbol in self.bot_cfg.symbols:
            try:
                df = fetch_recent_closed_klines(
                    symbol=symbol,
                    timeframe=self.bot_cfg.timeframe,
                    limit=max(self.bot_cfg.strategy.ema_trend + 50, 260),
                )
                htf_df = None
                if htf_tf and htf_tf != self.bot_cfg.timeframe:
                    htf_df = fetch_recent_closed_klines(
                        symbol=symbol,
                        timeframe=htf_tf,
                        limit=max(self.bot_cfg.strategy.htf_ema_trend + 60, 260),
                    )
            except Exception as exc:
                logger.error("Erreur récupération bougies %s : %s", symbol, exc)
                continue
            if df.empty:
                continue
            enriched = add_indicators(df, self.bot_cfg.strategy, htf_df=htf_df)
            market_frames[symbol] = enriched
            latest_prices[symbol] = float(enriched.iloc[-1]["close"])

        for symbol, enriched in market_frames.items():
            last_row = enriched.iloc[-1]
            candle_ts = last_row["timestamp"].to_pydatetime()
            candle_ts_iso = candle_ts.isoformat()

            if self.last_processed_ts.get(symbol) == candle_ts_iso:
                continue

            self.last_processed_ts[symbol] = candle_ts_iso
            open_p = float(last_row["open"])
            high_p = float(last_row["high"])
            low_p = float(last_row["low"])
            close_p = float(last_row["close"])

            # 1. Manage existing position on this symbol
            just_entered_cooldown = False
            pos = self.positions.get(symbol)
            if pos is not None:
                exited = False
                if pos.side == "LONG":
                    if low_p <= pos.stop_loss:
                        raw_exit = min(open_p, pos.stop_loss)
                        if pos.trailing_active:
                            reason = "TRAILING_STOP"
                        elif pos.breakeven_moved:
                            reason = "BREAKEVEN_STOP"
                        else:
                            reason = "STOP_LOSS"
                        trade, cash_back = _close_position(
                            pos, candle_ts, raw_exit, reason, self.bot_cfg.fee_rate, self.bot_cfg.slippage_rate, True
                        )
                        exited = True
                    elif pos.take_profit is not None and high_p >= pos.take_profit:
                        raw_exit = max(open_p, pos.take_profit)
                        trade, cash_back = _close_position(
                            pos, candle_ts, raw_exit, "TAKE_PROFIT", self.bot_cfg.fee_rate, self.bot_cfg.slippage_rate, False
                        )
                        exited = True
                else:
                    if high_p >= pos.stop_loss:
                        raw_exit = max(open_p, pos.stop_loss)
                        if pos.trailing_active:
                            reason = "TRAILING_STOP"
                        elif pos.breakeven_moved:
                            reason = "BREAKEVEN_STOP"
                        else:
                            reason = "STOP_LOSS"
                        trade, cash_back = _close_position(
                            pos, candle_ts, raw_exit, reason, self.bot_cfg.fee_rate, self.bot_cfg.slippage_rate, True
                        )
                        exited = True
                    elif pos.take_profit is not None and low_p <= pos.take_profit:
                        raw_exit = min(open_p, pos.take_profit)
                        trade, cash_back = _close_position(
                            pos, candle_ts, raw_exit, "TAKE_PROFIT", self.bot_cfg.fee_rate, self.bot_cfg.slippage_rate, False
                        )
                        exited = True

                if exited:
                    self.cash += cash_back
                    del self.positions[symbol]
                    self._append_trade(trade)
                    eq = self._total_equity(latest_prices)
                    self.risk_tracker.record_trade_closed(candle_ts, eq, trade.net_pnl)
                    if trade.net_pnl < 0.0:
                        self.cooldown_remaining[symbol] = self.bot_cfg.risk.cooldown_candles_after_loss
                        just_entered_cooldown = True
                    msg = f"CLOSE {symbol} {trade.side} @ {trade.exit_price:.4f} ({trade.exit_reason}) PnL={trade.net_pnl:+.2f} USDT ({trade.r_multiple:+.2f}R)"
                    logger.info(msg)
                    events.append(msg)
                    self.notifier.notify_close(
                        trade=trade,
                        equity=eq,
                        daily_pnl=self.risk_tracker.realized_pnl_today,
                        mode=self.bot_cfg.mode,
                    )
                else:
                    cur_atr = float(last_row["atr"]) if not last_row.isna()["atr"] else pos.initial_risk_per_unit
                    moved_trail = update_trailing_stop(pos, high_p, low_p, cur_atr, self.bot_cfg.risk)
                    moved_be = update_breakeven_stop(pos, high_p, low_p, self.bot_cfg.fee_rate, self.bot_cfg.risk)
                    if moved_trail:
                        msg = f"TRAILING_STOP {symbol} stop ajusté à {pos.stop_loss:.4f}"
                        logger.info(msg)
                        events.append(msg)
                    elif moved_be:
                        msg = f"BREAKEVEN {symbol} stop remonté à {pos.stop_loss:.4f}"
                        logger.info(msg)
                        events.append(msg)

            # 2. Decrement cooldown when flat
            if symbol not in self.positions and self.cooldown_remaining.get(symbol, 0) > 0 and not just_entered_cooldown:
                self.cooldown_remaining[symbol] -= 1

            # 3. Look for new entry signal on closed candle
            if symbol not in self.positions:
                signal = evaluate_signal(
                    df=enriched,
                    idx=len(enriched) - 1,
                    symbol=symbol,
                    bot_cfg=self.bot_cfg,
                    daily_setups=daily_setups,
                )
                if signal is not None:
                    eq = self._total_equity(latest_prices)
                    can_open, block_reason = self.risk_tracker.can_open_trade(
                        now=candle_ts,
                        equity=eq,
                        open_positions_count=len(self.positions),
                        cooldown_remaining=self.cooldown_remaining.get(symbol, 0),
                    )
                    if not can_open:
                        logger.info("Signal %s ignoré (%s)", symbol, block_reason)
                        today_key = candle_ts.date().isoformat()
                        if block_reason == "max_daily_loss_reached" and self.circuit_breaker_notified_day != today_key:
                            self.circuit_breaker_notified_day = today_key
                            self.notifier.notify_circuit_breaker(
                                daily_pnl=self.risk_tracker.realized_pnl_today,
                                equity=eq,
                                max_daily_loss_pct=self.bot_cfg.risk.max_daily_loss_pct,
                                mode=self.bot_cfg.mode,
                            )
                        continue

                    entry_price = _apply_entry_slippage(close_p, signal.side, self.bot_cfg.slippage_rate)
                    sl, tp, risk_per_unit = calculate_sl_tp(
                        side=signal.side,
                        entry_price=entry_price,
                        atr=signal.atr,
                        cfg=self.bot_cfg.risk,
                    )
                    qty = calculate_position_size(
                        equity=eq,
                        available_cash=self.cash,
                        entry_price=entry_price,
                        stop_loss=sl,
                        fee_rate=self.bot_cfg.fee_rate,
                        cfg=self.bot_cfg.risk,
                        risk_multiplier=signal.risk_multiplier,
                    )
                    if qty > 0.0:
                        entry_fee = entry_price * qty * self.bot_cfg.fee_rate
                        self.cash -= entry_price * qty + entry_fee
                        self.positions[symbol] = Position(
                            symbol=symbol,
                            side=signal.side,
                            entry_time=candle_ts,
                            entry_price=entry_price,
                            quantity=qty,
                            stop_loss=sl,
                            take_profit=tp,
                            initial_risk_per_unit=risk_per_unit,
                            entry_fee=entry_fee,
                            entry_reason=signal.reason,
                            setup_notes=signal.setup_notes,
                        )
                        self.risk_tracker.record_trade_opened(candle_ts, eq)
                        tp_str = f"{tp:.4f}" if tp is not None else "Trailing"
                        msg = (
                            f"OPEN {symbol} {signal.side} qty={qty:.6f} @ {entry_price:.4f} "
                            f"SL={sl:.4f} TP={tp_str} ({signal.reason})"
                        )
                        logger.info(msg)
                        events.append(msg)
                        self.notifier.notify_open(
                            position=self.positions[symbol],
                            equity=eq,
                            mode=self.bot_cfg.mode,
                        )

        self._save_state()
        return {
            "timestamp": now_utc.isoformat(),
            "equity": round(self._total_equity(latest_prices), 2),
            "cash": round(self.cash, 2),
            "open_positions": list(self.positions.keys()),
            "events": events,
        }

    def run_forever(self, poll_seconds: int = 30) -> None:
        logger.info(
            "Démarrage Paper Trader | paires=%s | tf=%s | capital=%.2f USDT | poll=%ds",
            ",".join(self.bot_cfg.symbols),
            self.bot_cfg.timeframe,
            self.cash,
            poll_seconds,
        )
        self.notifier.notify_startup(
            mode=self.bot_cfg.mode,
            symbols=self.bot_cfg.symbols,
            timeframe=self.bot_cfg.timeframe,
            equity=self.cash,
        )
        while True:
            try:
                status = self.step_once()
                if status["events"]:
                    logger.info("Événements: %s", " | ".join(status["events"]))
                else:
                    logger.info(
                        "Heartbeat | equity=%.2f USDT | cash=%.2f USDT | positions=%s",
                        status["equity"],
                        status["cash"],
                        status["open_positions"] or "aucune",
                    )
            except KeyboardInterrupt:
                logger.info("Arrêt manuel du Paper Trader.")
                break
            except Exception as exc:
                logger.exception("Erreur dans la boucle paper trading : %s", exc)
            time.sleep(poll_seconds)

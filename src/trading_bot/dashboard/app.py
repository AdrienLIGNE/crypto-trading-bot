from __future__ import annotations

import csv
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from trading_bot.backtester import run_backtest
from trading_bot.data_loader import (
    TIMEFRAME_MS,
    fetch_24h_tickers,
    fetch_live_klines,
    fetch_recent_closed_klines,
    load_or_download_klines,
)
from trading_bot.indicators import add_indicators, adx as calc_adx, ema as calc_ema
from trading_bot.models import BacktestResult, BotConfig, DailySetups
from trading_bot.notifier import TelegramNotifier
from trading_bot.paper_trader import PaperTradingEngine
from trading_bot.recap import generate_backtest_recap

logger = logging.getLogger("trading_bot.dashboard")
STATIC_DIR = Path(__file__).parent / "static"


class BacktestRunRequest(BaseModel):
    days: int = Field(default=30, ge=3, le=365)
    timeframe: str = Field(default="15m")
    allow_short: bool = False
    ignore_setups: bool = False


class RunnerToggleRequest(BaseModel):
    poll_seconds: int = Field(default=30, ge=5, le=300)


class _BackgroundPaperRunner:
    """Optional in-process paper-trading loop controllable from the GUI."""

    def __init__(
        self,
        config_path: Path,
        setups_path: Path,
        logs_dir: Path,
    ) -> None:
        self.config_path = config_path
        self.setups_path = setups_path
        self.logs_dir = logs_dir
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.poll_seconds: int = 30
        self.last_status: Optional[dict] = None
        self.last_error: Optional[str] = None

    @property
    def running(self) -> bool:
        return (
            self._thread is not None
            and self._thread.is_alive()
            and not self._stop_event.is_set()
        )

    def start(self, poll_seconds: int = 30) -> bool:
        with self._lock:
            if self.running:
                return True
            old_thread = self._thread
            if old_thread is not None and old_thread.is_alive():
                self._stop_event.set()
                old_thread.join(timeout=5.0)
            self.poll_seconds = poll_seconds
            stop_event = threading.Event()
            self._stop_event = stop_event
            self._thread = threading.Thread(
                target=self._loop,
                args=(stop_event,),
                name="paper-runner",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self) -> bool:
        with self._lock:
            if not self.running:
                return False
            self._stop_event.set()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
        return True

    def toggle(self, poll_seconds: int = 30) -> dict:
        thread_to_join: Optional[threading.Thread] = None
        with self._lock:
            if self.running:
                self._stop_event.set()
                thread_to_join = self._thread
            else:
                old_thread = self._thread
                if old_thread is not None and old_thread.is_alive():
                    self._stop_event.set()
                    old_thread.join(timeout=5.0)
                self.poll_seconds = poll_seconds
                stop_event = threading.Event()
                self._stop_event = stop_event
                self._thread = threading.Thread(
                    target=self._loop,
                    args=(stop_event,),
                    name="paper-runner",
                    daemon=True,
                )
                self._thread.start()
        if thread_to_join is not None:
            thread_to_join.join(timeout=2.0)
        return self.info()

    def _loop(self, stop_event: threading.Event) -> None:
        try:
            bot_cfg = BotConfig.from_file(self.config_path)
            init_engine = PaperTradingEngine(
                bot_cfg=bot_cfg,
                setups_path=self.setups_path,
                logs_dir=self.logs_dir,
            )
            init_engine.notifier.notify_startup(
                mode=bot_cfg.mode,
                symbols=bot_cfg.symbols,
                timeframe=bot_cfg.timeframe,
                equity=init_engine.cash,
            )
        except Exception:
            pass

        while not stop_event.is_set():
            try:
                bot_cfg = BotConfig.from_file(self.config_path)
                engine = PaperTradingEngine(
                    bot_cfg=bot_cfg,
                    setups_path=self.setups_path,
                    logs_dir=self.logs_dir,
                )
                self.last_status = engine.step_once()
                self.last_error = None
            except Exception as exc:
                self.last_error = str(exc)
                logger.exception("Erreur dans le runner paper trading: %s", exc)
            stop_event.wait(self.poll_seconds)

    def info(self) -> dict:
        return {
            "running": self.running,
            "poll_seconds": self.poll_seconds,
            "last_status": self.last_status,
            "last_error": self.last_error,
        }


def _read_json_safe(path: Path) -> Optional[Any]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _read_csv_rows(path: Path, limit: int = 200, reverse: bool = True) -> List[dict]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    try:
        with path.open("r", encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        if reverse:
            rows.reverse()
        return rows[:limit]
    except Exception:
        return []


def create_app(
    config_path: str | Path = "config/bot_config.json",
    setups_path: str | Path = "config/daily_setups.json",
    data_dir: str | Path = "data",
    logs_dir: str | Path = "logs",
    autostart_bot: bool = False,
    poll_seconds: int = 30,
) -> FastAPI:
    cfg_path = Path(config_path)
    stp_path = Path(setups_path)
    dat_dir = Path(data_dir)
    log_dir = Path(logs_dir)

    app = FastAPI(title="Crypto Trading Bot Dashboard", version="0.1.0")

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    runner = _BackgroundPaperRunner(cfg_path, stp_path, log_dir)
    if autostart_bot:
        runner.start(poll_seconds=poll_seconds)
    ticker_cache: Dict[str, Any] = {"ts": 0.0, "data": {}}
    htf_cache: Dict[str, Any] = {"ts": 0.0, "data": {}}
    spark_cache: Dict[str, Any] = {"ts": 0.0, "key": None, "data": {}}
    backtest_lock = threading.Lock()

    def _get_tickers_cached(symbols: List[str], ttl: float = 5.0) -> dict:
        now = time.time()
        if now - ticker_cache["ts"] < ttl and ticker_cache["data"]:
            return ticker_cache["data"]
        try:
            data = fetch_24h_tickers(symbols)
            ticker_cache["ts"] = now
            ticker_cache["data"] = data
            return data
        except Exception as exc:
            logger.warning("Tickers live indisponibles: %s", exc)
            return ticker_cache["data"] or {}

    def _get_htf_status_cached(bot_cfg: BotConfig, ttl: float = 60.0) -> dict:
        htf_tf = bot_cfg.strategy.htf_timeframe
        if not htf_tf:
            return {}
        now = time.time()
        if now - htf_cache["ts"] < ttl and htf_cache["data"]:
            return htf_cache["data"]

        out: Dict[str, dict] = {}
        for sym in bot_cfg.symbols:
            try:
                df_htf = fetch_recent_closed_klines(
                    symbol=sym,
                    timeframe=htf_tf,
                    limit=max(bot_cfg.strategy.htf_ema_trend + 60, 260),
                )
                if df_htf.empty or len(df_htf) < bot_cfg.strategy.htf_ema_slow:
                    continue
                ema_fast_s = calc_ema(df_htf["close"], bot_cfg.strategy.htf_ema_fast)
                ema_slow_s = calc_ema(df_htf["close"], bot_cfg.strategy.htf_ema_slow)
                ema_trend_s = calc_ema(df_htf["close"], bot_cfg.strategy.htf_ema_trend)
                adx_s = calc_adx(df_htf, bot_cfg.strategy.adx_period)

                last_close = float(df_htf["close"].iloc[-1])
                last_fast = float(ema_fast_s.iloc[-1])
                last_slow = float(ema_slow_s.iloc[-1])
                last_trend = float(ema_trend_s.iloc[-1])
                last_adx = float(adx_s.iloc[-1]) if not adx_s.isna().iloc[-1] else 0.0

                full_bull = (
                    last_fast > last_slow > last_trend and last_close > last_fast
                    if bot_cfg.strategy.long_require_full_htf_stack
                    else (last_fast > last_slow and last_close > last_slow)
                )
                if full_bull:
                    regime = "BULL"
                elif last_fast < last_slow and last_close < last_slow:
                    regime = "BEAR"
                else:
                    regime = "NEUTRE"

                long_ready = regime == "BULL" and last_adx >= bot_cfg.strategy.htf_adx_min
                short_ready = regime == "BEAR" and last_adx >= bot_cfg.strategy.short_htf_adx_min

                out[sym] = {
                    "timeframe": htf_tf,
                    "regime": regime,
                    "adx": round(last_adx, 1),
                    "adx_min_long": bot_cfg.strategy.htf_adx_min,
                    "adx_min_short": bot_cfg.strategy.short_htf_adx_min,
                    "long_ready": long_ready,
                    "short_ready": short_ready,
                    "ema_fast": round(last_fast, 6),
                    "ema_slow": round(last_slow, 6),
                    "ema_trend": round(last_trend, 6),
                    "close": round(last_close, 6),
                    "candle_time": df_htf["timestamp"].iloc[-1].isoformat(),
                }
            except Exception as exc:
                logger.warning("Statut HTF %s (%s) indisponible: %s", sym, htf_tf, exc)
                if sym in htf_cache["data"]:
                    out[sym] = htf_cache["data"][sym]

        if out:
            htf_cache["ts"] = now
            htf_cache["data"] = out
        return out or htf_cache["data"]

    @app.get("/", include_in_schema=False)
    def index():
        html_path = STATIC_DIR / "index.html"
        if not html_path.exists():
            raise HTTPException(status_code=404, detail="Dashboard UI introuvable.")
        return FileResponse(html_path)

    @app.get("/healthz")
    def healthz():
        return {
            "status": "ok",
            "runner_running": runner.running,
            "server_time": datetime.now(timezone.utc).isoformat(),
        }

    @app.get("/api/overview")
    def get_overview():
        bot_cfg = BotConfig.from_file(cfg_path)
        daily_setups = DailySetups.from_file(stp_path) if stp_path.exists() else DailySetups()
        tickers = _get_tickers_cached(bot_cfg.symbols)
        htf_status = _get_htf_status_cached(bot_cfg)

        state = _read_json_safe(log_dir / "paper_state.json") or {}
        cash = float(state.get("cash", bot_cfg.initial_capital))
        raw_positions = state.get("positions", {})

        positions_view = []
        unrealized_total = 0.0
        equity = cash

        for sym, pos in raw_positions.items():
            entry_price = float(pos["entry_price"])
            qty = float(pos["quantity"])
            side = pos["side"]
            mark_price = float(tickers.get(sym, {}).get("price", entry_price))
            notional = entry_price * qty
            if side == "LONG":
                unrealized = (mark_price - entry_price) * qty
                equity += qty * mark_price
            else:
                unrealized = (entry_price - mark_price) * qty
                equity += notional + unrealized
            unrealized_total += unrealized
            pnl_pct = (unrealized / notional * 100.0) if notional > 0 else 0.0
            positions_view.append(
                {
                    **pos,
                    "mark_price": round(mark_price, 6),
                    "notional": round(notional, 2),
                    "unrealized_pnl": round(unrealized, 2),
                    "unrealized_pnl_pct": round(pnl_pct, 2),
                }
            )

        paper_trades = _read_csv_rows(log_dir / "paper_trades.csv", limit=100, reverse=True)
        realized_total = sum(float(t.get("net_pnl", 0.0)) for t in paper_trades)
        wins = sum(1 for t in paper_trades if float(t.get("net_pnl", 0.0)) > 0.0)

        return {
            "server_time": datetime.now(timezone.utc).isoformat(),
            "mode": bot_cfg.mode,
            "exchange": bot_cfg.exchange,
            "config": bot_cfg.model_dump(),
            "daily_setups": daily_setups.model_dump(),
            "tickers": tickers,
            "htf_status": htf_status,
            "account": {
                "initial_capital": bot_cfg.initial_capital,
                "cash": round(cash, 2),
                "equity": round(equity, 2),
                "total_return_pct": round(((equity - bot_cfg.initial_capital) / bot_cfg.initial_capital) * 100.0, 2),
                "unrealized_pnl": round(unrealized_total, 2),
                "realized_pnl_today": round(float(state.get("realized_pnl_today", 0.0)), 2),
                "realized_pnl_total": round(realized_total, 2),
                "trades_opened_today": int(state.get("trades_opened_today", 0)),
                "closed_trades_count": len(paper_trades),
                "win_rate_pct": round((wins / len(paper_trades) * 100.0), 1) if paper_trades else 0.0,
                "state_updated_at": state.get("updated_at"),
                "positions": positions_view,
            },
            "paper_trades": paper_trades,
            "bot_runner": runner.info(),
            "telegram_configured": TelegramNotifier.from_env().enabled,
        }

    @app.get("/api/sparklines")
    def get_sparklines(
        timeframe: str = Query(default="1h"),
        points: int = Query(default=24, ge=5, le=200),
    ):
        """Lightweight close-price series for every configured symbol (ticker cards)."""
        if timeframe not in TIMEFRAME_MS:
            raise HTTPException(status_code=400, detail=f"Timeframe invalide: {timeframe}")
        bot_cfg = BotConfig.from_file(cfg_path)
        cache_key = (timeframe, points, tuple(bot_cfg.symbols))
        now = time.time()
        if spark_cache["key"] == cache_key and now - spark_cache["ts"] < 120.0 and spark_cache["data"]:
            return {"timeframe": timeframe, "series": spark_cache["data"]}

        def _one(sym: str) -> tuple[str, List[float]]:
            try:
                df = fetch_live_klines(symbol=sym, timeframe=timeframe, limit=points)
                return sym, [round(float(c), 8) for c in df["close"].tolist()]
            except Exception as exc:
                logger.warning("Sparkline %s indisponible: %s", sym, exc)
                return sym, list(spark_cache["data"].get(sym, []))

        with ThreadPoolExecutor(max_workers=min(8, max(1, len(bot_cfg.symbols)))) as pool:
            series = dict(pool.map(_one, bot_cfg.symbols))

        if any(series.values()):
            spark_cache.update({"ts": now, "key": cache_key, "data": series})
        return {"timeframe": timeframe, "series": series}

    @app.get("/api/candles/{symbol}")
    def get_candles(
        symbol: str,
        timeframe: str = Query(default="15m"),
        limit: int = Query(default=220, ge=50, le=500),
    ):
        if timeframe not in TIMEFRAME_MS:
            raise HTTPException(status_code=400, detail=f"Timeframe invalide: {timeframe}")
        bot_cfg = BotConfig.from_file(cfg_path)
        sym = symbol.upper()
        try:
            df = fetch_live_klines(symbol=sym, timeframe=timeframe, limit=max(limit, bot_cfg.strategy.ema_trend + 40))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Impossible de récupérer les bougies Binance: {exc}")

        if df.empty:
            return {"symbol": sym, "timeframe": timeframe, "candles": [], "indicators": {}}

        enriched = add_indicators(df, bot_cfg.strategy).tail(limit).reset_index(drop=True)
        candles = []
        ema_fast = []
        ema_slow = []
        ema_trend = []

        for _, row in enriched.iterrows():
            ts_sec = int(row["timestamp"].timestamp())
            candles.append(
                {
                    "time": ts_sec,
                    "open": float(row["open"]),
                    "high": float(row["high"]),
                    "low": float(row["low"]),
                    "close": float(row["close"]),
                    "volume": float(row["volume"]),
                }
            )
            if not row.isna()["ema_fast"]:
                ema_fast.append({"time": ts_sec, "value": round(float(row["ema_fast"]), 6)})
            if not row.isna()["ema_slow"]:
                ema_slow.append({"time": ts_sec, "value": round(float(row["ema_slow"]), 6)})
            if not row.isna()["ema_trend"]:
                ema_trend.append({"time": ts_sec, "value": round(float(row["ema_trend"]), 6)})

        now_utc = datetime.now(timezone.utc)
        closed_mask = enriched["close_time"] <= now_utc
        closed_indices = enriched.index[closed_mask].tolist()
        closed_idx = closed_indices[-1] if closed_indices else max(0, len(enriched) - 2)
        prev_idx = max(0, closed_idx - 1)

        live_row = enriched.iloc[-1]
        closed_row = enriched.iloc[closed_idx]
        prev_row = enriched.iloc[prev_idx]

        def _val(row, col: str, digits: int = 2) -> Optional[float]:
            if col not in row.index or row.isna()[col]:
                return None
            return round(float(row[col]), digits)

        don_hi = _val(closed_row, "donchian_high", 6)
        closed_close = float(closed_row["close"])
        closed_open = float(closed_row["open"])
        live_close = float(live_row["close"])
        don_dist_pct = round(((don_hi - closed_close) / closed_close) * 100.0, 2) if don_hi else None
        live_don_dist_pct = round(((don_hi - live_close) / live_close) * 100.0, 2) if don_hi else None

        htf_map = _get_htf_status_cached(bot_cfg)
        htf_info = htf_map.get(sym)
        scfg = bot_cfg.strategy

        closed_rsi = _val(closed_row, "rsi", 1)
        prev_rsi = _val(prev_row, "rsi", 1)
        closed_adx = _val(closed_row, "adx", 1)
        closed_vol_ratio = _val(closed_row, "volume_ratio", 2)
        closed_ema_fast = _val(closed_row, "ema_fast", 6)
        closed_ema_slow = _val(closed_row, "ema_slow", 6)
        closed_ema_trend = _val(closed_row, "ema_trend", 6)

        long_checks = [
            {
                "label": f"4h BULL + ADX ≥ {scfg.htf_adx_min:.0f}",
                "value": f"{htf_info['regime']} (ADX {htf_info['adx']})" if htf_info else "—",
                "passed": bool(htf_info and htf_info.get("long_ready")),
            },
            {
                "label": "Tendance 1h (>EMA200 & EMA20>50)",
                "value": "Alignée" if (closed_ema_trend and closed_ema_fast and closed_ema_slow and closed_close > closed_ema_trend and closed_ema_fast > closed_ema_slow) else "Non alignée",
                "passed": bool(closed_ema_trend and closed_ema_fast and closed_ema_slow and closed_close > closed_ema_trend and closed_ema_fast > closed_ema_slow),
            },
            {
                "label": f"ADX {timeframe} ≥ {scfg.adx_min:.0f}",
                "value": f"{closed_adx}" if closed_adx is not None else "—",
                "passed": bool(closed_adx is not None and closed_adx >= scfg.adx_min),
            },
            {
                "label": f"Volume ≥ {scfg.volume_min_ratio:.1f}×",
                "value": f"{closed_vol_ratio:.2f}×" if closed_vol_ratio is not None else "—",
                "passed": bool(closed_vol_ratio is not None and closed_vol_ratio >= scfg.volume_min_ratio),
            },
            {
                "label": f"Cassure Donchian {scfg.donchian_period}h",
                "value": f"{don_hi} ({don_dist_pct:+.2f}%)" if (don_hi and don_dist_pct is not None) else "—",
                "passed": bool(don_hi is not None and closed_close > don_hi),
            },
            {
                "label": "Bougie verte",
                "value": "Verte" if closed_close > closed_open else "Rouge",
                "passed": closed_close > closed_open,
            },
        ]

        short_checks = [
            {
                "label": f"4h BEAR + ADX ≥ {scfg.short_htf_adx_min:.0f}",
                "value": f"{htf_info['regime']} (ADX {htf_info['adx']})" if htf_info else "—",
                "passed": bool(htf_info and htf_info.get("short_ready")),
            },
            {
                "label": "Prix < EMA 200 (1h)",
                "value": "Sous EMA200" if (closed_ema_trend and closed_close < closed_ema_trend) else "Au-dessus",
                "passed": bool(closed_ema_trend and closed_close < closed_ema_trend),
            },
            {
                "label": f"Rebond RSI(n-1) ≥ {scfg.short_relief_rsi_min:.0f}",
                "value": f"{prev_rsi}" if prev_rsi is not None else "—",
                "passed": bool(prev_rsi is not None and prev_rsi >= scfg.short_relief_rsi_min),
            },
            {
                "label": "Retournement (RSI↓ + rouge)",
                "value": f"{prev_rsi}→{closed_rsi}" if (prev_rsi is not None and closed_rsi is not None) else "—",
                "passed": bool(prev_rsi is not None and closed_rsi is not None and closed_rsi < prev_rsi and closed_close < closed_open),
            },
        ]

        latest_stats = {
            "close": round(live_close, 6),
            "closed_close": round(closed_close, 6),
            "closed_time": closed_row["timestamp"].isoformat(),
            "rsi": closed_rsi,
            "prev_rsi": prev_rsi,
            "live_rsi": _val(live_row, "rsi", 1),
            "adx": closed_adx,
            "atr": _val(closed_row, "atr", 6),
            "volume": round(float(closed_row["volume"]), 2),
            "volume_sma": _val(closed_row, "volume_sma", 2),
            "volume_ratio": closed_vol_ratio,
            "live_volume_ratio": _val(live_row, "volume_ratio", 2),
            "donchian_high": don_hi,
            "donchian_period": scfg.donchian_period,
            "donchian_dist_pct": don_dist_pct,
            "live_donchian_dist_pct": live_don_dist_pct,
        }

        return {
            "symbol": sym,
            "timeframe": timeframe,
            "candles": candles,
            "ema_fast": ema_fast,
            "ema_slow": ema_slow,
            "ema_trend": ema_trend,
            "latest_stats": latest_stats,
            "signal_radar": {
                "strategy_mode": scfg.mode,
                "allow_short": bot_cfg.allow_short,
                "closed_time": closed_row["timestamp"].isoformat(),
                "long_score": sum(1 for c in long_checks if c["passed"]),
                "long_total": len(long_checks),
                "long_checks": long_checks,
                "short_score": sum(1 for c in short_checks if c["passed"]),
                "short_total": len(short_checks),
                "short_checks": short_checks,
            },
        }

    @app.get("/api/backtests")
    def get_backtests():
        return {
            "latest_summary": _read_json_safe(log_dir / "backtest_summary.json"),
            "latest_equity": _read_json_safe(log_dir / "backtest_equity.json"),
            "latest_trades": _read_csv_rows(log_dir / "backtest_trades.csv", limit=500, reverse=True),
            "history": _read_json_safe(log_dir / "backtest_history.json") or [],
        }

    @app.post("/api/backtests/run")
    def trigger_backtest(req: BacktestRunRequest):
        if req.timeframe not in TIMEFRAME_MS:
            raise HTTPException(status_code=400, detail=f"Timeframe invalide: {req.timeframe}")
        if not backtest_lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="Un backtest est déjà en cours.")
        try:
            bot_cfg = BotConfig.from_file(cfg_path)
            bot_cfg.timeframe = req.timeframe
            bot_cfg.allow_short = req.allow_short
            daily_setups = (
                DailySetups.from_file(stp_path)
                if (not req.ignore_setups and stp_path.exists())
                else None
            )
            results: List[BacktestResult] = []
            htf_tf = bot_cfg.strategy.htf_timeframe
            for sym in bot_cfg.symbols:
                df = load_or_download_klines(
                    symbol=sym,
                    timeframe=bot_cfg.timeframe,
                    days=req.days,
                    data_dir=dat_dir,
                    force_refresh=False,
                )
                htf_df = None
                if htf_tf and htf_tf != bot_cfg.timeframe:
                    htf_df = load_or_download_klines(
                        symbol=sym,
                        timeframe=htf_tf,
                        days=req.days,
                        data_dir=dat_dir,
                        force_refresh=False,
                    )
                results.append(
                    run_backtest(df=df, symbol=sym, bot_cfg=bot_cfg, daily_setups=daily_setups, htf_df=htf_df)
                )
            generate_backtest_recap(results, days=req.days, logs_dir=log_dir)
            return get_backtests()
        finally:
            backtest_lock.release()

    @app.post("/api/paper/step")
    def paper_step():
        bot_cfg = BotConfig.from_file(cfg_path)
        engine = PaperTradingEngine(bot_cfg=bot_cfg, setups_path=stp_path, logs_dir=log_dir)
        return engine.step_once()

    @app.post("/api/paper/toggle-runner")
    def toggle_runner(req: RunnerToggleRequest):
        return runner.toggle(poll_seconds=req.poll_seconds)

    @app.post("/api/setups/toggle-trading")
    def toggle_trading():
        setups = DailySetups.from_file(stp_path) if stp_path.exists() else DailySetups()
        setups.trading_enabled = not setups.trading_enabled
        setups.updated_at = datetime.now(timezone.utc).isoformat()
        setups.updated_by = "dashboard"
        stp_path.parent.mkdir(parents=True, exist_ok=True)
        stp_path.write_text(json.dumps(setups.model_dump(), indent=2), encoding="utf-8")
        return setups.model_dump()

    @app.post("/api/notifications/test")
    def test_telegram_notification():
        bot_cfg = BotConfig.from_file(cfg_path)
        notifier = TelegramNotifier.from_env()
        if not notifier.enabled:
            raise HTTPException(
                status_code=400,
                detail="Telegram non configuré (définir TELEGRAM_BOT_TOKEN et TELEGRAM_CHAT_ID).",
            )
        ok, detail = notifier.send_test(mode=bot_cfg.mode)
        if not ok:
            raise HTTPException(status_code=502, detail=f"Échec Telegram: {detail}")
        return {"ok": True, "detail": detail}

    return app

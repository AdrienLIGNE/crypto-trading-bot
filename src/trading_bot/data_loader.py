from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import pandas as pd
import requests

BINANCE_ENDPOINTS = (
    "https://data-api.binance.vision",
    "https://api.binance.com",
)

TIMEFRAME_MS = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}


def timeframe_to_ms(timeframe: str) -> int:
    if timeframe not in TIMEFRAME_MS:
        raise ValueError(f"Unsupported timeframe '{timeframe}'. Choose from {sorted(TIMEFRAME_MS)}")
    return TIMEFRAME_MS[timeframe]


def _request_klines(
    symbol: str,
    interval: str,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
    limit: int = 1000,
    timeout: int = 15,
) -> list:
    params: dict[str, str | int] = {
        "symbol": symbol.upper(),
        "interval": interval,
        "limit": limit,
    }
    if start_ms is not None:
        params["startTime"] = start_ms
    if end_ms is not None:
        params["endTime"] = end_ms

    last_error: Optional[Exception] = None
    for base_url in BINANCE_ENDPOINTS:
        url = f"{base_url}/api/v3/klines"
        try:
            resp = requests.get(url, params=params, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as exc:
            last_error = exc
            continue
    raise RuntimeError(f"Failed to fetch klines for {symbol} ({interval}): {last_error}")


def _raw_klines_to_df(raw: list) -> pd.DataFrame:
    if not raw:
        return pd.DataFrame(
            columns=["timestamp", "open", "high", "low", "close", "volume", "close_time"]
        )
    df = pd.DataFrame(
        raw,
        columns=[
            "open_time",
            "open",
            "high",
            "low",
            "close",
            "volume",
            "close_time",
            "quote_asset_volume",
            "number_of_trades",
            "taker_buy_base_vol",
            "taker_buy_quote_vol",
            "ignore",
        ],
    )
    out = pd.DataFrame()
    out["timestamp"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    out["close_time"] = pd.to_datetime(df["close_time"], unit="ms", utc=True)
    for col in ("open", "high", "low", "close", "volume"):
        out[col] = df[col].astype(float)
    out = out.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
    return out


def fetch_historical_klines(
    symbol: str,
    timeframe: str = "15m",
    days: int = 30,
    end_time: Optional[datetime] = None,
    pause_seconds: float = 0.08,
) -> pd.DataFrame:
    """Download historical OHLCV candles from Binance public API with pagination."""
    interval_ms = timeframe_to_ms(timeframe)
    end_dt = end_time or datetime.now(timezone.utc)
    if end_dt.tzinfo is None:
        end_dt = end_dt.replace(tzinfo=timezone.utc)
    start_dt = end_dt - timedelta(days=days)

    cursor_ms = int(start_dt.timestamp() * 1000)
    end_ms = int(end_dt.timestamp() * 1000)

    all_rows: list = []
    while cursor_ms < end_ms:
        batch = _request_klines(
            symbol=symbol,
            interval=timeframe,
            start_ms=cursor_ms,
            end_ms=end_ms,
            limit=1000,
        )
        if not batch:
            break
        all_rows.extend(batch)
        last_open_ms = int(batch[-1][0])
        next_cursor = last_open_ms + interval_ms
        if next_cursor <= cursor_ms:
            break
        cursor_ms = next_cursor
        if len(batch) < 1000:
            break
        time.sleep(pause_seconds)

    df = _raw_klines_to_df(all_rows)
    if not df.empty:
        # Exclude currently forming candle to avoid incomplete-bar bias.
        now_utc = datetime.now(timezone.utc)
        df = df[df["close_time"] <= now_utc].reset_index(drop=True)
    return df


def fetch_recent_closed_klines(
    symbol: str,
    timeframe: str = "15m",
    limit: int = 300,
) -> pd.DataFrame:
    """Fetch the most recent closed candles for live paper trading."""
    raw = _request_klines(symbol=symbol, interval=timeframe, limit=min(limit + 2, 1000))
    df = _raw_klines_to_df(raw)
    if df.empty:
        return df
    now_utc = datetime.now(timezone.utc)
    df = df[df["close_time"] <= now_utc].tail(limit).reset_index(drop=True)
    return df


def fetch_live_klines(
    symbol: str,
    timeframe: str = "15m",
    limit: int = 250,
) -> pd.DataFrame:
    """Fetch recent candles INCLUDING the currently forming candle for live charting."""
    raw = _request_klines(symbol=symbol, interval=timeframe, limit=min(limit, 1000))
    return _raw_klines_to_df(raw).tail(limit).reset_index(drop=True)


def fetch_24h_tickers(symbols: list[str], timeout: int = 10) -> dict[str, dict]:
    """Fetch 24h price & volume stats from Binance public API for a list of symbols."""
    if not symbols:
        return {}
    clean = [s.upper() for s in symbols]
    symbols_param = "[" + ",".join(f'"{s}"' for s in clean) + "]"
    last_error: Optional[Exception] = None
    for base_url in BINANCE_ENDPOINTS:
        url = f"{base_url}/api/v3/ticker/24hr"
        try:
            resp = requests.get(url, params={"symbols": symbols_param}, timeout=timeout)
            resp.raise_for_status()
            rows = resp.json()
            out: dict[str, dict] = {}
            for item in rows:
                sym = item["symbol"]
                out[sym] = {
                    "symbol": sym,
                    "price": float(item["lastPrice"]),
                    "change_pct_24h": float(item["priceChangePercent"]),
                    "high_24h": float(item["highPrice"]),
                    "low_24h": float(item["lowPrice"]),
                    "quote_volume_24h": float(item["quoteVolume"]),
                }
            return out
        except requests.RequestException as exc:
            last_error = exc
            continue
    raise RuntimeError(f"Failed to fetch 24h tickers: {last_error}")


def cache_path(data_dir: str | Path, symbol: str, timeframe: str, days: int) -> Path:
    return Path(data_dir) / f"{symbol.upper()}_{timeframe}_{days}d.csv"


def load_or_download_klines(
    symbol: str,
    timeframe: str = "15m",
    days: int = 30,
    data_dir: str | Path = "data",
    force_refresh: bool = False,
) -> pd.DataFrame:
    """Load cached CSV if available and fresh, otherwise download from Binance and save."""
    path = cache_path(data_dir, symbol, timeframe, days)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not force_refresh:
        df = pd.read_csv(path, parse_dates=["timestamp", "close_time"])
        if df["timestamp"].dt.tz is None:
            df["timestamp"] = df["timestamp"].dt.tz_localize("UTC")
        if df["close_time"].dt.tz is None:
            df["close_time"] = df["close_time"].dt.tz_localize("UTC")
        return df

    df = fetch_historical_klines(symbol=symbol, timeframe=timeframe, days=days)
    df.to_csv(path, index=False)
    return df

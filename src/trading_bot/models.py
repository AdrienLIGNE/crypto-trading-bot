from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

Side = Literal["LONG", "SHORT"]
Bias = Literal["long_only", "short_only", "both", "flat"]
StrategyMode = Literal["asymmetric", "donchian_breakout", "ema_pullback"]


class StrategyConfig(BaseModel):
    mode: StrategyMode = "asymmetric"
    donchian_period: int = Field(default=80, ge=5)
    htf_timeframe: Optional[str] = "4h"
    htf_ema_fast: int = Field(default=20, ge=2)
    htf_ema_slow: int = Field(default=50, ge=3)
    htf_ema_trend: int = Field(default=200, ge=10)
    long_require_full_htf_stack: bool = True
    htf_adx_min: float = Field(default=20.0, ge=0.0)
    short_htf_adx_min: float = Field(default=25.0, ge=0.0)
    short_relief_rsi_min: float = Field(default=58.0, ge=40.0, le=90.0)
    ema_fast: int = Field(default=20, ge=2)
    ema_slow: int = Field(default=50, ge=3)
    ema_trend: int = Field(default=200, ge=10)
    rsi_period: int = Field(default=14, ge=2)
    rsi_long_min: float = Field(default=42.0, ge=0.0, le=100.0)
    rsi_long_max: float = Field(default=68.0, ge=0.0, le=100.0)
    rsi_short_min: float = Field(default=32.0, ge=0.0, le=100.0)
    rsi_short_max: float = Field(default=58.0, ge=0.0, le=100.0)
    adx_period: int = Field(default=14, ge=2)
    adx_min: float = Field(default=18.0, ge=0.0)
    atr_period: int = Field(default=14, ge=2)
    volume_sma_period: int = Field(default=20, ge=2)
    volume_min_ratio: float = Field(default=1.0, ge=0.0)
    pullback_lookback: int = Field(default=4, ge=1)
    pullback_tolerance_atr: float = Field(default=0.4, ge=0.0)


class RiskConfig(BaseModel):
    risk_per_trade_pct: float = Field(default=1.0, gt=0.0, le=10.0)
    max_position_pct: float = Field(default=40.0, gt=0.0, le=100.0)
    max_open_positions: int = Field(default=3, ge=1)
    atr_sl_multiplier: float = Field(default=3.0, gt=0.0)
    short_atr_sl_multiplier: Optional[float] = Field(default=2.2, gt=0.0)
    min_stop_pct: float = Field(default=0.8, ge=0.0, le=20.0)
    use_take_profit: bool = False
    reward_risk_ratio: float = Field(default=2.5, gt=0.1)
    short_use_take_profit: bool = True
    short_reward_risk_ratio: float = Field(default=2.0, gt=0.1)
    enable_trailing_stop: bool = True
    trailing_trigger_r: float = Field(default=1.2, gt=0.0)
    trailing_atr_multiplier: float = Field(default=5.0, gt=0.2)
    short_trailing_atr_multiplier: Optional[float] = Field(default=2.6, gt=0.2)
    enable_breakeven: bool = False
    breakeven_trigger_r: float = Field(default=1.2, gt=0.0)
    max_daily_loss_pct: float = Field(default=3.0, gt=0.0, le=50.0)
    max_trades_per_day: int = Field(default=8, ge=1)
    cooldown_candles_after_loss: int = Field(default=3, ge=0)


class BotConfig(BaseModel):
    mode: Literal["paper", "live"] = "paper"
    exchange: str = "binance"
    symbols: List[str] = Field(default_factory=lambda: ["BTCUSDT", "ETHUSDT", "SOLUSDT"])
    timeframe: str = "15m"
    initial_capital: float = Field(default=10000.0, gt=0.0)
    fee_rate_bps: float = Field(default=10.0, ge=0.0)
    slippage_bps: float = Field(default=5.0, ge=0.0)
    allow_short: bool = False
    strategy: StrategyConfig = Field(default_factory=StrategyConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)

    @property
    def fee_rate(self) -> float:
        return self.fee_rate_bps / 10_000.0

    @property
    def slippage_rate(self) -> float:
        return self.slippage_bps / 10_000.0

    @classmethod
    def from_file(cls, path: str | Path) -> "BotConfig":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.model_validate(data)


class SymbolSetup(BaseModel):
    enabled: bool = True
    bias: Bias = "long_only"
    risk_multiplier: float = Field(default=1.0, ge=0.0, le=2.0)
    min_price: Optional[float] = None
    max_price: Optional[float] = None
    notes: str = ""


class DailySetups(BaseModel):
    updated_at: str = ""
    updated_by: str = "manual"
    trading_enabled: bool = True
    global_risk_multiplier: float = Field(default=1.0, ge=0.0, le=2.0)
    session_notes: str = ""
    symbols: Dict[str, SymbolSetup] = Field(default_factory=dict)

    @classmethod
    def from_file(cls, path: str | Path) -> "DailySetups":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.model_validate(data)

    def get_symbol_setup(self, symbol: str) -> SymbolSetup:
        return self.symbols.get(symbol, SymbolSetup())

    def allows(self, symbol: str, side: Side, price: float) -> tuple[bool, str]:
        if not self.trading_enabled:
            return False, "trading_disabled_globally"
        setup = self.get_symbol_setup(symbol)
        if not setup.enabled:
            return False, "symbol_disabled_in_daily_setup"
        if setup.bias == "flat":
            return False, "symbol_bias_flat"
        if side == "LONG" and setup.bias == "short_only":
            return False, "bias_short_only"
        if side == "SHORT" and setup.bias == "long_only":
            return False, "bias_long_only"
        if setup.min_price is not None and price < setup.min_price:
            return False, f"price_below_min_zone({setup.min_price})"
        if setup.max_price is not None and price > setup.max_price:
            return False, f"price_above_max_zone({setup.max_price})"
        return True, "ok"

    def effective_risk_multiplier(self, symbol: str) -> float:
        setup = self.get_symbol_setup(symbol)
        return self.global_risk_multiplier * setup.risk_multiplier


@dataclass
class Signal:
    timestamp: datetime
    symbol: str
    side: Side
    reference_price: float
    atr: float
    reason: str
    risk_multiplier: float = 1.0
    setup_notes: str = ""


@dataclass
class Position:
    symbol: str
    side: Side
    entry_time: datetime
    entry_price: float
    quantity: float
    stop_loss: float
    take_profit: Optional[float]
    initial_risk_per_unit: float
    entry_fee: float
    breakeven_moved: bool = False
    trailing_active: bool = False
    best_price: Optional[float] = None
    entry_reason: str = ""
    setup_notes: str = ""

    def __post_init__(self) -> None:
        if self.best_price is None:
            self.best_price = self.entry_price

    @property
    def notional(self) -> float:
        return self.entry_price * self.quantity


@dataclass
class Trade:
    symbol: str
    side: Side
    entry_time: datetime
    exit_time: datetime
    entry_price: float
    exit_price: float
    quantity: float
    gross_pnl: float
    fees: float
    net_pnl: float
    r_multiple: float
    exit_reason: str
    entry_reason: str = ""
    setup_notes: str = ""

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "side": self.side,
            "entry_time": self.entry_time.isoformat(),
            "exit_time": self.exit_time.isoformat(),
            "entry_price": round(self.entry_price, 6),
            "exit_price": round(self.exit_price, 6),
            "quantity": round(self.quantity, 8),
            "gross_pnl": round(self.gross_pnl, 4),
            "fees": round(self.fees, 4),
            "net_pnl": round(self.net_pnl, 4),
            "r_multiple": round(self.r_multiple, 3),
            "exit_reason": self.exit_reason,
            "entry_reason": self.entry_reason,
            "setup_notes": self.setup_notes,
        }


@dataclass
class BacktestResult:
    symbol: str
    timeframe: str
    initial_capital: float
    final_equity: float
    trades: List[Trade] = field(default_factory=list)
    equity_curve: List[tuple[datetime, float]] = field(default_factory=list)
    metrics: Dict[str, float] = field(default_factory=dict)

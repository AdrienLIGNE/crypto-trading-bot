from datetime import datetime, timedelta, timezone

import pytest

from trading_bot.models import Position, RiskConfig
from trading_bot.risk import (
    DailyRiskTracker,
    calculate_position_size,
    calculate_sl_tp,
    update_breakeven_stop,
    update_trailing_stop,
)


def test_calculate_sl_tp_long_and_short():
    cfg = RiskConfig(
        atr_sl_multiplier=2.0,
        short_atr_sl_multiplier=2.0,
        min_stop_pct=0.0,
        use_take_profit=True,
        reward_risk_ratio=2.5,
        short_use_take_profit=False,
    )
    sl, tp, risk = calculate_sl_tp("LONG", entry_price=100.0, atr=2.0, cfg=cfg)
    assert risk == pytest.approx(4.0)
    assert sl == pytest.approx(96.0)
    assert tp == pytest.approx(110.0)

    sl_s, tp_s, risk_s = calculate_sl_tp("SHORT", entry_price=100.0, atr=2.0, cfg=cfg)
    assert risk_s == pytest.approx(4.0)
    assert sl_s == pytest.approx(104.0)
    assert tp_s == pytest.approx(90.0)

    cfg_asym = RiskConfig(
        atr_sl_multiplier=2.0,
        short_atr_sl_multiplier=2.0,
        min_stop_pct=0.0,
        use_take_profit=False,
        short_use_take_profit=True,
        short_reward_risk_ratio=2.0,
    )
    _, tp_l, _ = calculate_sl_tp("LONG", entry_price=100.0, atr=2.0, cfg=cfg_asym)
    _, tp_sh, _ = calculate_sl_tp("SHORT", entry_price=100.0, atr=2.0, cfg=cfg_asym)
    assert tp_l is None
    assert tp_sh == pytest.approx(92.0)


def test_calculate_sl_tp_min_stop_and_trailing_only():
    cfg = RiskConfig(atr_sl_multiplier=1.0, min_stop_pct=1.0, use_take_profit=False)
    sl, tp, risk = calculate_sl_tp("LONG", entry_price=100.0, atr=0.3, cfg=cfg)
    assert risk == pytest.approx(1.0)
    assert sl == pytest.approx(99.0)
    assert tp is None


def test_trailing_stop_activates_and_ratchets():
    cfg = RiskConfig(enable_trailing_stop=True, trailing_trigger_r=1.2, trailing_atr_multiplier=2.0)
    pos = Position(
        symbol="BTCUSDT",
        side="LONG",
        entry_time=datetime(2026, 5, 1, tzinfo=timezone.utc),
        entry_price=100.0,
        quantity=1.0,
        stop_loss=95.0,
        take_profit=None,
        initial_risk_per_unit=5.0,
        entry_fee=0.1,
    )
    # Not yet at +1.2R (106.0)
    assert not update_trailing_stop(pos, candle_high=105.0, candle_low=99.0, current_atr=2.0, cfg=cfg)
    assert pos.trailing_active is False

    # Reaches 108.0 (>= 106.0) -> trailing activates, SL moves to 108 - 2*2 = 104
    assert update_trailing_stop(pos, candle_high=108.0, candle_low=102.0, current_atr=2.0, cfg=cfg)
    assert pos.trailing_active is True
    assert pos.stop_loss == pytest.approx(104.0)

    # Pullback never lowers stop-loss
    assert not update_trailing_stop(pos, candle_high=106.0, candle_low=104.5, current_atr=2.0, cfg=cfg)
    assert pos.stop_loss == pytest.approx(104.0)


def test_position_size_respects_risk_and_max_cap():
    cfg = RiskConfig(risk_per_trade_pct=1.0, max_position_pct=30.0)
    # Equity 10,000 -> risk budget = 100. Stop dist = 5 -> risk qty = 20 (notional 2,000 <= 3,000 cap)
    qty = calculate_position_size(
        equity=10_000.0,
        available_cash=10_000.0,
        entry_price=100.0,
        stop_loss=95.0,
        fee_rate=0.001,
        cfg=cfg,
    )
    assert qty == pytest.approx(20.0)

    # Tight stop dist = 0.5 -> risk qty = 200 (notional 20,000), must be capped at 30% equity = 3,000 -> qty 30
    qty_capped = calculate_position_size(
        equity=10_000.0,
        available_cash=10_000.0,
        entry_price=100.0,
        stop_loss=99.5,
        fee_rate=0.001,
        cfg=cfg,
    )
    assert qty_capped == pytest.approx(30.0)


def test_daily_risk_tracker_limits_and_day_reset():
    cfg = RiskConfig(max_daily_loss_pct=3.0, max_trades_per_day=2, max_open_positions=1)
    tracker = DailyRiskTracker(cfg=cfg)
    day1 = datetime(2026, 5, 1, 10, 0, tzinfo=timezone.utc)

    ok, _ = tracker.can_open_trade(day1, equity=10_000.0, open_positions_count=0)
    assert ok

    tracker.record_trade_opened(day1, 10_000.0)
    tracker.record_trade_closed(day1, 9_650.0, net_pnl=-350.0)  # -3.5% > 3% limit
    ok, reason = tracker.can_open_trade(day1 + timedelta(hours=1), equity=9_650.0, open_positions_count=0)
    assert not ok
    assert reason == "max_daily_loss_reached"

    # Next UTC day resets daily counters
    day2 = day1 + timedelta(days=1)
    ok2, _ = tracker.can_open_trade(day2, equity=9_650.0, open_positions_count=0)
    assert ok2


def test_breakeven_moves_only_after_trigger():
    cfg = RiskConfig(enable_breakeven=True, breakeven_trigger_r=1.0)
    pos = Position(
        symbol="BTCUSDT",
        side="LONG",
        entry_time=datetime(2026, 5, 1, tzinfo=timezone.utc),
        entry_price=100.0,
        quantity=1.0,
        stop_loss=95.0,
        take_profit=110.0,
        initial_risk_per_unit=5.0,
        entry_fee=0.1,
    )
    assert not update_breakeven_stop(pos, candle_high=104.0, candle_low=99.0, fee_rate=0.001, cfg=cfg)
    assert pos.stop_loss == pytest.approx(95.0)

    assert update_breakeven_stop(pos, candle_high=105.5, candle_low=101.0, fee_rate=0.001, cfg=cfg)
    assert pos.breakeven_moved is True
    assert pos.stop_loss > 100.0

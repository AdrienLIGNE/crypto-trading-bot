from trading_bot.models import DailySetups, SymbolSetup


def test_daily_setups_gating_rules():
    setups = DailySetups(
        trading_enabled=True,
        global_risk_multiplier=0.8,
        symbols={
            "BTCUSDT": SymbolSetup(
                enabled=True,
                bias="long_only",
                risk_multiplier=0.5,
                min_price=80_000.0,
                max_price=100_000.0,
            ),
            "SOLUSDT": SymbolSetup(enabled=True, bias="flat"),
        },
    )

    assert setups.allows("BTCUSDT", "LONG", 90_000.0)[0] is True
    assert setups.allows("BTCUSDT", "SHORT", 90_000.0) == (False, "bias_long_only")
    assert setups.allows("BTCUSDT", "LONG", 75_000.0)[0] is False
    assert setups.allows("BTCUSDT", "LONG", 105_000.0)[0] is False
    assert setups.allows("SOLUSDT", "LONG", 150.0) == (False, "symbol_bias_flat")
    assert setups.effective_risk_multiplier("BTCUSDT") == 0.4

    setups.trading_enabled = False
    assert setups.allows("BTCUSDT", "LONG", 90_000.0) == (False, "trading_disabled_globally")

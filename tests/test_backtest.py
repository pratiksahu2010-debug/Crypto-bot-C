from backtest import BacktestConfig, _stop_fill_price
from config import settings

def test_gap_through_stop_fills_at_adverse_open():
    assert _stop_fill_price(99.0,97.0,"LONG")==97.0
    assert _stop_fill_price(101.0,103.0,"SHORT")==103.0

def test_normal_stop_fill_uses_stop_price():
    assert _stop_fill_price(99.0,100.0,"LONG")==99.0
    assert _stop_fill_price(101.0,100.0,"SHORT")==101.0

def test_backtest_defaults_follow_configured_costs_and_time_stop():
    cfg=BacktestConfig()
    assert cfg.fee_rate==settings.taker_fee_rate
    assert cfg.slippage_rate==settings.slippage_rate
    assert cfg.max_holding_candles==settings.time_stop_candles

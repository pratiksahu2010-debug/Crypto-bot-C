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

def test_backtest_does_not_count_right_censored_trade_as_time_stop(monkeypatch):
    import numpy as np
    import pandas as pd
    import backtest
    from datetime import timezone
    from models import EngineResult, TradePlan

    candles=pd.DataFrame({
        "open_time":pd.date_range("2025-01-01",periods=90,freq="5min",tz="UTC"),
        "open":[100.0]*90,"high":[100.5]*90,"low":[99.5]*90,
        "close":[100.0]*90,"volume":[1000.0]*90
    })
    monkeypatch.setattr(backtest,"add_indicators",lambda frame:frame.copy())
    monkeypatch.setattr(backtest,"same_time_slot_rvol",lambda frame,*args:pd.Series(np.nan,index=frame.index))
    def one_signal(symbol,prefix):
        if len(prefix)!=88: return []
        plan=TradePlan(100.0,99.0,102.0,104.0,1.0,2.0,time_stop_candles=8)
        return [EngineResult("C1",symbol,"LONG",prefix.open_time.iloc[-1],"test",7.0,plan,{"atr14":1.0})]
    monkeypatch.setattr(backtest,"evaluate_prepared_symbol",one_signal)
    result=backtest.run_backtest("B-TEST_USDT",candles,BacktestConfig(max_holding_candles=8))
    assert result["trades"]==[]

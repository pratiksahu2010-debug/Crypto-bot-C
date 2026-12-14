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

def _run_one_synthetic_trade(monkeypatch, bars, direction="LONG", time_stop=8):
    import numpy as np
    import pandas as pd
    import backtest
    from models import EngineResult, TradePlan
    n=110
    candles=pd.DataFrame({
        "open_time":pd.date_range("2025-01-01",periods=n,freq="5min",tz="UTC"),
        "open":[100.0]*n,"high":[100.5]*n,"low":[99.5]*n,
        "close":[100.0]*n,"volume":[1000.0]*n
    })
    for offset,values in bars.items():
        for key,value in values.items(): candles.loc[88+offset,key]=value
    monkeypatch.setattr(backtest,"add_indicators",lambda frame:frame.copy())
    monkeypatch.setattr(backtest,"same_time_slot_rvol",lambda frame,*args:pd.Series(np.nan,index=frame.index))
    def one_signal(symbol,prefix):
        if len(prefix)!=88: return []
        plan=TradePlan(100.0,99.0,102.0,104.0,1.0,2.0,time_stop_candles=time_stop)
        return [EngineResult("C1",symbol,direction,prefix.open_time.iloc[-1],"test",7.0,plan,{"atr14":1.0})]
    monkeypatch.setattr(backtest,"evaluate_prepared_symbol",one_signal)
    return backtest.run_backtest("B-TEST_USDT",candles,BacktestConfig(max_holding_candles=time_stop))


def test_backtest_t1_partial_then_t2_exit(monkeypatch):
    result=_run_one_synthetic_trade(monkeypatch,{
        0:{"open":100.0,"high":102.2,"low":100.2,"close":101.5},
        1:{"open":101.5,"high":104.2,"low":100.2,"close":103.5},
    })
    assert result["trade_count"]==1
    trade=result["trades"][0]
    assert trade["outcome"]=="T2"
    assert trade["t1_hit"] is True
    assert trade["net_return"]>0


def test_backtest_t1_then_breakeven_stop_is_conservative(monkeypatch):
    result=_run_one_synthetic_trade(monkeypatch,{
        0:{"open":100.0,"high":102.2,"low":99.8,"close":101.5},
    })
    assert result["trade_count"]==1
    assert result["trades"][0]["outcome"]=="T1_BE"


def test_backtest_time_stop_closes_after_full_configured_window(monkeypatch):
    result=_run_one_synthetic_trade(monkeypatch,{
        i:{"open":100.0,"high":101.0,"low":99.5,"close":100.2}
        for i in range(8)
    })
    assert result["trade_count"]==1
    assert result["trades"][0]["outcome"]=="TIME"
    assert result["trades"][0]["duration_candles"]==8


def test_backtest_short_direction_t2_exit(monkeypatch):
    import numpy as np
    import pandas as pd
    import backtest
    from models import EngineResult, TradePlan
    candles=pd.DataFrame({
        "open_time":pd.date_range("2025-01-01",periods=110,freq="5min",tz="UTC"),
        "open":[100.0]*110,"high":[100.5]*110,"low":[99.5]*110,
        "close":[100.0]*110,"volume":[1000.0]*110
    })
    candles.loc[88,["open","high","low","close"]]=[100.0,99.8,95.5,98.0]
    candles.loc[89,["open","high","low","close"]]=[98.0,99.8,95.5,96.0]
    monkeypatch.setattr(backtest,"add_indicators",lambda frame:frame.copy())
    monkeypatch.setattr(backtest,"same_time_slot_rvol",lambda frame,*args:pd.Series(np.nan,index=frame.index))
    def one_signal(symbol,prefix):
        if len(prefix)!=88:return []
        plan=TradePlan(100.0,101.0,98.0,96.0,1.0,2.0,time_stop_candles=8)
        return [EngineResult("C1",symbol,"SHORT",prefix.open_time.iloc[-1],"test",7.0,plan,{"atr14":1.0})]
    monkeypatch.setattr(backtest,"evaluate_prepared_symbol",one_signal)
    result=backtest.run_backtest("B-TEST_USDT",candles)
    assert result["trade_count"]==1
    assert result["trades"][0]["outcome"]=="T2"

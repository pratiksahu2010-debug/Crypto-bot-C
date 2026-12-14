import pandas as pd
from engines import evaluate_symbol

def frame(n=180):
    rows=[]
    price=100.0
    for i in range(n):
        op=price
        cl=price+(0.2 if i%3 else -0.1)
        rows.append({"open_time":pd.Timestamp("2025-01-01",tz="UTC")+pd.Timedelta(minutes=5*i),
                     "open":op,"high":max(op,cl)+0.5,"low":min(op,cl)-0.5,
                     "close":cl,"volume":1000.0+(i%7)*10})
        price=cl
    return pd.DataFrame(rows)

def test_engine_returns_only_valid_plans():
    results=evaluate_symbol("B-BTC_USDT",frame())
    assert isinstance(results,list)
    assert all(x.engine in {"C1","C2","C3","C4"} for x in results)
    assert all(x.plan is not None for x in results)

def test_insufficient_history_blocks_evaluation():
    assert evaluate_symbol("B-BTC_USDT",frame(50))==[]

def synthetic_c4(direction="SHORT", structure_shift=True):
    import numpy as np
    n=100
    data={"open_time":pd.date_range("2025-01-01",periods=n,freq="5min",tz="UTC"),
          "open":[100.0]*n,"high":[100.5]*n,"low":[99.5]*n,"close":[100.0]*n,
          "volume":[1000.0]*n,"atr14":[4.0]*n,"rsi14":[50.0]*n,
          "ema9":[101.0]*n,"ema21":[100.0]*n,"ema50":[99.0]*n,"vwap_utc":[101.0]*n,
          "adx14":[20.0]*n,"plus_di":[20.0]*n,"minus_di":[15.0]*n,
          "pivot_high":[False]*n,"pivot_low":[False]*n,
          "pivot_high_price":[float("nan")]*n,"pivot_low_price":[float("nan")]*n,
          "rsi_pivot_high":[False]*n,"rsi_pivot_low":[False]*n,
          "rsi_pivot_high_value":[float("nan")]*n,"rsi_pivot_low_value":[float("nan")]*n}
    if direction=="SHORT":
        data["high"][70]=101.0; data["high"][80]=101.3
        for k in range(71,80): data["low"][k]=98.5
        data["low"][90]=75.0
        data["pivot_high"][73]=data["pivot_high"][83]=True
        data["pivot_high_price"][73]=101.0; data["pivot_high_price"][83]=101.3
        data["rsi_pivot_high"][73]=data["rsi_pivot_high"][83]=True
        data["rsi_pivot_high_value"][73]=70.0; data["rsi_pivot_high_value"][83]=65.0
        data["open"][99]=98.0; data["high"][99]=99.0; data["low"][99]=96.0
        data["close"][99]=97.0 if structure_shift else 99.0
    else:
        data["low"][70]=99.0; data["low"][80]=98.7
        for k in range(71,80): data["high"][k]=101.5
        data["high"][90]=125.0
        data["pivot_low"][73]=data["pivot_low"][83]=True
        data["pivot_low_price"][73]=99.0; data["pivot_low_price"][83]=98.7
        data["rsi_pivot_low"][73]=data["rsi_pivot_low"][83]=True
        data["rsi_pivot_low_value"][73]=30.0; data["rsi_pivot_low_value"][83]=35.0
        data["open"][99]=103.0; data["high"][99]=104.0; data["low"][99]=102.0
        data["close"][99]=103.0 if structure_shift else 100.0
    return pd.DataFrame(data)

def test_c4_requires_structure_shift(monkeypatch):
    import engines
    import numpy as np
    monkeypatch.setattr(engines,"add_indicators",lambda frame:frame.copy())
    monkeypatch.setattr(engines,"same_time_slot_rvol",lambda frame:pd.Series(np.nan,index=frame.index))
    results=engines.evaluate_symbol("B-TEST_USDT",synthetic_c4("SHORT",False))
    assert not any(r.engine=="C4" for r in results)

def test_c4_confirmed_divergence_and_structure_shift_both_directions(monkeypatch):
    import engines
    import numpy as np
    monkeypatch.setattr(engines,"add_indicators",lambda frame:frame.copy())
    monkeypatch.setattr(engines,"same_time_slot_rvol",lambda frame:pd.Series(np.nan,index=frame.index))
    short=engines.evaluate_symbol("B-TEST_USDT",synthetic_c4("SHORT",True))
    long=engines.evaluate_symbol("B-TEST_USDT",synthetic_c4("LONG",True))
    assert any(r.engine=="C4" and r.direction=="SHORT" for r in short)
    assert any(r.engine=="C4" and r.direction=="LONG" for r in long)

def test_prepared_prefix_matches_recomputed_prefix_without_lookahead():
    from indicators import add_indicators, same_time_slot_rvol
    from engines import evaluate_prepared_symbol
    data=frame(130)
    prepared=add_indicators(data)
    prepared["rvol"]=same_time_slot_rvol(prepared)
    for end in range(80,len(data)+1):
        expected=evaluate_symbol("B-BTC_USDT",data.iloc[:end])
        actual=evaluate_prepared_symbol("B-BTC_USDT",prepared.iloc[:end])
        key=lambda items: [(x.engine,x.direction,x.candle_time,
                            x.plan.entry if x.plan else None,
                            x.plan.stop_loss if x.plan else None,
                            x.plan.target_1 if x.plan else None) for x in items]
        assert key(actual)==key(expected)

def test_score_components_are_explainable_and_threshold_is_applied(monkeypatch):
    import engines
    import numpy as np
    from config import settings
    monkeypatch.setattr(engines,"add_indicators",lambda frame:frame.copy())
    monkeypatch.setattr(engines,"same_time_slot_rvol",lambda frame:pd.Series(np.nan,index=frame.index))
    monkeypatch.setattr(settings,"alert_score_threshold",9.0)
    assert not any(r.engine=="C4" for r in engines.evaluate_symbol("B-TEST_USDT",synthetic_c4("SHORT",True)))
    monkeypatch.setattr(settings,"alert_score_threshold",8.0)
    results=engines.evaluate_symbol("B-TEST_USDT",synthetic_c4("SHORT",True))
    signal=next(r for r in results if r.engine=="C4")
    assert signal.score==8.0
    assert signal.diagnostics["score_components"]=={
        "mandatory_divergence_structure_shift":7.0,
        "vwap_or_ema9_confirmation":1.0
    }
    assert signal.diagnostics["score_threshold"]==8.0

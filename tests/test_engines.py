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
        data["close"][98]=102.0
        data["close"][99]=97.0 if structure_shift else 99.0
    else:
        data["low"][70]=99.0; data["low"][80]=98.7
        for k in range(71,80): data["high"][k]=101.5
        data["high"][90]=125.0
        data["pivot_low"][73]=data["pivot_low"][83]=True
        data["pivot_low_price"][73]=99.0; data["pivot_low_price"][83]=98.7
        data["rsi_pivot_low"][73]=data["rsi_pivot_low"][83]=True
        data["rsi_pivot_low_value"][73]=30.0; data["rsi_pivot_low_value"][83]=35.0
        data["high"][81]=150.0  # post-pivot confirmation candle must not define intervening structure
        data["open"][99]=103.0; data["high"][99]=104.0; data["low"][99]=102.0
        data["close"][99]=103.0 if structure_shift else 100.0
    return pd.DataFrame(data)

def test_c4_requires_structure_shift(monkeypatch):
    import engines
    import numpy as np
    monkeypatch.setattr(engines,"add_indicators",lambda frame:frame.copy())
    monkeypatch.setattr(engines,"same_time_slot_rvol",lambda frame,*args:pd.Series(np.nan,index=frame.index))
    results=engines.evaluate_symbol("B-TEST_USDT",synthetic_c4("SHORT",False))
    assert not any(r.engine=="C4" for r in results)

def test_c4_confirmed_divergence_and_structure_shift_both_directions(monkeypatch):
    import engines
    import numpy as np
    monkeypatch.setattr(engines,"add_indicators",lambda frame:frame.copy())
    monkeypatch.setattr(engines,"same_time_slot_rvol",lambda frame,*args:pd.Series(np.nan,index=frame.index))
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
    monkeypatch.setattr(engines,"same_time_slot_rvol",lambda frame,*args:pd.Series(np.nan,index=frame.index))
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

def indicated_frame(n=100, start="2025-01-03T00:00:00Z"):
    times=pd.date_range(start,periods=n,freq="5min")
    return pd.DataFrame({
        "open_time":times,"open":[100.0]*n,"high":[100.5]*n,"low":[99.5]*n,
        "close":[100.0]*n,"volume":[1000.0]*n,
        "atr14":[2.0]*n,"rsi14":[50.0]*n,"adx14":[20.0]*n,
        "plus_di":[20.0]*n,"minus_di":[15.0]*n,
        "ema9":[100.0]*n,"ema21":[100.0]*n,"ema50":[100.0]*n,"vwap_utc":[100.0]*n,
        "pivot_high":[False]*n,"pivot_low":[False]*n,
        "pivot_high_price":[float("nan")]*n,"pivot_low_price":[float("nan")]*n,
        "rsi_pivot_high":[False]*n,"rsi_pivot_low":[False]*n,
        "rsi_pivot_high_value":[float("nan")]*n,"rsi_pivot_low_value":[float("nan")]*n
    })

def patch_prepared(monkeypatch):
    import engines
    import numpy as np
    monkeypatch.setattr(engines,"add_indicators",lambda frame:frame.copy())
    monkeypatch.setattr(engines,"same_time_slot_rvol",lambda frame,*args:pd.Series(np.nan,index=frame.index))

def test_c1_key_level_sweep_reclaim_long_and_short(monkeypatch):
    patch_prepared(monkeypatch)
    for direction in ("LONG","SHORT"):
        df=indicated_frame(300,"2025-01-01T20:00:00Z")
        df.loc[10,"high"]=105.0
        df.loc[11,"low"]=85.0
        if direction=="SHORT":
            df.loc[299,["open","high","low","close"]]=[100.0,106.0,103.0,104.0]
        else:
            df.loc[299,["open","high","low","close"]]=[86.0,87.0,84.0,86.0]
        results=__import__("engines").evaluate_symbol("B-TEST_USDT",df)
        assert any(x.engine=="C1" and x.direction==direction for x in results)

def test_c2_equal_level_sweep_long_and_short(monkeypatch):
    patch_prepared(monkeypatch)
    for direction in ("LONG","SHORT"):
        df=indicated_frame()
        if direction=="LONG":
            df.loc[50,"high"]=105.0
            df.loc[60,"pivot_low"]=df.loc[70,"pivot_low"]=df.loc[80,"pivot_low"]=True
            df.loc[60,"pivot_low_price"]=100.0; df.loc[70,"pivot_low_price"]=105.0; df.loc[80,"pivot_low_price"]=100.1
            df.loc[99,["open","high","low","close"]]=[100.3,101.0,99.5,100.5]
        else:
            df.loc[50,"low"]=95.0
            df.loc[60,"pivot_high"]=df.loc[70,"pivot_high"]=df.loc[80,"pivot_high"]=True
            df.loc[60,"pivot_high_price"]=100.0; df.loc[70,"pivot_high_price"]=105.0; df.loc[80,"pivot_high_price"]=100.1
            df.loc[99,["open","high","low","close"]]=[100.0,100.5,99.5,99.5]
        results=__import__("engines").evaluate_symbol("B-TEST_USDT",df)
        assert any(x.engine=="C2" and x.direction==direction for x in results)

def test_c3_false_breakout_reentry_long_and_short_excludes_breakout_bar_from_range(monkeypatch):
    patch_prepared(monkeypatch)
    for direction in ("LONG","SHORT"):
        df=indicated_frame()
        df["atr14"]=10.0
        df["high"]=110.0; df["low"]=90.0
        df["open"]=100.0; df["close"]=100.0
        if direction=="SHORT":
            df.loc[98,["open","high","low","close"]]=[110.5,112.0,110.4,111.0]
            df.loc[99,["open","high","low","close"]]=[109.5,109.8,108.5,109.0]
        else:
            df.loc[98,["open","high","low","close"]]=[89.5,89.8,88.0,89.0]
            df.loc[99,["open","high","low","close"]]=[90.5,92.0,90.2,91.0]
        results=__import__("engines").evaluate_symbol("B-TEST_USDT",df)
        assert any(x.engine=="C3" and x.direction==direction for x in results)

def test_recent_missing_5m_interval_blocks_evaluation(monkeypatch,caplog):
    patch_prepared(monkeypatch)
    df=indicated_frame()
    df=df.drop(index=90).reset_index(drop=True)
    results=__import__("engines").evaluate_symbol("B-TEST_USDT",df)
    assert results==[]
    assert "not evaluated" in caplog.text

def test_strong_trend_veto_requires_adx_and_widening_di_spread():
    from engines import _strong_trend_veto
    df=indicated_frame()
    df.loc[98,"adx14"]=35.0; df.loc[99,"adx14"]=35.0
    df.loc[98,"plus_di"]=30.0; df.loc[98,"minus_di"]=20.0
    df.loc[99,"plus_di"]=30.0; df.loc[99,"minus_di"]=20.0
    assert not _strong_trend_veto(df,99,"SHORT")  # ADX alone is not a veto.
    df.loc[98,"plus_di"]=25.0; df.loc[98,"minus_di"]=20.0
    assert _strong_trend_veto(df,99,"SHORT")  # Widening prevailing bullish DI, no exhaustion.
    df.loc[99,"rsi14"]=65.0
    assert not _strong_trend_veto(df,99,"SHORT")  # RSI exhaustion cancels the veto.

def test_c2_does_not_count_a_sweep_that_precedes_second_pivot_confirmation(monkeypatch):
    patch_prepared(monkeypatch)
    df=indicated_frame()
    df.loc[50,"low"]=95.0
    df.loc[70,"pivot_high"]=True; df.loc[70,"pivot_high_price"]=100.0
    df.loc[98,"pivot_high"]=True; df.loc[98,"pivot_high_price"]=100.3
    df.loc[97,"high"]=100.29  # Sweeps the average level before the second pivot is confirmed.
    df.loc[98,"high"]=100.0
    df.loc[99,["open","high","low","close"]]=[99.8,100.0,99.5,99.5]
    results=__import__("engines").evaluate_symbol("B-TEST_USDT",df)
    assert not any(x.engine=="C2" and x.direction=="SHORT" for x in results)

def test_c1_uses_session_high_as_it_existed_before_the_sweep(monkeypatch):
    patch_prepared(monkeypatch)
    df=indicated_frame(100,"2025-01-01T00:00:00Z")
    df["high"]=105.0; df["low"]=90.0
    df["open"]=100.0; df["close"]=100.0
    # The sweep candle makes a new session high; the reference must remain
    # the pre-sweep high of 105, not be recalculated as 106 afterward.
    df.loc[98,["open","high","low","close"]]=[104.0,106.0,103.5,104.5]
    df.loc[99,["open","high","low","close"]]=[104.0,104.9,103.8,104.5]
    results=__import__("engines").evaluate_symbol("B-TEST_USDT",df)
    signal=next((x for x in results if x.engine=="C1" and x.direction=="SHORT"),None)
    assert signal is not None
    assert signal.diagnostics["level"]==105.0
    assert signal.diagnostics["sweep_bar"]==98

def test_optional_hourly_level_and_taker_delta_flip_are_supporting_evidence():
    from engines import _optional_confirmations
    df=indicated_frame(288,"2025-01-01T00:00:00Z")
    df["high"]=100.2; df["low"]=99.8; df["close"]=100.1; df["atr14"]=2.0
    df["taker_delta"]=0.0
    df.loc[286,"taker_delta"]=-5.0
    df.loc[287,"taker_delta"]=7.0
    components,diagnostics=_optional_confirmations(df,287,"LONG",{})
    assert components["taker_delta_flip"]==1.0
    assert components["nearby_1h_level"]==1.0
    assert diagnostics["taker_delta_flip"] is True
    assert diagnostics["hourly_level_type"]=="1h_low"
    assert diagnostics["hourly_level_distance_atr"]<=0.25

def test_optional_taker_delta_is_not_fabricated_when_feed_data_is_missing():
    from engines import _optional_confirmations
    df=indicated_frame(100)
    components,diagnostics=_optional_confirmations(df,99,"LONG",{})
    assert "taker_delta_flip" not in components
    assert diagnostics["taker_delta_flip"] is False
    assert diagnostics["taker_delta"] is None

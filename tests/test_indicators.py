import pandas as pd
import pytest
from indicators import atr, rsi, add_indicators, validate_frame

def sample(n=120):
    return pd.DataFrame({"open_time":pd.date_range("2025-01-01",periods=n,freq="5min",tz="UTC"),
      "open":[100+i*.1 for i in range(n)],"high":[101+i*.1 for i in range(n)],
      "low":[99+i*.1 for i in range(n)],"close":[100.5+i*.1 for i in range(n)],
      "volume":[1000+i for i in range(n)]})

def test_indicator_warmup_and_finite_values():
    out=add_indicators(sample())
    assert pd.isna(out.atr14.iloc[0])
    assert out.atr14.iloc[-1]>0
    assert 0<=out.rsi14.iloc[-1]<=100

def test_validation_rejects_bad_high():
    df=sample()
    df.loc[5,"high"]=1
    with pytest.raises(ValueError): validate_frame(df)

def test_pivots_require_right_hand_confirmation():
    df=sample()
    df.loc[50,"high"]=150
    out=add_indicators(df)
    assert not bool(out.pivot_high.iloc[50])
    assert bool(out.pivot_high.iloc[53])
    truncated=add_indicators(df.iloc[:53])
    assert not bool(truncated.pivot_high.iloc[50])
    assert len(truncated)==53
    assert not bool(truncated.pivot_high.any())

def test_pivot_events_are_emitted_only_when_third_right_bar_is_available():
    df=sample(80)
    df.loc[30,"high"]=150
    early=add_indicators(df.iloc[:33])
    confirmed=add_indicators(df.iloc[:34])
    assert not bool(early.pivot_high.any())
    assert bool(confirmed.pivot_high.iloc[33])
    assert confirmed.pivot_high_price.iloc[33]==150

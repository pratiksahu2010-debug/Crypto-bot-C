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

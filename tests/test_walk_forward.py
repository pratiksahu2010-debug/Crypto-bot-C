from scripts.walk_forward import metrics, grouped_metrics

def trade(engine, direction, timestamp, result):
    return {"engine":engine,"direction":direction,"signal_time":timestamp,"net_return":result}

def test_walk_forward_metrics_and_groups():
    trades=[
        trade("C1","LONG","2025-01-01T00:00:00+00:00",0.02),
        trade("C1","SHORT","2025-01-01T00:05:00+00:00",-0.01),
        trade("C2","LONG","2025-01-01T00:10:00+00:00",0.01),
    ]
    report=metrics(trades)
    assert report["trade_count"]==3
    assert report["win_rate"]==2/3
    assert report["profit_factor"]==3.0
    assert grouped_metrics(trades,"engine")["C1"]["trade_count"]==2
    assert grouped_metrics(trades,"direction")["LONG"]["trade_count"]==2

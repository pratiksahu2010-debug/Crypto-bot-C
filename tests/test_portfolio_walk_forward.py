from scripts.portfolio_walk_forward import metrics, group_metrics


def trade(symbol,engine,ret,exit_time):
    return {"symbol":symbol,"engine":engine,"direction":"LONG",
            "net_return":ret,"exit_candle_open_time":exit_time}


def test_portfolio_metrics_and_grouping_are_deterministic():
    rows=[
        trade("B-BTC_USDT","C1",0.02,"2025-01-01T00:10:00+00:00"),
        trade("B-ETH_USDT","C2",-0.01,"2025-01-01T00:15:00+00:00"),
        trade("B-BTC_USDT","C1",0.03,"2025-01-01T00:20:00+00:00"),
    ]
    result=metrics(rows)
    assert result["trade_count"]==3
    assert result["win_rate"]==2/3
    assert result["profit_factor"]==5.0
    assert result["average_win"]==0.025
    assert result["average_loss"]==-0.01
    assert set(group_metrics(rows,"engine"))=={"C1","C2"}
    assert set(group_metrics(rows,"symbol"))=={"B-BTC_USDT","B-ETH_USDT"}

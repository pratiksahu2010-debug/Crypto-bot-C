from trade_manager import build_plan

def test_long_and_short_plan_symmetry():
    long=build_plan("LONG",100,99.5,2,98,106)
    short=build_plan("SHORT",100,100.5,2,94,102)
    assert long is not None and short is not None
    assert long.stop_loss<100< long.target_1
    assert short.stop_loss>100> short.target_1

def test_rejects_stop_too_wide_or_bad_rr():
    assert build_plan("LONG",100,95,2,99,101) is None
    assert build_plan("LONG",100,99.9,1,99,100.5) is None

def test_trade_plan_carries_configured_time_stop():
    from config import settings
    plan=build_plan("LONG",100,99.5,2,98,106)
    assert plan.time_stop_candles==settings.time_stop_candles

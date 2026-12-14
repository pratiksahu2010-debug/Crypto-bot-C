import pandas as pd
import app

def test_btc_opposition_is_warning_only_and_requires_same_completed_candle():
    times=pd.date_range("2025-01-01",periods=30,freq="5min",tz="UTC")
    close=[120.0-i for i in range(30)]
    app.runtime["frames"]["B-BTC_USDT"]=pd.DataFrame({
        "open_time":times,"close":close
    })
    context=app._btc_opposition_context("B-ETH_USDT","LONG",times[-1])
    assert context is not None
    assert context["trend"]=="BEARISH"
    assert context["opposes_signal"] is True
    assert app._btc_opposition_context("B-ETH_USDT","LONG",times[-1]+pd.Timedelta(minutes=5)) is None
    app.runtime["frames"].pop("B-BTC_USDT",None)

def test_btc_context_does_not_warn_on_btc_signal_itself():
    assert app._btc_opposition_context("B-BTC_USDT","LONG",pd.Timestamp("2025-01-01",tz="UTC")) is None

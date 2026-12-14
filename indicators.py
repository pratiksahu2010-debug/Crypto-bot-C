import numpy as np
import pandas as pd

REQUIRED = {"open_time", "open", "high", "low", "close", "volume"}

def validate_frame(df: pd.DataFrame) -> pd.DataFrame:
    missing = REQUIRED - set(df.columns)
    if missing:
        raise ValueError(f"missing candle columns: {sorted(missing)}")
    out = df.copy().sort_values("open_time").drop_duplicates("open_time", keep="last")
    for c in ("open", "high", "low", "close", "volume"):
        out[c] = pd.to_numeric(out[c], errors="coerce")
    out = out.dropna(subset=list(REQUIRED))
    if (out[["open", "high", "low", "close"]] <= 0).any().any() or (out["volume"] < 0).any():
        raise ValueError("invalid OHLCV values")
    if (out.high < out[["open", "close", "low"]].max(axis=1)).any():
        raise ValueError("invalid candle high")
    if (out.low > out[["open", "close", "high"]].min(axis=1)).any():
        raise ValueError("invalid candle low")
    return out.reset_index(drop=True)

def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    prev = df.close.shift(1)
    tr = pd.concat([(df.high-df.low), (df.high-prev).abs(), (df.low-prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1/period, adjust=False, min_periods=period).mean()

def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/period, adjust=False, min_periods=period).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/period, adjust=False, min_periods=period).mean()
    rs = gain / loss.replace(0, np.nan)
    result = 100 - (100 / (1 + rs))
    result = result.mask((loss == 0) & (gain > 0), 100)
    result = result.mask((gain == 0) & (loss > 0), 0)
    return result

def adx_di(df: pd.DataFrame, period: int = 14):
    up = df.high.diff()
    down = -df.low.diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    tr = atr(df, period)
    plus = 100 * plus_dm.ewm(alpha=1/period, adjust=False, min_periods=period).mean() / tr
    minus = 100 * minus_dm.ewm(alpha=1/period, adjust=False, min_periods=period).mean() / tr
    dx = 100 * (plus-minus).abs() / (plus+minus).replace(0, np.nan)
    return dx.ewm(alpha=1/period, adjust=False, min_periods=period).mean(), plus, minus

def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = validate_frame(df)
    for n in (9, 21, 50):
        out[f"ema{n}"] = out.close.ewm(span=n, adjust=False, min_periods=n).mean()
    out["atr14"] = atr(out, 14)
    out["rsi14"] = rsi(out.close, 14)
    out["adx14"], out["plus_di"], out["minus_di"] = adx_di(out, 14)
    typical = (out.high + out.low + out.close) / 3
    day = pd.to_datetime(out.open_time, utc=True).dt.floor("D")
    pv = typical * out.volume
    out["vwap_utc"] = pv.groupby(day).cumsum() / out.volume.groupby(day).cumsum().replace(0, np.nan)
    # Confirmed pivots are marked only after all three right-hand candles exist.
    out["pivot_high"] = False
    out["pivot_low"] = False
    out["rsi_pivot_high"] = False
    out["rsi_pivot_low"] = False
    for i in range(3, len(out)-3):
        hi = out.high.iloc[i]
        lo = out.low.iloc[i]
        if hi > out.high.iloc[i-3:i].max() and hi >= out.high.iloc[i+1:i+4].max():
            out.loc[out.index[i], "pivot_high"] = True
        if lo < out.low.iloc[i-3:i].min() and lo <= out.low.iloc[i+1:i+4].min():
            out.loc[out.index[i], "pivot_low"] = True
        rv = out.rsi14.iloc[i]
        left_rsi=out.rsi14.iloc[i-3:i]
        right_rsi=out.rsi14.iloc[i+1:i+4]
        if np.isfinite(rv) and rv > left_rsi.max() and rv >= right_rsi.max():
            out.loc[out.index[i], "rsi_pivot_high"] = True
        if np.isfinite(rv) and rv < left_rsi.min() and rv <= right_rsi.min():
            out.loc[out.index[i], "rsi_pivot_low"] = True
    return out

def same_time_slot_rvol(df: pd.DataFrame, lookback_days: int = 10) -> pd.Series:
    times = pd.to_datetime(df.open_time, utc=True)
    slot = times.dt.strftime("%H:%M")
    dates = times.dt.strftime("%Y-%m-%d")
    frame = pd.DataFrame({"volume": df.volume, "slot": slot, "date": dates})
    result = pd.Series(np.nan, index=df.index, dtype=float)
    for i in range(len(frame)):
        prior = frame.iloc[:i]
        sample = prior[(prior.slot == slot.iloc[i])].tail(lookback_days).volume
        if len(sample) >= 3 and sample.mean() > 0:
            result.iloc[i] = frame.volume.iloc[i] / sample.mean()
    return result

import logging
import numpy as np
import pandas as pd

log=logging.getLogger(__name__)

REQUIRED = {"open_time", "open", "high", "low", "close", "volume"}

def validate_frame(df: pd.DataFrame) -> pd.DataFrame:
    missing = REQUIRED - set(df.columns)
    if missing:
        raise ValueError(f"missing candle columns: {sorted(missing)}")
    out=df.copy()
    out["open_time"]=pd.to_datetime(out["open_time"],utc=True,errors="coerce")
    invalid_time=int(out.open_time.isna().sum())
    if invalid_time: log.warning("Dropped %s candles with invalid timestamps",invalid_time)
    out=out.dropna(subset=["open_time"])
    duplicate_count=int(out.open_time.duplicated(keep="last").sum())
    if duplicate_count:
        log.warning("Dropped %s duplicate candle timestamps",duplicate_count)
    out=out.sort_values("open_time").drop_duplicates("open_time",keep="last")
    for c in ("open", "high", "low", "close", "volume"):
        out[c] = pd.to_numeric(out[c], errors="coerce")
    invalid_ohlcv=int(out[["open","high","low","close","volume"]].isna().any(axis=1).sum())
    if invalid_ohlcv: log.warning("Dropped %s candles with malformed OHLCV values",invalid_ohlcv)
    out = out.dropna(subset=list(REQUIRED))
    if (out[["open", "high", "low", "close"]] <= 0).any().any() or (out["volume"] < 0).any():
        raise ValueError("invalid OHLCV values")
    if (out.high < out[["open", "close", "low"]].max(axis=1)).any():
        raise ValueError("invalid candle high")
    if (out.low > out[["open", "close", "high"]].min(axis=1)).any():
        raise ValueError("invalid candle low")
    out=out.reset_index(drop=True)
    if len(out)>1:
        gaps=(pd.to_datetime(out.open_time,utc=True).diff()>pd.Timedelta(minutes=5)).sum()
        if gaps:
            log.warning("Candle history contains %s missing 5-minute intervals",int(gaps))
    return out

def recent_gap_reason(df: pd.DataFrame, lookback: int = 80) -> str | None:
    if len(df)<2: return "insufficient candle history"
    times=pd.to_datetime(df.open_time,utc=True).iloc[-lookback:]
    deltas=times.diff().dropna()
    bad=deltas[deltas!=pd.Timedelta(minutes=5)]
    if bad.empty: return None
    idx=bad.index[0]
    return f"non-contiguous 5-minute history near {times.loc[idx].isoformat()} (gap={bad.iloc[0]})"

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
    # A pivot event is timestamped on its confirmation candle (third right-hand bar),
    # not retroactively on the pivot candle. This keeps every prefix causal in backtests.
    for name in ("pivot_high", "pivot_low", "rsi_pivot_high", "rsi_pivot_low"):
        out[name] = False
    for name in ("pivot_high_price", "pivot_low_price", "rsi_pivot_high_value", "rsi_pivot_low_value"):
        out[name] = np.nan
    for pivot_idx in range(3, len(out)-3):
        confirm_idx = pivot_idx + 3
        hi = out.high.iloc[pivot_idx]
        lo = out.low.iloc[pivot_idx]
        if hi > out.high.iloc[pivot_idx-3:pivot_idx].max() and hi >= out.high.iloc[pivot_idx+1:pivot_idx+4].max():
            out.loc[out.index[confirm_idx], "pivot_high"] = True
            out.loc[out.index[confirm_idx], "pivot_high_price"] = float(hi)
        if lo < out.low.iloc[pivot_idx-3:pivot_idx].min() and lo <= out.low.iloc[pivot_idx+1:pivot_idx+4].min():
            out.loc[out.index[confirm_idx], "pivot_low"] = True
            out.loc[out.index[confirm_idx], "pivot_low_price"] = float(lo)
        rv = out.rsi14.iloc[pivot_idx]
        left_rsi=out.rsi14.iloc[pivot_idx-3:pivot_idx]
        right_rsi=out.rsi14.iloc[pivot_idx+1:pivot_idx+4]
        if np.isfinite(rv) and rv > left_rsi.max() and rv >= right_rsi.max():
            out.loc[out.index[confirm_idx], "rsi_pivot_high"] = True
            out.loc[out.index[confirm_idx], "rsi_pivot_high_value"] = float(rv)
        if np.isfinite(rv) and rv < left_rsi.min() and rv <= right_rsi.min():
            out.loc[out.index[confirm_idx], "rsi_pivot_low"] = True
            out.loc[out.index[confirm_idx], "rsi_pivot_low_value"] = float(rv)
    return out

def same_time_slot_rvol(df: pd.DataFrame, lookback_days: int = 10) -> pd.Series:
    times = pd.to_datetime(df.open_time, utc=True)
    slot = times.dt.strftime("%H:%M")
    dates = times.dt.strftime("%Y-%m-%d")
    frame = pd.DataFrame({"volume": df.volume, "slot": slot, "date": dates})
    baseline = frame.groupby("slot", sort=False)["volume"].transform(
        lambda values: values.shift(1).rolling(lookback_days, min_periods=3).mean()
    )
    return frame["volume"] / baseline.replace(0, np.nan)

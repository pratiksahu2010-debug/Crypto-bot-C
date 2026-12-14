from dataclasses import asdict
import numpy as np
import pandas as pd
from indicators import add_indicators, same_time_slot_rvol
from models import EngineResult
from trade_manager import build_plan

def _result(engine, symbol, direction, row, reason, score=7.0, plan=None, **diag):
    return EngineResult(engine, symbol, direction, row.open_time, reason, score, plan, diag)

def _levels(df: pd.DataFrame, idx: int) -> dict[str, float]:
    # Only completed bars strictly before idx contribute to reference levels.
    prior = df.iloc[:idx].copy()
    if prior.empty: return {}
    t = pd.to_datetime(df.open_time.iloc[idx], utc=True)
    prior["day"] = pd.to_datetime(prior.open_time, utc=True).dt.strftime("%Y-%m-%d")
    prior["week"] = pd.to_datetime(prior.open_time, utc=True).dt.strftime("%G-%V")
    day = t.strftime("%Y-%m-%d")
    week = t.strftime("%G-%V")
    levels = {}
    prev_days = sorted(x for x in prior.day.unique() if x < day)
    prev_weeks = sorted(x for x in prior.week.unique() if x < week)
    if prev_days:
        d = prior[prior.day == prev_days[-1]]
        levels["PDH"], levels["PDL"] = float(d.high.max()), float(d.low.min())
    if prev_weeks:
        w = prior[prior.week == prev_weeks[-1]]
        levels["PWH"], levels["PWL"] = float(w.high.max()), float(w.low.min())
    # Current UTC day's running session extrema, excluding the signal candle.
    today = prior[pd.to_datetime(prior.open_time, utc=True).dt.strftime("%Y-%m-%d") == day]
    if not today.empty:
        levels["SESSION_HIGH"], levels["SESSION_LOW"] = float(today.high.max()), float(today.low.min())
    return levels

def _pivot_indices(frame, col):
    return [i for i, v in enumerate(frame[col].tolist()) if bool(v)]

def evaluate_symbol(symbol: str, raw: pd.DataFrame) -> list[EngineResult]:
    if len(raw) < 80: return []
    df = add_indicators(raw)
    df["rvol"] = same_time_slot_rvol(df)
    i = len(df)-1
    row = df.iloc[i]
    if not np.isfinite(row.atr14) or row.atr14 <= 0 or not np.isfinite(row.rsi14):
        return []
    out = []
    # C1: meaningful level swept, then close back through within three completed bars.
    levels = _levels(df, i)
    for name, level in levels.items():
        for direction, swept, reclaimed in (
            ("LONG", row.low < level and row.close > level, row.close > level),
            ("SHORT", row.high > level and row.close < level, row.close < level),
        ):
            if swept and reclaimed:
                candle_range = max(row.high-row.low, 1e-12)
                wick = (min(row.open,row.close)-row.low) if direction=="LONG" else (row.high-max(row.open,row.close))
                if wick / candle_range >= 0.50:
                    extreme = float(row.low if direction=="LONG" else row.high)
                    rlo, rhi = sorted([level, float(row.high if direction=="LONG" else row.low)])
                    plan = build_plan(direction, float(row.close), extreme, float(row.atr14), rlo, rhi)
                    if plan: out.append(_result("C1", symbol, direction, row, f"{name} sweep and close reclaim", plan=plan, level=level, wick_ratio=wick/candle_range, rvol=row.rvol))
    # C2: equal confirmed pivots in last 50 bars, within 0.15 ATR; sweep/reclaim range 0.05–1 ATR.
    start = max(0, i-50)
    for col, direction in (("pivot_low","LONG"),("pivot_high","SHORT")):
        piv = [p for p in _pivot_indices(df.iloc[:i], col) if p >= start]
        if len(piv) < 2: continue
        a,b = piv[-2],piv[-1]
        pa,pb = float(df.low.iloc[a] if direction=="LONG" else df.high.iloc[a]),float(df.low.iloc[b] if direction=="LONG" else df.high.iloc[b])
        level = (pa+pb)/2
        if abs(pa-pb) > 0.15*row.atr14: continue
        overshoot = (level-row.low) if direction=="LONG" else (row.high-level)
        reclaim = row.close > level if direction=="LONG" else row.close < level
        if reclaim and 0.05*row.atr14 <= overshoot <= 1.0*row.atr14:
            extreme=float(row.low if direction=="LONG" else row.high)
            rlo,rhi=sorted([level,float(row.high if direction=="LONG" else row.low)])
            plan=build_plan(direction,float(row.close),extreme,float(row.atr14),rlo,rhi)
            if plan: out.append(_result("C2",symbol,direction,row,"equal-pivot liquidity sweep and reclaim",plan=plan,level=level,pivots=[a,b],overshoot_atr=overshoot/row.atr14))
    # C3: prior 20-bar range <=3 ATR; breakout followed by re-entry within two completed candles.
    prior=df.iloc[max(0,i-22):i]
    if len(prior)>=20:
        hi,lo=float(prior.high.iloc[-20:].max()),float(prior.low.iloc[-20:].min())
        if hi-lo <= 3*row.atr14:
            for j in range(max(1,i-2),i):
                prev=df.iloc[j-1]
                brk=df.iloc[j]
                if brk.close>hi and row.close<hi:
                    direction="SHORT"; extreme=float(max(brk.high,row.high))
                elif brk.close<lo and row.close>lo:
                    direction="LONG"; extreme=float(min(brk.low,row.low))
                else: continue
                rlo,rhi=lo,hi
                plan=build_plan(direction,float(row.close),extreme,float(row.atr14),rlo,rhi)
                if plan: out.append(_result("C3",symbol,direction,row,"false range breakout re-entered within two bars",plan=plan,range_high=hi,range_low=lo,breakout_bar=j))
                break
    # C4: confirmed RSI/price divergence AND close through intervening structure.
    highs=_pivot_indices(df.iloc[:i], "pivot_high")
    lows=_pivot_indices(df.iloc[:i], "pivot_low")
    for piv, direction in ((highs,"SHORT"),(lows,"LONG")):
        if len(piv)<2: continue
        a,b=piv[-2],piv[-1]
        rsi_a,rsi_b=float(df.rsi14.iloc[a]),float(df.rsi14.iloc[b])
        price_a=float(df.high.iloc[a] if direction=="SHORT" else df.low.iloc[a])
        price_b=float(df.high.iloc[b] if direction=="SHORT" else df.low.iloc[b])
        divergent=(price_b>price_a and rsi_b<=rsi_a-3 and rsi_a>60) if direction=="SHORT" else (price_b<price_a and rsi_b>=rsi_a+3 and rsi_a<40)
        between=df.iloc[a+1:b]
        if not divergent or between.empty: continue
        structure=float(between.low.min() if direction=="SHORT" else between.high.max())
        shifted=(row.close<structure) if direction=="SHORT" else (row.close>structure)
        if shifted:
            extreme=float(max(df.high.iloc[b],row.high) if direction=="SHORT" else min(df.low.iloc[b],row.low))
            rlo,rhi=sorted([structure,extreme])
            plan=build_plan(direction,float(row.close),extreme,float(row.atr14),rlo,rhi)
            if plan: out.append(_result("C4",symbol,direction,row,"confirmed RSI divergence with structure shift",plan=plan,price_pivots=[a,b],rsi_first=rsi_a,rsi_second=rsi_b,structure=structure))
    return out

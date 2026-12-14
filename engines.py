import logging
import numpy as np
import pandas as pd
from indicators import add_indicators, same_time_slot_rvol, recent_gap_reason
from models import EngineResult
from config import settings
from trade_manager import build_plan

log=logging.getLogger(__name__)

def _result(engine, symbol, direction, row, reason, plan, score_components=None, **diag):
    def safe(value):
        try:
            return float(value) if np.isfinite(value) else None
        except (TypeError,ValueError):
            return None
    diagnostics={"atr14":safe(row.atr14),"ema9":safe(row.get("ema9")),"ema21":safe(row.get("ema21")),
                 "ema50":safe(row.get("ema50")),"adx14":safe(row.adx14),"plus_di":safe(row.plus_di),
                 "minus_di":safe(row.minus_di),"rsi14":safe(row.rsi14),
                 "vwap_utc":safe(row.get("vwap_utc")),"rvol":safe(row.get("rvol"))}
    components=score_components or {"mandatory_engine_setup":settings.engine_setup_base_score}
    score=min(10.0,sum(float(v) for v in components.values()))
    diagnostics.update({"score_components":components,"score_threshold":settings.alert_score_threshold,
                        "vetoes":[],"rejection_reasons":[]})
    diagnostics.update(diag)
    return EngineResult(engine, symbol, direction, row.open_time, reason, score, plan, diagnostics)

def _vwap_ema_confirmation(df, idx: int, direction: str) -> bool:
    if idx<1: return False
    row=df.iloc[idx]; prev=df.iloc[idx-1]
    vwap_now=row.get("vwap_utc",np.nan); vwap_prev=prev.get("vwap_utc",np.nan)
    ema_now=row.get("ema9",np.nan); ema_prev=prev.get("ema9",np.nan)
    if direction=="SHORT":
        vwap_cross=np.isfinite(vwap_now) and np.isfinite(vwap_prev) and row.close<vwap_now and prev.close>=vwap_prev
        ema_cross=np.isfinite(ema_now) and np.isfinite(ema_prev) and row.close<ema_now and prev.close>=ema_prev
    else:
        vwap_cross=np.isfinite(vwap_now) and np.isfinite(vwap_prev) and row.close>vwap_now and prev.close<=vwap_prev
        ema_cross=np.isfinite(ema_now) and np.isfinite(ema_prev) and row.close>ema_now and prev.close<=ema_prev
    return bool(vwap_cross or ema_cross)

def _completed_hourly_levels(df: pd.DataFrame, idx: int) -> dict:
    # Build only from 12 completed 5m candles per UTC hour; never include the current hour.
    if idx<12: return {"highs":[],"lows":[]}
    prior=df.iloc[:idx].copy()
    times=pd.to_datetime(prior.open_time,utc=True)
    current_hour=pd.to_datetime(df.open_time.iloc[idx],utc=True).floor("h")
    prior["_hour"]=times.dt.floor("h")
    prior=prior[prior["_hour"]<current_hour]
    if prior.empty: return {"highs":[],"lows":[]}
    grouped=prior.groupby("_hour").agg(high=("high","max"),low=("low","min"),count=("close","size"))
    complete=grouped[grouped["count"]==12].tail(24)
    return {
        "highs":[(stamp,float(row.high)) for stamp,row in complete.iterrows()],
        "lows":[(stamp,float(row.low)) for stamp,row in complete.iterrows()]
    }


def _optional_confirmations(df: pd.DataFrame, idx: int, direction: str, cache: dict):
    components={}
    diagnostics={"taker_delta_flip":False,"taker_delta":None,"previous_taker_delta":None}
    if "taker_delta" in df.columns and idx>=1:
        current=df.taker_delta.iloc[idx]
        previous=df.taker_delta.iloc[idx-1]
        if pd.notna(current) and pd.notna(previous):
            current=float(current); previous=float(previous)
            flip=(previous<0<current) if direction=="LONG" else (previous>0>current)
            diagnostics.update({"taker_delta_flip":bool(flip),"taker_delta":current,
                "previous_taker_delta":previous,"taker_delta_method":"tick_rule_volume_proxy"})
            if flip: components["taker_delta_flip"]=settings.supporting_evidence_points
    if "hourly_levels" not in cache:
        cache["hourly_levels"]=_completed_hourly_levels(df,idx)
    candidates=cache["hourly_levels"]["lows" if direction=="LONG" else "highs"]
    if candidates and np.isfinite(df.atr14.iloc[idx]) and df.atr14.iloc[idx]>0:
        close=float(df.close.iloc[idx]); atr_value=float(df.atr14.iloc[idx])
        stamp,level=min(candidates,key=lambda item:abs(close-item[1]))
        distance=abs(close-level)/atr_value
        if distance<=settings.hourly_level_near_atr:
            components["nearby_1h_level"]=settings.supporting_evidence_points
            diagnostics.update({"hourly_level":level,
                "hourly_level_type":"1h_low" if direction=="LONG" else "1h_high",
                "hourly_level_hour_utc":stamp.isoformat(),"hourly_level_distance_atr":distance})
    return components,diagnostics


def _levels(df: pd.DataFrame, idx: int) -> dict[str, tuple[float, float, float]]:
    prior = df.iloc[:idx].copy()
    if prior.empty: return {}
    t = pd.to_datetime(df.open_time.iloc[idx], utc=True)
    prior["day"] = pd.to_datetime(prior.open_time, utc=True).dt.strftime("%Y-%m-%d")
    prior["week"] = pd.to_datetime(prior.open_time, utc=True).dt.strftime("%G-%V")
    day, week = t.strftime("%Y-%m-%d"), t.strftime("%G-%V")
    result = {}
    prev_days = sorted(x for x in prior.day.unique() if x < day)
    prev_weeks = sorted(x for x in prior.week.unique() if x < week)
    if prev_days:
        d=prior[prior.day==prev_days[-1]]
        hi,lo=float(d.high.max()),float(d.low.min())
        result["PDH"]=(hi,lo,hi); result["PDL"]=(lo,lo,hi)
    if prev_weeks:
        w=prior[prior.week==prev_weeks[-1]]
        hi,lo=float(w.high.max()),float(w.low.min())
        result["PWH"]=(hi,lo,hi); result["PWL"]=(lo,lo,hi)
    today=prior[pd.to_datetime(prior.open_time,utc=True).dt.strftime("%Y-%m-%d")==day]
    if not today.empty:
        hi,lo=float(today.high.max()),float(today.low.min())
        result["SESSION_HIGH"]=(hi,lo,hi); result["SESSION_LOW"]=(lo,lo,hi)
    return result

def _pivot_indices(frame, col):
    return [i for i,v in enumerate(frame[col].tolist()) if bool(v)]

def _strong_trend_veto(df, i, direction, symbol=None, engine=None):
    row=df.iloc[i]
    if not np.isfinite(row.adx14) or row.adx14<=settings.strong_trend_adx or i<2: return False
    spread_now=abs(float(row.plus_di)-float(row.minus_di))
    prev=df.iloc[i-1]
    spread_prev=abs(float(prev.plus_di)-float(prev.minus_di)) if np.isfinite(prev.plus_di) and np.isfinite(prev.minus_di) else 0
    widening=spread_now>spread_prev
    if not widening: return False
    # Do not veto when the reversal already has exhaustion evidence at the documented RSI extremes.
    if direction=="LONG":
        veto=float(row.minus_di)>float(row.plus_di) and float(row.rsi14)>=settings.strong_trend_exhaustion_long_rsi
    else:
        veto=float(row.plus_di)>float(row.minus_di) and float(row.rsi14)<=settings.strong_trend_exhaustion_short_rsi
    if veto:
        log.info("Bot C veto engine=%s symbol=%s direction=%s reason=ADX_DI_spread_widening_without_RSI_exhaustion",
                 engine or "unknown",symbol or "unknown",direction)
    return veto

def evaluate_prepared_symbol(symbol: str, df: pd.DataFrame) -> list[EngineResult]:
    if len(df)<80: return []
    gap_reason=recent_gap_reason(df,80)
    if gap_reason:
        log.warning("Symbol %s not evaluated: %s",symbol,gap_reason)
        return []
    i=len(df)-1
    row=df.iloc[i]
    if not np.isfinite(row.atr14) or row.atr14<=0 or not np.isfinite(row.rsi14): return []
    out=[]
    optional_cache={}
    # C1: evaluate each level as it existed immediately before each candidate sweep.
    # This matters for current-session highs/lows, which change as new candles print.
    sweep_start=max(0,i-settings.c1_reclaim_bars+1)
    level_names=set()
    levels_by_bar={}
    for j in range(sweep_start,i+1):
        levels_by_bar[j]=_levels(df,j)
        level_names.update(levels_by_bar[j].keys())
    for name in sorted(level_names):
        direction="SHORT" if name.endswith("H") else "LONG"
        candidates=[]
        for j in range(sweep_start,i+1):
            level_info=levels_by_bar[j].get(name)
            if level_info is None: continue
            level,range_low,range_high=level_info
            bar=df.iloc[j]
            swept=(bar.low<level) if direction=="LONG" else (bar.high>level)
            reclaimed=(row.close>level) if direction=="LONG" else (row.close<level)
            if not swept or not reclaimed: continue
            candle_range=max(float(bar.high-bar.low),1e-12)
            wick=(min(bar.open,bar.close)-bar.low) if direction=="LONG" else (bar.high-max(bar.open,bar.close))
            wick_ratio=float(wick)/candle_range
            if wick_ratio>=settings.c1_min_wick_ratio:
                candidates.append((j,float(level),float(range_low),float(range_high),wick_ratio))
        if not candidates: continue
        sweep_bar,level,range_low,range_high,wick_ratio=candidates[-1]
        extreme=float(df.low.iloc[sweep_bar:i+1].min() if direction=="LONG" else df.high.iloc[sweep_bar:i+1].max())
        if _strong_trend_veto(df,i,direction,symbol,"C1"): continue
        plan=build_plan(direction,float(row.close),extreme,float(row.atr14),range_low,range_high)
        if plan:
            sweep_rvol=float(df.rvol.iloc[sweep_bar]) if np.isfinite(df.rvol.iloc[sweep_bar]) else None
            components={"mandatory_sweep_reclaim":settings.engine_setup_base_score}
            if sweep_rvol is not None and sweep_rvol>=settings.rvol_support_threshold:
                components["sweep_candle_rvol"]=settings.supporting_evidence_points
            if _vwap_ema_confirmation(df,i,direction):
                components["vwap_or_ema9_confirmation"]=settings.supporting_evidence_points
            optional_components,optional_diag=_optional_confirmations(df,i,direction,optional_cache)
            components.update(optional_components)
            out.append(_result("C1",symbol,direction,row,
                f"{name} sweep and reclaim within {settings.c1_reclaim_bars} completed candles",plan,
                score_components=components,level=level,sweep_bar=sweep_bar,
                reclaim_bars=i-sweep_bar+1,wick_ratio=wick_ratio,rvol=sweep_rvol,
                reclaim_rvol=float(row.rvol) if np.isfinite(row.rvol) else None,
                reference_range={"low":range_low,"high":range_high},**optional_diag))
        else:
            log.debug("Bot C rejection engine=C1 symbol=%s direction=%s reason=invalid_reference_range_stop_distance_or_reward_risk",symbol,direction)
    # C2: confirmed equal pivots; sweep may occur on any of the last three completed bars.
    start=max(0,i-settings.c2_lookback_bars)
    for col,direction in (("pivot_low","LONG"),("pivot_high","SHORT")):
        piv=[p for p in _pivot_indices(df.iloc[:i+1],col) if p>=start]
        if len(piv)<2: continue
        pairs=[]
        for right_pos in range(len(piv)-1,0,-1):
            b_candidate=piv[right_pos]
            pb_candidate=float(df.pivot_low_price.iloc[b_candidate] if direction=="LONG" else df.pivot_high_price.iloc[b_candidate])
            for left_pos in range(right_pos-1,-1,-1):
                a_candidate=piv[left_pos]
                pa_candidate=float(df.pivot_low_price.iloc[a_candidate] if direction=="LONG" else df.pivot_high_price.iloc[a_candidate])
                if abs(pa_candidate-pb_candidate)<=settings.c2_equal_pivot_atr*row.atr14:
                    pairs=[(a_candidate,b_candidate,pa_candidate,pb_candidate)]
                    break
            if pairs: break
        if not pairs: continue
        a,b,pa,pb=pairs[0]
        level=(pa+pb)/2
        reclaim=(row.close>level) if direction=="LONG" else (row.close<level)
        if not reclaim: continue
        c2_sweep_start=max(0,i-settings.c2_reclaim_bars+1)
        window=df.iloc[max(c2_sweep_start,b):i+1]
        if window.empty: continue
        overshoot=float(level-window.low.min() if direction=="LONG" else window.high.max()-level)
        if not settings.c2_sweep_min_atr*row.atr14<=overshoot<=settings.c2_sweep_max_atr*row.atr14: continue
        swept_rows=window[window.low<level] if direction=="LONG" else window[window.high>level]
        if swept_rows.empty: continue
        sweep_time=int(swept_rows.low.idxmin() if direction=="LONG" else swept_rows.high.idxmax())
        extreme=float(swept_rows.low.min() if direction=="LONG" else swept_rows.high.max())
        if _strong_trend_veto(df,i,direction,symbol,"C2"): continue
        # Equal-level range is the confirmed equal level to the opposite extreme of the prior 50-bar structure.
        structure=df.iloc[start:i]
        range_low=level if direction=="LONG" else float(structure.low.min())
        range_high=float(structure.high.max()) if direction=="LONG" else level
        plan=build_plan(direction,float(row.close),extreme,float(row.atr14),range_low,range_high)
        if plan:
            sweep_rvol=float(df.rvol.iloc[sweep_time]) if np.isfinite(df.rvol.iloc[sweep_time]) else None
            components={"mandatory_equal_level_sweep_reclaim":settings.engine_setup_base_score}
            if sweep_rvol is not None and sweep_rvol>=settings.rvol_support_threshold:
                components["sweep_candle_rvol"]=settings.supporting_evidence_points
            if _vwap_ema_confirmation(df,i,direction):
                components["vwap_or_ema9_confirmation"]=settings.supporting_evidence_points
            optional_components,optional_diag=_optional_confirmations(df,i,direction,optional_cache)
            components.update(optional_components)
            out.append(_result("C2",symbol,direction,row,f"equal-pivot sweep and reclaim within {settings.c2_reclaim_bars} completed candles",plan,score_components=components,
                level=level,pivots=[a,b],sweep_bar=int(sweep_time),sweep_extreme=extreme,overshoot_atr=overshoot/row.atr14,sweep_rvol=sweep_rvol,**optional_diag))
        else:
            log.debug("Bot C rejection engine=C2 symbol=%s direction=%s reason=invalid_reference_range_stop_distance_or_reward_risk",symbol,direction)
    # C3: breakout close must be outside the 20 bars BEFORE the breakout candle.
    lower_j=max(settings.c3_range_lookback,i-settings.c3_reentry_bars)
    for j in range(i-1,lower_j-1,-1):
        range_df=df.iloc[j-settings.c3_range_lookback:j]
        if len(range_df)<settings.c3_range_lookback: continue
        hi,lo=float(range_df.high.max()),float(range_df.low.min())
        if hi-lo>settings.c3_max_range_atr*row.atr14: continue
        brk=df.iloc[j]
        if brk.close>hi and row.close<hi:
            direction="SHORT"; extreme=float(max(brk.high,row.high))
        elif brk.close<lo and row.close>lo:
            direction="LONG"; extreme=float(min(brk.low,row.low))
        else:
            continue
        if _strong_trend_veto(df,i,direction,symbol,"C3"): continue
        plan=build_plan(direction,float(row.close),extreme,float(row.atr14),lo,hi)
        breakout_rvol=float(df.rvol.iloc[j]) if np.isfinite(df.rvol.iloc[j]) else None
        prior_rvol=float(df.rvol.iloc[j-1]) if j>0 and np.isfinite(df.rvol.iloc[j-1]) else None
        weak_volume=(breakout_rvol is not None and breakout_rvol<settings.rvol_support_threshold) or (breakout_rvol is not None and prior_rvol is not None and breakout_rvol<prior_rvol)
        if plan:
            components={"mandatory_false_breakout_reentry":settings.engine_setup_base_score}
            if weak_volume: components["weak_breakout_volume"]=settings.supporting_evidence_points
            optional_components,optional_diag=_optional_confirmations(df,i,direction,optional_cache)
            components.update(optional_components)
            out.append(_result("C3",symbol,direction,row,f"false breakout re-entry within {settings.c3_reentry_bars} completed candles",plan,score_components=components,
                range_high=hi,range_low=lo,breakout_bar=j,breakout_rvol=breakout_rvol,weak_breakout_volume=weak_volume,**optional_diag))
            break
        log.debug("Bot C rejection engine=C3 symbol=%s direction=%s reason=invalid_reference_range_stop_distance_or_reward_risk",symbol,direction)
    # C4: confirmed price/RSI divergence and a close through intervening structure.
    highs=_pivot_indices(df.iloc[:i+1],"pivot_high")
    lows=_pivot_indices(df.iloc[:i+1],"pivot_low")
    for piv,direction,rsi_col in ((highs,"SHORT","rsi_pivot_high"),(lows,"LONG","rsi_pivot_low")):
        if len(piv)<2: continue
        a,b=piv[-2],piv[-1]
        rsi_pivots=_pivot_indices(df.iloc[:i+1],rsi_col)
        def nearest_rsi_pivot(price_pivot):
            candidates=[p for p in rsi_pivots if abs(p-price_pivot)<=3]
            return min(candidates,key=lambda p:abs(p-price_pivot)) if candidates else None
        ra,rb=nearest_rsi_pivot(a),nearest_rsi_pivot(b)
        if ra is None or rb is None or ra==rb: continue
        rsi_value_col="rsi_pivot_high_value" if direction=="SHORT" else "rsi_pivot_low_value"
        rsi_a,rsi_b=float(df[rsi_value_col].iloc[ra]),float(df[rsi_value_col].iloc[rb])
        price_col="pivot_high_price" if direction=="SHORT" else "pivot_low_price"
        price_a,price_b=float(df[price_col].iloc[a]),float(df[price_col].iloc[b])
        divergent=(price_b>price_a and rsi_b<=rsi_a-settings.c4_min_rsi_divergence and rsi_a>settings.c4_bearish_rsi_first_min) if direction=="SHORT" else (price_b<price_a and rsi_b>=rsi_a+settings.c4_min_rsi_divergence and rsi_a<settings.c4_bullish_rsi_first_max)
        # a/b are confirmation-candle indices; price pivot candles occurred three bars earlier.
        between=df.iloc[max(0,a-2):max(0,b-3)]
        if not divergent or between.empty: continue
        structure=float(between.low.min() if direction=="SHORT" else between.high.max())
        shifted=(row.close<structure) if direction=="SHORT" else (row.close>structure)
        if not shifted or _strong_trend_veto(df,i,direction,symbol,"C4"): continue
        after=df.iloc[max(0,b-3):i+1]
        if direction=="SHORT":
            range_low=float(after.low.min()); range_high=structure
            extreme=float(after.high.max())
        else:
            range_low=structure; range_high=float(after.high.max())
            extreme=float(after.low.min())
        plan=build_plan(direction,float(row.close),extreme,float(row.atr14),range_low,range_high)
        if plan:
            vwap_confirm=_vwap_ema_confirmation(df,i,direction)
            components={"mandatory_divergence_structure_shift":settings.engine_setup_base_score}
            if vwap_confirm: components["vwap_or_ema9_confirmation"]=settings.supporting_evidence_points
            optional_components,optional_diag=_optional_confirmations(df,i,direction,optional_cache)
            components.update(optional_components)
            out.append(_result("C4",symbol,direction,row,"confirmed RSI divergence plus mandatory structure shift",plan,score_components=components,
            price_pivots=[a,b],rsi_pivots=[ra,rb],rsi_first=rsi_a,rsi_second=rsi_b,structure=structure,**optional_diag))
        else:
            log.debug("Bot C rejection engine=C4 symbol=%s direction=%s reason=invalid_reference_range_stop_distance_or_reward_risk",symbol,direction)
    accepted=[result for result in out if result.score>=settings.alert_score_threshold]
    for result in accepted:
        log.info("Bot C signal engine=%s symbol=%s direction=%s score=%.2f components=%s candle=%s",
                 result.engine,result.symbol,result.direction,result.score,result.diagnostics["score_components"],result.candle_time)
    if out and not accepted:
        log.info("Bot C setups below configured score threshold symbol=%s threshold=%.2f scores=%s",
                 symbol,settings.alert_score_threshold,[x.score for x in out])
    return accepted


def evaluate_symbol(symbol: str, raw: pd.DataFrame) -> list[EngineResult]:
    """Prepare causal indicators once, then evaluate the latest completed candle."""
    if len(raw)<80: return []
    df=add_indicators(raw)
    df["rvol"]=same_time_slot_rvol(df,settings.rvol_lookback_days)
    return evaluate_prepared_symbol(symbol,df)

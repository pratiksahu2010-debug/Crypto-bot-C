from dataclasses import dataclass
import pandas as pd
from engines import evaluate_prepared_symbol
from indicators import add_indicators, same_time_slot_rvol
from config import settings

@dataclass
class BacktestConfig:
    fee_rate: float = settings.taker_fee_rate
    slippage_rate: float = settings.slippage_rate
    max_holding_candles: int = settings.time_stop_candles

def _leg_return(entry: float, exit_price: float, direction: str, fraction: float, cfg: BacktestConfig) -> float:
    sign=1.0 if direction=="LONG" else -1.0
    adverse_exit=exit_price*(1-cfg.slippage_rate if direction=="LONG" else 1+cfg.slippage_rate)
    return fraction*(sign*(adverse_exit-entry)/entry)-fraction*(2*cfg.fee_rate)

def run_backtest(symbol: str, candles: pd.DataFrame, config: BacktestConfig | None=None):
    """Chronological replay: signal at completed close, fill next open, stop-first intrabar."""
    cfg=config or BacktestConfig()
    candles=add_indicators(candles)
    candles["rvol"]=same_time_slot_rvol(candles,settings.rvol_lookback_days)
    trades=[]
    seen=set()
    for i in range(80,len(candles)-1):
        prefix=candles.iloc[:i+1]
        for signal in evaluate_prepared_symbol(symbol,prefix):
            event=(signal.engine,signal.direction,signal.candle_time)
            if event in seen: continue
            seen.add(event)
            plan=signal.plan
            if plan is None: continue
            raw_entry=float(candles.open.iloc[i+1])
            entry=raw_entry*(1+cfg.slippage_rate if signal.direction=="LONG" else 1-cfg.slippage_rate)
            if (signal.direction=="LONG" and (entry<=plan.stop_loss or entry>=plan.target_1)) or (signal.direction=="SHORT" and (entry>=plan.stop_loss or entry<=plan.target_1)):
                continue
            actual_risk=abs(entry-plan.stop_loss)
            actual_reward=abs(plan.target_1-entry)
            if actual_risk<=0 or actual_reward/actual_risk<1.5:
                continue
            remaining=1.0
            t1_done=False
            stop=float(plan.stop_loss)
            net=0.0
            mfe=mae=0.0
            exit_price=None
            outcome="TIME"
            end=min(len(candles),i+1+cfg.max_holding_candles)
            for j in range(i+1,end):
                bar=candles.iloc[j]
                high,low,close=float(bar.high),float(bar.low),float(bar.close)
                risk=max(abs(entry-plan.stop_loss),1e-12)
                if signal.direction=="LONG":
                    mfe=max(mfe,(high-entry)/risk); mae=max(mae,(entry-low)/risk)
                    stop_hit=low<=stop
                    target_hit=high>=plan.target_1 if not t1_done else False
                    t2_hit=high>=plan.target_2
                else:
                    mfe=max(mfe,(entry-low)/risk); mae=max(mae,(high-entry)/risk)
                    stop_hit=high>=stop
                    target_hit=low<=plan.target_1 if not t1_done else False
                    t2_hit=low<=plan.target_2
                if not t1_done:
                    if stop_hit:
                        net+=_leg_return(entry,stop,signal.direction,remaining,cfg)
                        remaining=0; exit_price=stop; outcome="SL"; break
                    if target_hit:
                        net+=_leg_return(entry,plan.target_1,signal.direction,0.5,cfg)
                        remaining=0.5; t1_done=True; stop=entry
                        be_hit=(low<=entry) if signal.direction=="LONG" else (high>=entry)
                        if be_hit:
                            net+=_leg_return(entry,entry,signal.direction,remaining,cfg)
                            remaining=0; exit_price=entry; outcome="T1_BE"; break
                        if t2_hit:
                            net+=_leg_return(entry,plan.target_2,signal.direction,remaining,cfg)
                            remaining=0; exit_price=plan.target_2; outcome="T2"; break
                else:
                    if stop_hit:
                        net+=_leg_return(entry,stop,signal.direction,remaining,cfg)
                        remaining=0; exit_price=stop; outcome="T1_BE"; break
                    if t2_hit:
                        net+=_leg_return(entry,plan.target_2,signal.direction,remaining,cfg)
                        remaining=0; exit_price=plan.target_2; outcome="T2"; break
                if j==end-1:
                    net+=_leg_return(entry,close,signal.direction,remaining,cfg)
                    remaining=0; exit_price=close; outcome="TIME"
            trades.append({"engine":signal.engine,"symbol":symbol,"direction":signal.direction,
                           "signal_time":signal.candle_time.isoformat(),"entry_time":candles.open_time.iloc[i+1].isoformat(),
                           "entry":entry,"exit":exit_price,"outcome":outcome,"net_return":net,
                           "mfe_r":mfe,"mae_r":mae,"t1_hit":t1_done})
    if not trades:
        return {"trades":[],"trade_count":0,"win_rate":0.0,"net_expectancy":0.0,"profit_factor":0.0,"max_drawdown":0.0}
    returns=[t["net_return"] for t in trades]
    wins=[x for x in returns if x>0]; losses=[x for x in returns if x<0]
    pf=sum(wins)/abs(sum(losses)) if losses else float("inf")
    equity=peak=1.0; max_dd=0.0
    for ret in returns:
        equity*=1+ret; peak=max(peak,equity); max_dd=max(max_dd,(peak-equity)/peak)
    return {"trades":trades,"trade_count":len(trades),"win_rate":len(wins)/len(returns),
            "net_expectancy":sum(returns)/len(returns),"profit_factor":pf,"max_drawdown":max_dd}

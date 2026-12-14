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

    def __post_init__(self):
        if self.fee_rate<0 or self.slippage_rate<0 or self.max_holding_candles<1:
            raise ValueError("Backtest fees/slippage must be nonnegative and holding window positive")


def _leg_return(entry: float, exit_price: float, direction: str, fraction: float, cfg: BacktestConfig) -> float:
    sign=1.0 if direction=="LONG" else -1.0
    adverse_exit=exit_price*(1-cfg.slippage_rate if direction=="LONG" else 1+cfg.slippage_rate)
    return fraction*(sign*(adverse_exit-entry)/entry)-fraction*(2*cfg.fee_rate)


def _stop_fill_price(stop: float, open_price: float, direction: str) -> float:
    """Model adverse gap-through-stop fills at the candle open."""
    if direction=="LONG" and open_price<stop:
        return open_price
    if direction=="SHORT" and open_price>stop:
        return open_price
    return stop


def run_backtest(symbol: str, candles: pd.DataFrame, config: BacktestConfig | None=None):
    """Chronological replay: completed-close signal, next-open fill, conservative stop-first intrabar."""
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
            atr=float(signal.diagnostics.get("atr14") or 0.0)
            if actual_risk<=0 or actual_reward/actual_risk<settings.min_reward_risk:
                continue
            if atr<=0 or actual_risk>settings.max_stop_atr*atr:
                continue
            remaining=1.0
            t1_done=False
            stop=float(plan.stop_loss)
            net=0.0
            mfe=mae=0.0
            exit_price=None
            exit_time=None
            duration_candles=0
            outcome="TIME"
            holding_limit=min(cfg.max_holding_candles,plan.time_stop_candles)
            end=min(len(candles),i+1+holding_limit)
            for j in range(i+1,end):
                bar=candles.iloc[j]
                high,low,close=float(bar.high),float(bar.low),float(bar.close)
                bar_open=float(bar.open)
                risk=max(actual_risk,1e-12)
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
                        exit_price=_stop_fill_price(stop,bar_open,signal.direction)
                        net+=_leg_return(entry,exit_price,signal.direction,remaining,cfg)
                        remaining=0; outcome="SL"; exit_time=bar.open_time; duration_candles=j-i; break
                    if target_hit:
                        net+=_leg_return(entry,plan.target_1,signal.direction,0.5,cfg)
                        remaining=0.5; t1_done=True; stop=entry
                        be_hit=(low<=entry) if signal.direction=="LONG" else (high>=entry)
                        if be_hit:
                            exit_price=entry
                            net+=_leg_return(entry,exit_price,signal.direction,remaining,cfg)
                            remaining=0; outcome="T1_BE"; exit_time=bar.open_time; duration_candles=j-i; break
                        if t2_hit:
                            exit_price=plan.target_2
                            net+=_leg_return(entry,exit_price,signal.direction,remaining,cfg)
                            remaining=0; outcome="T2"; exit_time=bar.open_time; duration_candles=j-i; break
                else:
                    if stop_hit:
                        exit_price=_stop_fill_price(stop,bar_open,signal.direction)
                        net+=_leg_return(entry,exit_price,signal.direction,remaining,cfg)
                        remaining=0; outcome="T1_BE"; exit_time=bar.open_time; duration_candles=j-i; break
                    if t2_hit:
                        exit_price=plan.target_2
                        net+=_leg_return(entry,exit_price,signal.direction,remaining,cfg)
                        remaining=0; outcome="T2"; exit_time=bar.open_time; duration_candles=j-i; break
                if j==end-1:
                    # Do not count a trade as a completed time-stop if the dataset ends
                    # before its full holding window; this is right-censored data.
                    if end < i+1+holding_limit:
                        break
                    exit_price=close
                    net+=_leg_return(entry,exit_price,signal.direction,remaining,cfg)
                    remaining=0; outcome="TIME"; exit_time=bar.open_time; duration_candles=j-i
            if exit_price is None:
                continue
            trades.append({"engine":signal.engine,"symbol":symbol,"direction":signal.direction,
                           "signal_time":signal.candle_time.isoformat(),"entry_time":candles.open_time.iloc[i+1].isoformat(),
                           "exit_candle_open_time":pd.Timestamp(exit_time).isoformat(),"duration_candles":duration_candles,
                           "entry":entry,"exit":exit_price,"outcome":outcome,"net_return":net,
                           "mfe_r":mfe,"mae_r":mae,"t1_hit":t1_done})
    if not trades:
        return {"trades":[],"trade_count":0,"win_rate":0.0,"net_expectancy":0.0,"profit_factor":0.0,"max_drawdown":0.0}
    returns=[t["net_return"] for t in trades]
    wins=[x for x in returns if x>0]; losses=[x for x in returns if x<0]
    pf=sum(wins)/abs(sum(losses)) if losses else None
    equity=peak=1.0; max_dd=0.0
    for ret in returns:
        equity*=1+ret; peak=max(peak,equity); max_dd=max(max_dd,(peak-equity)/peak)
    return {"trades":trades,"trade_count":len(trades),"win_rate":len(wins)/len(returns),
            "net_expectancy":sum(returns)/len(returns),"profit_factor":pf,"max_drawdown":max_dd}

from dataclasses import dataclass, asdict
import pandas as pd
from engines import evaluate_symbol

@dataclass
class BacktestConfig:
    fee_rate: float = 0.0005
    slippage_rate: float = 0.0002
    max_holding_candles: int = 8

def run_backtest(symbol: str, candles: pd.DataFrame, config: BacktestConfig=BacktestConfig()):
    trades=[]
    # At each historical close, only the prefix available at that time is evaluated.
    for i in range(80,len(candles)-1):
        prefix=candles.iloc[:i+1].copy()
        for signal in evaluate_symbol(symbol,prefix):
            plan=signal.plan
            if plan is None: continue
            entry=float(candles.open.iloc[i+1])
            slip=entry*(1+config.slippage_rate if signal.direction=="LONG" else 1-config.slippage_rate)
            risk=abs(slip-plan.stop_loss)
            if risk<=0: continue
            exit_price=None; outcome="TIME"
            end=min(len(candles),i+1+config.max_holding_candles)
            for j in range(i+1,end):
                bar=candles.iloc[j]
                if signal.direction=="LONG":
                    stop_hit=bar.low<=plan.stop_loss
                    t1_hit=bar.high>=plan.target_1
                    t2_hit=bar.high>=plan.target_2
                else:
                    stop_hit=bar.high>=plan.stop_loss
                    t1_hit=bar.low<=plan.target_1
                    t2_hit=bar.low<=plan.target_2
                if stop_hit:
                    exit_price=plan.stop_loss; outcome="SL"; break
                if t2_hit:
                    exit_price=plan.target_2; outcome="T2"; break
                if t1_hit:
                    exit_price=plan.target_1; outcome="T1"; break
            if exit_price is None: exit_price=float(candles.close.iloc[end-1])
            gross=(exit_price-slip)*(1 if signal.direction=="LONG" else -1)/slip
            net=gross-2*config.fee_rate-2*config.slippage_rate
            trades.append({"engine":signal.engine,"symbol":symbol,"direction":signal.direction,
                           "entry":slip,"exit":exit_price,"outcome":outcome,"net_return":net})
    if not trades: return {"trades":[],"trade_count":0,"win_rate":0.0,"net_expectancy":0.0,"profit_factor":0.0}
    returns=[t["net_return"] for t in trades]
    wins=[x for x in returns if x>0]; losses=[x for x in returns if x<0]
    pf=sum(wins)/abs(sum(losses)) if losses else float("inf")
    return {"trades":trades,"trade_count":len(trades),"win_rate":len(wins)/len(returns),
            "net_expectancy":sum(returns)/len(returns),"profit_factor":pf}

"""Chronological train/test report for one symbol's 5m OHLCV CSV.

CSV columns: open_time, open, high, low, close, volume.
Indicators are calculated causally on the complete history; trade signals are
classified by their signal timestamp, with earlier candles retained as warmup.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

import pandas as pd

from backtest import BacktestConfig, run_backtest
from indicators import validate_frame
from config import settings


def metrics(trades):
    trades=sorted(trades,key=lambda t:t["signal_time"])
    returns=[float(t["net_return"]) for t in trades]
    wins=[x for x in returns if x>0]
    losses=[x for x in returns if x<0]
    gains=sum(wins)
    loss_abs=abs(sum(losses))
    equity=peak=1.0
    max_dd=0.0
    for value in returns:
        equity*=1.0+value
        peak=max(peak,equity)
        max_dd=max(max_dd,(peak-equity)/peak if peak else 0.0)
    return {
        "trade_count":len(returns),
        "win_rate":len(wins)/len(returns) if returns else 0.0,
        "net_expectancy":sum(returns)/len(returns) if returns else 0.0,
        "profit_factor":gains/loss_abs if loss_abs else None,
        "max_drawdown":max_dd,
        "average_win":sum(wins)/len(wins) if wins else 0.0,
        "average_loss":sum(losses)/len(losses) if losses else 0.0,
    }


def grouped_metrics(trades, key):
    groups=defaultdict(list)
    for trade in trades:
        groups[trade[key]].append(trade)
    return {name:metrics(rows) for name,rows in sorted(groups.items())}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--csv",required=True)
    parser.add_argument("--symbol",required=True)
    parser.add_argument("--train-fraction",type=float,default=0.70)
    parser.add_argument("--fee-rate",type=float,default=settings.taker_fee_rate)
    parser.add_argument("--slippage-rate",type=float,default=settings.slippage_rate)
    parser.add_argument("--output",default="walk_forward_report.json")
    args=parser.parse_args()
    if not 0.5<=args.train_fraction<0.9:
        raise SystemExit("--train-fraction must be between 0.5 and 0.9")
    frame=pd.read_csv(args.csv)
    required={"open_time","open","high","low","close","volume"}
    missing=required-set(frame.columns)
    if missing:
        raise SystemExit(f"CSV missing columns: {sorted(missing)}")
    frame["open_time"]=pd.to_datetime(frame["open_time"],utc=True,errors="coerce")
    frame=frame.dropna(subset=["open_time"])
    frame=validate_frame(frame)
    split_idx=int(len(frame)*args.train_fraction)
    if split_idx<100 or len(frame)-split_idx<100:
        raise SystemExit("Need at least 100 candles in both chronological train and test sections")
    split_time=frame.open_time.iloc[split_idx]
    backtest_result=run_backtest(args.symbol,frame,BacktestConfig(
        fee_rate=args.fee_rate,slippage_rate=args.slippage_rate
    ))
    trades=backtest_result["trades"]
    train=[t for t in trades if pd.Timestamp(t["signal_time"])<split_time]
    test=[t for t in trades if pd.Timestamp(t["signal_time"])>=split_time]
    report={
        "symbol":args.symbol,
        "candles":len(frame),
        "first_candle_utc":frame.open_time.iloc[0].isoformat(),
        "last_candle_utc":frame.open_time.iloc[-1].isoformat(),
        "split_time_utc":split_time.isoformat(),
        "train_fraction":args.train_fraction,
        "fees":args.fee_rate,
        "slippage":args.slippage_rate,
        "train":{"overall":metrics(train),"by_engine":grouped_metrics(train,"engine"),
                 "by_direction":grouped_metrics(train,"direction")},
        "out_of_sample":{"overall":metrics(test),"by_engine":grouped_metrics(test,"engine"),
                         "by_direction":grouped_metrics(test,"direction")},
        "warning":"Descriptive chronological replay only; not a profitability guarantee or parameter optimizer.",
    }
    Path(args.output).write_text(json.dumps(report,indent=2,allow_nan=False),encoding="utf-8")
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__=="__main__":
    main()

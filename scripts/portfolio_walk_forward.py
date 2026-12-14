"""Multi-symbol chronological walk-forward report for Bot C.

Input: one completed 5m OHLCV CSV per symbol, named <CoinDCX-pair>.csv.
Portfolio statistics are an unweighted signal/trade-event sequence proxy; they
are not an account-level simulation with position sizing or capital constraints.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

import pandas as pd

from backtest import BacktestConfig, run_backtest
from config import settings
from indicators import validate_frame


def metrics(trades):
    rows=sorted(trades,key=lambda x:(x["exit_candle_open_time"],x["symbol"],x["engine"],x["direction"]))
    returns=[float(x["net_return"]) for x in rows]
    wins=[x for x in returns if x>0]
    losses=[x for x in returns if x<0]
    equity=peak=1.0
    max_dd=0.0
    for value in returns:
        equity*=1.0+value
        peak=max(peak,equity)
        max_dd=max(max_dd,(peak-equity)/peak if peak else 0.0)
    return {
        "trade_count":len(rows),
        "win_rate":len(wins)/len(rows) if rows else 0.0,
        "net_expectancy":sum(returns)/len(rows) if rows else 0.0,
        "profit_factor":sum(wins)/abs(sum(losses)) if losses else None,
        "max_drawdown":max_dd,
        "average_win":sum(wins)/len(wins) if wins else 0.0,
        "average_loss":sum(losses)/len(losses) if losses else 0.0,
        "sum_of_trade_returns":sum(returns),
    }


def group_metrics(trades,key):
    groups=defaultdict(list)
    for trade in trades: groups[trade[key]].append(trade)
    return {str(k):metrics(v) for k,v in sorted(groups.items())}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--input-dir",required=True,help="Directory containing one <CoinDCX-pair>.csv per symbol")
    parser.add_argument("--pattern",default="*.csv")
    parser.add_argument("--train-fraction",type=float,default=0.70)
    parser.add_argument("--fee-rate",type=float,default=settings.taker_fee_rate)
    parser.add_argument("--slippage-rate",type=float,default=settings.slippage_rate)
    parser.add_argument("--output",default="bot_c_portfolio_walk_forward.json")
    args=parser.parse_args()
    if not 0.5<=args.train_fraction<0.9:
        raise SystemExit("--train-fraction must be between 0.5 and 0.9")
    files=sorted(Path(args.input_dir).glob(args.pattern))
    if not files: raise SystemExit(f"No CSV files matched {args.pattern!r} in {args.input_dir}")
    all_train=[]; all_test=[]; all_trades=[]; per_symbol={}
    for path in files:
        symbol=path.stem.upper()
        frame=pd.read_csv(path)
        required={"open_time","open","high","low","close","volume"}
        missing=required-set(frame.columns)
        if missing: raise SystemExit(f"{path}: missing columns {sorted(missing)}")
        frame["open_time"]=pd.to_datetime(frame["open_time"],utc=True,errors="coerce")
        frame=validate_frame(frame)
        split_idx=int(len(frame)*args.train_fraction)
        if split_idx<100 or len(frame)-split_idx<100:
            raise SystemExit(f"{path}: need at least 100 candles in both train and test sections")
        split_time=frame.open_time.iloc[split_idx]
        result=run_backtest(symbol,frame,BacktestConfig(
            fee_rate=args.fee_rate,slippage_rate=args.slippage_rate))
        trades=result["trades"]
        train=[t for t in trades if pd.Timestamp(t["signal_time"])<split_time]
        test=[t for t in trades if pd.Timestamp(t["signal_time"])>=split_time]
        all_train.extend(train); all_test.extend(test); all_trades.extend(trades)
        per_symbol[symbol]={
            "candles":len(frame),"first_candle_utc":frame.open_time.iloc[0].isoformat(),
            "last_candle_utc":frame.open_time.iloc[-1].isoformat(),"split_time_utc":split_time.isoformat(),
            "train":metrics(train),"out_of_sample":metrics(test)}
    all_trades.sort(key=lambda x:(x["exit_candle_open_time"],x["symbol"],x["engine"],x["direction"]))
    report={
        "symbols":sorted(per_symbol),"symbol_count":len(per_symbol),
        "train_fraction":args.train_fraction,"fees":args.fee_rate,"slippage":args.slippage_rate,
        "portfolio_method":"Unweighted independent signal/trade-event sequence. No concurrent-position sizing, capital cap, or cross-engine suppression is modeled; portfolio drawdown is a descriptive proxy, not an account equity curve.",
        "train":{"overall":metrics(all_train),"by_engine":group_metrics(all_train,"engine"),
                 "by_symbol":group_metrics(all_train,"symbol"),"by_direction":group_metrics(all_train,"direction")},
        "out_of_sample":{"overall":metrics(all_test),"by_engine":group_metrics(all_test,"engine"),
                         "by_symbol":group_metrics(all_test,"symbol"),"by_direction":group_metrics(all_test,"direction")},
        "all_sample":{"overall":metrics(all_trades),"by_engine":group_metrics(all_trades,"engine"),
                      "by_symbol":group_metrics(all_trades,"symbol"),"by_direction":group_metrics(all_trades,"direction")},
        "per_symbol":per_symbol,
        "warning":"Chronological descriptive replay only; no profitability guarantee, parameter optimizer, or account-level portfolio simulation."
    }
    Path(args.output).write_text(json.dumps(report,indent=2,allow_nan=False),encoding="utf-8")
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__=="__main__": main()

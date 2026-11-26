#!/usr/bin/env python3
"""日本企業の店頭（OTC）ADR の日足を Yahoo（yfinance・無料）から取る。ADR ページの「東証との価格比較」用。

2026-11-24 作成。対象は tickers/adr_tse_otc.csv（us,tse）。NYSE 上場の ADR（TM・SONY など）は通常の株価データを使うのでここには入れない。
毎回、過去1年分を取り直して data/otc_adr/<ティッカー>.csv（date,open,high,low,close,volume。分割・配当調整済み）に保存する（約30秒）。
取れなかった銘柄は data/otc_adr/_failed.txt に書く。

使い方:  ~/株分析/.venv/bin/python fetch_otc_adr.py
"""
import csv
import time
from pathlib import Path

import pandas as pd
import yfinance as yf

BASE = Path(__file__).resolve().parent
OUT = BASE / "data" / "otc_adr"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    with open(BASE / "tickers" / "adr_tse_otc.csv", encoding="utf-8-sig") as f:
        syms = [r["us"].strip() for r in csv.DictReader(f) if r.get("us")]
    ok, fail = 0, []
    for i in range(0, len(syms), 50):
        batch = syms[i:i + 50]
        df = None
        for attempt in range(3):
            try:
                df = yf.download(batch, period="1y", auto_adjust=True, actions=False, group_by="ticker",
                                 threads=True, progress=False, timeout=30)
                break
            except Exception as e:
                print(f"  取得エラー（{e}）→ 再試行")
                time.sleep(10 * (attempt + 1))
        for s in batch:
            try:
                sub = df[s] if isinstance(df.columns, pd.MultiIndex) else df
                sub = sub.dropna(subset=["Close"])
            except Exception:
                sub = None
            if sub is None or sub.empty:
                fail.append(s)
                continue
            with open(OUT / f"{s}.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["date", "open", "high", "low", "close", "volume"])
                for d, r in sub.iterrows():
                    v = r.get("Volume")
                    w.writerow([d.strftime("%Y-%m-%d"), *(round(float(r[k]), 4) if pd.notna(r[k]) else "" for k in ("Open", "High", "Low", "Close")),
                                int(v) if pd.notna(v) else 0])
            ok += 1
    (OUT / "_failed.txt").write_text("\n".join(fail), encoding="utf-8")
    print(f"OTC ADR: {ok}/{len(syms)} 銘柄を取得" + (f"（取れなかった: {' '.join(fail)}）" if fail else ""))


if __name__ == "__main__":
    main()

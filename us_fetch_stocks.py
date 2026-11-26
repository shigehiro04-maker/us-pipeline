#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
米国上場の普通株（tickers/us_tickers.csv）の日足（始値・高値・安値・終値・出来高）を取得して CSV 保存する。
東証版 fetch_stocks.py の米国版。データ元は Yahoo Finance（yfinance・無料）。

使い方:
    python us_fetch_stocks.py --init                  # 過去10年分を一括取得（初回）
    python us_fetch_stocks.py --init --skip-existing  # 株価CSVが無い銘柄だけ取得（途中再開・新規上場）
    python us_fetch_stocks.py                         # 日次更新（直近10営業日を取り直して追記）
    python us_fetch_stocks.py --codes AAPL,MSFT       # 銘柄を指定
    python us_fetch_stocks.py --raw                   # 分割・配当の調整をしない実際の株価

株価は既定で「分割・配当調整済み」。日次更新では直近の取り直し分と保存済みの値を突き合わせ、
2%以上ずれた銘柄（分割・大きな配当があった銘柄）は10年分を取り直して系列の不連続を防ぐ。

出力:
    data/prices/<Yahooコード>.csv  date,open,high,low,close,volume   （ファイル名は銘柄コード。BRK.B は BRK.B.csv）
    data/daily/<YYYY-MM-DD>.csv    code,name,market,date,open,high,low,close,volume（その日の全銘柄）
    logs/fetch_<YYYY-MM-DD>.log
日付は米国東部時間の取引日。
"""
import argparse
import csv
import logging
import os
import sys
import time
from datetime import datetime, timedelta

import pandas as pd
import yfinance as yf

BASE = os.path.dirname(os.path.abspath(__file__))
PRICES = os.path.join(BASE, "data", "prices")
DAILY = os.path.join(BASE, "data", "daily")
TICKERS = os.path.join(BASE, "tickers", "us_tickers.csv")
MISSING = os.path.join(BASE, "tickers", "missing_prices.txt")
LOGS = os.path.join(BASE, "logs")
HEADER = ["date", "open", "high", "low", "close", "volume"]
BATCH = 100
SLEEP = 1.5
REFETCH_DIFF = 0.02   # 保存済み終値と2%以上ずれたら全期間を取り直す

os.makedirs(PRICES, exist_ok=True)
os.makedirs(DAILY, exist_ok=True)
os.makedirs(LOGS, exist_ok=True)
logging.basicConfig(
    level=logging.INFO, format="[%(asctime)s] %(message)s",
    handlers=[logging.FileHandler(os.path.join(LOGS, f"fetch_{datetime.now():%Y-%m-%d}.log"), encoding="utf-8"),
              logging.StreamHandler(sys.stdout)])
log = logging.info
logging.getLogger("yfinance").setLevel(logging.CRITICAL)


def ppath(sym):
    """株価CSVの置き場所。ファイル名は銘柄コード（BRK.B）に揃える（Yahooコード BRK-B ではない）"""
    return os.path.join(PRICES, Y2C.get(sym, sym) + ".csv")


Y2C = {}


def load_tickers(codes=None):
    with open(TICKERS, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        Y2C[r["yahoo"]] = r["code"]
    if codes:
        want = {c.strip().upper().replace(".", "-") for c in codes.split(",")}
        rows = [r for r in rows if r["yahoo"] in want] or [
            {"code": c, "yahoo": c, "name": c, "market": "", "adr": ""} for c in want]
    return rows


def fmt(v, nd=4):
    if v is None or pd.isna(v):
        return ""
    return f"{float(v):.{nd}f}".rstrip("0").rstrip(".")


def frame_rows(df):
    out = []
    for d, r in df.iterrows():
        if pd.isna(r.get("Close")):
            continue
        out.append([d.strftime("%Y-%m-%d"), fmt(r["Open"]), fmt(r["High"]), fmt(r["Low"]),
                    fmt(r["Close"]), str(int(r["Volume"])) if not pd.isna(r["Volume"]) else ""])
    return out


def read_csv(path):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return {r[0]: r for r in csv.reader(f) if r and r[0] != "date"}


def write_csv(path, rows_by_date):
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        for d in sorted(rows_by_date):
            w.writerow(rows_by_date[d])
    os.replace(tmp, path)


def download(symbols, raw, **kw):
    for attempt in range(4):
        try:
            df = yf.download(symbols, auto_adjust=not raw, actions=False, group_by="ticker",
                             threads=True, progress=False, timeout=30, **kw)
            return df
        except Exception as e:
            log(f"  取得エラー（{e}）→ {10 * (attempt + 1)}秒待って再試行")
            time.sleep(10 * (attempt + 1))
    return None


def per_symbol(df, sym, n):
    if df is None or df.empty:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        if sym not in df.columns.get_level_values(0):
            return None
        sub = df[sym]
    else:
        sub = df if n == 1 else None
    if sub is None:
        return None
    sub = sub.dropna(how="all")
    return sub if not sub.empty else None


def run(rows, mode, years, raw):
    syms = [r["yahoo"] for r in rows]
    ok, fail, refetch = 0, [], []
    start = (datetime.now() - timedelta(days=365 * years + 5)).strftime("%Y-%m-%d")
    for i in range(0, len(syms), BATCH):
        batch = syms[i:i + BATCH]
        if mode == "init":
            df = download(batch, raw, start=start)
        else:
            df = download(batch, raw, period="1mo")
        for s in batch:
            sub = per_symbol(df, s, len(batch))
            if sub is None:
                fail.append(s)
                continue
            path = ppath(s)
            new = {r[0]: r for r in frame_rows(sub)}
            if mode == "init":
                write_csv(path, new)
            else:
                old = read_csv(path)
                if not old:
                    refetch.append(s)
                    continue
                # 重なる日付の終値が大きくずれていたら（分割・大口配当）全期間取り直し
                common = [d for d in new if d in old]
                bad = False
                for d in common[:5]:
                    try:
                        a, b = float(old[d][4]), float(new[d][4])
                        if a and abs(b / a - 1) > REFETCH_DIFF:
                            bad = True
                            break
                    except ValueError:
                        pass
                if bad:
                    refetch.append(s)
                    continue
                old.update(new)
                write_csv(path, old)
            ok += 1
        log(f"  {min(i + BATCH, len(syms))}/{len(syms)} 銘柄（成功 {ok}・失敗 {len(fail)}）")
        time.sleep(SLEEP)
    if refetch:
        log(f"分割・配当でずれた／未取得の {len(refetch)} 銘柄を10年分取り直します")
        r2 = [r for r in rows if r["yahoo"] in set(refetch)]
        ok2, fail2 = run(r2, "init", years, raw)
        ok += ok2
        fail += fail2
    return ok, fail


def write_daily(rows):
    """各銘柄の最終行から、その日の全銘柄一覧を作る（最も多い最終日付を『その日』とする）"""
    last = {}
    for r in rows:
        p = ppath(r["yahoo"])
        if not os.path.exists(p):
            continue
        with open(p, "rb") as f:
            try:
                f.seek(-200, 2)
            except OSError:
                f.seek(0)
            line = f.read().decode("utf-8", "ignore").strip().splitlines()[-1].split(",")
        if line and line[0] != "date":
            last[r["code"]] = (r, line)
    if not last:
        return None
    from collections import Counter
    day = Counter(v[1][0] for v in last.values()).most_common(1)[0][0]
    out = os.path.join(DAILY, f"{day}.csv")
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["code", "name", "market", "date", "open", "high", "low", "close", "volume"])
        for code in sorted(last):
            r, l = last[code]
            if l[0] == day:
                w.writerow([code, r["name"], r["market"]] + l)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--skip-existing", action="store_true")
    ap.add_argument("--catchup", action="store_true", help="日次更新と同じ（互換用）")
    ap.add_argument("--years", type=int, default=10)
    ap.add_argument("--codes")
    ap.add_argument("--raw", action="store_true")
    a = ap.parse_args()

    rows = load_tickers(a.codes)
    if a.skip_existing:
        rows = [r for r in rows if not os.path.exists(ppath(r["yahoo"]))]
    mode = "init" if a.init else "update"
    log(f"開始: {len(rows)} 銘柄（{'過去%d年分' % a.years if mode == 'init' else '日次更新'}）")
    t0 = time.time()
    ok, fail = run(rows, mode, a.years, a.raw) if rows else (0, [])
    log(f"完了: 成功 {ok}・失敗 {len(fail)}（{(time.time() - t0) / 60:.1f}分）")
    if fail:
        log("失敗: " + ",".join(fail[:100]) + (" ..." if len(fail) > 100 else ""))
    out = write_daily(load_tickers())
    if out:
        log(f"その日の一覧: {out}")
    # 株価の無い銘柄を書き直す
    allr = load_tickers()
    miss = [r["yahoo"] for r in allr if not os.path.exists(ppath(r["yahoo"]))]
    with open(MISSING, "w", encoding="utf-8") as f:
        f.write("\n".join(miss) + ("\n" if miss else ""))
    return 0 if ok or not rows else 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
米国の株価CSVの点検と修正（run_daily.sh で us_fetch_stocks.py の直後に毎回呼ぶ）  2026-12-22 作成

なぜ必要か（2026-12-22 の全銘柄点検）:
  ・Yahoo が分割・併合より前の株価を直していない銘柄がある（EMBJ は 2026-11-16 の4分割で −76% の偽の急落になっていた）
  ・大きな特別配当などの調整で、昔の株価がマイナスや0になっている銘柄がある（NFE・CBIO・VATE・AVZO・DEC）

やること（通信は2の銘柄を取り直すときだけ）:
  1. 直近400日の分割・併合（fundamentals/shares_quote.csv の最終分割日）の前後4日に、分割比と同じ向き・同じ大きさ
     （直したあとの1日の変化が −45%〜+80% に収まる）の段差があれば、その日より前の株価を分割比で直す
  2. 0以下の株価がある銘柄は、配当を調整しない株価（分割だけ調整）で取り直す。それでも残る0以下の行は消す
  直す前の CSV は data/prices_backup/ に1銘柄1つだけ残す（公開しない）。

  python us_check_prices.py [--dry-run]
出力: fundamentals/verify/price_fix.csv
"""
import argparse
import os
import shutil
import signal
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
P = BASE / "data" / "prices"
BK = BASE / "data" / "prices_backup"
V = BASE / "fundamentals" / "verify"
PX = ["open", "high", "low", "close"]


def limit(sec):
    """通信が止まったまま戻らないことがあるので、sec 秒で打ち切る（0 で解除）"""
    def stop(*_):
        raise TimeoutError("時間切れ")
    signal.signal(signal.SIGALRM, stop)
    signal.alarm(sec)


def save(c, d, dry):
    if dry:
        return
    BK.mkdir(exist_ok=True)
    if (P / f"{c}.csv").exists():
        shutil.copy2(P / f"{c}.csv", BK / f"{c}.csv")
    d = d.copy()
    for k in PX:
        d[k] = d[k].map(lambda v: "" if pd.isna(v) else f"{v:.4f}".rstrip("0").rstrip("."))
    d["volume"] = d["volume"].map(lambda v: "" if pd.isna(v) else str(int(round(v))))
    d.to_csv(P / f"{c}.csv.tmp", index=False)
    (P / f"{c}.csv.tmp").replace(P / f"{c}.csv")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    t = pd.read_csv(BASE / "tickers" / "us_tickers.csv", dtype=str, keep_default_na=False)
    q = pd.read_csv(BASE / "fundamentals" / "shares_quote.csv", dtype=str, keep_default_na=False).drop_duplicates("コード").set_index("コード")
    since = (date.today() - timedelta(days=400)).isoformat()
    log, led = [], []
    for c, y in zip(t["code"], t["yahoo"]):
        p = P / f"{c}.csv"
        if not p.exists():
            continue
        d = pd.read_csv(p).astype({k: float for k in (*PX, "volume")})
        if (d[PX] <= 0).any().any():
            n = int((d[PX] <= 0).any(axis=1).sum())
            new = None
            if not a.dry_run:
                try:
                    import yfinance as yf
                    limit(60)
                    h = yf.download(y, start=str(d["date"].iloc[0]), auto_adjust=False, actions=False, progress=False, timeout=30)
                    if isinstance(h.columns, pd.MultiIndex):
                        h.columns = h.columns.get_level_values(0)
                    h = h.dropna(subset=["Close"])
                    if len(h) >= len(d) * 0.9:
                        new = pd.DataFrame({"date": h.index.strftime("%Y-%m-%d"), **{k: h[k.capitalize()].values for k in PX}, "volume": h["Volume"].values})
                except Exception as e:  # noqa
                    print(c, "取り直せません", str(e)[:80])
                finally:
                    limit(0)
            how = "配当を調整しない株価で取り直し" if new is not None else "0以下の行を削除"
            d = new if new is not None else d
            d = d[(d[PX] > 0).all(axis=1)].reset_index(drop=True)
            if len(d):
                save(c, d, a.dry_run)
                log.append((c, "0以下の株価", n, how))
        if len(d) < 3:
            continue
        r = d["close"] / d["close"].shift()
        ex, ra = q["最終分割日"].get(c, ""), q["最終分割比"].get(c, "")
        # 株数・分割の情報（shares_quote）は週1回の取得なので、直近30営業日に2.5倍超・0.4倍未満の段差があり、
        # それが載っていない銘柄だけ、分割の履歴を Yahoo に確かめる（CAN の 2026-12 の併合など。1日に数銘柄）
        w = [i for i in d.index[-30:] if i > 0 and (r[i] > 2.5 or r[i] < 0.4)]
        if w and not a.dry_run and not any(abs((pd.Timestamp(d["date"][i]) - pd.Timestamp(ex)).days) <= 4 for i in w if ex):
            try:
                import yfinance as yf
                limit(25)
                h = yf.Ticker(y).splits
                h = [(str(k.date()), float(v)) for k, v in h.items() if v > 0 and
                     any(abs((pd.Timestamp(d["date"][i]) - pd.Timestamp(k.date())).days) <= 4 for i in w)]
                if h:
                    ex, ra = h[-1][0], f"{h[-1][1]:g}:1"
            except Exception as e:  # noqa
                print(c, "分割の履歴を取れません", str(e)[:80])
            finally:
                limit(0)
        if not ex or ex < since or ":" not in ra:
            continue
        x, z = map(float, ra.split(":"))
        if not x or not z or x == z:
            continue
        f = z / x                       # 分割で株価が何倍になるはずか（4:1 なら 0.25、1:20 の併合なら 20）
        dd = (pd.to_datetime(d["date"]) - pd.Timestamp(ex)).dt.days
        hit = [i for i in d.index[1:] if -4 <= dd[i] <= 4 and 0.55 <= r[i] / f <= 1.8 and
               abs(np.log(r[i] / f)) < 0.5 * abs(np.log(r[i]))]      # 直すと段差が半分未満になるときだけ（直した銘柄を二重に直さない）
        if not hit or not (f >= 1.4 or f <= 0.72):
            continue
        i = min(hit, key=lambda k: abs(r[k] / f - 1))
        for k in PX:
            d.loc[: i - 1, k] = d.loc[: i - 1, k] * f
        d.loc[: i - 1, "volume"] = d.loc[: i - 1, "volume"] / f
        save(c, d, a.dry_run)
        led.append(dict(コード=c, 権利落ち日=ex, 株価の倍率=f))
        log.append((c, "分割の調整漏れ", d["date"][i], f"{ra}・1日の変化 {r[i] - 1:+.0%} → {r[i] / f - 1:+.0%}"))
    # 見つけた分割の台帳。us_fetch_fundamentals.py が、分割の前に取った株数を直すのに使う
    lp = BASE / "data" / "splits_found.csv"
    old = pd.read_csv(lp, dtype={"コード": str}, keep_default_na=False) if lp.exists() else pd.DataFrame(columns=["コード", "権利落ち日", "株価の倍率"])
    if led and not a.dry_run:
        pd.concat([old, pd.DataFrame(led)]).drop_duplicates(["コード", "権利落ち日"], keep="last").to_csv(lp, index=False)
    V.mkdir(exist_ok=True)
    pd.DataFrame(log, columns=["コード", "種類", "日付・行数", "直し方"]).to_csv(V / "price_fix.csv", index=False, encoding="utf-8-sig")
    print(f"株価の点検: 直した銘柄 {len(log)}")
    for x in log:
        print("  ", *x)


if __name__ == "__main__":
    main()
    sys.stdout.flush()
    os._exit(0)      # 通信の後始末で終わらないことがあるため

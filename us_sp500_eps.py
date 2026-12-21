#!/usr/bin/env python3
"""S&P500 採用銘柄の四半期純利益から、12ヶ月（TTM）利益の前四半期比を計算して公開フォルダに置く（通信なし）。
東証版のセクターローテーション（相場の四季）が、multpl.com の S&P500 EPS（公表が遅い）の続きを延ばすのに使う。2026-12-21
  出力: data/charts/sp500_eps.json  {"asof":…, "q":{"2026-09-30":{"g":前四半期比の倍率,"n":使った社数,"of":採用銘柄数}}}
  ・決算期のずれは S&P と同じく暦の四半期に寄せる（8〜10月末→7〜9月期 など）
  ・同じ会社どうしで比べる（5四半期そろう会社だけ）。採用銘柄の7割に満たない四半期は出さない
"""
import json
from datetime import date
from pathlib import Path

import pandas as pd

B = Path(__file__).resolve().parent
OUT = B / "data" / "charts" / "sp500_eps.json"
lists = {x["k"]: x["c"] for x in json.load(open(B / "data" / "index_members.json", encoding="utf-8"))["lists"]}
codes = set(lists["sp500"])
q = pd.read_csv(B / "fundamentals" / "fundamentals_by_quarter.csv", usecols=["コード", "四半期末", "通貨", "当期純利益"], parse_dates=["四半期末"])
q = q[q["コード"].isin(codes) & (q["通貨"] == "USD")].copy()
q["cq"] = q["四半期末"].map(lambda d: (d.year * 12 + d.month - 2) // 3)
p = q.pivot_table(index="cq", columns="コード", values="当期純利益", aggfunc="last")
old = {}
if OUT.exists():
    try:
        old = json.load(open(OUT, encoding="utf-8"))["q"]
    except Exception:
        pass
for c in p.index:
    need = list(range(c - 4, c + 1))
    if not set(need) <= set(p.index):
        continue
    x = p.loc[need].dropna(axis=1)
    if x.shape[1] < 0.7 * len(codes):
        continue
    prev, cur = x.iloc[:4].sum().sum(), x.iloc[1:].sum().sum()
    end = (pd.Timestamp(c // 4, (c % 4) * 3 + 3, 1) + pd.offsets.MonthEnd(0)).date()
    old[str(end)] = {"g": round(float(cur / prev), 5), "n": int(x.shape[1]), "of": len(codes)}
json.dump({"asof": str(date.today()), "q": dict(sorted(old.items()))}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
print("S&P500 の利益:", old)

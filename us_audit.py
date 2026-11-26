#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""取得状況の点検（通信なし）。市場別の銘柄数・株価の取得率と最終日・主要項目の取得率を表示し、
logs/audit_<日付>.txt に保存する。"""
import csv
import os
from collections import Counter, defaultdict
from datetime import date

BASE = os.path.dirname(os.path.abspath(__file__))


def rows(p):
    p = os.path.join(BASE, p)
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


out = []
say = out.append
tick = rows("tickers/us_tickers.csv")
say(f"対象銘柄: {len(tick)}（ADR {sum(1 for t in tick if t['adr'])}）・除外 {len(rows('tickers/us_excluded.csv'))}")

last = Counter()
nrows = []
miss = []
for t in tick:
    p = os.path.join(BASE, "data", "prices", t["code"] + ".csv")
    if not os.path.exists(p):
        miss.append(t["code"])
        continue
    with open(p, encoding="utf-8") as f:
        ls = f.read().strip().splitlines()
    nrows.append(len(ls) - 1)
    last[ls[-1].split(",")[0]] += 1
say(f"株価CSV: {len(tick) - len(miss)}/{len(tick)} 銘柄・最終日 {dict(last.most_common(3))}")
if nrows:
    say(f"  行数 中央値 {sorted(nrows)[len(nrows) // 2]}（10年≒2,515行）・上場10年未満 {sum(1 for n in nrows if n < 2400)} 銘柄")
if miss:
    say(f"  株価なし: {','.join(miss[:30])}")

lat = rows("fundamentals/fundamentals_latest.csv")
say(f"\n決算データ: {len(lat)}/{len(tick)} 銘柄")
by_mkt = defaultdict(lambda: [0, 0])
codes = {r["コード"] for r in lat}
for t in tick:
    by_mkt[t["market"]][1] += 1
    by_mkt[t["market"]][0] += t["code"] in codes
for m, (a, b) in sorted(by_mkt.items(), key=lambda x: -x[1][1]):
    say(f"  {m}: {a}/{b}（{a / b * 100:.1f}%）")
if lat:
    say("主要項目の取得率:")
    for k in ["業種", "時価総額", "売上高", "営業利益", "当期純利益", "EPS", "BPS", "PER", "PBR", "一株配当",
              "自己資本比率(%)", "流動比率(%)", "営業CF", "フリーCF", "有利子負債", "EBITDA", "最新四半期"]:
        n = sum(1 for r in lat if r.get(k) not in ("", None))
        say(f"  {k:<12} {n / len(lat) * 100:5.1f}%")
    old = sum(1 for r in lat if r["決算期"] and (date.today() - date.fromisoformat(r["決算期"])).days > 460)
    say(f"決算期が15か月以上前: {old} 銘柄")
    say(f"通貨: {dict(Counter(r['通貨'] for r in lat).most_common(8))}")
    say(f"指標の出どころ: {dict(Counter(r['指標の出どころ'] for r in lat))}")
    say(f"セクター: {dict(Counter(r['業種'] or '(なし)' for r in lat).most_common(12))}")

sq = rows("fundamentals/shares_quote.csv")
if sq:
    say(f"\n株数・空売り: {len(sq)} 銘柄（空売り残高あり {sum(1 for r in sq if r['空売り残高'])}）")
sh = rows("fundamentals/shareholders.csv")
say(f"大株主（機関上位10社）: {len({r['コード'] for r in sh})} 銘柄")
cal = rows("fundamentals/earnings_calendar.csv")
say(f"次回決算日あり: {sum(1 for r in cal if r['次回決算日'])} 銘柄")

text = "\n".join(out)
print(text)
os.makedirs(os.path.join(BASE, "logs"), exist_ok=True)
with open(os.path.join(BASE, "logs", f"audit_{date.today()}.txt"), "w", encoding="utf-8") as f:
    f.write(text + "\n")

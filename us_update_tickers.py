#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
米国上場の普通株の一覧（tickers/us_tickers.csv）を作る。run_daily.sh から毎日呼ばれる。

データ元は NASDAQ Trader の公式シンボル一覧（無料・登録不要、毎営業日更新）。
  nasdaqlisted.txt … NASDAQ 上場銘柄
  otherlisted.txt  … NYSE / NYSE American / NYSE Arca / Cboe など NASDAQ 以外

東証版と同じく「普通株だけ」を対象にする。
  除外: ETF、テスト銘柄、ワラント、ライツ、ユニット、優先株、社債・ノート類
  含む: 普通株、ADR（米国預託証券。市場名の後ろに「ADR」と付ける）
  ※ クローズドエンド型ファンドなど名前で見分けられないものは、us_fetch_profile.py が
    Yahoo の種別（quoteType）を見て us_tickers.csv から外す（tickers/us_excluded.csv）。

出力:
    tickers/us_tickers.csv      code,yahoo,name,market,adr   （code は取引所の表記 BRK.B、yahoo は BRK-B）
    tickers/missing_prices.txt  一覧にあって株価CSVが無い銘柄
    logs/tickers_changes.csv    追加・除外の履歴（日付,区分,コード,銘柄名,市場）
"""
import csv
import io
import os
import re
import sys
from datetime import date

import requests

BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "tickers", "us_tickers.csv")
EXCLUDED = os.path.join(BASE, "tickers", "us_excluded.csv")
MISSING = os.path.join(BASE, "tickers", "missing_prices.txt")
PRICES_DIR = os.path.join(BASE, "data", "prices")
CHANGES = os.path.join(BASE, "logs", "tickers_changes.csv")

URL_NASDAQ = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
URL_OTHER = "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt"
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}

NASDAQ_TIER = {"Q": "NASDAQ Global Select", "G": "NASDAQ Global Market", "S": "NASDAQ Capital Market"}
OTHER_EXCH = {"N": "NYSE", "A": "NYSE American", "P": "NYSE Arca", "Z": "Cboe BZX", "V": "IEX", "F": "NYSE Texas"}

# 名前にこれが入っていたら普通株ではない
NG = re.compile(
    r"\bwarrants?\b|\brights?\b|\bunits?\b|\bpreferred\b|\bpreference\b|\bnotes?\b(?! ?holdings)"
    r"|\bdebentures?\b|\bsubordinated\b|\bbonds?\b|\bbaby bond|\bfixed[- ]to[- ]floating\b"
    r"|\bdepositary shares,? each representing\b|\d+(\.\d+)?\s?%|\bseries [a-z]\b.*\bcumulative\b"
    r"|\bcumulative\b|\bperpetual\b|\bexchange[- ]traded\b|\betn\b|\bwhen[- ]issued\b"
    r"|\bcontingent value\b|\bescrow\b|\btrust units?\b|\bcapital securities\b",
    re.I)
ADR = re.compile(r"american depositary|\bADS\b|\bADR\b", re.I)


def get(url):
    r = requests.get(url, headers=HEADERS, timeout=60)
    r.raise_for_status()
    lines = [l for l in r.text.splitlines() if l and not l.startswith("File Creation Time")]
    return list(csv.DictReader(io.StringIO("\n".join(lines)), delimiter="|"))


SUFFIX = re.compile(
    r"\s*[-,]?\s*(\(The\)\s*)?((New|Class [A-Z]|Series [A-Z0-9]+|Subordinate|Voting|Non-?Voting|Registered)\s+)*"
    r"(Common Stock|Common Shares|Ordinary Shares|Common Units|Shares|American Depositary.*|ADS.*|Sponsored ADR.*"
    r"|Capital Stock|Stock|Class [A-Z])\b.*$", re.I)


def clean_name(n):
    # "Apple Inc. - Common Stock" → "Apple Inc."、"Alcoa Corporation Common Stock" → "Alcoa Corporation"
    n = re.split(r"\s+-\s+", n, maxsplit=1)[0]
    m = SUFFIX.sub("", n).strip(" ,-")
    return m if len(m) >= 2 else n.strip()


def build():
    rows = {}
    for r in get(URL_NASDAQ):
        sym, name = (r.get("Symbol") or "").strip(), (r.get("Security Name") or "").strip()
        if not sym or r.get("Test Issue") == "Y" or r.get("ETF") == "Y" or NG.search(name):
            continue
        if not re.fullmatch(r"[A-Z]{1,5}", sym):
            continue
        rows[sym] = {"code": sym, "yahoo": sym, "name": clean_name(name),
                     "market": NASDAQ_TIER.get(r.get("Market Category"), "NASDAQ"),
                     "adr": "1" if ADR.search(name) else ""}
    for r in get(URL_OTHER):
        sym, name = (r.get("ACT Symbol") or "").strip(), (r.get("Security Name") or "").strip()
        if not sym or r.get("Test Issue") == "Y" or r.get("ETF") == "Y" or NG.search(name):
            continue
        # BRK.B のような種類株は許可。$（優先株）や長い記号は除外
        if not re.fullmatch(r"[A-Z]{1,5}(\.[A-Z])?", sym):
            continue
        rows[sym] = {"code": sym, "yahoo": sym.replace(".", "-"), "name": clean_name(name),
                     "market": OTHER_EXCH.get(r.get("Exchange"), r.get("Exchange") or ""),
                     "adr": "1" if ADR.search(name) else ""}
    return rows


def main():
    try:
        rows = build()
    except Exception as e:
        print(f"一覧の取得に失敗（{e}）。保存済みのリストを使います", file=sys.stderr)
        return 1
    if len(rows) < 3000:
        print(f"件数が少なすぎます（{len(rows)}）。保存済みのリストを使います", file=sys.stderr)
        return 1
    # Yahoo の種別で除外済みの銘柄（ファンド等）は外したまま
    if os.path.exists(EXCLUDED):
        with open(EXCLUDED, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                rows.pop(r["code"], None)

    old = {}
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            old = {r["code"]: r for r in csv.DictReader(f)}

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["code", "yahoo", "name", "market", "adr"])
        w.writeheader()
        for k in sorted(rows):
            w.writerow(rows[k])

    if old:
        today = date.today().isoformat()
        added = [rows[k] for k in rows if k not in old]
        removed = [old[k] for k in old if k not in rows]
        if added or removed:
            new_file = not os.path.exists(CHANGES)
            with open(CHANGES, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new_file:
                    w.writerow(["日付", "区分", "コード", "銘柄名", "市場"])
                for r in added:
                    w.writerow([today, "追加", r["code"], r["name"], r["market"]])
                for r in removed:
                    w.writerow([today, "除外", r["code"], r["name"], r["market"]])
        print(f"追加 {len(added)} / 除外 {len(removed)}")

    missing = [r["yahoo"] for r in rows.values()
               if not os.path.exists(os.path.join(PRICES_DIR, r["yahoo"] + ".csv"))]
    with open(MISSING, "w", encoding="utf-8") as f:
        f.write("\n".join(missing) + ("\n" if missing else ""))

    from collections import Counter
    c = Counter(r["market"] for r in rows.values())
    print(f"普通株 {len(rows)} 銘柄（ADR {sum(1 for r in rows.values() if r['adr'])}）")
    for m, n in c.most_common():
        print(f"  {m}: {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

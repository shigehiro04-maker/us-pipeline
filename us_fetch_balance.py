#!/usr/bin/env python3
"""米国株の貸借対照表（年次・最大4期）を Yahoo Finance から取得し、東証版と同じ形の
fundamentals/balance_sheet.json を作る（無料・登録不要）。

東証版では有価証券報告書から取り出している「貸借対照表」グラフ（資産：現金・売上債権・棚卸資産・
その他流動・有形固定・その他固定／負債・純資産：仕入債務・その他流動負債・固定負債・その他純資産・株主資本）
を、米国株でも出すためのもの。

  ~/株分析/.venv/bin/python us_fetch_balance.py                 # 30日以上前の銘柄と、決算を取り直した銘柄だけ
  ~/株分析/.venv/bin/python us_fetch_balance.py --refresh       # 全銘柄（約30分）
  ~/株分析/.venv/bin/python us_fetch_balance.py --rebuild-only  # 通信せず JSON だけ作り直す
  ~/株分析/.venv/bin/python us_fetch_balance.py --codes AAPL,MSFT

出力
  fundamentals/raw_bs/<Yahooコード>.json   取得したままのデータ（キャッシュ）
  fundamentals/balance_sheet.json          {コード: {期末日: {ta, ca, cl, tl, na, eq, cash, recv, inv, ppe, pay, std, ccy}}}
                                           金額は財務の通貨のまま（ドル換算は us_prepare_site.py が site_usd/ に作る）
"""
from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import us_fetch_fundamentals as uf   # 取得の仕組み（セッション・間隔・429 の扱い）は決算の取得と共通

BASE = Path(__file__).resolve().parent
RAW = BASE / "fundamentals" / "raw_bs"
OUT = BASE / "fundamentals" / "balance_sheet.json"

KEYS = ["TotalAssets", "CurrentAssets", "CashCashEquivalentsAndShortTermInvestments", "CashAndCashEquivalents",
        "AccountsReceivable", "Receivables", "Inventory", "NetPPE",
        "CurrentLiabilities", "AccountsPayable", "Payables", "TotalLiabilitiesNetMinorityInterest",
        "StockholdersEquity", "TotalEquityGrossMinorityInterest"]


def fetch(sym, pacer):
    p = uf.ts_request(sym, ",".join(f"annual{k}" for k in KEYS), pacer)
    return {"timeseries": {"result": (p or {}).get("timeseries", {}).get("result") or []}}


def first(r, *ks):
    for k in ks:
        if r.get(k) is not None:
            return r[k]
    return None


def to_rows(payload):
    ann = uf.parse_payload(payload)["annual"]
    out = {}
    for end, r in sorted(ann.items()):
        ta = r.get("TotalAssets")
        if not ta:
            continue
        out[end] = {k: v for k, v in {
            "ta": ta, "ca": r.get("CurrentAssets"), "cl": r.get("CurrentLiabilities"),
            "tl": r.get("TotalLiabilitiesNetMinorityInterest"),
            "na": first(r, "TotalEquityGrossMinorityInterest", "StockholdersEquity"),
            "eq": r.get("StockholdersEquity"),
            "cash": first(r, "CashCashEquivalentsAndShortTermInvestments", "CashAndCashEquivalents"),
            "recv": first(r, "AccountsReceivable", "Receivables"), "inv": r.get("Inventory"),
            "ppe": r.get("NetPPE"), "pay": first(r, "AccountsPayable", "Payables"),
            "std": "US", "ccy": r.get("__ccy")}.items() if v is not None}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--rebuild-only", action="store_true")
    ap.add_argument("--max-age-days", type=float, default=30)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--interval", type=float, default=0.35)
    ap.add_argument("--minutes", type=float, default=0, help="この分数で取得を打ち切る（0＝制限なし）。残りは次回")
    a = ap.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)
    uni = uf.load_universe(a.codes)

    if not a.rebuild_only:
        cutoff = time.time() - a.max_age_days * 86400

        def due(m):
            p = RAW / f"{m['yahoo']}.json"
            if a.refresh or a.codes or not p.exists():
                return True
            fr = uf.RAW_DIR / f"{m['yahoo']}.json"     # 決算を取り直した銘柄は貸借対照表も取り直す
            return p.stat().st_mtime < cutoff or (fr.exists() and fr.stat().st_mtime > p.stat().st_mtime)

        todo = [m for m in uni if due(m)]
        uf.log(f"貸借対照表の取得: {len(todo)} 銘柄（全 {len(uni)}）")
        pacer, ok, ng = uf.Pacer(a.interval), 0, []
        t_end = time.time() + a.minutes * 60 if a.minutes else None

        def job(m):
            if t_end and time.time() > t_end:
                return "skip"
            (RAW / f"{m['yahoo']}.json").write_text(json.dumps(fetch(m["yahoo"], pacer)))
            return "ok"

        with ThreadPoolExecutor(a.workers) as ex:
            futs = {ex.submit(job, m): m for m in todo}
            for i, f in enumerate(as_completed(futs), 1):
                try:
                    if f.result() == "ok":
                        ok += 1
                except Exception as e:
                    ng.append((futs[f]["code"], str(e)[:60]))
                if i % 500 == 0:
                    uf.log(f"  {i}/{len(todo)}（失敗 {len(ng)}）")
        uf.log(f"取得完了: 成功 {ok}・失敗 {len(ng)}" + (f"（例 {ng[:3]}）" if ng else ""))

    # JSON の組み立て（全銘柄。--codes のときも既存分は残す）
    allu = uf.load_universe()
    data = {}
    for m in allu:
        p = RAW / f"{m['yahoo']}.json"
        if p.exists():
            try:
                rows = to_rows(json.loads(p.read_text()))
            except Exception:
                continue
            if rows:
                data[m["code"]] = rows
    OUT.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    uf.log(f"貸借対照表: {len(data):,} 銘柄 → {OUT}")


if __name__ == "__main__":
    main()

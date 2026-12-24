#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
米国版：フリーCF の直し（2026-12-24 作成）

  python us_capex_fix.py --fetch   足りない会社だけ SEC から設備投資を取り、続けて直す（run_daily.sh。初回だけ約100社、以後は新しい期が出た会社だけ）
  python us_capex_fix.py           通信せず、保存済みの値で直す（run_site.sh の us_sec_fill.py の次）

Yahoo に設備投資の額が無い期は、フリーCF に営業CF がそのまま入っている（約5%）。
  1. SEC（companyfacts）に設備投資があれば  営業CF − 設備投資
  2. 無ければ、設備の大きい業種（エネルギー・素材・公益・資本財）で、営業CF が黒字・減価償却費が投資CF の4分の1以上の会社だけ  営業CF ＋ 投資CF
     （探鉱会社などは投資CF が定期預金や権利の買い取りなので代わりにならない）
  3. それ以外は、設備投資が無い・ごく小さい会社が多く、投資CF は有価証券の売買が中心なので、そのまま
金融・不動産は投資CF・設備投資の意味が違うので触らない。
保存: fundamentals/capex_sec.json（会社ごとの設備投資）、記録: fundamentals/verify/capex_fix.csv
"""
import argparse
import datetime as dt
import json
import os
import time

import pandas as pd

import us_sec_fill as sf

F, V = sf.F, sf.V
STORE = F / "capex_sec.json"
SKIP = {"Financial Services", "Real Estate"}
HEAVY = {"Energy", "Basic Materials", "Utilities", "Industrials"}
TAGS = ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets",
        "PaymentsToAcquireOilAndGasPropertyAndEquipment", "PaymentsToExploreAndDevelopOilAndGasProperties",
        "PaymentsToAcquireMiningAssets", "PaymentsToAcquireEquipmentOnLease", "PaymentsForCapitalImprovements",
        "PaymentsToAcquireOtherPropertyPlantAndEquipment", "PaymentsToAcquireOtherProductiveAssets",
        "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"]
num = lambda s: pd.to_numeric(s, errors="coerce")


def bad(d):
    o = num(d["営業CF"])
    return (num(d["フリーCF"]) == o) & (o != 0) & (num(d["投資CF"]) < 0) & d["業種"].notna() & ~d["業種"].isin(SKIP)


def pick(j):
    """設備投資の項目だけを {項目名: [[期首, 期末, 額, 提出日], …], 通貨} に"""
    out = {}
    for tax in ("us-gaap", "ifrs-full"):
        g = j.get("facts", {}).get(tax, {})
        for t in TAGS:
            for u, rows in g.get(t, {}).get("units", {}).items():
                b = {}
                for x in sorted(rows, key=lambda z: z["filed"]):
                    if x["end"] >= "2021-06" and x.get("start"):
                        b[(x["start"], x["end"])] = [x["val"], x["filed"]]
                if b:
                    out.setdefault(u, {})[t] = [[*k, *v] for k, v in b.items()]
    return out


def fetch(need, store):
    import requests
    h = sf.ua()
    if not h:
        print("SEC に名乗る連絡先が無いので取得しません")
        return
    r = requests.get("https://www.sec.gov/files/company_tickers.json", headers=h, timeout=60)
    r.raise_for_status()
    norm = lambda s: "".join(c for c in str(s).upper() if c.isalnum())
    cik = {}
    for x in r.json().values():
        cik.setdefault(norm(x["ticker"]), int(x["cik_str"]))
    today, n, t0 = dt.date.today().isoformat(), 0, time.monotonic()
    for c, end in sorted(need.items()):
        z = store.get(c)
        if z and (z["end"] >= end or z["got"] > (dt.date.today() - dt.timedelta(days=30)).isoformat()) and z["want"] >= end:
            continue
        if norm(c) not in cik:
            store[c] = dict(end="", want=end, got=today, d={})
            continue
        if time.monotonic() - t0 > 600:        # 10分で打ち切り、残りは次の回
            print("時間切れ。残りは次回")
            break
        time.sleep(0.15)
        try:
            q = requests.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik[norm(c)]:010d}.json", headers=h, timeout=60)
        except requests.RequestException as e:   # 1社の失敗で止めない（次の回にもう一度取る）
            print("取得できず", c, type(e).__name__)
            continue
        if q.status_code in (403, 429):        # 断られたら続けない
            print("SEC に断られたので取得をやめます", q.status_code)
            break
        if q.status_code not in (200, 404):
            continue
        d = pick(q.json()) if q.status_code == 200 else {}
        last = max((x[1] for u in d.values() for rows in u.values() for x in rows), default="")
        store[c] = dict(end=last, want=end, got=today, d=d)
        n += 1
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(store, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, STORE)
    print(f"設備投資を SEC から取得: {n} 社")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true")
    a = ap.parse_args()
    rk = dict(dtype={"コード": str}, encoding="utf-8-sig", low_memory=False, keep_default_na=False, na_values=[""])
    T = {p: pd.read_csv(F / p, **rk) for p in ("fundamentals_by_year.csv", "fundamentals_by_quarter.csv", "fundamentals_latest.csv")}
    dcol = {"fundamentals_by_year.csv": "決算期", "fundamentals_by_quarter.csv": "四半期末", "fundamentals_latest.csv": "決算期"}
    cur = dict(zip(T["fundamentals_latest.csv"]["コード"], T["fundamentals_latest.csv"]["通貨"]))
    try:
        store = json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        store = {}
    if a.fetch:
        y = T["fundamentals_by_year.csv"]
        fetch(y[bad(y)].groupby("コード")["決算期"].max().astype(str).to_dict(), store)
    fx, log = {}, []
    for p, d in T.items():
        if not {"営業CF", "投資CF", "フリーCF", "業種"} <= set(d.columns):
            continue
        da = num(d["減価償却費"]).fillna(0) if "減価償却費" in d else {}
        kind = "Q" if "quarter" in p else "Y"
        for i in d.index[bad(d)]:
            c, e = d.at[i, "コード"], str(d.at[i, dcol[p]])[:10]
            g = store.get(c, {}).get("d", {}).get(cur.get(c) or "USD", {})
            fc = fx.setdefault(c, sf.Facts({"g": g, "sh": []}))
            v = next((x for x in (fc.flow(t, e, kind) for t in TAGS if t in g) if x is not None and x > 0), None)
            o, ic = float(d.at[i, "営業CF"]), float(d.at[i, "投資CF"])
            if v is not None:
                new, how = o - v, "SEC の設備投資"
            elif d.at[i, "業種"] in HEAVY and o > 0 and da.get(i, 0) >= 0.25 * -ic:
                new, how = o + ic, "営業CF＋投資CF"
            else:
                continue
            d.at[i, "フリーCF"] = new
            log.append(dict(表=p, コード=c, 銘柄名=d.at[i, "銘柄名"], 期末=e, 直す前=o, 直した後=new, 投資CF=ic, 方法=how))
        d.to_csv(F / (p + ".tmp"), index=False, encoding="utf-8-sig")
        os.replace(F / (p + ".tmp"), F / p)
    V.mkdir(exist_ok=True)
    if log or a.fetch:
        pd.DataFrame(log, columns=["表", "コード", "銘柄名", "期末", "直す前", "直した後", "投資CF", "方法"]).to_csv(V / "capex_fix.csv", index=False, encoding="utf-8-sig")
    z = pd.DataFrame(log)
    print("フリーCF を直した:", 0 if z.empty else z.groupby(["表", "方法"]).size().to_dict())


if __name__ == "__main__":
    main()

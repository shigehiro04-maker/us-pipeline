#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
米国版の決算を SEC（米証券取引委員会）の公式データで点検し、足りない期を補い、誤りを直す  2026-12-22 作成

  python us_sec_fill.py --fetch   必要な会社だけ SEC から取り、続けて直す（run_daily.sh で毎回。初回だけ数分、以後は数十秒）
  python us_sec_fill.py           通信せず、保存済みのデータで直す（run_site.sh の最初）

なぜ必要か（2026-12-22 の全銘柄点検）:
  ・Yahoo の決算表は反映が遅い。NVDA・AVGO・WMT など 358社で、SEC に提出済みの期がまだ無かった（取り直しても 0/45社）
  ・自己資本に優先株などを含めた値・SPAC の負債込みの合計が入っている会社、別会社だったころの純利益が入っている会社がある

やり方:
  1. data/ai_yosou/ext/sec.parquet（AI予想が毎日更新する SEC の要約）と表を比べ、期が足りない会社・5%超ずれる会社を選ぶ
  2. その会社だけ companyfacts を取り、必要な項目だけ fundamentals/raw_sec/<コード>.json.gz に保存（新しい提出があるまで使い回す）
  3. SEC の項目名は会社ごとに違うので、過去の期で Yahoo の表と値が合う項目名をその会社の「対応する項目」とし、新しい期を足す。
     売上高・純利益のどちらかに合う項目名が無い会社は足さずに「要確認」に出す
  4. 既にある期は、総資産が SEC と合う（＝同じ会社の同じ期）ときだけ、自己資本・純利益（総売上高が Yahoo に無い会社は売上高も）を直す
Yahoo が追いつけば、その期は自然に Yahoo の値になる。財務が USD の会社だけが対象（外国企業は 10-Q・10-K を出さない）。

連絡先: SEC の決まりどおり名乗って取る（AI予想・センチメントと同じ SEC_CONTACT ／ sentiment/sec_contact.txt）。1秒に8件以下。
出力: fundamentals/verify/sec_fix.csv（足した・直した値）・sec_review.csv（要確認）
"""
import argparse
import csv
import datetime as dt
import gzip
import json
import os
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
F = BASE / "fundamentals"
V = F / "verify"
RAW = F / "raw_sec"
SEC = BASE / "data" / "ai_yosou" / "ext" / "sec.parquet"

# 表の項目 → SEC の項目名の候補（先にあるものを優先）
FLOW = {
    "売上高": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "RevenueFromContractWithCustomerIncludingAssessedTax",
              "RevenuesNetOfInterestExpense", "SalesRevenueNet", "RegulatedAndUnregulatedOperatingRevenue", "OperatingLeaseLeaseIncome",
              "RealEstateRevenueNet", "InterestAndDividendIncomeOperating"],
    "売上原価": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization"],
    "売上総利益": ["GrossProfit"],
    "営業利益": ["OperatingIncomeLoss"],
    "税引前利益": ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
               "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
               "IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic"],
    "当期純利益": ["NetIncomeLossAvailableToCommonStockholdersBasic", "NetIncomeLoss", "ProfitLoss"],
    "営業CF": ["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
    "投資CF": ["NetCashProvidedByUsedInInvestingActivities", "NetCashProvidedByUsedInInvestingActivitiesContinuingOperations"],
    "財務CF": ["NetCashProvidedByUsedInFinancingActivities", "NetCashProvidedByUsedInFinancingActivitiesContinuingOperations"],
    "減価償却費": ["DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet", "DepreciationAndAmortization", "Depreciation"],
    "支払利息": ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"],
    "_設備投資": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "_配当": ["PaymentsOfDividends", "PaymentsOfDividendsCommonStock"],
    "EPS": ["EarningsPerShareBasic", "EarningsPerShareBasicAndDiluted", "EarningsPerShareDiluted"],
}
STOCK = {
    "総資産": ["Assets"],
    "自己資本": ["StockholdersEquity", "PartnersCapital", "MembersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    "流動資産": ["AssetsCurrent"],
    "流動負債": ["LiabilitiesCurrent"],
    "現金同等物": ["CashCashEquivalentsAndShortTermInvestments", "CashAndCashEquivalentsAtCarryingValue"],
}
TAGS = {t for v in (*FLOW.values(), *STOCK.values()) for t in v}
NI_TAGS = FLOW["当期純利益"]
D = lambda s: dt.date.fromisoformat(s).toordinal()


def ok(*v):
    return all(x is not None and not pd.isna(x) for x in v)


def rd(v, n=2):
    return None if not ok(v) or np.isinf(v) else round(float(v), n)


def div(a, b, k=1.0):
    return a / b * k if ok(a, b) and b else None


def near(a, b, tol=0.01):
    return ok(a, b) and abs(a - b) <= max(abs(b) * tol, 1500)


def month_end(d):
    """52・53週決算の期末（10/25・11/1 など）を、Yahoo と同じ月末の書き方にそろえる"""
    t = pd.Timestamp(d)
    if t.day <= 7:
        t = t - pd.Timedelta(days=t.day)
    return (t + pd.offsets.MonthEnd(0)).strftime("%Y-%m-%d")


# ---------------------------------------------------------------- 取得
def ua():
    c = os.environ.get("SEC_CONTACT")
    if not c:
        p = BASE / "sentiment" / "sec_contact.txt"
        c = p.read_text().splitlines()[0].strip() if p.exists() else ""
    return {"User-Agent": "kabu-analysis " + c} if c else None


def slim(j):
    out = {"g": {}, "sh": []}
    g = j.get("facts", {}).get("us-gaap", {})
    for t in TAGS:
        for u, rows in g.get(t, {}).get("units", {}).items():
            if not u.startswith("USD"):
                continue
            # 同じ期の値が書類によって違うことがある（会計基準の変更で組み替えた期首残高、まれに誤記）。
            # いちばん多くの書類に載っている値を使い、同数なら新しい書類の値を使う
            best = {}
            for x in rows:
                if x["end"] >= "2021-06" and x.get("form", "")[:4] in ("10-Q", "10-K"):
                    z = best.setdefault((x.get("start", ""), x["end"]), {}).setdefault(x["val"], [0, ""])
                    z[0] += 1
                    z[1] = max(z[1], x["filed"])
            if best:
                out["g"][t] = [[*k, *max(((v, n, f) for v, (n, f) in b.items()), key=lambda q: (q[1], q[2]))[::2]] for k, b in best.items()]
    for u, rows in j.get("facts", {}).get("dei", {}).get("EntityCommonStockSharesOutstanding", {}).get("units", {}).items():
        out["sh"] = [[x["end"], x["val"], x["filed"]] for x in rows[-8:]]
    return out


def fetch(codes, filed):
    import requests
    h = ua()
    if not h:
        print("SEC に名乗る連絡先が無いので取得しません（保存済みのデータで続行）")
        return
    RAW.mkdir(exist_ok=True)
    norm = lambda s: "".join(c for c in str(s).upper() if c.isalnum())
    r = requests.get("https://www.sec.gov/files/company_tickers.json", headers=h, timeout=60)
    r.raise_for_status()
    cik = {}
    for x in r.json().values():
        cik.setdefault(norm(x["ticker"]), int(x["cik_str"]))
    todo = []
    for c in codes:
        p = RAW / f"{c}.json.gz"
        if norm(c) not in cik:
            continue
        if p.exists() and dt.date.fromtimestamp(p.stat().st_mtime).isoformat() > filed.get(c, ""):
            continue
        todo.append(c)
    lock, nxt, stat, stop = threading.Lock(), [time.monotonic()], Counter(), threading.Event()

    def job(c):
        if stop.is_set():
            return
        with lock:
            t = max(time.monotonic(), nxt[0])
            nxt[0] = t + 0.14
        time.sleep(max(0, t - time.monotonic()))
        try:
            q = requests.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik[norm(c)]:010d}.json", headers=h, timeout=60)
            if q.status_code in (403, 429):       # 断られたら続けない
                stop.set()
            if q.status_code != 200:
                stat[f"HTTP {q.status_code}"] += 1
                return
            with gzip.open(RAW / f"{c}.json.gz", "wt") as f:
                json.dump(slim(q.json()), f)
            stat["成功"] += 1
        except Exception as e:  # noqa
            stat[type(e).__name__] += 1

    with ThreadPoolExecutor(4) as ex:
        list(ex.map(job, todo))
    print(f"SEC から取得: 対象 {len(todo)} 社 {dict(stat)}")


# ---------------------------------------------------------------- SEC の値を期ごとに引く
class Facts:
    def __init__(self, j):
        self.g, self.sh = j["g"], j["sh"]
        self.memo = {}

    def flow(self, tag, end, kind):
        """end で終わる年度（kind=Y）・四半期（Q）の値。四半期は 3か月の値、無ければ累計どうしの差"""
        k = (tag, end, kind)
        if k not in self.memo:
            self.memo[k] = self._flow(tag, end, kind)
        return self.memo[k]

    def _flow(self, tag, end, kind):
        e = D(end)
        rows = [(D(s), D(x), v) for s, x, v, _ in self.g.get(tag, []) if s]
        at = [(s, x, v) for s, x, v in rows if abs(x - e) <= 10]
        if kind == "Y":
            m = [v for s, x, v in at if 345 <= x - s <= 385]
            return m[-1] if m else None
        m = [v for s, x, v in at if 75 <= x - s <= 125]
        if m:
            return m[-1]
        for s, x, v in at:              # 累計（6・9・12か月）－ 1つ前の累計
            if x - s < 150:
                continue
            for s2, x2, v2 in rows:
                if abs(s2 - s) <= 3 and 75 <= x - x2 <= 125:
                    return v - v2
        return None

    def stock(self, tag, end):
        e = D(end)
        m = [v for s, x, v, _ in self.g.get(tag, []) if not s and abs(D(x) - e) <= 10]
        return m[-1] if m else None

    def ends(self, kind):
        """SEC にある期末（純利益か総資産のある期）"""
        out = set()
        for t in NI_TAGS:
            for s, x, v, _ in self.g.get(t, []):
                n = D(x) - D(s) if s else 0
                if kind == "Y" and 345 <= n <= 385 or kind == "Q" and (75 <= n <= 125 or n > 150):
                    out.add(x)
        return sorted(out)


def choose(fx, col, rows, kind, datecol):
    """過去の期で表の値といちばん合う SEC の項目名の並び。合うものが無ければ []"""
    get = (lambda t, e: fx.flow(t, e, kind)) if col in FLOW else fx.stock
    n = {}
    for t in (FLOW.get(col) or STOCK.get(col)):
        hit = sum(1 for r in rows if ok(r.get(col)) and near(r[col], get(t, r[datecol])))
        if hit:
            n[t] = hit
    order = list(FLOW.get(col) or STOCK.get(col))
    return sorted(n, key=lambda t: (-n[t], order.index(t)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true")
    a = ap.parse_args()
    if not SEC.exists():
        print("sec.parquet がありません（AI予想のデータ）。何もしません")
        return
    rk = dict(dtype={"コード": str}, encoding="utf-8-sig", low_memory=False, keep_default_na=False, na_values=[""])
    la = pd.read_csv(F / "fundamentals_latest.csv", **rk)
    by = pd.read_csv(F / "fundamentals_by_year.csv", **rk)
    bq = pd.read_csv(F / "fundamentals_by_quarter.csv", **rk)
    S = pd.read_parquet(SEC)
    S["code"] = S["code"].astype(str)
    S["end"], S["filed"] = S["end"].astype(str), S["filed"].astype(str)
    usd = set(la.loc[la["通貨"] == "USD", "コード"])
    S = S[S["code"].isin(usd)]
    filed = S.groupby("code")["filed"].max().to_dict()
    try:
        nototal = set(json.loads((F / "no_total_revenue.json").read_text()))
    except (OSError, ValueError):
        nototal = set()
    sub = lambda d: {c: g.to_dict("records") for c, g in d[d["コード"].isin(usd)].groupby("コード")}
    Y, Q = sub(by.sort_values("決算期", ascending=False)), sub(bq.sort_values("四半期末", ascending=False))

    # 1. SEC と比べて、期が足りない会社・ずれている会社を選ぶ
    want, why = {}, {}
    for c, g in S.groupby("code"):
        y, q = Y.get(c), Q.get(c)
        if not y:
            continue
        k = g[g["form"] == "10-K"]
        if len(k) and D(k["end"].max()) - D(y[0]["決算期"]) > 20:
            want.setdefault(c, set()).add("年度が足りない")
        if not q or D(g["end"].max()) - D(q[0]["四半期末"]) > 20:
            want.setdefault(c, set()).add("四半期が足りない")
        k = k[(pd.to_datetime(k["end"]) - pd.Timestamp(y[0]["決算期"])).abs().dt.days <= 10]
        if len(k):
            z = k.sort_values("filed").iloc[-1]
            for col, s in (("当期純利益", "ni"), ("自己資本", "eq"), ("総資産", "ta"), ("売上高", "rev")):
                if s == "rev" and c not in nototal:
                    continue        # 総売上高のある会社の売上は、項目名の選び方の違いなので照合しない
                if ok(y[0][col], z[s]) and abs(y[0][col] - z[s]) > max((0.005 if s == "rev" else 0.05) * abs(z[s]), 2e5):
                    want.setdefault(c, set()).add("値のずれ")
    print("SEC との照合:", len({r for r in S["code"]}), "社中、確認が要る会社", len(want),
          dict(Counter(x for v in want.values() for x in v)))
    if a.fetch:
        fetch(sorted(want), filed)

    log, review = [], []
    name = dict(zip(la["コード"], la["銘柄名"]))
    note = lambda c, per, k, x, y, w: log.append(dict(コード=c, 銘柄名=name.get(c), 期末=per, 項目=k, 直す前=x, 直した後=y, 内容=w))
    addY, addQ, chgY, chgQ, newfy = [], [], {}, {}, set()

    for c in sorted(want):
        p = RAW / f"{c}.json.gz"
        if not p.exists():
            review.append(dict(コード=c, 銘柄名=name.get(c), 内容="SEC のデータなし", 理由="・".join(sorted(want[c]))))
            continue
        with gzip.open(p, "rt") as f:
            fx = Facts(json.load(f))
        for kind, rows, dcol, chg, add in (("Y", Y[c], "決算期", chgY, addY), ("Q", Q.get(c, []), "四半期末", chgQ, addQ)):
            if not rows:
                continue
            use = {col: choose(fx, col, rows, kind, dcol) for col in (*FLOW, *STOCK)}
            # 2. 既にある期の誤り（総資産が合う期だけ）
            revfix = False
            for r in rows:
                e = r[dcol]
                ta = fx.stock("Assets", e)
                if not near(r["総資産"], ta, 0.03):
                    continue
                new = {}
                eq = next((v for v in (fx.stock(t, e) for t in STOCK["自己資本"][:3]) if v is not None), None)
                if ok(r["自己資本"], eq) and not near(r["自己資本"], eq, 0.03) and abs(r["自己資本"] - eq) > 2e5:
                    new["自己資本"] = eq
                vals = [fx.flow(t, e, kind) for t in NI_TAGS]
                if ok(r["当期純利益"]) and any(ok(v) for v in vals) and not any(near(r["当期純利益"], v, 0.03) for v in vals):
                    t = next((t for t in (use["当期純利益"] or NI_TAGS) if ok(fx.flow(t, e, kind))), None)
                    v = fx.flow(t, e, kind) if t else None
                    # SEC の1株利益×株数とも合うときだけ（種類株で利益を分ける会社などは、どちらも正しいので触らない）
                    eps = next((x for x in (fx.flow(q, e, kind) for q in FLOW["EPS"][:2]) if ok(x)), None)
                    est = eps * r["発行済株式数"] if ok(eps, r.get("発行済株式数")) else None
                    flip = ok(est, v) and est * v > 0 and r["当期純利益"] * v < 0      # 表だけ赤字・黒字が逆
                    if not (flip or (ok(est, v) and est * v > 0 and 0.75 <= est / v <= 1.35)):
                        v = None
                    if ok(v) and abs(v - r["当期純利益"]) > max(0.05 * abs(v), 2e5):
                        new["当期純利益"] = v
                if c in nototal and (r is rows[0] or revfix):    # 最新の期が合っている会社の昔の期は、組み替え後の値なので触らない
                    vs = [x for x in (fx.flow(t, e, kind) for t in FLOW["売上高"][:3]) if ok(x)]
                    v = max(vs, default=None)
                    if any(near(r["売上高"], x, 0.005) for x in vs):   # 酒税を除いた売上など、どれかと合えば正しい
                        v = None
                    if ok(r["売上高"], v) and r["売上高"] > 0 and not near(r["売上高"], v, 0.005) and 0.7 <= v / r["売上高"] <= 1.4:
                        new["売上高"] = v
                        revfix = True
                for k, v in new.items():
                    note(c, e, k, r[k], v, "SEC の値に直す（" + ("年度" if kind == "Y" else "四半期") + "）")
                    r[k] = v
                if new:
                    if "売上高" in new:
                        for k, m in (("売上総利益率(%)", "売上総利益"), ("営業利益率(%)", "営業利益")):
                            r[k] = rd(div(r[m], r["売上高"], 100))
                    r["自己資本比率(%)"] = rd(div(r["自己資本"], r["総資産"], 100))
                    sh = r.get("発行済株式数")
                    if kind == "Y" and "自己資本" in new:
                        r["BPS"] = rd(div(r["自己資本"], sh))
                    if "当期純利益" in new:
                        r["EPS"] = rd(div(r["当期純利益"], sh))
                    chg.setdefault(c, []).append(r)
            if revfix:
                use["売上高"] = choose(fx, "売上高", rows, kind, dcol)
            # 3. 足りない期を足す
            last = rows[0][dcol]
            miss = [e for e in fx.ends(kind) if D(e) - D(last) > 20 and D(e) <= dt.date.today().toordinal()]
            made = []
            for e in sorted({month_end(x): x for x in miss}.values()):
                if fx.stock("Assets", e) is None:
                    continue
                n = {k: rows[0].get(k) for k in ("コード", "銘柄名", "市場", "業種", "通貨")}
                n[dcol] = month_end(e)
                for col in (*FLOW, *STOCK):
                    get = (lambda t: fx.flow(t, e, kind)) if col in FLOW else (lambda t: fx.stock(t, e))
                    tags = use[col]
                    if not tags and not any(ok(r.get(col)) for r in rows):
                        tags = (FLOW.get(col) or STOCK.get(col)) if col in ("営業利益", "自己資本", "_設備投資", "_配当", "EPS") else []
                    if col in ("_設備投資", "_配当", "EPS", "総資産"):
                        tags = tags or (FLOW.get(col) or STOCK.get(col))
                    if col == "自己資本":
                        tags = STOCK["自己資本"][:3] if get("StockholdersEquity") is not None else tags
                    n[col] = next((v for v in map(get, tags) if v is not None), None)
                had = [k for k in ("売上高", "当期純利益") if ok(rows[0].get(k)) and not ok(n[k])]
                if had:
                    review.append(dict(コード=c, 銘柄名=name.get(c), 内容=f"{n[dcol]} の{'年度' if kind == 'Y' else '四半期'}を足せない",
                                       理由="・".join(had) + "に対応する SEC の項目が決まらない"))
                    continue
                if not ok(n["売上総利益"]) and ok(n["売上高"], n["売上原価"]):
                    n["売上総利益"] = n["売上高"] - n["売上原価"]
                if not ok(n["売上原価"]) and ok(n["売上高"], n["売上総利益"]):
                    n["売上原価"] = n["売上高"] - n["売上総利益"]
                sh = next((v for x, v, fl in reversed(fx.sh) if D(x) >= D(e) - 10 and len({x2 for x2, *_ in fx.sh}) == len(fx.sh)), None)
                prev = rows[0].get("発行済株式数")
                if not (ok(sh, prev) and 0.67 <= sh / prev <= 1.5):
                    sh = prev
                n["発行済株式数"] = sh
                n["発行済株式総数"] = sh
                n["売上総利益率(%)"] = rd(div(n["売上総利益"], n["売上高"], 100))
                n["営業利益率(%)"] = rd(div(n["営業利益"], n["売上高"], 100))
                n["自己資本比率(%)"] = rd(div(n["自己資本"], n["総資産"], 100))
                n["流動比率(%)"] = rd(div(n["流動資産"], n["流動負債"], 100))
                n["フリーCF"] = n["営業CF"] - n["_設備投資"] if ok(n["営業CF"], n["_設備投資"]) else None
                n["EBITDA"] = n["税引前利益"] + n["支払利息"] + n["減価償却費"] if ok(n["税引前利益"], n["支払利息"], n["減価償却費"]) else None
                n["BPS"] = rd(div(n["自己資本"], sh))
                n["EPS"] = rd(n["EPS"]) if ok(n["EPS"]) else rd(div(n["当期純利益"], sh))
                n["一株配当"] = rd(div(n["_配当"], sh), 4) if ok(n["_配当"]) else (0.0 if ok(n["財務CF"]) and not (rows[0].get("一株配当") or 0) else None)
                pv = (made or rows)[0 if not made else -1]
                n["総資本増加率(%)"] = rd(div(n["総資産"] - pv["総資産"], pv["総資産"], 100)) if kind == "Y" and ok(n["総資産"], pv["総資産"]) else None
                made.append(n)
                note(c, n[dcol], "売上高", "（無かった期）", n["売上高"], "SEC から" + ("年度" if kind == "Y" else "四半期") + "を足す")
                note(c, n[dcol], "当期純利益", "（無かった期）", n["当期純利益"], "SEC から" + ("年度" if kind == "Y" else "四半期") + "を足す")
            add += made
            if made and kind == "Y":
                newfy.add(c)

    # 4. 表に書き戻す
    def merge(df, dcol, chg, add, keep):
        rec = {(r["コード"], r[dcol]): r for v in chg.values() for r in v}
        out = []
        for r in df.to_dict("records"):
            z = rec.get((r["コード"], r[dcol]))
            if z:
                r.update({k: v for k, v in z.items() if k in r})
            out.append(r)
        out += [{k: n.get(k) for k in df.columns} for n in add]
        d = pd.DataFrame(out, columns=df.columns)
        d["_o"] = d["コード"].map({c: i for i, c in enumerate(dict.fromkeys(df["コード"]))})
        d = d.sort_values(["_o", dcol], ascending=[True, False], kind="stable").drop(columns="_o")
        return d[d.groupby("コード").cumcount() < keep]

    by2 = merge(by, "決算期", chgY, addY, 5)
    bq2 = merge(bq, "四半期末", chgQ, addQ, 8)
    g = {c: x.to_dict("records") for c, x in by2[by2["コード"].isin(newfy | set(chgY))].groupby("コード")}
    lq = bq2.groupby("コード")["四半期末"].max()
    out = []
    for r in la.to_dict("records"):
        out.append(r)
        c = r["コード"]
        if c in lq.index and str(lq[c]) > str(r["最新四半期"] if ok(r["最新四半期"]) else ""):
            r["最新四半期"] = lq[c]
        if c not in g:
            continue
        x = g[c]
        y = x[0]
        cols = [k for k in by2.columns if k in r and k not in ("コード", "銘柄名", "市場", "業種", "発行済株式数", "発行済株式総数")]
        for k in cols:
            if ok(y[k]):                # SEC から取れない項目（有利子負債など）は前の期の値のまま
                r[k] = y[k]
        for n, sfx in ((1, "_前期"), (2, "_前々期")):
            for k in ("売上高", "営業利益", "当期純利益"):
                r[k + sfx] = x[n][k] if len(x) > n else None
        for k, col in (("売上高", "売上高成長率(%)"), ("営業利益", "営業利益成長率(%)")):
            r[col] = rd(div(r[k] - r[k + "_前期"], r[k + "_前期"], 100)) if ok(r[k], r[k + "_前期"]) else None
        m = r["時価総額"]
        if ok(m):
            for k, col in (("当期純利益", "PER"), ("自己資本", "PBR"), ("売上高", "PSR")):
                if ok(r[k]) and r[k]:
                    r[col] = rd(m / r[k])
            if c in newfy and ok(y["一株配当"], r["株価"]) and r["株価"]:
                r["配当利回り(%)"] = rd(y["一株配当"] / r["株価"] * 100)
    la2 = pd.DataFrame(out, columns=la.columns)
    for d, p in ((by2, "fundamentals_by_year.csv"), (bq2, "fundamentals_by_quarter.csv"), (la2, "fundamentals_latest.csv")):
        d.to_csv(F / (p + ".tmp"), index=False, encoding="utf-8-sig", quoting=csv.QUOTE_MINIMAL)
        os.replace(F / (p + ".tmp"), F / p)
    V.mkdir(exist_ok=True)
    # 同じ日に2回動いても（run_daily.sh と run_site.sh）、2回目は直すものが無いだけなので、記録は空で上書きしない
    if log or a.fetch:
        pd.DataFrame(log, columns=["コード", "銘柄名", "期末", "項目", "直す前", "直した後", "内容"]).to_csv(V / "sec_fix.csv", index=False, encoding="utf-8-sig")
        pd.DataFrame(review, columns=["コード", "銘柄名", "内容", "理由"]).to_csv(V / "sec_review.csv", index=False, encoding="utf-8-sig")
    print(f"SEC で補った期: 年度 {len(addY)}・四半期 {len(addQ)}（{len({n['コード'] for n in addY + addQ})} 社）、"
          f"直した会社: 年度 {len(chgY)}・四半期 {len(chgQ)}、要確認 {len(review)} 件")


if __name__ == "__main__":
    main()

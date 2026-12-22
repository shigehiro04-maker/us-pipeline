#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""米国株 ファンダメンタルデータ取得（東証版 fetch_fundamentals.py の米国版）

Yahoo Finance の fundamentals-timeseries API（無料）から、銘柄ごとに
・損益計算書（売上高・売上原価・営業利益・税引前利益・当期純利益・EPS・一株配当）
・貸借対照表（総資産・自己資本・流動資産・流動負債・発行済株式数・有利子負債 など）
・キャッシュフロー計算書（営業CF・投資CF・財務CF・フリーCF）
を取得し、東証版と同じ列の CSV に出力する。米国企業は四半期決算（10-Q）が基本なので四半期も保存する。

出力（列名・並びは東証版と同じ。金額は「通貨」列の通貨。ほとんどは USD）
  fundamentals/fundamentals_by_year.csv     1行 = 銘柄 × 決算期（直近4期）
  fundamentals/fundamentals_latest.csv      1行 = 銘柄（最新期＋3期推移、スクリーニング用）
  fundamentals/fundamentals_by_quarter.csv  1行 = 銘柄 × 四半期（Yahoo の保有は直近5〜6四半期）
  fundamentals/earnings_updates.csv         新しい本決算を検知した銘柄の記録
  fundamentals/failed.csv                   取得できなかった銘柄
  fundamentals/raw/<yahoo>.json             APIの生レスポンス（キャッシュ）

東証版との違い
  ・時価総額は米国の慣行どおり「自己株式を除く発行済株式数（全種類合計）」× 終値
    （いまの株数は us_fetch_profile.py の shares_quote.csv。無ければ直近決算の株数）
  ・PER・PBR・PSR・配当利回りは「時価総額 ÷ 純利益・自己資本・売上高・配当支払総額」で計算する。
    ADR（1ADR＝複数株）や種類株（BRK.A／BRK.B）でも単位がずれないため。
    時価総額が Yahoo の値と30%以上違うときは Yahoo の値を使う（「指標の出どころ」列が「Yahoo時価総額」）
  ・財務が USD 以外の通貨（外国企業）は、時価総額を為替で財務の通貨に換算して計算する
  ・EPS・BPS・一株配当は決算どおりの値（ADR は原株1株あたり・財務の通貨）。Yahoo の米国株の財務は
    株式分割があると過去にさかのぼって分割後の株数に修正されているので、分割の調整はしない
  ・経常利益は日本固有の区分なので、東証版と同じく持たない

使い方
  python us_fetch_fundamentals.py                  # 7日以内に取得済みはキャッシュ（初回は全銘柄・30分前後）
  python us_fetch_fundamentals.py --due-only       # 新しい決算が出ているはずの銘柄だけ取り直す（毎週水曜）
  python us_fetch_fundamentals.py --rebuild-only   # 通信せず、その日の終値で CSV を作り直す（毎日）
  python us_fetch_fundamentals.py --codes AAPL,MSFT --refresh
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
import threading
import time
import datetime as dt
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

BASE = Path(__file__).resolve().parent
TICKERS_CSV = BASE / "tickers" / "us_tickers.csv"
SECTORS_CSV = BASE / "tickers" / "us_sectors.csv"
SHARES_CSV = BASE / "fundamentals" / "shares_quote.csv"
PRICES_DIR = BASE / "data" / "prices"
OUT_DIR = BASE / "fundamentals"
RAW_DIR = OUT_DIR / "raw"
RAW_DIR.mkdir(parents=True, exist_ok=True)

TS_URL = "https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{sym}"

ANNUAL_KEYS = [
    "TotalRevenue", "OperatingRevenue", "GrossProfit", "CostOfRevenue",
    "OperatingIncome", "TotalOperatingIncomeAsReported", "PretaxIncome",
    "NetIncome", "NetIncomeCommonStockholders",
    "BasicEPS", "DilutedEPS", "BasicAverageShares", "DividendPerShare",
    "TotalAssets", "StockholdersEquity", "TotalEquityGrossMinorityInterest",
    "CurrentAssets", "CurrentLiabilities",
    "OrdinarySharesNumber", "ShareIssued", "TreasurySharesNumber",
    "OperatingCashFlow", "InvestingCashFlow", "FinancingCashFlow",
    "FreeCashFlow", "CashDividendsPaid",
    "TotalDebt", "NetDebt", "CashAndCashEquivalents",
    "CashCashEquivalentsAndShortTermInvestments", "InvestedCapital",
    "EBITDA", "NormalizedEBITDA", "ReconciledDepreciation", "InterestExpense",
    "NormalizedIncome", "LongTermDebt", "LongTermDebtAndCapitalLeaseObligation",
    "IssuanceOfCapitalStock", "CommonStockIssuance",
]
# 四半期は東証版の業績ダッシュボード（四半期の推移）に使う項目だけ
QUARTERLY_KEYS = [
    "TotalRevenue", "OperatingRevenue", "GrossProfit", "CostOfRevenue",
    "OperatingIncome", "TotalOperatingIncomeAsReported", "PretaxIncome",
    "NetIncome", "NetIncomeCommonStockholders", "BasicEPS", "DilutedEPS",
    "TotalAssets", "StockholdersEquity", "CurrentAssets", "CurrentLiabilities",
    "OrdinarySharesNumber", "OperatingCashFlow", "InvestingCashFlow",
    "FinancingCashFlow", "FreeCashFlow", "TotalDebt", "CashCashEquivalentsAndShortTermInvestments",
    "EBITDA", "ReconciledDepreciation",
]
TRAILING_KEYS = ["MarketCap", "PeRatio", "PbRatio", "PsRatio"]
PERIOD1 = int(dt.datetime(2015, 1, 1).timestamp())
PL_KEYS = ("TotalRevenue", "OperatingRevenue", "OperatingIncome",
           "TotalOperatingIncomeAsReported", "PretaxIncome", "NetIncome", "NetIncomeCommonStockholders")

_print_lock = threading.Lock()
_local = threading.local()


def log(msg):
    with _print_lock:
        print(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


class Pacer:
    def __init__(self, interval):
        self.interval = interval
        self._next = 0.0
        self._lock = threading.Lock()

    def wait(self):
        with self._lock:
            now = time.monotonic()
            t = max(now, self._next)
            self._next = t + self.interval
        if t > now:
            time.sleep(t - now)

    def slow_down(self):
        with self._lock:
            self.interval = min(self.interval * 1.5, 3.0)
            self._next = max(self._next, time.monotonic() + 20.0)
        log(f"レート制限を検知 → 間隔を {self.interval:.2f} 秒に広げて20秒待機")


def num(v):
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def first(d, *keys):
    for k in keys:
        if d.get(k) is not None:
            return d[k]
    return None


def div(a, b, scale=1.0):
    a, b = num(a), num(b)
    if a is None or b in (None, 0):
        return None
    return a / b * scale


def rnd(v, nd=2):
    return None if v is None else round(v, nd)


def get_session():
    s = getattr(_local, "session", None)
    if s is None:
        from curl_cffi import requests as creq
        s = creq.Session(impersonate="chrome")
        _local.session = s
    return s


class RateLimited(Exception):
    pass


def ts_request(sym, types, pacer, retries=4):
    params = {"symbol": sym, "type": types, "period1": PERIOD1, "period2": int(time.time())}
    last = None
    for attempt in range(retries):
        pacer.wait()
        try:
            r = get_session().get(TS_URL.format(sym=sym), params=params, timeout=20)
            if r.status_code == 429:
                raise RateLimited()
            if r.status_code == 404:
                return None
            if r.status_code >= 400:
                raise RuntimeError(f"HTTP {r.status_code}")
            return r.json()
        except RateLimited as e:
            last = e
            pacer.slow_down()
        except Exception as e:
            last = e
            _local.session = None
            time.sleep(min(2 ** attempt, 8) + random.random())
    raise last or RuntimeError("unknown")


def fetch_symbol(sym, pacer, quarterly=True):
    results = []
    groups = [[f"annual{k}" for k in ANNUAL_KEYS[:20]] + [f"trailing{k}" for k in TRAILING_KEYS],
              [f"annual{k}" for k in ANNUAL_KEYS[20:]]]
    if quarterly:
        groups.append([f"quarterly{k}" for k in QUARTERLY_KEYS])
    for g in groups:
        p = ts_request(sym, ",".join(g), pacer)
        if p:
            results += (p.get("timeseries") or {}).get("result") or []
    return {"timeseries": {"result": results}}


def parse_payload(payload):
    out = {"annual": {}, "quarterly": {}, "trailing": {}}
    for item in (payload.get("timeseries") or {}).get("result") or []:
        for tname, points in item.items():
            if tname in ("meta", "timestamp") or not isinstance(points, list):
                continue
            for pre in ("annual", "quarterly", "trailing"):
                if tname.startswith(pre):
                    base, kind = tname[len(pre):], pre
                    break
            else:
                continue
            for p in points:
                if not p:
                    continue
                as_of, v = p.get("asOfDate"), (p.get("reportedValue") or {}).get("raw")
                if as_of is None or v is None:
                    continue
                if kind == "trailing":
                    prev = out["trailing"].get(base)
                    if prev is None or as_of >= prev[0]:
                        out["trailing"][base] = (as_of, v)
                else:
                    rec = out[kind].setdefault(as_of, {})
                    rec[base] = v
                    if p.get("currencyCode"):
                        rec["__ccy"] = p["currencyCode"]
    return out


def year_metrics(rec, prev, reported=True):
    # 営業利益は会社が発表した値（TotalOperatingIncomeAsReported）。Yahoo の OperatingIncome は減損・リストラ費用などを
    # 除いた独自の値で、SEC の値と合うのは54%だけだった（発表値は93%。2026-12-22）。発表値の無い会社は従来の値。
    revenue, core = num(rec.get("TotalRevenue")), num(rec.get("OperatingRevenue"))
    if revenue is None:
        # 総売上高（TotalRevenue）が無い会社が約1割ある。OperatingRevenue は一部の売上を含まないことがある（ADSK は約6%少ない）
        # ので、「売上総利益＋売上原価」が作れて、営業収益と大きく離れていなければそちらを使う（SEC の売上高と一致。2026-12-22）
        g, k = num(rec.get("GrossProfit")), num(rec.get("CostOfRevenue"))
        tot = g + k if g is not None and k is not None else None
        revenue = tot if tot is not None and (core is None or (core and 0.7 <= tot / core <= 1.4)) else core
    op = num(first(rec, *(("TotalOperatingIncomeAsReported", "OperatingIncome") if reported
                          else ("OperatingIncome", "TotalOperatingIncomeAsReported"))))
    net = num(first(rec, "NetIncomeCommonStockholders", "NetIncome"))
    assets = num(rec.get("TotalAssets"))
    equity = num(first(rec, "StockholdersEquity", "TotalEquityGrossMinorityInterest"))
    cur_a, cur_l = num(rec.get("CurrentAssets")), num(rec.get("CurrentLiabilities"))
    shares = num(rec.get("OrdinarySharesNumber"))
    issued = num(rec.get("ShareIssued"))
    treasury = num(rec.get("TreasurySharesNumber")) or 0.0
    if shares is None and issued:
        shares = issued - treasury
    if issued is None and shares is not None:
        issued = shares + treasury
    eps = num(first(rec, "BasicEPS", "DilutedEPS"))
    if eps is None:
        eps = div(net, shares)
    dps = num(rec.get("DividendPerShare"))
    if dps is None:
        paid = num(rec.get("CashDividendsPaid"))
        if paid and shares:
            dps = round(abs(paid) / shares, 4)
        elif rec.get("FinancingCashFlow") is not None:
            dps = 0.0
    gross, cost_rev = num(rec.get("GrossProfit")), num(rec.get("CostOfRevenue"))
    if gross is None and revenue is not None and cost_rev is not None:
        gross = revenue - cost_rev
    if cost_rev is None and revenue is not None and gross is not None:
        cost_rev = revenue - gross
    prev_assets = num(prev.get("TotalAssets")) if prev else None
    return {
        "通貨": rec.get("__ccy") or "",
        "売上高": revenue, "売上原価": cost_rev, "売上総利益": gross,
        "売上総利益率(%)": rnd(div(gross, revenue, 100)),
        "営業利益": op, "税引前利益": num(rec.get("PretaxIncome")), "当期純利益": net,
        "営業利益率(%)": rnd(div(op, revenue, 100)),
        "総資産": assets, "自己資本": equity, "自己資本比率(%)": rnd(div(equity, assets, 100)),
        "流動資産": cur_a, "流動負債": cur_l, "流動比率(%)": rnd(div(cur_a, cur_l, 100)),
        "営業CF": num(rec.get("OperatingCashFlow")), "投資CF": num(rec.get("InvestingCashFlow")),
        "財務CF": num(rec.get("FinancingCashFlow")), "フリーCF": num(rec.get("FreeCashFlow")),
        "発行済株式数": shares, "発行済株式総数": issued,
        "有利子負債": num(rec.get("TotalDebt")), "純有利子負債": num(rec.get("NetDebt")),
        "現金同等物": num(first(rec, "CashCashEquivalentsAndShortTermInvestments", "CashAndCashEquivalents")),
        "投下資本": num(rec.get("InvestedCapital")),
        "EBITDA": num(first(rec, "EBITDA", "NormalizedEBITDA")),
        "減価償却費": num(rec.get("ReconciledDepreciation")), "支払利息": num(rec.get("InterestExpense")),
        "特別損益前純利益": num(rec.get("NormalizedIncome")),
        "長期借入金": num(first(rec, "LongTermDebt", "LongTermDebtAndCapitalLeaseObligation")),
        "株式発行収入": num(first(rec, "IssuanceOfCapitalStock", "CommonStockIssuance")),
        "BPS": rnd(div(equity, shares)), "EPS": rnd(eps), "一株配当": dps,
        "_paid": num(rec.get("CashDividendsPaid")),
        "総資本増加率(%)": rnd(div(assets - prev_assets, prev_assets, 100)) if (assets and prev_assets) else None,
    }


BY_YEAR_COLS = [
    "コード", "銘柄名", "市場", "業種", "決算期", "通貨",
    "売上高", "売上原価", "売上総利益", "売上総利益率(%)",
    "営業利益", "税引前利益", "当期純利益", "営業利益率(%)",
    "総資産", "自己資本", "自己資本比率(%)", "流動資産", "流動負債", "流動比率(%)",
    "営業CF", "投資CF", "財務CF", "フリーCF",
    "発行済株式数", "発行済株式総数", "BPS", "EPS", "一株配当", "総資本増加率(%)",
    "有利子負債", "純有利子負債", "現金同等物", "投下資本", "EBITDA", "減価償却費", "支払利息",
    "特別損益前純利益", "長期借入金", "株式発行収入",
]
QUARTER_COLS = [
    "コード", "銘柄名", "市場", "業種", "四半期末", "通貨",
    "売上高", "売上原価", "売上総利益", "売上総利益率(%)", "営業利益", "税引前利益", "当期純利益",
    "営業利益率(%)", "EPS", "総資産", "自己資本", "自己資本比率(%)", "流動比率(%)",
    "営業CF", "投資CF", "財務CF", "フリーCF", "有利子負債", "現金同等物", "EBITDA", "減価償却費",
    "発行済株式数",
]
LATEST_COLS = [
    "コード", "銘柄名", "市場", "業種", "業種(詳細)", "株価", "株価日付", "時価総額",
    "決算期", "通貨",
    "売上高", "営業利益", "税引前利益", "当期純利益", "営業利益率(%)",
    "自己資本比率(%)", "流動比率(%)", "営業CF", "投資CF", "財務CF", "フリーCF",
    "BPS", "EPS", "一株配当", "配当利回り(%)", "PER", "PBR", "PSR", "総資本増加率(%)",
    "売上高_前期", "売上高_前々期", "営業利益_前期", "営業利益_前々期",
    "当期純利益_前期", "当期純利益_前々期", "売上高成長率(%)", "営業利益成長率(%)",
    "総資産", "自己資本", "発行済株式数", "発行済株式総数",
    "有利子負債", "純有利子負債", "現金同等物", "投下資本", "EBITDA", "減価償却費", "支払利息",
    "時価総額(自己株式除く)", "最新四半期", "ADR", "指標の出どころ", "取得日",
]


DUP_KEYS = ("売上高", "売上原価", "営業利益", "税引前利益", "当期純利益")


def fix_duplicate_year(by_year, by_q):
    """Yahoo が直近の年度の欄に前年の損益をそのまま入れている銘柄を、四半期の表の値で直す（2026-12-22。例：SIM）。
    対象は、純利益を含む3項目以上が前年とほぼ同じ（差 0.02% 以内）で、総資産は前年と違う銘柄だけ
    （年間と四半期の合計が違うだけの銘柄は、四半期側の誤りや修正再表示のことが多いので触らない）。
    年間の値は、期末の四半期の欄がほかの四半期の平均の2.5倍を超えるとき（年間の累計が入っている）はその欄、
    それ以外は4四半期がそろっているときの合計。どちらでも決められないときは何もしない。"""
    if len(by_year) < 2:
        return False
    a, b = by_year[0], by_year[1]
    same = [k for k in DUP_KEYS if a.get(k) and b.get(k) and abs(a[k] - b[k]) <= abs(b[k]) * 2e-4]
    if len(same) < 3 or "当期純利益" not in same or a.get("総資産") == b.get("総資産"):
        return False
    end = a["決算期"]
    qs = {r["四半期末"]: r for r in by_q}
    q4 = qs.get(end)
    if not q4 or not q4.get("売上高") or q4.get("当期純利益") is None:
        return False
    others = [r["売上高"] for d, r in qs.items() if d != end and r.get("売上高")]
    if len(others) >= 2 and q4["売上高"] > 2.5 * sum(others) / len(others):
        val = {k: q4.get(k) for k in DUP_KEYS}
    else:
        ds = [d for d in sorted(qs, reverse=True) if d <= end][:4]
        mon = lambda d: int(d[:4]) * 12 + int(d[5:7])
        if len(ds) < 4 or mon(ds[0]) - mon(ds[3]) != 9:
            return False
        val = {k: (None if any(qs[d].get(k) is None for d in ds) else sum(qs[d][k] for d in ds))
               for k in DUP_KEYS}
        if val["売上高"] is None or val["当期純利益"] is None:
            return False
    a.update(val)
    a["売上総利益"] = a["売上高"] - a["売上原価"] if a["売上原価"] is not None else None
    a["売上総利益率(%)"] = rnd(div(a["売上総利益"], a["売上高"], 100))
    a["営業利益率(%)"] = rnd(div(a["営業利益"], a["売上高"], 100))
    a["EPS"] = rnd(div(a["当期純利益"], a.get("発行済株式数")))
    a["特別損益前純利益"] = None
    # EBITDA も前年の値なので計算し直す（減価償却費は年間の値が正しい。SIM は会社発表の 6,446百万ペソと一致）
    a["EBITDA"] = a["営業利益"] + a["減価償却費"] if a["営業利益"] is not None and a.get("減価償却費") else None
    return True


def build_rows(meta, parsed, price, fx, sq, years):
    annual = parsed.get("annual") or {}
    trailing = parsed.get("trailing") or {}
    dates = sorted((d for d, r in annual.items() if any(k in r for k in PL_KEYS)), reverse=True)
    head = {"コード": meta["code"], "銘柄名": meta["name"], "市場": meta["market"], "業種": meta["sector"]}
    by_year = []
    # 発表値と Yahoo の値が年によって混ざると増益率が狂うので、直近2期とも発表値があるときだけ発表値を使う
    use_rep = lambda t, ds: all(t[d].get("TotalOperatingIncomeAsReported") is not None or t[d].get("OperatingIncome") is None for d in ds)
    rep_y = use_rep(annual, dates[:2])
    for i, d in enumerate(dates[:years]):
        prev = annual.get(dates[i + 1]) if i + 1 < len(dates) else None
        row = dict(head, 決算期=d)
        row.update(year_metrics(annual[d], prev, rep_y))
        by_year.append(row)
    # Yahoo の EPS の誤り（TTD は 0.94 が 91.0、赤字なのにプラスなど）は「純利益÷株数」に直す。
    # 株数が大きく増えた年は期中平均で割った EPS と違って当然なので、前の年からの株数の変化が小さい年だけ
    for i, r in enumerate(by_year):
        e, n = div(r["当期純利益"], r["発行済株式数"]), r["発行済株式数"]
        p = by_year[i + 1]["発行済株式数"] if i + 1 < len(by_year) else None
        if not e or r["EPS"] is None or meta.get("adr"):
            continue
        flip = r["EPS"] * e < 0 and abs(r["EPS"]) > 0.05 and abs(e) > 0.05
        far = r["EPS"] * e > 0 and not 0.2 <= r["EPS"] / e <= 5 and abs(r["EPS"] - e) > 0.5 and p and 0.67 <= n / p <= 1.5
        if flip or far:
            r["EPS"] = rnd(e)

    q = parsed.get("quarterly") or {}
    by_q = []
    for d in sorted((d for d, r in q.items() if any(k in r for k in PL_KEYS)), reverse=True):
        m = year_metrics(q[d], None, rep_y)
        r = dict(head, 四半期末=d)
        r.update({k: m.get(k) for k in QUARTER_COLS if k in m})
        by_q.append(r)

    if not by_year:
        return [], None, by_q
    if fix_duplicate_year(by_year, by_q):
        log(f"{meta['code']}: 直近の年度が前年と同じ値だったため、四半期の表の値に直しました（{by_year[0]['決算期']}）")
    latest = by_year[0]
    close = price[1] if price else None
    ccy = latest["通貨"] or "USD"
    rate = 1.0 if ccy == "USD" else fx.get(ccy)       # 1USD = rate 現地通貨
    close_l = close * rate if (close and rate) else None  # 財務の通貨に換算した株価

    # 時価総額 ＝ 終値 × いまの株数（全種類合計・ADR換算）。Yahoo の時価総額と30%以上違えば Yahoo の値を使う
    cur = (num(sq.get("発行済株式数(全種類)")) or num(sq.get("発行済株式数"))) if sq else None
    cur = cur / split_after(meta) if cur else cur
    shares = cur or latest["発行済株式数"]
    adr = bool(meta.get("adr"))
    src = "自前"
    mcap = close * shares if (close and shares) else None
    ymcap = num(trailing.get("MarketCap", (None, None))[1])   # USD
    # Yahoo の時価総額は決算を取った日の値で、何週間も前のことがある。そのまま比べると、株価が大きく動いた銘柄ほど
    # 古い時価総額に置き換わる（CSCO など335銘柄。2026-12-22）ので、その日の株価からいまの株価への変化を掛けてから比べる
    if ymcap and close:
        then = close_on(meta["code"], str(trailing["MarketCap"][0])[:10])
        ymcap = ymcap * close / then if then else None
    if ymcap and (mcap is None or not (0.7 <= mcap / ymcap <= 1.43)):
        mcap, src = ymcap, "Yahoo時価総額"
    # PER・PBR・PSR・配当利回りは「時価総額 ÷ 会社全体の数字」で計算する。
    # 1株指標（EPS・BPS）は ADR（1ADR＝複数株）や種類株（BRK.A／BRK.B）で株価と単位が合わないため使わない。
    mcap_l = mcap * rate if (mcap and rate) else None          # 財務の通貨に換算した時価総額
    per = div(mcap_l, latest["当期純利益"]) if (mcap_l and latest["当期純利益"]) else None
    pbr = div(mcap_l, latest["自己資本"]) if (mcap_l and latest["自己資本"]) else None
    psr = div(mcap_l, latest["売上高"]) if (mcap_l and latest["売上高"]) else None
    paid = latest.get("_paid")
    if paid is not None and mcap_l:
        dy = abs(paid) / mcap_l * 100
    elif latest.get("一株配当") == 0.0:
        dy = 0.0
    else:
        dy = div(latest.get("一株配当"), close_l, 100) if (close_l and not adr) else None
    if mcap_l is None:
        # 財務の通貨の為替が取れないときだけ Yahoo の値
        src = "Yahoo"
        per = num(trailing.get("PeRatio", (None, None))[1])
        pbr = num(trailing.get("PbRatio", (None, None))[1])
        psr = num(trailing.get("PsRatio", (None, None))[1])

    prior = by_year[1] if len(by_year) > 1 else {}
    prior2 = by_year[2] if len(by_year) > 2 else {}
    row = dict(head)
    row.update({
        "業種(詳細)": meta.get("industry", ""),
        "株価": close, "株価日付": price[0] if price else "",
        "時価総額": rnd(mcap, 0) if mcap else None,
        "時価総額(自己株式除く)": rnd(mcap, 0) if mcap else None,
        "決算期": latest["決算期"], "通貨": latest["通貨"],
        "配当利回り(%)": rnd(dy), "PER": rnd(per), "PBR": rnd(pbr), "PSR": rnd(psr),
        "売上高_前期": prior.get("売上高"), "売上高_前々期": prior2.get("売上高"),
        "営業利益_前期": prior.get("営業利益"), "営業利益_前々期": prior2.get("営業利益"),
        "当期純利益_前期": prior.get("当期純利益"), "当期純利益_前々期": prior2.get("当期純利益"),
        "売上高成長率(%)": rnd(div((latest["売上高"] or 0) - (prior.get("売上高") or 0), prior.get("売上高"), 100)),
        "営業利益成長率(%)": rnd(div((latest["営業利益"] or 0) - (prior.get("営業利益") or 0), prior.get("営業利益"), 100)),
        "最新四半期": by_q[0]["四半期末"] if by_q else "",
        "ADR": "1" if adr else "", "指標の出どころ": src,
        "取得日": dt.date.today().isoformat(),
    })
    for k in ("売上高", "営業利益", "税引前利益", "当期純利益", "営業利益率(%)", "自己資本比率(%)",
              "流動比率(%)", "営業CF", "投資CF", "財務CF", "フリーCF", "BPS", "EPS", "一株配当",
              "総資本増加率(%)", "総資産", "自己資本", "発行済株式数", "発行済株式総数", "有利子負債",
              "純有利子負債", "現金同等物", "投下資本", "EBITDA", "減価償却費", "支払利息"):
        row[k] = latest.get(k)
    if cur:
        row["発行済株式数"] = cur
    return by_year, row, by_q[:8]


def read_csv(path, key):
    if not path.exists():
        return {}
    with open(path, encoding="utf-8-sig") as f:
        return {r[key]: r for r in csv.DictReader(f)}


def load_universe(codes=None):
    with open(TICKERS_CSV, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    sec = read_csv(SECTORS_CSV, "code")
    out = []
    for r in rows:
        s = sec.get(r["code"], {})
        out.append({"code": r["code"], "yahoo": r["yahoo"], "name": r["name"], "market": r["market"],
                    "adr": r.get("adr", ""), "sector": s.get("sector", ""), "industry": s.get("industry", "")})
    if codes:
        want = {c.strip().upper() for c in codes.split(",")}
        out = [r for r in out if r["code"] in want or r["yahoo"] in want]
    return out


def last_price(code):
    p = PRICES_DIR / f"{code}.csv"
    if not p.exists():
        return None
    with open(p, "rb") as f:
        try:
            f.seek(-200, 2)
        except OSError:
            f.seek(0)
        line = f.read().decode("utf-8", "ignore").strip().splitlines()[-1].split(",")
    try:
        return (line[0], float(line[4]))
    except (ValueError, IndexError):
        return None


_FOUND = None


def split_after(meta):
    """株数（週1回の取得）を取った日より後の分割で、株価が何倍になったか。us_check_prices.py の台帳から。無ければ 1"""
    global _FOUND
    if _FOUND is None:
        _FOUND = {}
        p = BASE / "data" / "splits_found.csv"
        if p.exists():
            with open(p, encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    _FOUND.setdefault(r["コード"], []).append((r["権利落ち日"], float(r["株価の倍率"])))
    p = OUT_DIR / "raw_profile" / f"{meta['yahoo']}.json"
    if meta["code"] not in _FOUND or not p.exists():
        return 1.0
    got = dt.date.fromtimestamp(p.stat().st_mtime).isoformat()
    k = 1.0
    for d, f in _FOUND[meta["code"]]:
        if d >= got:
            k *= f
    return k


def close_on(code, day):
    """data/prices/<code>.csv の day 以前で最後の終値（分割調整済み）。無ければ None"""
    p = PRICES_DIR / f"{code}.csv"
    if not p.exists():
        return None
    last = None
    with open(p, encoding="utf-8") as f:
        for r in csv.reader(f):
            if not r or r[0] == "date":
                continue
            if r[0] > day:
                break
            last = r[4]
    v = num(last or None)
    return v if v and v > 0 else None


def load_fx(ccys):
    """1USD = 何<通貨> か。Yahoo の為替（<通貨>=X）の直近終値"""
    fx = {}
    ccys = sorted(c for c in ccys if c and c != "USD")
    if not ccys:
        return fx
    cache = OUT_DIR / "fx_latest.json"
    try:
        import yfinance as yf
        df = yf.download([f"{c}=X" for c in ccys], period="10d", progress=False, auto_adjust=False)["Close"]
        for c in ccys:
            col = f"{c}=X"
            if hasattr(df, "columns") and col in df.columns:
                s = df[col].dropna()
            elif len(ccys) == 1:
                s = df.dropna() if not hasattr(df, "columns") else df.iloc[:, 0].dropna()
            else:
                continue
            if len(s):
                fx[c] = float(s.iloc[-1])
        cache.write_text(json.dumps(fx))
    except Exception as e:
        log(f"為替の取得に失敗（{e}）。前回の値を使います")
        if cache.exists():
            fx = json.loads(cache.read_text())
    return fx


def is_due(prev_row, raw_path):
    """新しい決算（四半期を含む）が出ているはずか。最新四半期末から100日超で、取得から5日以上経過"""
    if not raw_path.exists() or prev_row is None:
        return True
    age = time.time() - raw_path.stat().st_mtime
    if age < 5 * 86400:
        return False
    # 表の最新四半期は us_sec_fill.py が SEC から足した期のことがあるので、Yahoo の元データの最新四半期で判断する
    try:
        p = parse_payload(json.loads(raw_path.read_text()))
        last_q = max((d for d, r in (p["quarterly"] or p["annual"]).items() if any(k in r for k in PL_KEYS)), default="")
    except (OSError, ValueError):
        return True
    try:
        d = dt.date.fromisoformat(last_q)
    except ValueError:
        return True
    return (dt.date.today() - d).days > 100


def write_csv(path, rows, cols):
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes")
    ap.add_argument("--years", type=int, default=4)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--interval", type=float, default=0.35)
    ap.add_argument("--max-age-days", type=float, default=7)
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--due-only", action="store_true")
    ap.add_argument("--rebuild-only", action="store_true")
    ap.add_argument("--no-quarterly", action="store_true")
    a = ap.parse_args()

    uni = load_universe(a.codes)
    prev_latest = read_csv(OUT_DIR / "fundamentals_latest.csv", "コード")
    if not a.rebuild_only:
        if a.due_only:
            todo = [m for m in uni if is_due(prev_latest.get(m["code"]), RAW_DIR / f"{m['yahoo']}.json")]
        elif a.refresh:
            todo = uni
        else:
            cutoff = time.time() - a.max_age_days * 86400
            todo = [m for m in uni if not (RAW_DIR / f"{m['yahoo']}.json").exists()
                    or (RAW_DIR / f"{m['yahoo']}.json").stat().st_mtime < cutoff]
        log(f"取得: {len(todo)} 銘柄（全 {len(uni)}）")
        pacer = Pacer(a.interval)
        fails = []
        done = 0

        def job(m):
            payload = fetch_symbol(m["yahoo"], pacer, quarterly=not a.no_quarterly)
            (RAW_DIR / f"{m['yahoo']}.json").write_text(json.dumps(payload))

        with ThreadPoolExecutor(a.workers) as ex:
            futs = {ex.submit(job, m): m for m in todo}
            for f in as_completed(futs):
                try:
                    f.result()
                    done += 1
                except Exception as e:
                    fails.append((futs[f]["code"], str(e)[:80]))
                n = done + len(fails)
                if n % 250 == 0:
                    log(f"  {n}/{len(todo)}（失敗 {len(fails)}）")
        log(f"取得完了: 成功 {done}・失敗 {len(fails)}")

    # ---- CSV の組み立て（通信は為替だけ）
    sq_all = read_csv(SHARES_CSV, "コード")
    parsed_all = {}
    ccys = set()
    for m in uni:
        p = RAW_DIR / f"{m['yahoo']}.json"
        if p.exists():
            try:
                parsed_all[m["code"]] = parse_payload(json.loads(p.read_text()))
            except Exception:
                continue
            for rec in parsed_all[m["code"]]["annual"].values():
                ccys.add(rec.get("__ccy"))
    fx = load_fx(ccys)
    by_year_all, latest_all, q_all, failed = [], [], [], []
    for m in uni:
        parsed = parsed_all.get(m["code"])
        if not parsed:
            failed.append({"コード": m["code"], "銘柄名": m["name"], "理由": "未取得"})
            continue
        by_year, latest, by_q = build_rows(m, parsed, last_price(m["code"]), fx, sq_all.get(m["code"]), a.years)
        if not latest:
            failed.append({"コード": m["code"], "銘柄名": m["name"], "理由": "決算データなし"})
            continue
        by_year_all += by_year
        latest_all.append(latest)
        q_all += by_q

    if a.codes and (OUT_DIR / "fundamentals_latest.csv").exists():
        # 一部の銘柄だけ取ったときは、他の銘柄の行を残す
        keep = {m["code"] for m in uni}
        old_y = [r for r in read_csv_rows(OUT_DIR / "fundamentals_by_year.csv") if r["コード"] not in keep]
        old_l = [r for r in prev_latest.values() if r["コード"] not in keep]
        old_q = [r for r in read_csv_rows(OUT_DIR / "fundamentals_by_quarter.csv") if r["コード"] not in keep]
        by_year_all, latest_all, q_all = old_y + by_year_all, old_l + latest_all, old_q + q_all

    write_csv(OUT_DIR / "fundamentals_by_year.csv", by_year_all, BY_YEAR_COLS)
    write_csv(OUT_DIR / "fundamentals_latest.csv", sorted(latest_all, key=lambda r: r["コード"]), LATEST_COLS)
    write_csv(OUT_DIR / "fundamentals_by_quarter.csv", q_all, QUARTER_COLS)
    if not a.codes:   # 直近の年度に総売上高が無い会社（us_sec_fill.py が SEC の売上高で確かめる）
        nt = sorted(c for c, p in parsed_all.items() if p["annual"] and p["annual"][max(p["annual"])].get("TotalRevenue") is None)
        (OUT_DIR / "no_total_revenue.json").write_text(json.dumps(nt))
    if not a.codes:
        write_csv(OUT_DIR / "failed.csv", failed, ["コード", "銘柄名", "理由"])

    # 新しい本決算の検知
    upd = []
    for r in latest_all:
        p = prev_latest.get(r["コード"])
        if p and p.get("決算期") and r["決算期"] > p["決算期"]:
            upd.append({"検知日": dt.date.today().isoformat(), "コード": r["コード"], "銘柄名": r["銘柄名"],
                        "市場": r["市場"], "業種": r["業種"], "新決算期": r["決算期"], "前決算期": p["決算期"],
                        "売上高": r["売上高"], "売上高成長率(%)": r["売上高成長率(%)"], "営業利益": r["営業利益"],
                        "営業利益成長率(%)": r["営業利益成長率(%)"], "当期純利益": r["当期純利益"],
                        "EPS": r["EPS"], "一株配当": r["一株配当"], "自己資本比率(%)": r["自己資本比率(%)"],
                        "営業CF": r["営業CF"]})
    if upd:
        path = OUT_DIR / "earnings_updates.csv"
        new = not path.exists()
        with open(path, "a", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(upd[0].keys()))
            if new:
                w.writeheader()
            w.writerows(upd)
    log(f"出力: 最新 {len(latest_all)} 銘柄・年次 {len(by_year_all)} 行・四半期 {len(q_all)} 行"
        f"・取得できず {len(failed)}・新しい本決算 {len(upd)}")
    return 0


def read_csv_rows(path):
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


if __name__ == "__main__":
    sys.exit(main())

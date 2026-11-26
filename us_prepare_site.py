#!/usr/bin/env python3
"""米国株のデータを、東証版のページ生成スクリプトが読む形に並べ直す（通信なし・数秒）。

東証版から複製した make_*.py などは tickers/tse_tickers.csv・tickers/sectors.csv を読むので、
米国株の銘柄一覧（us_tickers.csv）と業種（us_sectors.csv）からこの2つを作る。

  tickers/tse_tickers.csv   code,name,market           market は NYSE / NASDAQ / NYSE American / その他
  tickers/prime_tickers.csv code,name
  tickers/sectors.csv       code,name,market,sector33,size,listed,industry,market_detail
      sector33 … 11セクターの日本語名（東証版の33業種の列に入れる）
      size     … 時価総額の区分（超大型 2,000億ドル以上／大型 100億ドル以上／中型 20億ドル以上／小型 それ未満）
"""
import csv
from pathlib import Path

BASE = Path(__file__).resolve().parent
T = BASE / "tickers"

SECTOR_JA = {
    "Technology": "情報技術", "Healthcare": "ヘルスケア", "Financial Services": "金融",
    "Industrials": "資本財", "Consumer Cyclical": "一般消費財", "Consumer Defensive": "生活必需品",
    "Energy": "エネルギー", "Basic Materials": "素材", "Communication Services": "通信サービス",
    "Real Estate": "不動産", "Utilities": "公益",
}


def market_group(m):
    m = (m or "").strip()
    if m.startswith("NASDAQ"):
        return "NASDAQ"
    if m == "NYSE American":
        return "NYSE American"
    if m in ("NYSE", "NYSE Texas", "NYSE Arca"):
        return "NYSE"
    return "その他"


def size_class(mcap):
    try:
        v = float(mcap)
    except (TypeError, ValueError):
        return ""
    if v >= 200e9:
        return "超大型"
    if v >= 10e9:
        return "大型"
    if v >= 2e9:
        return "中型"
    if v > 0:
        return "小型"
    return ""


def rows(p):
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def main():
    tick = rows(T / "us_tickers.csv")
    sec = {r["code"]: r for r in rows(T / "us_sectors.csv")}
    mcap = {r["コード"]: r.get("時価総額") for r in rows(BASE / "fundamentals" / "fundamentals_latest.csv")}
    out_t, out_s = [], []
    for r in tick:
        c = r["code"]
        mk = market_group(r["market"])
        s = sec.get(c, {})
        out_t.append([c, r["name"], mk])
        out_s.append([c, r["name"], mk, SECTOR_JA.get(s.get("sector", ""), s.get("sector", "") or ""),
                      size_class(mcap.get(c)), 1, s.get("industry", ""), r["market"]])
    with open(T / "tse_tickers.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(["code", "name", "market"]); w.writerows(out_t)
    with open(T / "prime_tickers.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(["code", "name"]); w.writerows([x[:2] for x in out_t])
    with open(T / "sectors.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["code", "name", "market", "sector33", "size", "listed", "industry", "market_detail"])
        w.writerows(out_s)
    from collections import Counter
    print(f"銘柄 {len(out_t):,}: " + "・".join(f"{k} {v:,}" for k, v in Counter(x[2] for x in out_t).most_common()))
    print("規模: " + "・".join(f"{k or '不明'} {v:,}" for k, v in Counter(x[4] for x in out_s).most_common()))




# ---------------------------------------------------------------- スクリーニング用の円換算データ
# analyze_fundamentals.py（東証版のスコア・スクリーニング）は金額を「億円」で扱い、時価総額や
# 利益の下限も円で決めてある。米国株でも同じ基準で使えるよう、金額の列だけ円に換算した
# コピーを fundamentals/site/ に作る（株価・1株あたりの数字・比率はそのまま）。
# 換算は最新の為替（fundamentals/fx_latest.json、1ドルあたりの各通貨）。外国企業は財務の通貨から円へ。
import json
import pandas as pd
# ティッカー「NA」（Nano Labs）などが欠損扱いにならないよう、文字列 "NA" は欠損にしない
_NA_VALUES = sorted(set(pd._libs.parsers.STR_NA_VALUES) - {"NA"})
_read_csv_orig = pd.read_csv
def _read_csv_keep_na_ticker(*a, **k):
    if "na_values" not in k and "keep_default_na" not in k:
        k["keep_default_na"] = False
        k["na_values"] = _NA_VALUES
    return _read_csv_orig(*a, **k)
pd.read_csv = _read_csv_keep_na_ticker

MONEY_LATEST = ["時価総額", "売上高", "営業利益", "税引前利益", "当期純利益", "営業CF", "投資CF", "財務CF", "フリーCF",
                "売上高_前期", "売上高_前々期", "営業利益_前期", "営業利益_前々期", "当期純利益_前期", "当期純利益_前々期",
                "総資産", "自己資本", "有利子負債", "純有利子負債", "現金同等物", "投下資本", "EBITDA", "減価償却費",
                "支払利息", "時価総額(自己株式除く)"]
MONEY_YEAR = ["売上高", "売上原価", "売上総利益", "営業利益", "税引前利益", "当期純利益", "総資産", "自己資本", "流動資産",
              "流動負債", "営業CF", "投資CF", "財務CF", "フリーCF", "有利子負債", "純有利子負債", "現金同等物", "投下資本",
              "EBITDA", "減価償却費", "支払利息", "特別損益前純利益", "長期借入金", "株式発行収入"]


USD_COLS = {"時価総額", "時価総額(自己株式除く)"}   # 財務の通貨に関係なくドル建ての列


def jpy_rates():
    fx = json.loads((BASE / "fundamentals" / "fx_latest.json").read_text())
    usdjpy = float(fx["JPY"])
    rate = {k: usdjpy / float(v) for k, v in fx.items() if v}
    rate["USD"] = usdjpy
    return rate, usdjpy


def to_site(df, money, rate):
    d = df.copy()
    f = d["通貨"].fillna("USD").map(rate)
    for c in money:
        if c in USD_COLS:      # 時価総額は通貨に関係なくドルで持っている
            d[c] = pd.to_numeric(d[c], errors="coerce") * rate["USD"]
        elif c in d.columns:
            d[c] = pd.to_numeric(d[c], errors="coerce") * f
    if "業種" in d.columns:
        d["業種"] = d["業種"].map(lambda s: SECTOR_JA.get(s, s) if isinstance(s, str) else s)
    if "市場" in d.columns:
        d["市場"] = d["市場"].map(market_group)
    return d


def write_site_fundamentals():
    rate, usdjpy = jpy_rates()
    F = BASE / "fundamentals"
    out = F / "site"
    out.mkdir(exist_ok=True)
    lat = pd.read_csv(F / "fundamentals_latest.csv", encoding="utf-8-sig", dtype={"コード": str}, low_memory=False)
    yr = pd.read_csv(F / "fundamentals_by_year.csv", encoding="utf-8-sig", dtype={"コード": str}, low_memory=False)
    to_site(lat, MONEY_LATEST, rate).to_csv(out / "fundamentals_latest.csv", index=False, encoding="utf-8-sig")
    to_site(yr, MONEY_YEAR, rate).to_csv(out / "fundamentals_by_year.csv", index=False, encoding="utf-8-sig")
    (out / "usdjpy.txt").write_text(f"{usdjpy:.2f}\n")
    print(f"円換算データ: {out}（1ドル={usdjpy:.2f}円、{len(lat):,}銘柄）")


# ---------------------------------------------------------------- 銘柄ページ用のドル建てデータ
# 株式分析ダッシュボード・業績グラフ・理論株価は株価（ドル）と並べて見るので、金額はドルで持つ。
# 財務が USD 以外の外国企業（TSM の TWD など）は、金額と1株あたりの数字をドルに換算したコピーを
# fundamentals/site_usd/ に作る（USD の銘柄は元のまま）。
PER_SHARE = ["BPS", "EPS", "一株配当"]
MONEY_QUARTER = ["売上高", "売上原価", "売上総利益", "営業利益", "税引前利益", "当期純利益", "総資産", "自己資本",
                 "営業CF", "投資CF", "財務CF", "フリーCF", "有利子負債", "現金同等物", "EBITDA", "減価償却費"]


def to_usd(df, money):
    fx = json.loads((BASE / "fundamentals" / "fx_latest.json").read_text())
    d = df.copy()
    f = d["通貨"].fillna("USD").map(lambda c: 1.0 if c == "USD" else (1.0 / float(fx[c]) if fx.get(c) else float("nan")))
    for c in money + PER_SHARE:
        if c in d.columns and c not in USD_COLS:   # 時価総額はもともとドル
            d[c] = pd.to_numeric(d[c], errors="coerce") * f
    if "業種" in d.columns:
        d["業種"] = d["業種"].map(lambda s: SECTOR_JA.get(s, s) if isinstance(s, str) else s)
    if "市場" in d.columns:
        d["市場"] = d["市場"].map(market_group)
    d["財務の通貨"] = d["通貨"]
    d["通貨"] = "USD"
    return d


def write_site_usd():
    F = BASE / "fundamentals"
    out = F / "site_usd"
    out.mkdir(exist_ok=True)
    for name, money in (("fundamentals_latest.csv", MONEY_LATEST), ("fundamentals_by_year.csv", MONEY_YEAR),
                        ("fundamentals_by_quarter.csv", MONEY_QUARTER)):
        df = pd.read_csv(F / name, encoding="utf-8-sig", dtype={"コード": str}, low_memory=False)
        to_usd(df, money).to_csv(out / name, index=False, encoding="utf-8-sig")
    # 貸借対照表（us_fetch_balance.py）もドルにそろえる
    bs = F / "balance_sheet.json"
    if bs.exists():
        fx = json.loads((F / "fx_latest.json").read_text())
        data = json.loads(bs.read_text(encoding="utf-8"))
        for per in data.values():
            for r in per.values():
                c = r.get("ccy") or "USD"
                f = 1.0 if c == "USD" else (1.0 / float(fx[c]) if fx.get(c) else None)
                for k in ("ta", "ca", "cl", "tl", "na", "eq", "cash", "recv", "inv", "ppe", "pay"):
                    if k in r:
                        r[k] = r[k] * f if f else None
                r["ccy"] = "USD"
        (out / "balance_sheet.json").write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    print(f"ドル建てデータ: {out}")


if __name__ == "__main__":
    main()
    write_site_fundamentals()
    write_site_usd()

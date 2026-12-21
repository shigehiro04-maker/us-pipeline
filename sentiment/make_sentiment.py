"""センチメントページ（data/charts/sentiment.html）と、株式分析ダッシュボード用の銘柄ごとの要約
（data/sentiment/per/<コード>.json）を作る。通信なし・数秒。
入力：fetch_market_sentiment.py・fetch_news_sentiment.py・fetch_filing_sentiment.py の出力。
"""
import csv, json, datetime as dt, os, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent; ROOT = HERE.parent
SD = ROOT / "data" / "sentiment"
SITE = Path(os.environ["SENT_OUT"]) if os.environ.get("SENT_OUT") else ROOT / "data" / "charts"
PER = SD / "per"; PER.mkdir(parents=True, exist_ok=True)

# ページの設定（型 sentiment_template.html は東証版と共通）
CFG = {"key": "us", "reddit": True, "md": True, "idx": "S&P500", "erLabel": "決算発表文", "mdLabel": "MD&A",
       "groups": [["all", "すべて"], ["sp500", "S&P500"], ["ndx", "NASDAQ100"], ["dow", "NYダウ"], ["sox", "SOX指数"]],
       "note": ("<b>市場の心理</b>：CNN の Fear &amp; Greed Index と同じ考え方で、S&amp;P500・VIX・CBOE のプット/コール比・HYG（ハイイールド債）・"
                "IEF（米国債7〜10年）・SPY の無料データから自前で計算した指数です（CNN の値そのものではありません）。新高値・新安値と50日線より上の割合は "
                "S&amp;P500 採用銘柄の日足から数えています。<br>"
                "<b>ニュース</b>：Google ニュースの見出しだけ（本文は取っていません）を金融向けの言語モデル FinBERT で −1（弱気）〜＋1（強気）に点数化し、"
                "直近7日で平均しました。前週比は7〜13日前の平均との差。S&amp;P500・NASDAQ100・NYダウ・SOX の採用銘柄は毎日、それ以外は週1回の更新です。"
                "見出しの内容が銘柄と関係ない・言い回しが曖昧なときは点数が外れることがあります。<br>"
                "<b>決算の文章</b>：SEC EDGAR の決算発表文（8-K 添付 99.1）と 10-Q・10-K の「経営者による説明（MD&amp;A）」を文ごとに FinBERT で"
                "点数化した平均（論調）。変化は前回の同じ種類の書類との差です。<br>"
                "<b>Reddit の話題</b>：ApeWisdom の集計（Reddit の主な株式板での言及数・賛成数、直近24時間）。強気・弱気の区別はなく、話題になっている度合いです。")}


def jload(p, d=None):
    try: return json.load(open(p, encoding="utf-8"))
    except Exception: return d


def avg(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 3) if xs else None


def prior_week(daily):
    """7〜13日前の見出しの平均（前の週）"""
    today = dt.date.today(); s = n = 0
    for d, a, k in daily:
        age = (today - dt.date.fromisoformat(d)).days
        if 7 <= age < 14: s += a * k; n += k
    return round(s / n, 3) if n >= 5 else None  # 前の週の見出しが少ないときは比べない


def reddit():
    f = SD / "reddit_history.csv"
    if not f.exists(): return {}, None
    rows = list(csv.DictReader(open(f)))
    last = max(r["date"] for r in rows)
    hist = {}
    for r in rows:
        hist.setdefault(r["ticker"], []).append([r["date"], int(float(r["mentions"] or 0))])
    cur = {r["ticker"]: r for r in rows if r["date"] == last}
    return {t: {"rank": int(float(r["rank"])), "m": int(float(r["mentions"] or 0)), "up": int(float(r["upvotes"] or 0)),
                "m24": int(float(r["mentions_24h_ago"])) if r["mentions_24h_ago"] not in ("", "None") else None,
                "h": sorted(hist.get(t, []))[-30:]} for t, r in cur.items()}, last


def main():
    names = {r["code"]: r["name"] for r in csv.DictReader(open(ROOT / "tickers" / "us_tickers.csv", encoding="utf-8"))}
    members = {x["k"]: set(x["c"]) for x in jload(ROOT / "data" / "index_members.json", {"lists": []})["lists"]}
    mk = jload(SD / "market_sentiment.json", {})
    rd, rd_date = reddit()
    codes = sorted({p.stem for p in (SD / "news").glob("*.json")} | {p.stem for p in (SD / "filings").glob("*.json")} | set(rd))
    codes = [c for c in codes if c in names]
    rows = []
    for c in codes:
        nw = jload(SD / "news" / f"{c}.json"); fl = jload(SD / "filings" / f"{c}.json"); r = rd.get(c)
        d7 = (nw or {}).get("d7") or {}
        pw = prior_week(nw["daily"]) if nw else None
        er = (fl or {}).get("er") or {}; md = (fl or {}).get("md") or {}
        flag = "".join(k[0] for k in ("sp500", "ndx", "dow", "sox") if c in members.get(k, ()))  # s n d s
        rows.append([c, names[c][:60], d7.get("avg"), d7.get("n", 0), d7.get("pos", 0), d7.get("neg", 0),
                     round(d7["avg"] - pw, 3) if d7.get("avg") is not None and pw is not None else None,
                     r["m"] if r else None, r["rank"] if r else None,
                     er.get("last"), er.get("chg"), md.get("last"), md.get("chg"),
                     ",".join(k for k in ("sp500", "ndx", "dow", "sox") if c in members.get(k, ())),
                     (nw or {}).get("built", "")[:10]])
        per = {"code": c,
               "news": None if not nw else {"d1": nw["d1"], "d7": d7, "d30": nw["d30"], "pw": pw,
                                            "daily": nw["daily"][-30:], "built": nw["built"],
                                            "h": [{k: x[k] for k in ("t", "src", "url", "ts", "s")} for x in nw["h"][:12]]},
               "reddit": r, "reddit_date": rd_date,
               "filings": None if not fl else {"er": er, "md": md, "docs": [
                   {k: d.get(k) for k in ("form", "kind", "date", "period", "url", "tone", "pos", "neg", "n")} |
                   {"tp": (d.get("top_pos") or [None])[0], "tn": (d.get("top_neg") or [None])[0]} for d in fl["docs"]]},
               "mkt": {"total": mk.get("total"), "label": mk.get("label"), "asof": mk.get("asof")}}
        json.dump(per, open(PER / f"{c}.json", "w"), ensure_ascii=False, separators=(",", ":"))
    data = {"mkt": mk, "rows": rows, "rd_date": rd_date, "built": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "cfg": CFG}
    tmpl = (HERE / "sentiment_template.html").read_text(encoding="utf-8").replace("__SITE__", "米国株分析")
    head = ""
    try:
        sys.path.insert(0, str(ROOT)); import make_home
        t = make_home.TMPL; head = t[t.index("<script>(function(){var m="):t.index("</style>") + len("</style>")]
    except Exception as ex:
        print("トップ画面の見た目を読めませんでした:", ex)
    page = tmpl.replace("__HEAD__", head).replace("__DATA__", json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    SITE.mkdir(parents=True, exist_ok=True)
    (SITE / "sentiment.html").write_text(page, encoding="utf-8")
    json.dump({"asof": mk.get("asof"), "total": mk.get("total"), "label": mk.get("label"), "prev": mk.get("prev")},
              open(SITE / "sentiment_summary.json", "w"), ensure_ascii=False)
    print(f"センチメントページ: {SITE/'sentiment.html'}（{len(rows)}銘柄・{(SITE/'sentiment.html').stat().st_size/1024:.0f} KB）")


if __name__ == "__main__":
    main()

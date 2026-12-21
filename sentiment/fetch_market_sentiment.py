"""市場全体の心理指標（米国）。CNN の Fear & Greed と同じ考え方の7つの材料を自前の無料データで計算し、
0（極度の恐怖）〜100（極度の強欲）の総合点にする。各材料は直近1年（252営業日）の中での位置（百分位）。

材料：
 1 株価の勢い      S&P500 ÷ 125日線 − 1                       （高いほど強欲）
 2 新高値・新安値   S&P500採用銘柄の52週高値数 − 52週安値数      （高いほど強欲）
 3 上昇銘柄の広がり S&P500採用銘柄のうち50日線より上の割合      （高いほど強欲）
 4 プット/コール比  CBOE 全体のP/C比の5日平均                  （低いほど強欲）
 5 VIX            VIX ÷ 50日平均                              （低いほど強欲）
 6 ジャンク債の需要 HYG と IEF の20日騰落率の差                  （高いほど強欲）
 7 安全資産の需要   SPY と IEF の20日騰落率の差                  （高いほど強欲）
参考（総合点には入れない）：VIX期間構造（VIX÷VIX3M）、SKEW、Reddit の話題度上位（ApeWisdom）。

出力：data/sentiment/market_sentiment.json（ページ用）、data/sentiment/market_history.csv
通信：Yahoo（日足）、CBOE 日次統計（P/C比、初回だけ1年分さかのぼる）、ApeWisdom。数十秒〜数分。
"""
import json, time, datetime as dt
from pathlib import Path
import numpy as np, pandas as pd, requests, yfinance as yf

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "sentiment"; OUT.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "kabu-sentiment/0.1 (personal research)"}
WIN = 252


def yahoo(sym, period="3y"):
    h = yf.Ticker(sym).history(period=period, auto_adjust=True)
    h.index = h.index.tz_localize(None).normalize()
    return h["Close"].rename(sym)


def local_close(path):
    d = pd.read_csv(path, usecols=lambda c: c.lower() in ("date", "close"))
    d.columns = [c.lower() for c in d.columns]
    return d.set_index(pd.to_datetime(d["date"]))["close"]


def putcall():
    """CBOE の日次統計から TOTAL PUT/CALL RATIO をためる（足りない日だけ取る）"""
    f = OUT / "putcall.csv"
    have = pd.read_csv(f, parse_dates=["date"]).set_index("date")["pc"] if f.exists() else pd.Series(dtype=float)
    days = pd.bdate_range(dt.date.today() - dt.timedelta(days=400), dt.date.today() - dt.timedelta(days=1))
    miss = [d for d in days if d not in have.index]
    tried = set(json.load(open(OUT / "putcall_skip.json"))) if (OUT / "putcall_skip.json").exists() else set()
    new = {}
    for d in miss:
        k = d.strftime("%Y-%m-%d")
        if k in tried and d < pd.Timestamp.today() - pd.Timedelta(days=7):
            continue  # 休場日など
        try:
            r = requests.get(f"https://cdn.cboe.com/data/us/options/market_statistics/daily/{k}_daily_options",
                             headers=UA, timeout=20)
            v = next((x["value"] for x in r.json()["ratios"] if x["name"] == "TOTAL PUT/CALL RATIO"), None) if r.ok else None
            if v: new[d] = float(v)
            else: tried.add(k)
        except Exception:
            tried.add(k)
        time.sleep(0.3)
    json.dump(sorted(tried), open(OUT / "putcall_skip.json", "w"))
    s = pd.concat([have, pd.Series(new, dtype=float)]).sort_index()
    s = s[~s.index.duplicated()]
    s.rename("pc").rename_axis("date").to_csv(f)
    print(f"P/C比: {len(s)}日分（新規 {len(new)}）")
    return s


def breadth():
    """S&P500 採用銘柄の 52週高値・安値の数、50日線より上の割合（手元の日足から）"""
    mem = next(x["c"] for x in json.load(open(ROOT / "data" / "index_members.json"))["lists"] if x["k"] == "sp500")
    cl = {}
    for c in mem:
        p = ROOT / "data" / "prices" / f"{c}.csv"
        if p.exists():
            s = local_close(p); cl[c] = s[s.index >= pd.Timestamp.today() - pd.Timedelta(days=365 * 3)]
    df = pd.DataFrame(cl).sort_index()
    hi = (df >= df.rolling(252, min_periods=200).max()).sum(1)
    lo = (df <= df.rolling(252, min_periods=200).min()).sum(1)
    n = df.notna().sum(1)
    above = (df > df.rolling(50).mean()).sum(1) / n * 100
    print(f"広がり: S&P500 {df.shape[1]}銘柄")
    return (hi - lo).rename("hilo"), above.rename("above50"), hi.rename("hi"), lo.rename("lo")


def pct_rank(s, invert=False):
    r = s.rolling(WIN, min_periods=120).apply(lambda a: (a[:-1] < a[-1]).mean() * 100 + (a[:-1] == a[-1]).mean() * 50, raw=True)
    return 100 - r if invert else r


def reddit_hype(pages=7):
    rows = []
    for p in range(1, pages + 1):
        try:
            r = requests.get(f"https://apewisdom.io/api/v1.0/filter/all-stocks/page/{p}", headers=UA, timeout=20)
            j = r.json(); rows += j.get("results", [])
            if p >= j.get("pages", 1): break
        except Exception as e:
            print("ApeWisdom:", e); break
        time.sleep(0.5)
    today = dt.date.today().isoformat()
    df = pd.DataFrame(rows)
    if len(df):
        df["date"] = today
        h = OUT / "reddit_history.csv"
        old = pd.read_csv(h) if h.exists() else pd.DataFrame()
        old = old[old.get("date", pd.Series(dtype=str)) != today] if len(old) else old
        pd.concat([old, df[["date", "ticker", "rank", "mentions", "upvotes", "mentions_24h_ago", "rank_24h_ago"]]]) \
          .to_csv(h, index=False)
    print(f"Reddit 話題度: {len(df)}銘柄")
    return df


def label(v):
    if v is None or np.isnan(v): return "—"
    return "極度の恐怖" if v < 25 else "恐怖" if v < 45 else "中立" if v <= 55 else "強欲" if v <= 75 else "極度の強欲"


def main():
    sp = local_close(ROOT / "主要指数" / "data" / "sp500.csv")
    vix = local_close(ROOT / "主要指数" / "data" / "vix.csv")
    px = pd.concat([yahoo(s) for s in ["SPY", "HYG", "IEF", "^VIX3M", "^SKEW", "^VIX9D"]], axis=1)
    pc = putcall()
    hilo, above, hi, lo = breadth()
    raw = pd.DataFrame({
        "momentum": sp / sp.rolling(125).mean() - 1,
        "hilo": hilo, "above50": above,
        "putcall": pc.rolling(5, min_periods=3).mean(),
        "vix": vix / vix.rolling(50).mean(),
        "junk": px["HYG"].pct_change(20) - px["IEF"].pct_change(20),
        "safe": px["SPY"].pct_change(20) - px["IEF"].pct_change(20),
    })
    raw = raw[raw.index >= pd.Timestamp.today() - pd.Timedelta(days=365 * 3)].sort_index()
    raw = raw.dropna(subset=["momentum"]).ffill(limit=3)
    sc = pd.DataFrame({k: pct_rank(raw[k], invert=k in ("putcall", "vix")) for k in raw})
    sc["total"] = sc.mean(1, skipna=True).where(sc.notna().sum(1) >= 5)
    ext = pd.DataFrame({"vix": vix, "vix3m": px["^VIX3M"], "vix9d": px["^VIX9D"], "skew": px["^SKEW"],
                        "hi": hi, "lo": lo}).reindex(sc.index)
    hist = pd.concat([sc.add_prefix("s_"), raw.add_prefix("r_"), ext.add_prefix("x_")], axis=1).dropna(subset=["s_total"])
    hist.round(4).rename_axis("date").to_csv(OUT / "market_history.csv")

    last = hist.index[-1]; L = hist.loc[last]
    def ago(n):
        i = max(0, len(hist) - 1 - n); return round(float(hist["s_total"].iloc[i]), 1)
    names = {"momentum": "株価の勢い", "hilo": "新高値・新安値", "above50": "上昇銘柄の広がり",
             "putcall": "プット/コール比", "vix": "VIX（恐怖指数）", "junk": "ジャンク債の需要", "safe": "安全資産の需要"}
    fmt = {"momentum": lambda v: f"125日線比 {v*100:+.1f}%", "hilo": lambda v: f"高値{int(L['x_hi'])}・安値{int(L['x_lo'])}（差 {v:+.0f}）",
           "above50": lambda v: f"50日線より上 {v:.0f}%", "putcall": lambda v: f"5日平均 {v:.2f}",
           "vix": lambda v: f"VIX {L['x_vix']:.1f}（50日平均比 {(v-1)*100:+.0f}%）",
           "junk": lambda v: f"20日の差 {v*100:+.2f}pt", "safe": lambda v: f"20日の差 {v*100:+.2f}pt"}
    desc = {"momentum": "S&P500 が125日移動平均よりどれだけ上か下か。上にあるほど強気（強欲）。",
            "hilo": "S&P500 採用銘柄のうち52週高値を付けた数と52週安値を付けた数の差。高値が多いほど強欲。",
            "above50": "S&P500 採用銘柄のうち株価が50日移動平均より上にある割合。広く上がっているほど強欲。",
            "putcall": "CBOE 全体のプット（売る権利）÷コール（買う権利）の売買高の5日平均。プットが多いほど恐怖。",
            "vix": "VIX（S&P500 の予想変動率）とその50日平均の比。VIX が平均より高いほど恐怖。",
            "junk": "ハイイールド債（HYG）と米国債（IEF）の20日騰落率の差。低格付け債が買われるほど強欲。",
            "safe": "株（SPY）と米国債（IEF）の20日騰落率の差。株が債券より上がるほど強欲、債券に逃げるほど恐怖。"}
    # 材料ごとのグラフ（ページの型が読む。s は hist の中の系列名）
    charts = {
        "momentum": {"lines": [{"s": "sp", "c": "fg"}, {"s": "sp125", "c": "mut", "dash": 1}], "leg": "━ S&P500　┅ 125日移動平均"},
        "hilo": {"lines": [{"s": "hi", "c": "up", "bar": 1}, {"s": "lo", "c": "dn", "bar": 1, "neg": 1}], "ref": 0, "refl": "0",
                 "leg": "上：52週高値の数　下：52週安値の数"},
        "above50": {"lines": [{"s": "r.above50", "c": "fg"}], "ref": 50, "refl": "50%", "lo": 0, "hi": 100, "u": "%",
                    "leg": "━ 50日線より上の銘柄の割合"},
        "putcall": {"lines": [{"s": "r.putcall", "c": "fg"}], "ref": "avg", "d": 2, "leg": "━ P/C比の5日平均　┅ 1年平均"},
        "vix": {"lines": [{"s": "vix", "c": "fg"}, {"s": "vix50", "c": "mut", "dash": 1}], "leg": "━ VIX　┅ 50日移動平均"},
        "junk": {"lines": [{"s": "r.junk", "c": "fg", "mul": 100}], "ref": 0, "refl": "0", "d": 1, "u": "pt",
                 "leg": "━ HYG−IEF の20日騰落率の差"},
        "safe": {"lines": [{"s": "r.safe", "c": "fg", "mul": 100}], "ref": 0, "refl": "0", "d": 1, "u": "pt",
                 "leg": "━ SPY−IEF の20日騰落率の差"}}
    comp = []
    for k in names:
        v = L.get(f"s_{k}")
        comp.append({"k": k, "t": names[k], "desc": desc[k], "chart": charts[k], "s": None if pd.isna(v) else round(float(v), 1),
                     "lab": label(v), "raw": fmt[k](L[f"r_{k}"]) if not pd.isna(L[f"r_{k}"]) else "—",
                     "spark": [None if pd.isna(x) else round(float(x), 1) for x in hist[f"s_{k}"].iloc[-120:]]})
    hype = reddit_hype()
    j = {
        "asof": last.strftime("%Y-%m-%d"), "built": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "total": round(float(L["s_total"]), 1), "label": label(L["s_total"]),
        "prev": {"前日": ago(1), "1週間前": ago(5), "1か月前": ago(21), "1年前": ago(252)},
        "comp": comp,
        "ref": {"vix_term": round(float(L["x_vix"] / L["x_vix3m"]), 3) if L["x_vix3m"] else None,
                "vix9d": round(float(L["x_vix9d"]), 2), "vix": round(float(L["x_vix"]), 2),
                "vix3m": round(float(L["x_vix3m"]), 2), "skew": round(float(L["x_skew"]), 1)},
        "hist": {"d": [d.strftime("%Y-%m-%d") for d in hist.index], "total": hist["s_total"].round(1).tolist(),
                 "sp": [None if pd.isna(x) else round(float(x), 2) for x in sp.reindex(hist.index)],
                 # 材料ごとのグラフ用（元の値と点数）
                 "r": {k: [None if pd.isna(x) else round(float(x), 4) for x in hist[f"r_{k}"]] for k in names},
                 "s": {k: [None if pd.isna(x) else round(float(x), 1) for x in hist[f"s_{k}"]] for k in names},
                 "vix": [None if pd.isna(x) else round(float(x), 2) for x in hist["x_vix"]],
                 "hi": [None if pd.isna(x) else int(x) for x in hist["x_hi"]],
                 "lo": [None if pd.isna(x) else int(x) for x in hist["x_lo"]],
                 "sp125": [None if pd.isna(x) else round(float(x), 2) for x in sp.rolling(125).mean().reindex(hist.index)],
                 "vix50": [None if pd.isna(x) else round(float(x), 2) for x in vix.rolling(50).mean().reindex(hist.index)]},
        "reddit": hype.head(30)[["ticker", "name", "rank", "mentions", "upvotes", "mentions_24h_ago", "rank_24h_ago"]]
                      .to_dict("records") if len(hype) else [],
    }
    json.dump(j, open(OUT / "market_sentiment.json", "w"), ensure_ascii=False)
    print(f"市場心理 {j['asof']}: {j['total']}（{j['label']}）", {c['t']: c['s'] for c in comp})


if __name__ == "__main__":
    main()

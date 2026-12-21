"""センチメント分析：無料データ元の取得テスト（書き込みなし・数銘柄だけ）"""
import json, time, datetime as dt
import requests, yfinance as yf

UA = {"User-Agent": "Mozilla/5.0 (Macintosh) kabu-sentiment-test"}
SEC_UA = {"User-Agent": "kabu-sentiment personal research shigenohiroto@example.com"}
T = ["AAPL", "NVDA", "PLTR", "SOFI", "CVV"]  # 大型〜小型

def show(name, ok, info):
    print(f"[{'OK ' if ok else 'NG '}] {name}: {info}")

def t_get(url, h=UA, **kw):
    t0 = time.time()
    r = requests.get(url, headers=h, timeout=20, **kw)
    return r, time.time() - t0

# 1) Yahoo ニュース（yfinance）
for s in T:
    try:
        t0 = time.time(); n = yf.Ticker(s).news or []
        titles = [ (x.get("content") or x).get("title") for x in n ][:2]
        show(f"yahoo news {s}", len(n) > 0, f"{len(n)}件 {time.time()-t0:.1f}s {titles}")
    except Exception as e:
        show(f"yahoo news {s}", False, e)

# 2) Google ニュース RSS（銘柄別）
for s in T[:2]:
    try:
        r, sec = t_get(f"https://news.google.com/rss/search?q={s}+stock&hl=en-US&gl=US&ceid=US:en")
        show(f"google rss {s}", r.ok, f"{r.status_code} items={r.text.count('<item>')} {sec:.1f}s")
    except Exception as e:
        show("google rss", False, e)

# 3) StockTwits
for s in T:
    try:
        r, sec = t_get(f"https://api.stocktwits.com/api/2/streams/symbol/{s}.json")
        info = f"{r.status_code} {sec:.1f}s"
        if r.ok:
            m = r.json().get("messages", [])
            tag = [ (x.get("entities") or {}).get("sentiment") for x in m ]
            bull = sum(1 for t in tag if t and t.get("basic") == "Bullish")
            bear = sum(1 for t in tag if t and t.get("basic") == "Bearish")
            info += f" msgs={len(m)} bull={bull} bear={bear} limit={r.headers.get('X-RateLimit-Limit')} remain={r.headers.get('X-RateLimit-Remaining')}"
        else:
            info += " " + r.text[:120].replace("\n", " ")
        show(f"stocktwits {s}", r.ok, info)
    except Exception as e:
        show(f"stocktwits {s}", False, e)

# 4) SEC EDGAR（提出書類一覧）
try:
    r, sec = t_get("https://www.sec.gov/files/company_tickers.json", SEC_UA)
    show("sec tickers", r.ok, f"{r.status_code} {len(r.json()) if r.ok else ''} {sec:.1f}s")
    r, sec = t_get("https://data.sec.gov/submissions/CIK0000320193.json", SEC_UA)
    if r.ok:
        f = r.json()["filings"]["recent"]
        recent = [(f["form"][i], f["filingDate"][i]) for i in range(8)]
        show("sec submissions AAPL", True, f"{sec:.1f}s {recent}")
    else:
        show("sec submissions", False, r.status_code)
except Exception as e:
    show("sec", False, e)

# 5) 市場全体の心理
tests = {
    "cnn fear&greed": "https://production.dataviz.cnn.io/index/fearandgreed/graphdata",
    "aaii survey xls": "https://www.aaii.com/files/surveys/sentiment.xls",
    "cboe p/c daily": f"https://cdn.cboe.com/data/us/options/market_statistics/daily/{(dt.date.today()-dt.timedelta(days=3)).isoformat()}_daily_options",
    "cboe vix3m csv": "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX3M_History.csv",
    "naaim exposure": "https://naaim.org/programs/naaim-exposure-index/",
}
for k, u in tests.items():
    try:
        r, sec = t_get(u)
        show(k, r.ok, f"{r.status_code} {len(r.content)}B {sec:.1f}s {r.headers.get('content-type')}")
    except Exception as e:
        show(k, False, e)
for s in ["^VIX", "^VIX9D", "^VIX3M", "^SKEW", "HYG", "IEF"]:
    try:
        h = yf.Ticker(s).history(period="5d")
        show(f"yahoo {s}", len(h) > 0, f"{len(h)}行 last={h['Close'].iloc[-1]:.2f}" if len(h) else "なし")
    except Exception as e:
        show(f"yahoo {s}", False, e)

"""代わりの窓口のテスト：SNS・銘柄別ニュース・回数制限"""
import time, requests
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"}
def g(name, url, n=200):
    try:
        t0 = time.time(); r = requests.get(url, headers=UA, timeout=20)
        print(f"[{'OK ' if r.ok else 'NG '}] {name}: {r.status_code} {len(r.content)}B {time.time()-t0:.1f}s {r.text[:n].replace(chr(10),' ')!r}")
        return r
    except Exception as e:
        print(f"[NG ] {name}: {e}")

g("yahoo rss AAPL", "https://feeds.finance.yahoo.com/rss/2.0/headline?s=AAPL&region=US&lang=en-US", 120)
g("nasdaq rss AAPL", "https://www.nasdaq.com/feed/rssoutbound?symbol=AAPL", 120)
g("finviz quote", "https://finviz.com/quote.ashx?t=AAPL", 80)
g("stocktwits trending", "https://api.stocktwits.com/api/2/trending/symbols.json", 80)
g("reddit wsb json", "https://www.reddit.com/r/wallstreetbets/new.json?limit=5", 120)
g("reddit old json", "https://old.reddit.com/r/stocks/new.json?limit=5", 120)
g("apewisdom", "https://apewisdom.io/api/v1.0/filter/all-stocks/page/1", 300)
g("tradestie wsb", "https://api.tradestie.com/v1/apps/reddit", 200)
g("huggingface finbert", "https://huggingface.co/api/models/ProsusAI/finbert", 120)
g("sec 8-K index AAPL", "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0000320193&type=8-K&count=5&output=atom", 80)

# Google RSS の連続取得（60回）で制限がかかるか
syms = "MSFT AMZN GOOGL META TSLA AVGO JPM V MA UNH XOM HD PG COST JNJ ABBV BAC KO PEP MRK WMT CVX ORCL CRM AMD NFLX ADBE TMO LIN MCD CSCO ABT DIS WFC INTU IBM QCOM GE CAT VZ TXN AMGN PM NOW ISRG SPGI GS UBER BKNG RTX HON LOW NEE PFE UNP BLK T ELV".split()
t0 = time.time(); codes = {}; items = 0
for s in syms:
    r = requests.get(f"https://news.google.com/rss/search?q=%22{s}%22+stock+when:7d&hl=en-US&gl=US&ceid=US:en", headers=UA, timeout=20)
    codes[r.status_code] = codes.get(r.status_code, 0) + 1; items += r.text.count("<item>")
print(f"google rss x{len(syms)}: {codes} 平均{items/len(syms):.0f}件 {time.time()-t0:.0f}s")

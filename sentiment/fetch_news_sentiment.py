"""銘柄別ニュース見出しのセンチメント（米国）。
Google ニュースの RSS から直近7日の見出し・配信元・リンク・時刻だけを取り（本文は取らない）、
FinBERT（sent_model.py）で −1〜+1 に点数化して data/sentiment/news/<コード>.json に30日分ためる。

使い方：
  fetch_news_sentiment.py --set daily   S&P500・NASDAQ100・NYダウ・SOX の採用銘柄＋ sentiment/daily_extra.txt（毎日）
  fetch_news_sentiment.py --set all     全銘柄（週1回。約2〜3時間）
  fetch_news_sentiment.py AAPL MSFT     指定した銘柄だけ
Google の回数制限に配慮して1件ごとに間隔をあけ、429 が返ったら待ってからやり直す。
"""
import sys, os, re, json, time, html, argparse, datetime as dt
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote
import xml.etree.ElementTree as ET
import pandas as pd, requests

HERE = Path(__file__).resolve().parent; ROOT = HERE.parent
sys.path.insert(0, str(HERE))
OUT = ROOT / "data" / "sentiment" / "news"; OUT.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "kabu-sentiment/0.1 (personal research)"}
GAP = 1.6       # 1件ごとの間隔（秒）
KEEP = 30       # 保存する日数
N429 = [0]      # 429（回数制限）を受けた回数

SUFFIX = re.compile(r"\b(incorporated|inc|corp|corporation|company|co|holdings?|group|ltd|limited|plc|n\.?v|s\.?a|ag|se|l\.?p|llc|"
                    r"trust|the|class [a-c]|common stock|ordinary shares?|american depositary shares?|ads|adr|sponsored)\b\.?", re.I)


def short_name(name):
    s = re.split(r"\s[-–(]|,", name or "")[0]
    s = SUFFIX.sub("", s); s = re.sub(r"[^\w&'. -]", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" .&-")
    return s


def names():
    t = pd.read_csv(ROOT / "tickers" / "us_tickers.csv", dtype=str)
    return {r.code: short_name(r.name) for r in t.itertuples()}


def universe(kind):
    if kind == "all":
        codes = set(pd.read_csv(ROOT / "tickers" / "us_tickers.csv", dtype=str)["code"])
        have = {p.stem for p in (ROOT / "data" / "prices").glob("*.csv")}
        return sorted(codes & have) if have else sorted(codes)  # クラウドでは株価を取り出さないので一覧だけ
    L = json.load(open(ROOT / "data" / "index_members.json"))["lists"]
    s = set()
    for x in L:
        if x["k"] in ("sp500", "ndx", "dow", "sox"): s |= set(x["c"])
    ex = HERE / "daily_extra.txt"
    if ex.exists():
        s |= {w.strip().upper() for w in ex.read_text().split() if w.strip() and not w.startswith("#")}
    return sorted(s)


# 記事ではない株価・予想・書類のページ
NOT_NEWS = re.compile(r"(stock price (and|&) (data|news|quote)|share price today|live chart|stock (price )?forecasts?\b|"
                      r"stock quote|price prediction|historical (prices|data)|^form (144|4|3)\b|stock price, news)", re.I)


def relevant(title, code, nm):
    if NOT_NEWS.search(title): return False
    first = nm.split(" ")[0] if nm else ""
    keys = [w for w in [nm, first if len(first) >= 4 else ""] if w]
    # 社名は大文字小文字を区別（Visa と visa、Apple と apple を分ける）
    if any(re.search(rf"\b{re.escape(k)}\b", title) for k in keys): return True
    if len(code) >= 2 and re.search(rf"(\${code}\b|\({code}\)|\b{code}\b(?= (stock|shares)))", title): return True
    return len(code) >= 3 and re.search(rf"\b{re.escape(code)}\b", title) is not None


def fetch(code, nm, tries=3):
    q = f'"{nm}" (stock OR shares) when:7d' if nm else f'"{code}" stock when:7d'
    url = f"https://news.google.com/rss/search?q={quote(q)}&hl=en-US&gl=US&ceid=US:en"
    for k in range(tries):
        r = requests.get(url, headers=UA, timeout=25)
        if r.status_code == 429:
            N429[0] += 1
            w = 60 * (k + 1); print(f"  {code}: 429 → {w}秒待ち"); time.sleep(w); continue
        r.raise_for_status(); break
    else:
        raise RuntimeError("429 が続いた")
    items = []
    for it in ET.fromstring(r.content).iter("item"):
        title = html.unescape(it.findtext("title") or "")
        src = it.findtext("source") or ""
        if src and title.endswith(" - " + src): title = title[: -len(src) - 3]
        try: ts = parsedate_to_datetime(it.findtext("pubDate")).astimezone(dt.timezone.utc)
        except Exception: continue
        if relevant(title, code, nm):
            items.append({"t": title, "src": src, "url": it.findtext("link"), "ts": ts.strftime("%Y-%m-%dT%H:%MZ")})
    # 同じ見出しは1つに
    seen, uniq = set(), []
    for x in sorted(items, key=lambda x: x["ts"], reverse=True):
        k = re.sub(r"\W+", "", x["t"].lower())[:70]
        if k not in seen: seen.add(k); uniq.append(x)
    return uniq[:60]


def summarize(h):
    now = dt.datetime.now(dt.timezone.utc)
    def win(days):
        xs = [x["s"] for x in h if (now - dt.datetime.fromisoformat(x["ts"].replace("Z", "+00:00"))).days < days]
        if not xs: return {"n": 0, "avg": None, "pos": 0, "neg": 0}
        return {"n": len(xs), "avg": round(sum(xs) / len(xs), 3),
                "pos": sum(1 for s in xs if s >= 0.3), "neg": sum(1 for s in xs if s <= -0.3)}
    daily = {}
    for x in h:
        d = x["ts"][:10]; daily.setdefault(d, []).append(x["s"])
    return {"d7": win(7), "d1": win(1), "d30": win(30),
            "daily": [[d, round(sum(v) / len(v), 3), len(v)] for d, v in sorted(daily.items())]}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("codes", nargs="*"); ap.add_argument("--set")
    ap.add_argument("--shard", default="", help="クラウドで分けて動かすとき 0/4 のように「何番目/いくつに分けるか」")
    ap.add_argument("--limit", type=int, default=0, help="試験用：先頭から何銘柄だけ")
    a = ap.parse_args()
    codes = [c.upper() for c in a.codes] or universe(a.set or "daily")
    if a.shard:
        i, n = map(int, a.shard.split("/")); codes = codes[i::n]
    if a.limit:
        codes = codes[:a.limit]
    import sent_model
    nm = names(); t0 = time.time(); ok = ng = 0
    dl = float(os.environ.get("SENT_DEADLINE") or 0)  # クラウド：6時間の上限の前に止める（UNIX 時刻）
    for i, c in enumerate(codes):
        if dl and time.time() > dl:
            print(f"時間切れのため {i}/{len(codes)} 銘柄で止めます（残りは次の回）"); break
        f = OUT / f"{c}.json"
        try:
            new = fetch(c, nm.get(c, ""))
            old = json.load(open(f))["h"] if f.exists() else []
            have = {x["url"] for x in old}
            add = [x for x in new if x["url"] not in have]
            if add:
                for x, (s, l) in zip(add, sent_model.score([x["t"] for x in add])): x["s"], x["l"] = s, l
            cut = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=KEEP)).strftime("%Y-%m-%dT%H:%MZ")
            h = sorted([x for x in old + add if x["ts"] >= cut], key=lambda x: x["ts"], reverse=True)
            json.dump({"code": c, "q": nm.get(c, ""), "built": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                       **summarize(h), "h": h}, open(f, "w"), ensure_ascii=False)
            ok += 1
        except Exception as e:
            ng += 1; print(f"  {c}: {e}")
        if (i + 1) % 50 == 0:
            print(f"{i+1}/{len(codes)} 成功{ok} 失敗{ng} {time.time()-t0:.0f}s")
        time.sleep(GAP)
    el = time.time() - t0
    print(f"ニュースのセンチメント: {ok}/{len(codes)} 銘柄（失敗 {ng}・429 {N429[0]}回）{el:.0f}s・1銘柄 {el/max(1,len(codes)):.1f}s")


if __name__ == "__main__":
    main()

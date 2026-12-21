"""決算説明の文章のセンチメント（米国、SEC EDGAR・無料）。
- 決算発表文：8-K のうち Item 2.02（Results of Operations）の添付 EX-99.1
- 経営者による説明：10-Q・10-K の MD&A（Management's Discussion and Analysis）
文を1つずつ FinBERT で点数化し、書類ごとの「論調」（平均点）・前向き/後ろ向きの文の割合を
data/sentiment/filings/<コード>.json に保存。新しい書類だけを取る（取得済みの書類は取り直さない）。
SEC の決まりに従い、名乗り（User-Agent）に連絡先を入れ、1秒10回未満に抑える。
使い方： fetch_filing_sentiment.py AAPL MSFT ／ --set daily ／ --set all
"""
import sys, re, json, time, html, argparse, datetime as dt
from pathlib import Path
import requests

HERE = Path(__file__).resolve().parent; ROOT = HERE.parent
sys.path.insert(0, str(HERE))
OUT = ROOT / "data" / "sentiment" / "filings"; OUT.mkdir(parents=True, exist_ok=True)
# SEC の名乗り。sentiment/sec_contact.txt に連絡先（メールアドレス）を1行書くとそれを使う
# クラウドでは GitHub の Secrets（SEC_CONTACT）から渡す（公開リポジトリにアドレスを置かないため）
import os
_c = os.environ.get("SEC_CONTACT") or ((HERE / "sec_contact.txt").read_text().strip() if (HERE / "sec_contact.txt").exists() else "")
if not _c:
    raise SystemExit("SEC の連絡先（SEC_CONTACT または sentiment/sec_contact.txt）がありません")
SEC_UA = {"User-Agent": f"kabu-sentiment personal research {_c}"}
N_8K, N_10Q = 4, 4          # 直近約1年分（決算発表文4回・10-Q/10-K 4回）
CAP_8K, CAP_10Q = 200, 300  # 1書類で点数化する文の数の上限（多いときは全体から均等に間引く）
_last = [0.0]


def sec_get(url, **kw):
    w = 0.12 - (time.time() - _last[0])
    if w > 0: time.sleep(w)
    _last[0] = time.time()
    r = requests.get(url, headers=SEC_UA, timeout=30, **kw); r.raise_for_status(); return r


def cik_map():
    f = ROOT / "data" / "sentiment" / "sec_tickers.json"
    if not f.exists() or time.time() - f.stat().st_mtime > 7 * 86400:
        f.write_text(sec_get("https://www.sec.gov/files/company_tickers.json").text)
    return {v["ticker"].upper().replace("-", "."): v["cik_str"] for v in json.load(open(f)).values()}


def text_of(raw):
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    t = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t)).replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", t)


def sentences(t, cap):
    out = []
    for para in t.split("\n"):
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", para.strip()):
            s = s.strip()
            letters = sum(ch.isalpha() for ch in s)
            digits = sum(ch.isdigit() for ch in s)
            table_row = re.search(r"\(\d[\d,.]*\)\s*\(?[\d,.]+\)?\s*$|[\d,]{3,}\s+\(?[\d,]{3,}\)?\s*$", s)  # 決算表の行
            words = len(re.findall(r"[A-Za-z]{2,}", s))
            if (50 <= len(s) <= 500 and letters > 0.6 * len(s) and digits <= 0.12 * len(s) and words >= 7
                    and not table_row and not re.search(r"forward-looking statements|safe harbor", s, re.I)):
                out.append(s)
    if len(out) > cap:  # 長い書類は全体から均等に間引く
        step = len(out) / cap; out = [out[int(i * step)] for i in range(cap)]
    return out


def mdna(t):
    m = list(re.finditer(r"(?i)item\s*[27]\.?\s*management.{0,3}s discussion and analysis", t))
    if not m: return t
    st = m[-1].start() if len(m) > 1 else m[0].start()  # 目次の次の本文
    en = re.search(r"(?i)item\s*(3|7a)\.?\s*quantitative and qualitative", t[st + 200:])
    return t[st: st + 200 + en.start()] if en else t[st: st + 150000]


def tone(sents):
    import sent_model
    if not sents: return None
    sc = sent_model.score(sents, max_len=128)
    vals = [s for s, _ in sc]
    rank = sorted(zip(vals, sents))
    return {"n": len(vals), "tone": round(sum(vals) / len(vals), 3),
            "pos": round(sum(v >= 0.5 for v in vals) / len(vals) * 100, 1),
            "neg": round(sum(v <= -0.5 for v in vals) / len(vals) * 100, 1),
            "top_pos": [s[:240] for v, s in rank[-2:][::-1] if v > 0.5],
            "top_neg": [s[:240] for v, s in rank[:2] if v < -0.5]}


def one(code, cik):
    f = OUT / f"{code}.json"
    old = json.load(open(f)) if f.exists() else {"docs": []}
    have = {d["acc"] for d in old["docs"]}
    sub = sec_get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json").json()["filings"]["recent"]
    pick8, pick10 = [], []
    for i, form in enumerate(sub["form"]):
        acc = sub["accessionNumber"][i]
        if form == "8-K" and "2.02" in (sub["items"][i] or "") and len(pick8) < N_8K: pick8.append(i)
        if form in ("10-Q", "10-K") and len(pick10) < N_10Q: pick10.append(i)
    docs = list(old["docs"])
    for i in pick8 + pick10:
        acc = sub["accessionNumber"][i]
        if acc in have: continue
        base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}"
        form = sub["form"][i]
        try:
            if form == "8-K":
                idx = sec_get(f"{base}/index.json").json()["directory"]["item"]
                ex = [x["name"] for x in idx if re.search(r"ex[-_]?99", x["name"], re.I) and x["name"].lower().endswith((".htm", ".html", ".txt"))]
                if not ex: continue
                url = f"{base}/{sorted(ex)[0]}"; body = text_of(sec_get(url).text)
                kind = "決算発表文"
            else:
                url = f"{base}/{sub['primaryDocument'][i]}"; body = mdna(text_of(sec_get(url).text))
                kind = "MD&A（" + form + "）"
            t = tone(sentences(body, CAP_8K if form == "8-K" else CAP_10Q))
            if t:
                docs.append({"acc": acc, "form": form, "kind": kind, "date": sub["filingDate"][i],
                             "period": sub["reportDate"][i], "url": url, **t})
        except Exception as e:
            print(f"  {code} {form} {acc}: {e}")
    docs.sort(key=lambda d: d["date"], reverse=True)
    keep = [d for d in docs if d["form"] == "8-K"][:N_8K] + [d for d in docs if d["form"] != "8-K"][:N_10Q]
    keep.sort(key=lambda d: d["date"], reverse=True)
    def trend(ds):  # 直近と前回の差
        return round(ds[0]["tone"] - ds[1]["tone"], 3) if len(ds) >= 2 else None
    e8 = [d for d in keep if d["form"] == "8-K"]; e10 = [d for d in keep if d["form"] != "8-K"]
    json.dump({"code": code, "cik": cik, "built": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
               "er": {"last": e8[0]["tone"] if e8 else None, "chg": trend(e8), "date": e8[0]["date"] if e8 else None},
               "md": {"last": e10[0]["tone"] if e10 else None, "chg": trend(e10), "date": e10[0]["date"] if e10 else None},
               "docs": keep}, open(f, "w"), ensure_ascii=False)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("codes", nargs="*"); ap.add_argument("--set")
    ap.add_argument("--shard", default="", help="0/12 のように「何番目/いくつに分けるか」")
    a = ap.parse_args()
    from fetch_news_sentiment import universe
    codes = [c.upper() for c in a.codes] or universe(a.set or "daily")
    if a.shard:
        si, sn = map(int, a.shard.split("/")); codes = codes[si::sn]
    cm = cik_map(); t0 = time.time(); ok = 0
    dl = float(os.environ.get("SENT_DEADLINE") or 0)
    for i, c in enumerate(codes):
        if dl and time.time() > dl:
            print(f"時間切れのため {i}/{len(codes)} 銘柄で止めます（残りは次の回）"); break
        cik = cm.get(c)
        if not cik: continue
        try: one(c, cik); ok += 1
        except Exception as e: print(f"  {c}: {e}")
        if (i + 1) % 100 == 0: print(f"{i+1}/{len(codes)} {time.time()-t0:.0f}s")
    print(f"決算文章のセンチメント: {ok}/{len(codes)} 銘柄 {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()

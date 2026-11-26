#!/usr/bin/env python3
"""決算カレンダー用のデータを取る（米国版。2026-11-24 作成）。すべて無料・登録不要。

1) SEC EDGAR（米国証券取引委員会。公式・無料）
   決算発表の 8-K（Item 2.02 Results of Operations）の受付日時 → 過去の決算発表日と時刻（米東部時間）。
   外国企業（6-K で開示）は Item が無いので対象外（Yahoo の日付を使う）。
   出力 fundamentals/earnings_sec.json  {コード: [["YYYY-MM-DD","HH:MM"], ...]}
   - 初回・--sec-all：全銘柄の提出書類一覧（data.sec.gov/submissions）を取る（約5,000件・1秒8件まで・約12分）
   - 毎日：EDGAR の日次インデックス（直近 --days 日）で 8-K を出した会社だけ取り直す（数十〜数百件）
2) Yahoo quoteSummary（calendarEvents・earningsHistory・earningsTrend）
   次の決算日（予定か推定か・時刻）、EPS・売上のコンセンサス、過去4四半期の EPS 実績と予想。
   出力 fundamentals/raw_earn/<コード>.json
   - 初回・--yf-all：全銘柄（約15分）
   - 毎日：決算日が「6日前〜10日後」の銘柄と、SEC で新しい決算 8-K が出た銘柄だけ（シーズン中でも数百〜千件）

使い方
  python us_fetch_earnings.py                 # 毎日の更新
  python us_fetch_earnings.py --sec-all --yf-all   # 初回
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import us_fetch_profile as P  # Yahoo の cookie・crumb・間隔の仕組みを共用

FUND = BASE / "fundamentals"
SEC_OUT = FUND / "earnings_sec.json"
SEC_STATE = FUND / "earnings_sec_state.json"
RAW = FUND / "raw_earn"
RAW.mkdir(parents=True, exist_ok=True)
ET = ZoneInfo("America/New_York")
# SEC は利用者の連絡先（「名前 メールアドレス」）を User-Agent に書くよう求めている（無いと 403）。
# sec_contact.txt に1行で書く（例: Taro Yamada taro@example.jp）。ファイルが無いあいだは SEC の取得を飛ばす
_CF = BASE / "sec_contact.txt"
SEC_CONTACT = _CF.read_text(encoding="utf-8").strip() if _CF.exists() else ""
UA = {"User-Agent": SEC_CONTACT}
SINCE = "2025-01-01"
MODULES = "calendarEvents,earningsHistory,earningsTrend,earnings,defaultKeyStatistics"


def log(m):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {m}", flush=True)


def tickers():
    return [t["code"] for t in P.load_tickers()]


# ---------------- SEC ----------------
class SecPacer:
    def __init__(self, per_sec=8):
        self.iv, self.t = 1.0 / per_sec, 0.0

    def wait(self):
        now = time.monotonic()
        if now < self.t:
            time.sleep(self.t - now)
        self.t = max(now, self.t) + self.iv


def sec_get(sess, url, pacer, tries=4):
    for a in range(tries):
        pacer.wait()
        try:
            r = sess.get(url, headers=UA, timeout=30)
            if r.status_code == 404:
                return None
            if r.status_code in (403, 429, 503):
                time.sleep(10 * (a + 1))
                continue
            r.raise_for_status()
            return r
        except requests.RequestException:
            time.sleep(3 * (a + 1))
    return None


def cik_map(sess, pacer):
    r = sec_get(sess, "https://www.sec.gov/files/company_tickers.json", pacer)
    m = {}
    for v in (r.json() if r else {}).values():
        m[str(v["ticker"]).upper().replace("-", ".").replace("/", ".")] = int(v["cik_str"])
    return m


def earnings_8k(sess, cik, pacer):
    """会社の 8-K のうち Item 2.02 を含むものの受付日時（米東部時間）"""
    r = sec_get(sess, f"https://data.sec.gov/submissions/CIK{cik:010d}.json", pacer)
    if not r:
        return None
    rec = r.json().get("filings", {}).get("recent", {})
    out = set()
    for f, it, acc in zip(rec.get("form", []), rec.get("items", []), rec.get("acceptanceDateTime", [])):
        if f not in ("8-K", "8-K/A") or "2.02" not in (it or "") or not acc:
            continue
        if f == "8-K/A":
            continue  # 訂正は発表日ではない
        t = datetime.fromisoformat(acc.replace("Z", "+00:00")).astimezone(ET)
        if t.date().isoformat() >= SINCE:
            out.add((t.date().isoformat(), t.strftime("%H:%M")))
    # 同じ決算で数日内に2回出す会社があるので、5日以内の2件目は捨てる
    res = []
    for d, hm in sorted(out):
        if res and (date.fromisoformat(d) - date.fromisoformat(res[-1][0])).days <= 5:
            continue
        res.append([d, hm])
    return res


def ciks_from_daily_index(sess, pacer, days):
    """直近 days 日の EDGAR 日次インデックスで 8-K を出した CIK"""
    out = set()
    d = date.today()
    for _ in range(days + 4):
        q = (d.month - 1) // 3 + 1
        r = sec_get(sess, f"https://www.sec.gov/Archives/edgar/daily-index/{d.year}/QTR{q}/form.{d:%Y%m%d}.idx", pacer, tries=2)
        if r is not None:
            for line in r.text.splitlines():
                if line.startswith("8-K "):   # 最後の列 edgar/data/<CIK>/<受付番号>.txt
                    fp = line.split()[-1].split("/")
                    if len(fp) >= 3 and fp[2].isdigit():
                        out.add(int(fp[2]))
        d -= timedelta(days=1)
    return out


def run_sec(all_=False, days=5):
    if not SEC_CONTACT:
        log("SEC: sec_contact.txt（連絡先）が無いので飛ばします")
        return set()
    sess, pacer = requests.Session(), SecPacer()
    cm = cik_map(sess, pacer)
    codes = tickers()
    want = {c: cm[c.upper()] for c in codes if c.upper() in cm}
    cur = json.load(open(SEC_OUT)) if SEC_OUT.exists() else {}
    if all_ or not cur:
        todo = list(want.items())
    else:
        hit = ciks_from_daily_index(sess, pacer, days)
        todo = [(c, k) for c, k in want.items() if k in hit]
    log(f"SEC: CIK 対応 {len(want)}/{len(codes)} 銘柄、取得 {len(todo)} 件")
    n = 0
    for i, (c, k) in enumerate(todo, 1):
        ev = earnings_8k(sess, k, pacer)
        if ev is not None:
            cur[c] = ev; n += 1
        if i % 500 == 0:
            log(f"  {i}/{len(todo)}")
            json.dump(cur, open(SEC_OUT, "w"), separators=(",", ":"))
    json.dump(cur, open(SEC_OUT, "w"), separators=(",", ":"))
    json.dump({"updated": datetime.now().isoformat(timespec="seconds"), "fetched": n}, open(SEC_STATE, "w"))
    log(f"SEC: {n} 件更新、決算 8-K のある銘柄 {sum(1 for v in cur.values() if v)}")
    return {c for c, _ in todo}


# ---------------- Yahoo ----------------
def yf_fetch(sym, pacer):
    last, gen = None, None
    for attempt in range(5):
        pacer.wait()
        try:
            s, crumb, gen = P.session(gen if attempt and last == "401" else None)
            r = s.get(P.API.format(sym=sym), params={"modules": MODULES, "crumb": crumb}, timeout=25)
            if r.status_code == 429:
                pacer.slow(); last = "429"; continue
            if r.status_code == 404:
                return {"_notfound": True}
            if r.status_code == 401:
                last = "401"; continue
            r.raise_for_status()
            res = (r.json().get("quoteSummary") or {}).get("result") or []
            return res[0] if res else {"_notfound": True}
        except Exception as e:
            last = str(e)
            time.sleep(min(2 ** attempt, 10))
    raise RuntimeError(str(last))


def near_codes(extra):
    """決算日が 6日前〜10日後の銘柄（Yahoo の earnings_calendar.csv と raw_earn の両方を見る）"""
    t = date.today()
    lo, hi = (t - timedelta(days=6)).isoformat(), (t + timedelta(days=10)).isoformat()
    out = set(extra)
    f = FUND / "earnings_calendar.csv"
    if f.exists():
        for r in csv.DictReader(open(f, encoding="utf-8-sig")):
            if lo <= (r.get("次回決算日") or "")[:10] <= hi:
                out.add(r["コード"])
    for p in RAW.glob("*.json"):
        try:
            ed = (json.load(open(p)).get("calendarEvents") or {}).get("earnings", {}).get("earningsDate") or []
            if any(lo <= P.fmtdate(x) <= hi for x in ed):
                out.add(p.stem)
        except Exception:
            pass
    return out


def run_yf(all_=False, extra=()):
    T = {t["code"]: t["yahoo"] for t in P.load_tickers()}
    codes = list(T) if all_ else sorted(c for c in near_codes(extra) if c in T)
    if not all_:
        codes += [c for c in T if not (RAW / f"{c}.json").exists() and c not in codes]
    log(f"Yahoo: {len(codes)} 銘柄を取得")
    pacer = P.Pacer(0.12)
    ok = ng = 0

    def one(c):
        d = yf_fetch(T[c], pacer)
        d["_fetched"] = datetime.now().isoformat(timespec="seconds")
        (RAW / f"{c}.json").write_text(json.dumps(d, separators=(",", ":")))

    with ThreadPoolExecutor(4) as ex:
        futs = {ex.submit(one, c): c for c in codes}
        for i, f in enumerate(as_completed(futs), 1):
            try:
                f.result(); ok += 1
            except Exception:
                ng += 1
            if i % 1000 == 0:
                log(f"  {i}/{len(codes)}")
    log(f"Yahoo: 成功 {ok}・失敗 {ng}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sec-all", action="store_true")
    ap.add_argument("--yf-all", action="store_true")
    ap.add_argument("--days", type=int, default=5)
    ap.add_argument("--no-sec", action="store_true")
    ap.add_argument("--no-yf", action="store_true")
    a = ap.parse_args()
    upd = set()
    if not a.no_sec:
        try:
            upd = run_sec(a.sec_all, a.days)
        except Exception as e:
            log(f"SEC の取得に失敗: {e}")
    if not a.no_yf:
        run_yf(a.yf_all, upd if not a.sec_all else ())

#!/usr/bin/env python3
"""決算カレンダー（米国版。data/charts/kessan.html と kessan_data.js）。2026-11-24 作成、同日 表を EPS 中心の形に変更（利用者の選択）。
見た目は東証版と共通（~/株分析/kessan_cal_page.py）。

表の列：コード・銘柄名・発表時間・種別（本決算・四半期決算）・EPS実績・コンセンサスEPS・達成率（☀️☁️☂️）・売上高・コンセンサス売上高（百万ドル）
データ元（すべて手元のファイル。通信なし。取得は us_fetch_earnings.py）
  発表日・時刻   これから：Yahoo の次回決算日（fundamentals/raw_earn）。会社が発表した日は「予定」、Yahoo の推定は「予想」
                 時刻は Yahoo の区分（寄り前＝8:30・引け後＝16:00 で持っている）
                 過去：SEC の決算 8-K の受付日時（fundamentals/earnings_sec.json。sec_contact.txt を置くと取れる）と、
                       Yahoo で見えた発表日の記録（fundamentals/earnings_seen_us.json。このスクリプトが毎回書き足す）
  EPS            実績と発表前のコンセンサス（Yahoo earningsHistory。発表日の前 110日以内に終わった四半期）
  売上高         実績は Yahoo earnings（直近4四半期）、無ければ fundamentals_by_quarter.csv
  コンセンサス   これからの決算は Yahoo calendarEvents の EPS・売上高の予想平均。
                 発表前に見えた予想平均を fundamentals/earnings_cons_us.json に残し、発表後もそれを出す
                 （2026-11-24 から記録。それより前の決算の売上高コンセンサスは無い）
  種別           四半期末の月が決算期末の月（Yahoo defaultKeyStatistics）と同じなら本決算
  達成率・天気   EPS実績 ÷ コンセンサスEPS。☀️ 実績がコンセンサス以上／☁️ 5%以内の下回り／☂️ それ以上の下回り
                 （コンセンサスが 0 以下のときは達成率を出さない）
"""
from __future__ import annotations

import csv
import datetime
import json
import sys
import unicodedata
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
sys.path.append(str(Path.home() / "株分析"))   # 末尾に足す（make_home などは米国版を先に読む）
import make_kessan_cal as JP

SITE = BASE / "data" / "charts"
FUND = BASE / "fundamentals"
RAW = FUND / "raw_earn"
SEEN = FUND / "earnings_seen_us.json"
CONS = FUND / "earnings_cons_us.json"
ET = ZoneInfo("America/New_York")
SINCE = JP.SINCE


def _f(v):
    if isinstance(v, dict):
        v = v.get("raw")
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def slot_of(hm):
    """米国は 9:30〜16:00。Yahoo は寄り前を 8:30、引け後を 16:00 で持つ"""
    if not hm or hm == "00:00":
        return 0
    return 1 if hm < "09:30" else 2 if hm < "16:00" else 3


def ts_et(x):
    v = _f(x)
    if not v:
        return None, None
    t = datetime.datetime.fromtimestamp(v, ET)
    return t.date().isoformat(), t.strftime("%H:%M")


def load_json(p, default):
    try:
        return json.load(open(p))
    except Exception:
        return default


def load_raw():
    return {p.stem: load_json(p, {}) for p in RAW.glob("*.json")}


def update_seen(raw, prof, today):
    """Yahoo で見えた「会社が発表した決算日」を記録する（過去の発表日を残すため）。{コード: {日付: 時刻}}"""
    seen = load_json(SEEN, {})
    for src in (prof, raw):
        for c, d in src.items():
            e = (d.get("calendarEvents") or {}).get("earnings") or {}
            ed = e.get("earningsDate") or []
            if len(ed) != 1:
                continue
            day, hm = ts_et(ed[0])
            if day and (not e.get("isEarningsDateEstimate") or day < today):
                seen.setdefault(c, {})[day] = hm
    f = FUND / "earnings_calendar.csv"
    if f.exists():
        for r in csv.DictReader(open(f, encoding="utf-8-sig")):
            d = (r.get("次回決算日") or "")[:10]
            if d and d < today and not r.get("次回決算日_幅"):
                seen.setdefault(r["コード"], {}).setdefault(d, "")
    json.dump(seen, open(SEEN, "w"), separators=(",", ":"), sort_keys=True)
    return seen


def update_cons(raw, today):
    """発表前のコンセンサス（EPS・売上高）を日付ごとに残す。{コード: {日付: [EPS, 売上高]}}"""
    cons = load_json(CONS, {})
    for c, d in raw.items():
        e = (d.get("calendarEvents") or {}).get("earnings") or {}
        ed = [ts_et(x)[0] for x in (e.get("earningsDate") or [])]
        if ed and ed[0] and ed[0] >= today:
            eps, rev = _f(e.get("earningsAverage")), _f(e.get("revenueAverage"))
            if eps is not None or rev is not None:
                cons.setdefault(c, {})[ed[0]] = [eps, rev]
    json.dump(cons, open(CONS, "w"), separators=(",", ":"), sort_keys=True)
    return cons


def quarters():
    """コード → {四半期末: 売上高}"""
    out = {}
    f = FUND / "fundamentals_by_quarter.csv"
    if f.exists():
        for r in csv.DictReader(open(f, encoding="utf-8-sig")):
            out.setdefault(r["コード"], {})[r["四半期末"][:10]] = _f(r.get("売上高"))
    return out


def fy_month(d, p):
    for src in (d, p):
        v = (src.get("defaultKeyStatistics") or {}).get("lastFiscalYearEnd") or {}
        if v.get("fmt"):
            return int(v["fmt"][5:7])
    return None


def is_fy(qend, fm):
    if not qend or not fm:
        return None
    return (int(qend[5:7]) - fm) % 12 in (0, 11)


def stocks():
    rows = json.load(open(SITE / "_summary.json", encoding="utf-8"))
    dd = json.load(open(FUND / "analysis" / "dashboard_data.json", encoding="utf-8"))
    ix = {k: i for i, k in enumerate(dd["fields"])}
    try:
        jpy = float(json.load(open(FUND / "fx_latest.json"))["JPY"])
    except Exception:
        jpy = None
    mc = {str(r[0]): _f(r[ix["時価総額(億円)"]]) for r in dd["stocks"]}
    S = []
    for s in rows:
        c = str(s.get("code", ""))
        if c:
            m = mc.get(c)
            S.append([c, unicodedata.normalize("NFKC", s.get("name", "")), s.get("mk", ""),
                      round(m / jpy, 2) if m is not None and jpy else None, _f(s.get("close")), _f(s.get("chg"))])
    return S, max((s.get("date", "") for s in rows), default="")


def judge(a, c):
    """達成率（％）と天気"""
    if a is None or c is None:
        return None, 0
    w = 1 if a >= c else 2 if a >= c - 0.05 * abs(c) else 3
    return (round(a / c * 100, 1) if c > 0 else None), w


def mil(v):
    return round(v / 1e6) if v is not None else None   # 百万ドル


def build_data():
    """E: [S の番号, 日付, 時刻, 区分, 状態, 種別, 達成率, 天気, EPS実績, コンセンサスEPS, 売上高(百万ドル), コンセンサス売上高(百万ドル)]"""
    today = datetime.date.today().isoformat()
    S, asof = stocks()
    si = {s[0]: i for i, s in enumerate(S)}
    raw = load_raw()
    prof = {p.stem: load_json(p, {}) for p in (FUND / "raw_profile").glob("*.json")}
    seen = update_seen(raw, prof, today)
    cons = update_cons(raw, today)
    sec = load_json(FUND / "earnings_sec.json", {})
    qs = quarters()
    E = []
    for c, i in si.items():
        d, p = raw.get(c) or {}, prof.get(c) or {}
        fm = fy_month(d, p)
        hist = []
        for h in ((d.get("earningsHistory") or {}).get("history") or []):
            q = h.get("quarter") or {}
            if q.get("fmt"):
                hist.append([q["fmt"], _f(h.get("epsActual")), _f(h.get("epsEstimate")), None])
        hist.sort()
        fq = ((d.get("earnings") or {}).get("financialsChart") or {}).get("quarterly") or []
        for h, f in zip(reversed(hist), reversed(fq)):   # どちらも古い順の直近4四半期
            h[3] = _f(f.get("revenue"))
        for h in hist:
            if h[3] is None:
                h[3] = qs.get(c, {}).get(h[0])
        past = {day: hm for day, hm in sec.get(c, [])}
        for day, hm in (seen.get(c) or {}).items():
            if all(abs((datetime.date.fromisoformat(day) - datetime.date.fromisoformat(x)).days) > 5 for x in past):
                past[day] = hm
        cc = cons.get(c, {})
        for day, hm in sorted(past.items()):
            if day < SINCE or day >= today:
                continue
            dd = datetime.date.fromisoformat(day)
            h = [x for x in hist if 0 < (dd - datetime.date.fromisoformat(x[0])).days <= 110]
            q = h[-1] if h else None
            pc = next((v for k, v in cc.items() if abs((datetime.date.fromisoformat(k) - dd).days) <= 5), [None, None])
            ea, ec = (q[1] if q else None), (q[2] if q and q[2] is not None else pc[0])
            a, w = judge(ea, ec)
            fy = is_fy(q[0] if q else None, fm)
            E.append([i, day, hm or "", slot_of(hm), 0, "" if fy is None else "本決算" if fy else "四半期決算",
                      a, w, ea, ec, mil(q[3]) if q else None, mil(pc[1])])
        e = (d.get("calendarEvents") or {}).get("earnings") or {}
        ed = [x for x in (ts_et(x) for x in (e.get("earningsDate") or [])) if x[0]]
        nq = None
        if hist:
            y, mth = int(hist[-1][0][:4]), int(hist[-1][0][5:7]) + 3
            nq = f"{y + (mth - 1) // 12}-{(mth - 1) % 12 + 1:02d}-28"
        kind = "" if is_fy(nq, fm) is None else "本決算" if is_fy(nq, fm) else "四半期決算"
        if ed and ed[0][0] >= today:
            day, hm = ed[0]
            st = 2 if (e.get("isEarningsDateEstimate") or len(ed) > 1) else 1
            E.append([i, day, hm if st == 1 else "", slot_of(hm) if st == 1 else 0, st, kind, None, 0,
                      None, _f(e.get("earningsAverage")), None, mil(_f(e.get("revenueAverage")))])
        elif past:   # Yahoo に次の日付が無い：直近の発表日の 91日（13週）後を「予想」に
            nx = datetime.date.fromisoformat(max(past)) + datetime.timedelta(days=91)
            while nx.isoformat() < today:
                nx += datetime.timedelta(days=91)
            if (nx - datetime.date.today()).days <= 100:
                E.append([i, nx.isoformat(), "", 0, 2, kind, None, 0, None, None, None, None])
    E.sort(key=lambda e: (e[1], -(S[e[0]][3] or 0)))
    n_f = sum(1 for e in E if e[4])
    print(f"決算カレンダー: 発表済み {len(E) - n_f}件（{SINCE}〜、SEC {len(sec)}銘柄）・これから {n_f}件"
          f"（予定 {sum(1 for e in E if e[4] == 1)}・予想 {sum(1 for e in E if e[4] == 2)}）")
    return {"site": "us", "asof": asof, "today": today, "built": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "since": SINCE, "sec": bool(sec), "S": S, "E": E}


NOTE = ("日付を押すとその日に決算を発表する（した）銘柄の一覧が出ます。コード・銘柄名を押すと株式分析ダッシュボードを開きます。日付と時刻は米東部時間、金額はドル。"
        "これからの日付は会社が発表した日、Yahoo の推定日は発表時間の欄に「予想」と付けています。発表済みの日付は__PASTSRC__。"
        "種別は、その四半期の末が決算期末なら本決算、それ以外は四半期決算です。"
        "EPS は Yahoo の実績と発表前のアナリスト予想の平均（コンセンサス。調整後 EPS のことが多い）。"
        "達成率は EPS実績 ÷ コンセンサスEPS で、☀️ コンセンサス以上・☁️ 5%以内の下回り・☂️ それ以上の下回りです（コンセンサスが0以下のときは％を出しません）。"
        "売上高は四半期の実績、コンセンサス売上高は発表前の予想平均です（2026年11月24日から記録を始めたため、それより前に発表した決算の売上高コンセンサスはありません）。"
        "時価総額・市場・監視銘柄の一覧表で絞り込めます。")


def build(head: str, site_name: str = "米国 株分析"):
    import kessan_cal_page as K
    data = build_data()
    src = ("SEC（米国証券取引委員会）に提出された決算の 8-K の受付日時（外国企業は Yahoo の日付）" if data["sec"]
           else "Yahoo に出ていた日付（2026-11 から記録。それより前は銘柄ごとに直近の1回だけ）")
    return K.write(SITE, data, head, site_name, NOTE.replace("__PASTSRC__", src))


if __name__ == "__main__":
    import make_home
    t = make_home.TMPL
    head = t[t.index("<script>(function(){var m="):t.index("</style>") + len("</style>")]
    print(f"決算カレンダーを作成: {build(head)}")

#!/usr/bin/env python3
"""米国株の需給分析（空売り残高）。東証版の 需給分析 の米国株版（通信なし・約1分）。

米国には信用残・投資部門別の制度が無いので、FINRA が月2回公表する空売り残高（Yahoo 経由で
us_fetch_profile.py が fundamentals/shares_quote.csv に保存）と、機関投資家・内部者の保有比率で
需給を見る。

2026-12-25 作り直し：FINRA の履歴・日々の空売り・売り方の目安を足し、画面は jukyu_template.html・jukyu_style.css に分けた。

入力
  data/ai_yosou/ext/si.parquet         FINRA の空売り残高（月2回、2021年〜。AI予想の材料と共用）
  data/shortvol/日付.csv.gz            FINRA の日々の空売り出来高（fetch_shortvol.py）
  fundamentals/shares_quote.csv        空売り残高・前回・空売り比率(浮動株%)・空売り日数・保有比率
  fundamentals/shareholders.json       機関投資家の上位10社
  fundamentals/earnings_calendar.csv   次回決算日
  fundamentals/new_high.csv            25日線乖離（踏み上げの判定に使う）
  fundamentals/technical.csv           20日騰落率
  tickers/tse_tickers.csv, tickers/sectors.csv   銘柄名・市場・セクター
出力
  fundamentals/jukyu.csv               銘柄ごとの需給指標（スコア一覧・株式分析ダッシュボードが読む）
  data/charts/jukyu/<コード>.js        銘柄の画面のデータ
  data/charts/jukyu.html               ページ（ランキング・市場全体・業種別・読み方、銘柄は #コード で内訳）
  data/charts/jukyu_summary.json       トップ画面のカード用

需給スコア（0〜100、50が中立。高いほど株価に追い風）
  空売り比率（浮動株に対する%）  2%未満 +5 ／ 5〜10% −5 ／ 10〜20% −10 ／ 20%以上 −15
  空売りの増減（1か月前比）     −20%以下 +10 ／ −20〜−5% +5 ／ +5〜+20% −5 ／ +20%以上 −10
  踏み上げ余地                    空売り日数5日以上かつ空売り比率10%以上で、空売りが増えておらず株価が25日線より上なら +15、
                                  株価が25日線より下なら −5
  判定  踏み上げ候補（踏み上げ余地あり）／好需給（60以上）／売り圧力（40以下）／中立
"""
from __future__ import annotations

import csv
import json
import math
import statistics
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
FUND = BASE / "fundamentals"
SITE = BASE / "data" / "charts"
DIR = Path(__file__).resolve().parent


def read(p):
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def num(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def r(v, d=2):
    return None if v is None else round(v, d)


def score_row(sp, chg, dtc, dev25):
    s, memo = 50.0, []
    if sp is not None:
        if sp < 2:
            s += 5; memo.append("空売りが少ない")
        elif sp >= 20:
            s -= 15; memo.append("空売りが非常に多い")
        elif sp >= 10:
            s -= 10; memo.append("空売りが多い")
        elif sp >= 5:
            s -= 5
    if chg is not None:
        if chg <= -20:
            s += 10; memo.append("買い戻しが進んだ")
        elif chg <= -5:
            s += 5; memo.append("空売りが減った")
        elif chg >= 20:
            s -= 10; memo.append("空売りが急増")
        elif chg >= 5:
            s -= 5; memo.append("空売りが増えた")
    squeeze = False
    if dtc is not None and sp is not None and dtc >= 5 and sp >= 10 and dev25 is not None:
        if dev25 > 0 and (chg is None or chg <= 0):   # 売り方が増やしていないのに株価が上向き
            s += 15; squeeze = True; memo.append("株価が25日線の上で踏み上げ余地")
        else:
            s -= 5
    s = max(0.0, min(100.0, s))
    judge = "踏み上げ候補" if squeeze else "好需給" if s >= 60 else "売り圧力" if s <= 40 else "中立"
    return round(s), judge, "・".join(memo)


def last_volume(code):
    """株価CSVの最終行の出来高（スクリーニングの「出来高(株)」列に使う）"""
    p = BASE / "data" / "prices" / f"{code}.csv"
    try:
        with open(p, "rb") as f:
            try:
                f.seek(-200, 2)
            except OSError:
                f.seek(0)
            return num(f.read().decode("utf-8", "ignore").strip().splitlines()[-1].split(",")[5])
    except Exception:
        return None


# ---------------------------------------------------------------- FINRA の履歴・株価
N_CYC, N_DAY, N_SV = 36, 90, 60      # 空売り残高 36回（約1年半）・株価 90日・日々の空売り 60日


def load_finra():
    """FINRA の空売り残高（月2回）。AI予想の材料 data/ai_yosou/ext/si.parquet（毎日の更新で追加）を使う。
    分割・併合の前の株数は、いまの株数にそろえる。戻り値 (基準日の一覧, {コード: {基準日: (残高, 1日平均出来高)}})"""
    p = BASE / "data" / "ai_yosou" / "ext" / "si.parquet"
    if not p.exists():
        print("※ FINRA の履歴がありません（data/ai_yosou/ext/si.parquet）。最新の値だけで作ります")
        return [], {}
    import pandas as pd
    d = pd.read_parquet(p)
    d["date"] = d["date"].astype(str)
    days = sorted(d["date"].unique())[-N_CYC:]
    d = d[d["date"].isin(days)]
    ev = {}
    q = p.with_name("splits.parquet")
    if q.exists():
        for x in pd.read_parquet(q).itertuples():
            ev.setdefault(x.code, []).append((str(x.date)[:10], float(x.ratio)))
    for x in read(FUND / "shares_quote.csv"):      # 分割の履歴は週1回の更新なので、最新の1件を補う
        a, b = x.get("最終分割日", ""), x.get("最終分割比", "")
        if a >= days[0] and ":" in b:
            u, v = (num(t) for t in b.split(":"))
            L = ev.setdefault(x["コード"], [])
            if u and v and not any(abs((datetime.fromisoformat(a) - datetime.fromisoformat(e[0])).days) <= 5 for e in L):
                L.append((a, u / v))
    out = {}
    for c, t, s, a in zip(d["code"], d["date"], d["si"], d["adv"]):
        k = 1.0
        for e, ratio in ev.get(c, ()):
            if t < e and ratio > 0:
                k *= ratio
        if s == s:
            out.setdefault(c, {})[t] = (s * k, a * k if a == a else None)
    return days, out


def load_shortvol(days):
    """日々の空売り出来高（FINRA）→ (日付の一覧, {コード: [空売り比率%…]}, 全体の比率)"""
    import gzip
    D = BASE / "data" / "shortvol"
    use = [d for d in days[-N_SV:] if (D / f"{d}.csv.gz").exists()]
    out, tot = {}, []
    for i, d in enumerate(use):
        s = t = 0
        with gzip.open(D / f"{d}.csv.gz", "rt", encoding="utf-8") as f:
            next(f)
            for ln in f:
                c, a, b = ln.rstrip().split(",")
                a, b = int(a), int(b)
                s += a
                t += b
                if b >= 1000:
                    out.setdefault(c, [None] * len(use))[i] = round(a / b * 100, 1)
        tot.append(round(s / t * 100, 2) if t else None)
    return use, out, tot


def load_price(code, n=420):
    """株価CSVの最後の n 日 [(日付, 高, 安, 終, 出来高)…]"""
    p = BASE / "data" / "prices" / f"{code}.csv"
    try:
        with open(p, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - n * 70))
            L = f.read().decode("utf-8", "ignore").splitlines()[1:]
    except OSError:
        return []
    out = []
    for x in L[-n:]:
        q = x.split(",")
        if len(q) < 6:
            continue
        h, l, c, v = (num(q[i]) for i in (2, 3, 4, 5))
        if c and h and l:
            out.append((q[0], h, l, c, v or 0))
    return out


def vwap(P):
    v = sum(x[4] for x in P)
    return sum((x[1] + x[2] + x[3]) / 3 * x[4] for x in P) / v if v > 0 else None


def px(v):
    return None if v is None else round(v, 4 if abs(v) < 1 else 2)


def build():
    tick = {t["code"]: t for t in read(BASE / "tickers" / "tse_tickers.csv")}
    sec = {t["code"]: t.get("sector33") or "未分類" for t in read(BASE / "tickers" / "sectors.csv")}
    nh = {x["コード"]: x for x in read(FUND / "new_high.csv")}
    te = {x["コード"]: x for x in read(FUND / "technical.csv")}
    cal = {x["コード"]: x for x in read(FUND / "earnings_calendar.csv")}
    lat = {x["コード"]: x for x in read(FUND / "site_usd" / "fundamentals_latest.csv")}
    try:
        holders = json.loads((FUND / "shareholders.json").read_text(encoding="utf-8"))
    except Exception:
        holders = {}
    try:
        sp5 = next(set(x["c"]) for x in json.loads((BASE / "data" / "index_members.json").read_text(encoding="utf-8"))["lists"]
                   if x["t"] == "S&P500")
    except Exception:
        sp5 = set()
    cyc, FI = load_finra()
    days = [x[0] for x in load_price("AAPL")][-N_DAY:]
    svd, SV, svt = load_shortvol(days)
    di = {d: i for i, d in enumerate(days)}
    ST = SITE / "jukyu"
    ST.mkdir(parents=True, exist_ok=True)
    rows, out, seen = [], [], set()
    agg = {"sp": [0.0] * len(cyc), "now": [0.0, 0.0, 0.0], "all": [0.0, 0.0, 0.0]}
    for q in read(FUND / "shares_quote.csv"):
        c = q["コード"]
        if c not in tick:
            continue
        si, si_m = num(q.get("空売り残高")), num(q.get("空売り残高_前月"))
        sp, dtc, base = num(q.get("空売り比率(浮動株%)")), num(q.get("空売り日数")), q.get("空売り基準日", "") or ""
        fl = num(q.get("浮動株数"))
        F = FI.get(c, {})
        S = [F.get(d) for d in cyc]
        chg_p = None
        if cyc and S[-1] and cyc[-1] >= base:        # FINRA の公式値を使う（Yahoo の「前月」は1か月前の値）
            y = F.get(base)
            if sp is not None and si and y and y[0] and abs(si / y[0] - 1) < 0.02:
                sp = sp * S[-1][0] / y[0]            # 比率の分母（Yahoo の浮動株）はこれまでと同じものを使う
            else:                                    # Yahoo の残高が公式値と合わない（優先株との取り違えなど）
                sp = S[-1][0] / fl * 100 if fl else None
            si, base = S[-1][0], cyc[-1]
            dtc = si / S[-1][1] if S[-1][1] else dtc
            si_m = S[-3][0] if len(S) >= 3 and S[-3] and S[-3][0] >= 1000 else None   # 千株未満からの増減は意味が無い
            if len(S) >= 2 and S[-2] and S[-2][0] >= 1000:
                chg_p = (si / S[-2][0] - 1) * 100
        if sp is not None and sp > 100:      # 浮動株数の取り違えとみられる値は使わない
            sp = None
        ins, inst = num(q.get("内部者保有(%)")), num(q.get("機関保有(%)"))
        ins = ins if ins is not None and ins <= 100 else None
        inst = inst if inst is not None and inst <= 150 else None
        chg = (si / si_m - 1) * 100 if si is not None and si_m else None      # 1か月前（2回前の基準日）比
        dev25 = num(nh.get(c, {}).get("25日線乖離(%)"))
        r20 = num(te.get(c, {}).get("20日騰落率(%)"))
        mc = num(lat.get(c, {}).get("時価総額"))
        sc, judge, memo = score_row(sp, chg, dtc, dev25)
        t = tick[c]
        P = load_price(c)
        vol = P[-1][4] if P else last_volume(c)
        out.append({"コード": c, "大口空売り比率(%)": r(sp), "空売り残高(株)": si, "空売り残高_前回(株)": si_m,
                    "空売り増減(%)": r(chg, 1), "空売り日数": r(dtc), "機関保有(%)": r(inst, 1), "内部者保有(%)": r(ins, 1),
                    "空売り基準日": base, "需給スコア": sc, "需給判定": judge, "需給メモ": memo,
                    "信用残の申込日": base, "出来高(株)": vol, "空売り前回比(%)": r(chg_p, 1)})
        close = P[-1][3] if P else None
        d1 = (P[-1][3] / P[-2][3] - 1) * 100 if len(P) > 1 else None
        tv = statistics.fmean(x[3] * x[4] for x in P[-25:]) / 1e6 if P else None
        # 売り方の目安：残高の集計期間（前の基準日の翌日〜基準日）ごとの平均売買価格（出来高加重）
        cv, cp = [], []
        for i, d in enumerate(cyc):
            lo = cyc[i - 1] if i else ""
            w = [x for x in P if lo < x[0] <= d][-14:]
            cv.append(px(vwap(w)) if w and w[-1][0] >= (lo or "0") else None)
            cp.append(px(w[-1][3]) if w else None)
        ent = cv[-1] if cv and S[-1] else None
        pls = (1 - close / ent) * 100 if ent and close else None
        v60 = vwap(P[-60:]) if len(P) >= 20 else None
        z = SV.get(c)
        s5 = [x for x in (z or [])[-5:] if x is not None]
        s20 = [x for x in (z or [])[-20:] if x is not None]
        sv5 = statistics.fmean(s5) if len(s5) >= 3 else None
        sv20 = statistics.fmean(s20) if len(s20) >= 12 else None
        rows.append([c, t["name"], t["market"], sec.get(c, "未分類"), px(close), r(d1), r(sp), si and round(si), r(chg_p, 1), r(chg, 1),
                     r(dtc, 1), r(inst, 1), r(ins, 1), sc, judge, memo, r(dev25, 1), r(r20, 1), r(mc / 1e8, 4) if mc else None,
                     cal.get(c, {}).get("次回決算日", ""), base, r(tv, 2), r(sv5, 1), r(sv20, 1), ent, r(pls, 1), px(v60),
                     fl and round(fl)])
        if close and cyc and S[-1]:
            for k, on in (("now", c in sp5), ("all", True)):
                if on and all(S[-j] for j in (1, 2, 3) if len(S) >= j):
                    for j in range(3):
                        agg[k][j] += S[-1 - j][0] * close if len(S) > j else 0
            if c in sp5:
                for i, x in enumerate(S):
                    if x and cp[i]:
                        agg["sp"][i] += x[0] * cp[i]
        # 銘柄ごとのファイル（日付は本体の CY・DY・VY と同じ並び。公開容量を抑えるため最小限）
        pr = [None] * len(days)
        for x in P[-N_DAY - 5:]:
            if x[0] in di:
                pr[di[x[0]]] = px(x[3])
        o = {"c": c, "p": pr, "si": [x and round(x[0]) for x in S],
             "dc": [x and x[1] and round(x[0] / x[1], 1) or None for x in S], "cp": cp, "cv": cv}
        if z:
            o["sv"] = z
        w = P[-60:]
        if len(w) >= 20:
            lo, hi = min(x[2] for x in w), max(x[1] for x in w)
            if hi > lo:
                h = [0.0] * 20
                for x in w:
                    h[min(19, int(((x[1] + x[2] + x[3]) / 3 - lo) / (hi - lo) * 20))] += x[4]
                mx = max(h) or 1
                o["vp"] = [px(lo), px(hi), [round(x / mx * 100) for x in h]]
        H = (holders.get(c) or {}).get("holders") or []
        if H:
            o["ho"] = [[x[0], x[2], x[3]] for x in H[:10]]
        (ST / f"{c}.js").write_text(f"window.JK_LOAD({json.dumps(o, ensure_ascii=False, separators=(',', ':'))});", encoding="utf-8")
        seen.add(f"{c}.js")
    for f in ST.glob("*.js"):                 # 上場廃止などで無くなった銘柄
        if f.name not in seen:
            f.unlink()
    agg["sp"] = [round(x / 1e8, 1) if x else None for x in agg["sp"]]
    ser = {"CY": cyc, "DY": days, "VY": svd, "svt": svt, "agg": agg}
    return out, rows, ser


def write_csv(out):
    cols = list(out[0].keys())
    with open(FUND / "jukyu.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(out)


def med(L, i, d=2):
    v = [y[i] for y in L if y[i] is not None]
    return r(statistics.median(v), d) if v else 0


def summary(rows):
    """rows の並び：jukyu_template.html の F と同じ（6 空売り比率・8 前回比・9 1か月前比・10 日数・11 機関・14 判定・18 時価総額・20 基準日）"""
    asof = max((x[20] for x in rows if x[20]), default="")
    big = sorted([x for x in rows if x[18]], key=lambda x: -x[18])[:500]
    ch = [x[8] if x[8] is not None else x[9] for x in rows]
    ch = [v for v in ch if v is not None]
    S = {"asof": asof, "銘柄数": len(rows), "上位500の空売り比率中央値": med(big, 6) or None,
         "空売りが増えた割合": r(sum(1 for v in ch if v > 0) / len(ch) * 100, 1) if ch else None,
         "空売り比率20%以上": sum(1 for x in rows if x[6] is not None and x[6] >= 20),
         **{k: sum(1 for x in rows if x[14] == k) for k in ("踏み上げ候補", "好需給", "売り圧力")}}
    secs = {}
    for x in rows:
        secs.setdefault(x[3], []).append(x)
    S["業種"] = [[k, len(v), med(v, 6), med(v, 9, 1), med(v, 10), med(v, 11, 1), sum(1 for y in v if y[14] == "踏み上げ候補")]
                for k, v in secs.items()]
    return S


def main():
    out, rows, ser = build()
    write_csv(out)
    S = summary(rows)
    data = {"rows": rows, "sum": S, "ser": ser, "pxd": ser["DY"][-1] if ser["DY"] else ""}
    page = (DIR / "jukyu_template.html").read_text(encoding="utf-8")
    page = (page.replace("/*CSS*/", (DIR / "jukyu_style.css").read_text(encoding="utf-8"))
            .replace("/*DATA*/", json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"))
            .replace("__ASOF__", S["asof"]))
    SITE.mkdir(parents=True, exist_ok=True)
    (SITE / "jukyu.html").write_text(page, encoding="utf-8")
    (SITE / "jukyu_summary.json").write_text(json.dumps({k: v for k, v in S.items() if k != "業種"}, ensure_ascii=False, indent=1),
                                             encoding="utf-8")
    print(f"需給分析（空売り）: {len(rows):,}銘柄（{S['asof']} 時点、履歴 {len(ser['CY'])}回・日々の空売り {len(ser['VY'])}日）"
          f"踏み上げ候補 {S['踏み上げ候補']}・好需給 {S['好需給']}・売り圧力 {S['売り圧力']} → {SITE / 'jukyu.html'}")


if __name__ == "__main__":
    main()

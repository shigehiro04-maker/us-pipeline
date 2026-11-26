#!/usr/bin/env python3
"""米国株の需給分析（空売り残高）。東証版の 需給分析 の米国株版（通信なし・数秒）。

米国には信用残・投資部門別の制度が無いので、FINRA が月2回公表する空売り残高（Yahoo 経由で
us_fetch_profile.py が fundamentals/shares_quote.csv に保存）と、機関投資家・内部者の保有比率で
需給を見る。

入力
  fundamentals/shares_quote.csv        空売り残高・前回・空売り比率(浮動株%)・空売り日数・保有比率
  fundamentals/shareholders.json       機関投資家の上位10社
  fundamentals/earnings_calendar.csv   次回決算日
  fundamentals/new_high.csv            25日線乖離（踏み上げの判定に使う）
  fundamentals/technical.csv           20日騰落率
  tickers/tse_tickers.csv, tickers/sectors.csv   銘柄名・市場・セクター
出力
  fundamentals/jukyu.csv               銘柄ごとの需給指標（スコア一覧・株式分析ダッシュボードが読む）
  data/charts/jukyu.html               ページ（ランキング・市場全体・業種別・読み方、銘柄は #コード で内訳）
  data/charts/jukyu_summary.json       トップ画面のカード用

需給スコア（0〜100、50が中立。高いほど株価に追い風）
  空売り比率（浮動株に対する%）  2%未満 +5 ／ 5〜10% −5 ／ 10〜20% −10 ／ 20%以上 −15
  空売りの増減（前回の公表値比）  −20%以下 +10 ／ −20〜−5% +5 ／ +5〜+20% −5 ／ +20%以上 −10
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
    rows, out = [], []
    for q in read(FUND / "shares_quote.csv"):
        c = q["コード"]
        if c not in tick:
            continue
        si, si0 = num(q.get("空売り残高")), num(q.get("空売り残高_前月"))
        sp, dtc = num(q.get("空売り比率(浮動株%)")), num(q.get("空売り日数"))
        if sp is not None and sp > 100:      # 浮動株数の取り違えとみられる値は使わない
            sp = None
        ins, inst = num(q.get("内部者保有(%)")), num(q.get("機関保有(%)"))
        ins = ins if ins is not None and ins <= 100 else None
        inst = inst if inst is not None and inst <= 150 else None
        chg = (si / si0 - 1) * 100 if si is not None and si0 else None
        dev25 = num(nh.get(c, {}).get("25日線乖離(%)"))
        vol = last_volume(c)
        r20 = num(te.get(c, {}).get("20日騰落率(%)"))
        mc = num(lat.get(c, {}).get("時価総額"))
        sc, judge, memo = score_row(sp, chg, dtc, dev25)
        t = tick[c]
        out.append({"コード": c, "大口空売り比率(%)": r(sp), "空売り残高(株)": si, "空売り残高_前回(株)": si0,
                    "空売り増減(%)": r(chg, 1), "空売り日数": r(dtc), "機関保有(%)": r(inst, 1), "内部者保有(%)": r(ins, 1),
                    "空売り基準日": q.get("空売り基準日", ""), "需給スコア": sc, "需給判定": judge, "需給メモ": memo,
                    "信用残の申込日": q.get("空売り基準日", ""), "出来高(株)": vol})
        h = holders.get(c) or {}
        rows.append([c, t["name"], t["market"], sec.get(c, "未分類"), r(sp), si, r(chg, 1), r(dtc), r(inst, 1), r(ins, 1),
                     sc, judge, memo, r(dev25, 1), r(r20, 1), r(mc / 1e8, 4) if mc else None,
                     cal.get(c, {}).get("次回決算日", ""), q.get("空売り基準日", ""),
                     [[x[0], x[2], x[3]] for x in (h.get("holders") or [])[:10]], num(q.get("浮動株数"))])
    return out, rows


def write_csv(out):
    cols = list(out[0].keys())
    with open(FUND / "jukyu.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(out)


def summary(rows):
    asof = max((x[17] for x in rows if x[17]), default="")
    big = sorted([x for x in rows if x[15]], key=lambda x: -x[15])[:500]
    sp = [x[4] for x in big if x[4] is not None]
    ch = [x[6] for x in rows if x[6] is not None]
    S = {"asof": asof, "銘柄数": len(rows),
         "上位500の空売り比率中央値": r(statistics.median(sp)) if sp else None,
         "空売りが増えた割合": r(sum(1 for v in ch if v > 0) / len(ch) * 100, 1) if ch else None,
         "空売り比率20%以上": sum(1 for x in rows if x[4] is not None and x[4] >= 20),
         "踏み上げ候補": sum(1 for x in rows if x[11] == "踏み上げ候補"),
         "好需給": sum(1 for x in rows if x[11] == "好需給"),
         "売り圧力": sum(1 for x in rows if x[11] == "売り圧力")}
    secs = {}
    for x in rows:
        secs.setdefault(x[3], []).append(x)
    S["業種"] = sorted([[k, len(v), r(statistics.median([y[4] for y in v if y[4] is not None] or [0])),
                        r(statistics.median([y[6] for y in v if y[6] is not None] or [0]), 1),
                        r(statistics.median([y[7] for y in v if y[7] is not None] or [0])),
                        r(statistics.median([y[8] for y in v if y[8] is not None] or [0]), 1),
                        sum(1 for y in v if y[11] == "踏み上げ候補")] for k, v in secs.items()],
                      key=lambda z: -(z[2] or 0))
    return S


def main():
    out, rows = build()
    write_csv(out)
    S = summary(rows)
    css = (DIR / "jukyu_style.css").read_text(encoding="utf-8") + EXTRA_CSS
    data = {"rows": rows, "sum": S}
    gen = datetime.now().strftime("%Y-%m-%d %H:%M")
    page = (PAGE.replace("/*CSS*/", css).replace("/*DATA*/", json.dumps(data, ensure_ascii=False, separators=(",", ":")))
            .replace("__ASOF__", S["asof"]).replace("__GEN__", gen))
    SITE.mkdir(parents=True, exist_ok=True)
    (SITE / "jukyu.html").write_text(page, encoding="utf-8")
    (SITE / "jukyu_summary.json").write_text(json.dumps({k: v for k, v in S.items() if k != "業種"}, ensure_ascii=False, indent=1),
                                             encoding="utf-8")
    print(f"需給分析（空売り）: {len(rows):,}銘柄（{S['asof']} 時点）踏み上げ候補 {S['踏み上げ候補']}・好需給 {S['好需給']}・"
          f"売り圧力 {S['売り圧力']} → {SITE / 'jukyu.html'}")


EXTRA_CSS = """
.panel{background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:14px 16px;margin-bottom:14px}
.kp{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}.kp>div{border:1px solid var(--border);border-radius:10px;padding:8px 10px}
.kp .k{font-size:12px;color:var(--ink2)}.kp .v{font-size:19px;font-weight:700;font-variant-numeric:tabular-nums}.kp .s{font-size:12px;color:var(--muted)}
@media (max-width:700px){.kp{grid-template-columns:repeat(2,1fr)}}
.badge{display:inline-block;font-size:12px;font-weight:700;padding:2px 9px;border-radius:999px;border:1px solid var(--border)}
.v-売り圧力{background:var(--bearbg);color:var(--bear);border-color:transparent}
.hold{width:100%;border-collapse:collapse;font-size:12.5px}.hold td{padding:4px 6px;border-bottom:1px solid var(--grid)}
.hold td.n{text-align:right;font-variant-numeric:tabular-nums}
.back{font-size:13px;color:var(--s1);cursor:pointer;background:none;border:0;padding:0;margin-bottom:8px}
"""

PAGE = r"""<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>需給分析（空売り） | 米国株分析</title>
<script>(function(){try{var t=localStorage.getItem('fdb-theme');if(t)document.documentElement.setAttribute('data-theme',t);}catch(e){}})();</script>
<style>/*CSS*/</style></head><body><div class="wrap">
<header><h1><a href="./index.html" title="トップへ" style="text-decoration:none;color:inherit;margin-right:8px">‹</a>需給分析（空売り）</h1>
<div class="meta">空売り残高 __ASOF__ 時点（FINRA・月2回公表）・作成 __GEN__・データ：Yahoo Finance（FINRA の空売り残高、13F の機関投資家保有）</div></header>

<div class="panel" id="mood"></div>
<div class="panel" id="qbox"><input type="search" id="q" placeholder="銘柄を探す — ティッカー・銘柄名（例: AAPL、Tesla）　選ぶと内訳が別画面で開きます" autocomplete="off"><div id="sugg"></div></div>

<nav class="tabs" id="tabs"><a href="#rank" data-s="rank" class="on">ランキング</a><a href="#sector" data-s="sector">業種別</a><a href="#guide" data-s="guide">読み方</a></nav>

<section class="sec" id="s-stock"><div id="detail"></div></section>

<section class="sec on" id="s-rank"><div class="panel">
<div class="chips" id="chips"></div><div class="chips sm" id="mkt"></div><p class="hl z-neu" id="rankdesc"></p>
<div class="rkbar"><span class="meta" id="rcount"></span></div>
<table class="tbl rk" id="rank"></table><p class="tip">行を押すと、その銘柄の内訳を別画面で開きます。列名を押すと並べ替えできます。最大200件。色：<span class="zt z-bull">●株価に追い風</span>・<span class="zt z-warn">●注意</span>・<span class="zt z-bear">●向かい風</span></p>
</div></section>

<section class="sec" id="s-sector"><div class="panel"><h2>業種別（セクター）の空売り</h2>
<table class="tbl" id="sect"></table><p class="tip">中央値。空売り比率は浮動株に対する空売り残高の割合、空売り日数は空売り残高÷1日の平均出来高（全部買い戻すのに何日かかるか）。</p></div></section>

<section class="sec" id="s-guide"><div class="panel"><h2>読み方</h2>
<h3>空売り残高とは</h3><p>株を借りて売り、まだ買い戻していない株数です。米国では FINRA（金融取引業規制機構）が月2回（15日ごろと月末の時点）集計し、約1週間後に公表します。日本の信用売り残に近いものですが、機関投資家のヘッジ売りも含みます。</p>
<h3>空売り比率（浮動株%）</h3><p>空売り残高÷浮動株（市場で売買できる株）。米国株では <b>5%未満がふつう</b>、<b>10%以上で多い</b>、<b>20%を超えると非常に多い</b>とされます。多いほど「下がる」と見る投資家が多い一方、良い材料が出ると買い戻し（踏み上げ）で急騰しやすくなります。</p>
<h3>空売り日数（Days to Cover）</h3><p>空売り残高÷1日の平均出来高。全部を買い戻すのに何日かかるか。<b>5日以上</b>だと買い戻しが一度に出たときに値が飛びやすくなります。</p>
<h3>需給スコア</h3><ul>
<li>50が中立、高いほど株価に追い風。空売り比率（2%未満 +5、5〜10% −5、10〜20% −10、20%以上 −15）と、前回の公表値からの増減（−20%以下 +10、−5%以下 +5、+5%以上 −5、+20%以上 −10）で決めます。</li>
<li><b>踏み上げ候補</b>：空売り比率10%以上・空売り日数5日以上で、空売りが前回より増えておらず、株価が25日移動平均線より上（売り方が苦しくなり始めている）。+15。</li>
<li><b>好需給</b>：スコア60以上。<b>売り圧力</b>：40以下。</li></ul>
<h3>機関保有・内部者保有</h3><p>機関保有は13F（運用資産1億ドル超の機関が四半期ごとに出す保有報告）にもとづく比率で、四半期末から45日遅れです。内部者保有は役員・大株主の保有比率。</p>
<p class="tip">空売り残高は公表まで約1週間、機関の保有は最大4か月半の遅れがあります。売買を勧めるものではありません。</p></div></section>
</div>
<script>
const DATA=/*DATA*/;
const R=DATA.rows,S=DATA.sum;
// 0 code,1 name,2 mkt,3 sec,4 空売り比率,5 空売り残高,6 増減%,7 空売り日数,8 機関,9 内部者,10 スコア,11 判定,12 メモ,13 25日線乖離,14 20日騰落,15 時価総額(億ドル),16 次回決算,17 基準日,18 上位機関,19 浮動株
const $=id=>document.getElementById(id);
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const f=(v,d=1)=>v==null?'—':Number(v).toLocaleString('ja-JP',{minimumFractionDigits:d,maximumFractionDigits:d});
const sh=v=>{if(v==null)return '—';const a=Math.abs(v);return a>=1e8?(v/1e8).toFixed(2)+'億':a>=1e4?(v/1e4).toFixed(a>=1e6?0:1)+'万':Math.round(v).toLocaleString();};
const sg=(v,d=1,u='%')=>v==null?'—':`<span class="${v>0?'up':v<0?'dn':''}">${v>0?'+':''}${f(v,d)}${u}</span>`;
// 時価総額（億ドル）。100万ドル未満は万ドルで出す（0百万ドルと表示しない）
const cap=v=>v==null?'—':v>=10000?(v/10000).toFixed(2)+'兆ドル':v>=1?Math.round(v).toLocaleString()+'億ドル':v>=0.01?Math.round(v*100).toLocaleString()+'百万ドル':Math.max(1,Math.round(v*10000)).toLocaleString()+'万ドル';
const ZJ={'踏み上げ候補':'bull','好需給':'bull','中立':'neu','売り圧力':'bear'};
const zsp=v=>v==null?'neu':v>=20?'bear':v>=10?'warn':'neu';
const zch=v=>v==null?'neu':v<=-5?'bull':v>=5?'bear':'neu';

/* 地合い */
(function(){const m=S['上位500の空売り比率中央値'],u=S['空売りが増えた割合'];
 const z=u==null?'neu':u>=60?'bear':u<=40?'bull':'neu';
 $('mood').innerHTML=`<div class="mood"><div class="verdict z-${z}"><div class="w">${z==='bear'?'空売りが増加':z==='bull'?'買い戻し優勢':'横ばい'}</div><div class="s">前回の公表値から空売りが増えた銘柄 ${f(u)}%</div></div>
 <div class="sig"><div class="z-neu"><div class="k"><span class="dot"></span>大型500社の空売り比率</div><div class="v">${f(m,2)}%</div><div class="s">中央値（浮動株に対する割合）</div></div>
 <div class="z-bear"><div class="k"><span class="dot"></span>空売り20%以上</div><div class="v">${S['空売り比率20%以上'].toLocaleString()}</div><div class="s">銘柄</div></div>
 <div class="z-bull"><div class="k"><span class="dot"></span>踏み上げ候補</div><div class="v">${S['踏み上げ候補'].toLocaleString()}</div><div class="s">空売り多め・株価は上向き</div></div>
 <div class="z-neu"><div class="k"><span class="dot"></span>好需給 ／ 売り圧力</div><div class="v">${S['好需給'].toLocaleString()} ／ ${S['売り圧力'].toLocaleString()}</div><div class="s">需給スコア60以上 ／ 40以下</div></div></div></div>`;})();

/* 検索 */
const nk=s=>String(s||'').normalize('NFKC').toLowerCase();
R.forEach(x=>x._s=nk(x[0]+' '+x[1]));
$('q').addEventListener('input',e=>{const q=nk(e.target.value).trim();if(!q){$('sugg').innerHTML='';return;}
 const hit=R.filter(x=>x._s.includes(q)).sort((a,b)=>(a[0].toLowerCase()===q?-1:0)-(b[0].toLowerCase()===q?-1:0)||(b[15]||0)-(a[15]||0)).slice(0,12);
 $('sugg').innerHTML=hit.map(x=>`<button data-c="${esc(x[0])}">${esc(x[0])} ${esc(x[1])}</button>`).join('');});
$('q').addEventListener('keydown',e=>{if(e.key==='Enter'){const b=$('sugg').querySelector('button');if(b)open_(b.dataset.c);}});
$('sugg').addEventListener('click',e=>{const b=e.target.closest('button');if(b)open_(b.dataset.c);});
function open_(c){window.open(location.pathname+'#'+encodeURIComponent(c),'_blank');}

/* 銘柄の内訳 */
const BY={};R.forEach(x=>BY[x[0]]=x);
function gauge(v){const p=Math.max(0,Math.min(100,v));return `<div class="track"><i class="zb-bear" style="width:40%"></i><i class="zb-neu" style="width:20%"></i><i class="zb-bull" style="width:40%"></i><span class="mk" style="left:${p}%"></span></div><div class="ax"><span>0 売り圧力</span><span>50</span><span>追い風 100</span></div>`;}
function mtRow(k,sub,v,lv,max,z,t){const p=lv==null?0:Math.max(0,Math.min(100,lv/max*100));
 return `<div class="k">${k}<small>${sub}</small></div><div class="v">${v}</div><div class="tw z-${z}"><div class="mini" style="width:100%"><i style="width:100%"><b style="width:${p}%"></b></i></div></div><div class="t z-${z}">${t}</div>`;}
function detail(c){const x=BY[c];if(!x){$('detail').innerHTML='<div class="panel">見つかりませんでした。</div>';return;}
 const j=x[11],z=ZJ[j]||'neu';
 const tsp=x[4]==null?'—':x[4]>=20?'非常に多い':x[4]>=10?'多い':x[4]>=5?'やや多い':'ふつう';
 const tch=x[6]==null?'—':x[6]<=-20?'大きく減った（買い戻し）':x[6]<=-5?'減った':x[6]>=20?'急増':x[6]>=5?'増えた':'横ばい';
 const tdc=x[7]==null?'—':x[7]>=10?'買い戻しに時間がかかる':x[7]>=5?'やや長い':'短い';
 const hold=(x[18]||[]).map(h=>`<tr><td>${esc(h[0])}</td><td class="n">${f(h[1],2)}%</td><td class="n meta">${esc(h[2])}</td></tr>`).join('');
 $('detail').innerHTML=`<button class="back" onclick="location.hash='';">‹ ランキングへ戻る</button>
 <div class="panel"><div class="head"><div><div class="name">${esc(x[0])} ${esc(x[1])}</div>
 <div class="meta">${esc(x[2])}・${esc(x[3])}・時価総額 ${cap(x[15])}${x[16]?'・次回決算 '+esc(x[16]):''}</div>
 <div class="px"><span class="badge v-${esc(j)}">${esc(j)}</span> <span class="meta">${esc(x[12]||'')}</span></div>
 <div class="facts"><span>25日線から ${sg(x[13])}</span><span>20日騰落 ${sg(x[14])}</span><span>空売り ${esc(x[17])} 時点</span>
 <a href="./one/${encodeURIComponent(x[0])}.html">株式分析ダッシュボード ›</a><a href="./${encodeURIComponent(x[0])}.html">チャート ›</a></div></div>
 <div class="gauge z-${z}"><div class="lbl"><span>需給スコア</span><span class="zt">${j}</span></div><div class="big">${x[10]}<small style="font-size:14px;color:var(--muted)"> / 100</small></div>${gauge(x[10])}</div></div></div>
 <div class="panel"><h2>空売りの内訳</h2><div class="mt">
 ${mtRow('空売り比率','浮動株に対する空売り残高',x[4]==null?'—':f(x[4],2)+'%',x[4],30,zsp(x[4]),tsp)}
 ${mtRow('空売りの増減','前回の公表値から',sg(x[6]),x[6]==null?null:Math.abs(x[6]),100,zch(x[6]),tch)}
 ${mtRow('空売り日数','残高÷1日の平均出来高',x[7]==null?'—':f(x[7],1)+'日',x[7],15,x[7]>=5?'warn':'neu',tdc)}
 ${mtRow('空売り残高','株数',sh(x[5])+'株',null,1,'neu','浮動株 '+sh(x[19])+'株')}
 ${mtRow('機関保有','13F（四半期末）',x[8]==null?'—':f(x[8])+'%',x[8],100,'neu',x[8]>=80?'機関がほとんど':x[8]>=40?'機関が多い':'個人が多め')}
 ${mtRow('内部者保有','役員・大株主',x[9]==null?'—':f(x[9])+'%',x[9],50,'neu',x[9]>=20?'経営陣の保有が大きい':'—')}
 </div></div>
 ${hold?`<div class="panel"><h2>機関投資家の上位10社</h2><table class="hold">${hold}</table><p class="tip">保有比率は発行済株式に対する割合。日付は13Fの基準日。</p></div>`:''}`;}

/* ランキング */
const RK=[
 ['sp','空売り比率が高い','浮動株に対する空売り残高の割合が大きい順。下がると見る投資家が多い一方、好材料で踏み上げ（急騰）が起きやすい銘柄です。',x=>x[4],-1],
 ['dtc','空売り日数が長い','空売り残高÷平均出来高が大きい順。買い戻しに時間がかかるため、買い戻しが始まると値が飛びやすい。空売り比率5%以上に限る。',x=>x[4]>=5?x[7]:null,-1],
 ['up','空売りが急増','前回の公表値から空売り残高が増えた割合が大きい順（空売り比率3%以上）。売り方が新しく入っています。',x=>x[4]>=3?x[6]:null,-1],
 ['dn','買い戻しが進んだ','前回の公表値から空売り残高が減った割合が大きい順（空売り比率3%以上）。',x=>x[4]>=3?x[6]:null,1],
 ['sq','踏み上げ候補','空売り比率10%以上・空売り日数5日以上・空売りが増えておらず、株価が25日線より上。スコアの高い順。',x=>x[11]==='踏み上げ候補'?x[10]:null,-1],
 ['good','需給スコアが高い','需給スコアの高い順（同点は時価総額の大きい順）。',x=>x[10],-1],
 ['bad','需給スコアが低い','需給スコアの低い順（同点は時価総額の大きい順）。',x=>x[10],1],
 ['inst','機関保有が高い','13F にもとづく機関投資家の保有比率が高い順（時価総額20億ドル以上）。',x=>(x[15]||0)>=20?x[8]:null,-1],
];
const MKT=['全市場','NYSE','NASDAQ','NYSE American'];
let st={rk:'sp',mk:'全市場',sk:null,asc:false};
$('chips').innerHTML=RK.map(r=>`<button data-k="${r[0]}"${r[0]===st.rk?' class="on"':''}>${r[1]}</button>`).join('');
$('mkt').innerHTML=MKT.map(m=>`<button data-m="${m}"${m===st.mk?' class="on"':''}>${m}</button>`).join('');
$('chips').onclick=e=>{const b=e.target.closest('button');if(!b)return;st.rk=b.dataset.k;st.sk=null;[...$('chips').children].forEach(x=>x.classList.toggle('on',x===b));rank();};
$('mkt').onclick=e=>{const b=e.target.closest('button');if(!b)return;st.mk=b.dataset.m;[...$('mkt').children].forEach(x=>x.classList.toggle('on',x===b));rank();};
const COLS=[['銘柄',null],['判定',11],['スコア',10],['空売り比率',4],['増減',6],['空売り日数',7],['機関保有',8],['25日線',13],['時価総額',15]];
function rank(){const R0=RK.find(r=>r[0]===st.rk);$('rankdesc').textContent=R0[2];
 let L=R.filter(x=>(st.mk==='全市場'||x[2]===st.mk)&&R0[3](x)!=null);
 if(st.sk!=null){const i=st.sk;L.sort((a,b)=>a[i]==null?1:b[i]==null?-1:(typeof a[i]==='string'?a[i].localeCompare(b[i]):(a[i]-b[i]))*(st.asc?1:-1));}
 else L.sort((a,b)=>(R0[3](a)-R0[3](b))*R0[4]||(b[15]||0)-(a[15]||0));
 $('rcount').textContent=`該当 ${L.length.toLocaleString()} 銘柄`;
 const td=(l,v,cls='n')=>`<td class="${cls}" data-l="${l}">${v}</td>`;
 $('rank').innerHTML='<thead><tr>'+COLS.map(([h,i])=>`<th class="${i==null?'':'n'}${st.sk===i&&i!=null?' sorted'+(st.asc?' asc':''):''}" data-i="${i==null?'':i}">${h}</th>`).join('')+'</tr></thead><tbody>'+
  L.slice(0,200).map(x=>`<tr class="rw" data-c="${esc(x[0])}"><td class="nm"><b>${esc(x[0])}</b> ${esc(x[1])}<small>${esc(x[2])}・${esc(x[3])}</small></td>`+
   td('判定',`<span class="badge v-${esc(x[11])}">${esc(x[11])}</span>`,'bd')+td('スコア',x[10])+
   td('空売り比率',`<span class="cv z-${zsp(x[4])}"><span class="dot"></span>${x[4]==null?'—':f(x[4],2)+'%'}</span>`,'n'+(st.rk==='sp'?' key':''))+
   td('増減',sg(x[6]),'n'+(st.rk==='up'||st.rk==='dn'?' key':''))+td('空売り日数',x[7]==null?'—':f(x[7],1)+'日','n'+(st.rk==='dtc'?' key':''))+
   td('機関保有',x[8]==null?'—':f(x[8])+'%','n hide-sp')+td('25日線',sg(x[13]),'n hide-sp')+td('時価総額',cap(x[15]),'n hide-sp')+'</tr>').join('')+'</tbody>';}
$('rank').addEventListener('click',e=>{const th=e.target.closest('th');if(th&&th.dataset.i!==''){const i=+th.dataset.i;if(st.sk===i)st.asc=!st.asc;else{st.sk=i;st.asc=false;}rank();return;}
 const tr=e.target.closest('tr.rw');if(tr)open_(tr.dataset.c);});
rank();

/* 業種別 */
$('sect').innerHTML='<thead><tr><th>業種</th><th class="n">銘柄数</th><th class="n">空売り比率</th><th class="n">増減</th><th class="n">空売り日数</th><th class="n">機関保有</th><th class="n">踏み上げ候補</th></tr></thead><tbody>'+
 S['業種'].map(s=>`<tr><td>${esc(s[0])}</td><td class="n">${s[1]}</td><td class="n">${f(s[2],2)}%</td><td class="n">${sg(s[3])}</td><td class="n">${f(s[4],1)}日</td><td class="n">${f(s[5])}%</td><td class="n">${s[6]}</td></tr>`).join('')+'</tbody>';

/* 画面の切り替え：#rank #sector #guide はタブ、それ以外は銘柄コード */
function route(){const h=decodeURIComponent(location.hash.slice(1));const tabs=['rank','sector','guide'];
 const t=tabs.includes(h)?h:(h?'stock':'rank');
 document.querySelectorAll('.sec').forEach(s=>s.classList.toggle('on',s.id==='s-'+t));
 document.querySelectorAll('#tabs a').forEach(a=>a.classList.toggle('on',a.dataset.s===t));
 const hide=t==='stock';$('mood').hidden=hide;$('tabs').hidden=hide;
 if(t==='stock'){detail(h);scrollTo(0,0);document.title=h+' 需給（空売り） | 米国株分析';}}
addEventListener('hashchange',route);route();
</script></body></html>
"""

if __name__ == "__main__":
    main()

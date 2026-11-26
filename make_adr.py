#!/usr/bin/env python3
"""ADR ページ（data/charts/adr.html）を作る。通信なし（手元のファイルだけ）。run_site.sh から呼ぶ。

2026-11-24 作成（利用者の依頼）
  1) ADR の前日比一覧：前日比 ±5%・±3%・±1% 以上動いた銘柄を一覧表で見る（上昇・下落の別、国、ADR表記の有無で絞り込み）
  2) 東証との価格比較：東証にも上場している日本企業の ADR について、東証の株価（前日比）と
     ADR を円・東証1株あたりに直した値段（東証比）を並べる

対象（ADR）
  ・tickers/us_tickers.csv の adr=1（NASDAQ Trader の銘柄名に American Depositary / ADS / ADR とあるもの）
  ・銘柄名に表記が無くても、本社が米国・カナダ以外で決算の通貨がドル以外の会社（TSM・TM・MUFG・ASML・NVO など）
  ・決算がドル建てで上の条件から漏れる大型の ADR は tickers/adr_extra.csv に書く（NVS・HSBC・AZN など）
  画面では「ADR表記あり」と「外国企業（表記なし）」を区分で見分け、表記ありだけに絞ることもできる。

東証比
  ・組み合わせは tickers/adr_tse_map.csv（us,tse,ratio）。ratio＝ADR 1株が東証の何株にあたるか。
    空欄なら過去約1年の「ADR終値×ドル円 ÷ 東証終値」の中央値に近いきりのよい数（1・2・5・10・0.5 など）を使う。
  ・ADR（円換算・東証1株あたり）＝ ADR終値 × ドル円 ÷ ratio
  ・東証比 ＝ ADR（円換算）− 東証の直近の終値（ADR の取引日以前で最新の東証の終値）
  ・ドル円は data/market/usdjpy.csv（Yahoo JPY=X）の ADR と同じ日の終値

使い方:  python3 make_adr.py
"""
from __future__ import annotations

import csv
import datetime
import json
import math
import statistics
import sys
import unicodedata
from pathlib import Path

BASE = Path(__file__).resolve().parent
SITE = BASE / "data" / "charts"
PRICES = BASE / "data" / "prices"
JP = BASE.parent / "株分析"
JP_PRICES = JP / "data" / "prices"
NICE = [0.02, 0.05, 0.1, 0.125, 0.2, 0.25, 1 / 3, 0.4, 0.5, 1, 2, 3, 4, 5, 8, 10, 20, 25, 40, 50, 100]

COUNTRY = {
    "China": "中国", "Hong Kong": "香港", "Taiwan": "台湾", "Japan": "日本", "South Korea": "韓国", "India": "インド",
    "Singapore": "シンガポール", "Malaysia": "マレーシア", "Indonesia": "インドネシア", "Philippines": "フィリピン",
    "Thailand": "タイ", "Vietnam": "ベトナム", "Kazakhstan": "カザフスタン", "Australia": "豪州", "New Zealand": "NZ",
    "United Kingdom": "英国", "Ireland": "アイルランド", "Germany": "ドイツ", "France": "フランス", "Netherlands": "オランダ",
    "Belgium": "ベルギー", "Luxembourg": "ルクセンブルク", "Switzerland": "スイス", "Italy": "イタリア", "Spain": "スペイン",
    "Portugal": "ポルトガル", "Denmark": "デンマーク", "Sweden": "スウェーデン", "Norway": "ノルウェー", "Finland": "フィンランド",
    "Austria": "オーストリア", "Greece": "ギリシャ", "Cyprus": "キプロス", "Turkey": "トルコ", "Israel": "イスラエル",
    "United Arab Emirates": "UAE", "Saudi Arabia": "サウジ", "South Africa": "南アフリカ", "Brazil": "ブラジル",
    "Argentina": "アルゼンチン", "Chile": "チリ", "Peru": "ペルー", "Colombia": "コロンビア", "Mexico": "メキシコ",
    "Uruguay": "ウルグアイ", "Panama": "パナマ", "Cayman Islands": "ケイマン", "Bermuda": "バミューダ",
    "British Virgin Islands": "英領バージン", "Monaco": "モナコ", "Poland": "ポーランド", "Hungary": "ハンガリー",
    "Czech Republic": "チェコ", "Russia": "ロシア", "Jersey": "ジャージー", "Guernsey": "ガーンジー", "Isle of Man": "マン島",
    "United States": "米国", "Canada": "カナダ", "Macau": "マカオ", "Egypt": "エジプト", "Nigeria": "ナイジェリア",
}


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) or math.isinf(x) else x


def _csv(path):
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _closes(path):
    """日足 CSV → [(日付, 終値)]（古い順）"""
    out = []
    try:
        for r in _csv(path):
            c = _num(r.get("close"))
            if c and c > 0:
                out.append((r["date"], c))
    except FileNotFoundError:
        pass
    return out


def _asof(series, d):
    """series の d 以前で最新の (日付, 値, 位置)"""
    lo, hi = 0, len(series)
    while lo < hi:
        m = (lo + hi) // 2
        if series[m][0] <= d:
            lo = m + 1
        else:
            hi = m
    i = lo - 1
    return (series[i][0], series[i][1], i) if i >= 0 else (None, None, None)


def adr_set():
    tick = {r["code"]: r for r in _csv(BASE / "tickers" / "us_tickers.csv")}
    sec = {r["code"]: r for r in _csv(BASE / "tickers" / "us_sectors.csv")}
    cur = {}
    for r in _csv(BASE / "fundamentals" / "fundamentals_latest.csv"):
        cur[r.get("コード", "")] = r.get("通貨", "")
    extra = set()
    f = BASE / "tickers" / "adr_extra.csv"
    if f.exists():
        extra = {r["code"].strip() for r in _csv(f) if r.get("code")}
    kind = {}
    for code, t in tick.items():
        cty = sec.get(code, {}).get("country", "")
        if t.get("adr") == "1":
            kind[code] = 1
        elif code in extra:
            kind[code] = 2
        elif cty and cty not in ("United States", "Canada") and cur.get(code, "") not in ("", "USD"):
            kind[code] = 2
    return kind, sec


def build_list(kind, sec):
    sys.path.insert(0, str(BASE))
    import make_watch   # 株価・前日比・出来高・売買代金・時価総額は監視銘柄と同じ計算
    wd = make_watch.build_data()
    summ = {r["code"]: r for r in json.load(open(SITE / "_summary.json", encoding="utf-8"))}
    out = []
    for r in wd["S"]:
        code = r[0]
        if code not in kind:
            continue
        cty = sec.get(code, {}).get("country", "")
        s = summ.get(code, {})
        # [code, 名前, 国, 区分, 株価, 前日比$, 前日比%, 出来高, 売買代金(百万$), 時価総額(億$), 業種, 日付]
        out.append([code, r[1], COUNTRY.get(cty, cty or "―"), kind[code], r[3], r[4], r[5], r[6], r[7], r[12],
                     s.get("sc", ""), s.get("date", "")])
    return out, wd.get("asof", "")


def _bars(path):
    """日足 CSV → [(日付, 終値, 出来高)]（古い順）"""
    out = []
    try:
        for r in _csv(path):
            c = _num(r.get("close"))
            if c and c > 0:
                out.append((r["date"], c, _num(r.get("volume")) or 0))
    except FileNotFoundError:
        pass
    return out


def build_pairs():
    """東証との比較。上場 ADR（tickers/adr_tse_map.csv、株価は data/prices）と
    店頭 ADR（tickers/adr_tse_otc.csv、株価は fetch_otc_adr.py の data/otc_adr）"""
    maps = []
    for fn, mk in (("adr_tse_map.csv", "上場"), ("adr_tse_otc.csv", "OTC")):
        f = BASE / "tickers" / fn
        if f.exists():
            maps += [(m, mk) for m in _csv(f) if m.get("us") and m.get("tse")]
    fx = _closes(BASE / "data" / "market" / "usdjpy.csv")
    jpn = {}
    try:
        jpn = {r["code"]: r for r in json.load(open(JP / "data" / "charts" / "_summary.json", encoding="utf-8"))}
    except Exception:
        pass
    out, seen, skip = [], set(), []
    us_last = max((d for d, _ in fx), default="")
    for m, mk in maps:
        us, tse = m["us"].strip(), m["tse"].strip()
        if tse in seen:      # 上場 ADR を優先（同じ東証銘柄は1行）
            continue
        a = _bars((PRICES if mk == "上場" else BASE / "data" / "otc_adr") / f"{us}.csv")
        t = _closes(JP_PRICES / f"{tse}.csv")
        if len(a) < 2 or len(t) < 2 or not fx:
            skip.append(f"{us}(株価なし)")
            continue
        if (datetime.date.fromisoformat(us_last) - datetime.date.fromisoformat(a[-1][0])).days > 10:
            skip.append(f"{us}(取引が止まっている {a[-1][0]})")
            continue
        # 東証何株ぶんか：直近15取引日で ADR に出来高のあった日の「ADR×ドル円÷東証終値」の中央値
        # （ADR の比率変更・東証の株式分割に早く追いつくため短めにする。例：DWAHY は 2026-10 中旬に 2 → 1）
        tmap = dict(t)
        raws = []
        for d, c, v in a[-15:]:
            _, fv, _ = _asof(fx, d)
            if d in tmap and fv and (v > 0 or mk == "上場"):
                raws.append(c * fv / tmap[d])
        ratio = _num(m.get("ratio"))
        med = statistics.median(raws) if len(raws) >= 3 else None
        if not ratio:
            if not med:
                skip.append(f"{us}(取引が少ない)")
                continue
            ratio = min(NICE, key=lambda n: abs(math.log(med / n)))
            if abs(math.log(med / ratio)) > 0.08:
                skip.append(f"{us}(比率が合わない {med:.3f})")
                continue
        d, c, vol = a[-1]
        pc = a[-2][1]
        fd, fv, _ = _asof(fx, d)
        td, tc, ti = _asof(t, d)
        tp = t[ti - 1][1] if ti and ti > 0 else None
        yen = c * fv / ratio
        if abs(yen / tc - 1) > 0.15:   # 比率の変更直後や異常な約定。誤解を招くので出さない
            skip.append(f"{us}(東証比 {(yen / tc - 1) * 100:+.0f}% で異常)")
            continue
        hist = []
        for dd, cc, vv in a[-40:]:
            _, fvv, _ = _asof(fx, dd)
            _, tcc, _ = _asof(t, dd)
            if fvv and tcc:
                hist.append([dd, round((cc * fvv / ratio / tcc - 1) * 100, 2)])
        jn = jpn.get(tse, {})
        seen.add(tse)
        out.append({
            "us": us, "tse": tse, "mk": mk, "name": unicodedata.normalize("NFKC", jn.get("name") or m.get("memo", "")),
            "sc": jn.get("sc", ""), "ratio": ratio, "med": round(med, 4) if med else None,
            "adr": c, "adr_prev": pc, "adr_date": d, "adr_chg": round((c / pc - 1) * 100, 2),
            "adr_vol": int(vol), "adr_val": round(c * vol / 1e6, 2), "stale": d < us_last or vol == 0,
            "fx": round(fv, 3), "fx_date": fd,
            "tse_close": tc, "tse_prev": tp, "tse_date": td,
            "tse_chg": round((tc / tp - 1) * 100, 2) if tp else None,
            "yen": round(yen, 1), "diff": round(yen - tc, 1), "diffp": round((yen / tc - 1) * 100, 2),
            "hist": hist,
        })
    if skip:
        print(f"  東証比較から外した {len(skip)}: " + " ".join(skip))
    return out


PAGE = r"""<!doctype html><html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ADR | 米国株分析</title>
__HEAD__
<style>
.tabs{display:flex;gap:4px;margin-top:18px;overflow-x:auto;scrollbar-width:none}.tabs::-webkit-scrollbar{display:none}
.tab{flex:0 0 auto;border:0;border-radius:10px 10px 0 0;padding:10px 16px 9px;font:inherit;font-size:13.5px;font-weight:700;cursor:pointer;color:var(--mut);background:color-mix(in srgb,var(--fg) 9%,var(--bg));box-shadow:inset 0 3px 0 transparent}
.tab:hover{color:var(--fg)}.tab.on{background:var(--card);color:var(--fg);box-shadow:inset 0 3px 0 var(--fg)}
.pane{background:var(--card);border-radius:0 14px 14px 14px;padding-bottom:6px}
.ctl{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;padding:14px 16px 10px}
.fg{display:flex;gap:4px;flex-wrap:wrap;align-items:center}.fg>span{font-size:11.5px;color:var(--mut);margin-right:2px}
.chip{border:1px solid var(--line);background:transparent;color:var(--fg2);border-radius:999px;padding:5px 12px;font:inherit;font-size:12.5px;font-weight:700;cursor:pointer}
.chip small{font-weight:400;margin-left:5px;color:var(--mut)}
.chip:hover{border-color:var(--fg);color:var(--fg)}.chip.on{background:var(--fg);border-color:var(--fg);color:var(--bg)}.chip.on small{color:var(--bg);opacity:.8}
select,.ck{font:inherit;font-size:12.5px;color:var(--fg)}select{height:30px;border:1px solid var(--line);border-radius:8px;background:var(--bg);padding:0 6px}
.ck{display:flex;gap:5px;align-items:center;cursor:pointer}
.sum{padding:0 16px 10px;color:var(--mut);font-size:12px}.sum b{color:var(--fg);font-weight:800}
.tw{overflow-x:auto;-webkit-overflow-scrolling:touch}
table{border-collapse:collapse;width:100%;font-size:13px;white-space:nowrap}
th,td{padding:9px 11px;text-align:right;border-top:1px solid var(--line)}
th{font-size:11.5px;font-weight:600;color:var(--mut);cursor:pointer;user-select:none;-webkit-user-select:none}
th:hover{color:var(--fg)}th.on{color:var(--fg);font-weight:800}
td{font-weight:600}td small{font-weight:400;font-size:11px;color:var(--mut)}
th:first-child,td:first-child{position:sticky;left:0;z-index:1;text-align:left;background:var(--card);padding-left:16px}
tbody tr:hover td{background:color-mix(in srgb,var(--fg) 5%,var(--card))}
td.nm{max-width:260px;overflow:hidden;text-overflow:ellipsis}td.nm a{color:var(--fg);text-decoration:none}td.nm a:hover span{text-decoration:underline}
td.nm b{font-weight:800;margin-right:6px}td.l{text-align:left}
td.px a{color:var(--fg);text-decoration:none;border-bottom:1px dotted var(--mut)}
td.big{font-weight:800;font-size:14px}
.tg{display:inline-block;font-size:10.5px;padding:0 5px;border-radius:5px;border:1px solid var(--line);color:var(--mut)}
.tg.on{background:var(--fg);border-color:var(--fg);color:var(--bg);font-weight:700}
.na{color:var(--mut);font-weight:400}
.u{color:var(--up)}.d{color:var(--dn)}
.bar{display:inline-block;height:8px;border-radius:2px;vertical-align:middle;margin-left:6px;opacity:.85}
.more{display:flex;justify-content:center;padding:12px}.more button{border:1px solid var(--line);background:transparent;color:var(--fg2);border-radius:8px;padding:6px 14px;font:inherit;font-size:12.5px;cursor:pointer}
.empty{padding:16px;color:var(--mut);font-size:13px}
.jt td{vertical-align:middle}.jt td.sp{padding:4px 11px}
.note{margin-top:20px;color:var(--mut);font-size:11.5px;line-height:1.75}
@media(max-width:760px){.wrap{padding:16px 10px 40px}.ctl{padding:12px 12px 8px}.sum{padding:0 12px 8px}
table{font-size:12.5px}th,td{padding:8px 9px}th:first-child,td:first-child{padding-left:12px}td.nm{max-width:130px}td.nm b{display:block}}
</style>
</head><body><div class="wrap">
<header><div><h1><a href="./index.html" title="トップへ" style="text-decoration:none;color:inherit;margin-right:8px">‹</a>ADR</h1>
<div class="sub" id="sub"></div></div>
<button class="btn" id="theme" type="button">明暗</button></header>
<div class="tabs"><button class="tab" data-p="mv">前日比で絞り込み</button><button class="tab" data-p="jp">東証との価格比較</button></div>
<div class="pane" id="p-mv">
 <div class="ctl">
  <div class="fg" id="thr"><span>前日比</span></div>
  <div class="fg" id="dir"><span>向き</span></div>
  <div class="fg"><span>国</span><select id="cty"></select></div>
  <label class="ck"><input type="checkbox" id="only"> ADR表記のある銘柄だけ</label>
  <label class="ck"><input type="checkbox" id="liq"> 売買代金 100万ドル以上</label>
 </div>
 <div class="sum" id="sum"></div>
 <div class="tw"><table id="tb"><thead></thead><tbody></tbody></table></div>
 <div class="more" id="more"></div>
</div>
<div class="pane" id="p-jp" hidden>
 <div class="ctl">
  <input type="search" id="jq" placeholder="銘柄を探す（7974 / 任天堂 / NTDOY）" style="height:32px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--fg);padding:0 10px;font:inherit;font-size:13px;width:min(300px,100%)">
  <div class="fg" id="jmk"><span>市場</span></div>
  <label class="ck"><input type="checkbox" id="jliq"> ADRの売買代金 10万ドル以上</label>
 </div>
 <div class="sum" id="jsum"></div>
 <div class="tw"><table class="jt" id="jt"><thead></thead><tbody></tbody></table></div>
</div>
<p class="note">__NOTE__</p>
</div>
<script>
const D=__DATA__;
const $=id=>document.getElementById(id);
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const NA='<span class="na">―</span>',cl=v=>v>0?'u':v<0?'d':'';
const sg=(v,n=2)=>v==null?NA:`<span class="${cl(v)}">${v>0?'+':''}${v.toFixed(n)}</span>`;
const num=(v,n=0)=>v==null?NA:Number(v).toLocaleString('ja-JP',{minimumFractionDigits:n,maximumFractionDigits:n});
const usd=v=>v==null?NA:'$'+num(v,v<1?4:2);
const md=s=>s?s.slice(5).replace('-','/'):'';
const ST=(k,v)=>{try{if(v===undefined)return localStorage.getItem('adr-'+k);localStorage.setItem('adr-'+k,v)}catch(e){return null}};
// ---- 付箋
function tab(p){document.querySelectorAll('.tab').forEach(b=>b.classList.toggle('on',b.dataset.p===p));
 $('p-mv').hidden=p!=='mv';$('p-jp').hidden=p!=='jp';ST('tab',p);if(location.hash!=='#'+p)history.replaceState(null,'','#'+p);}
document.querySelectorAll('.tab').forEach(b=>b.onclick=()=>tab(b.dataset.p));
// ---- 前日比で絞り込み
const R=D.S;   // [code,名前,国,区分,株価,前日比$,前日比%,出来高,売買代金(百万$),時価総額(億$),業種,日付]
const TH=[5,3,1,0],DIRS=[['both','上昇・下落'],['up','上昇'],['dn','下落']];
let thr=+(ST('thr')??5),dir=ST('dir')||'both',sk=+(ST('sk')??6),sd=ST('sd')||'abs',lim=200;
if(!TH.includes(thr))thr=5;
const ctys=[...new Set(R.map(r=>r[2]))].map(c=>[c,R.filter(r=>r[2]===c).length]).sort((a,b)=>b[1]-a[1]);
$('cty').innerHTML='<option value="">すべての国</option>'+ctys.map(([c,n])=>`<option value="${esc(c)}">${esc(c)}（${n}）</option>`).join('');
$('cty').value=ST('cty')||'';$('only').checked=ST('only')==='1';$('liq').checked=ST('liq')==='1';
const base=()=>{const c=$('cty').value,o=$('only').checked,l=$('liq').checked;
 return R.filter(r=>r[6]!=null&&(!c||r[2]===c)&&(!o||r[3]===1)&&(!l||(r[8]||0)>=1));};
const pass=(r,t,dr)=>(dr==='up'?r[6]>0:dr==='dn'?r[6]<0:true)&&Math.abs(r[6])>=t&&(t>0||true);
const COLS=[{l:'銘柄',k:0},{l:'前日比(%)',k:6},{l:'株価',k:4},{l:'前日比',k:5},
 {l:'出来高',k:7},{l:'売買代金<small>(百万$)</small>',k:8},{l:'時価総額<small>(億$)</small>',k:9},{l:'国',k:2},{l:'区分',k:3},{l:'業種',k:10}];
function draw(){const B=base();
 $('thr').innerHTML='<span>前日比</span>'+TH.map(t=>`<button class="chip${t===thr?' on':''}" data-t="${t}">${t?'±'+t+'%以上':'すべて'}<small>${B.filter(r=>pass(r,t,dir)).length}</small></button>`).join('');
 $('dir').innerHTML='<span>向き</span>'+DIRS.map(([k,l])=>`<button class="chip${k===dir?' on':''}" data-d="${k}">${l}<small>${B.filter(r=>pass(r,thr,k)).length}</small></button>`).join('');
 $('thr').querySelectorAll('.chip').forEach(b=>b.onclick=()=>{thr=+b.dataset.t;ST('thr',thr);lim=200;draw();});
 $('dir').querySelectorAll('.chip').forEach(b=>b.onclick=()=>{dir=b.dataset.d;ST('dir',dir);lim=200;draw();});
 let L=B.filter(r=>pass(r,thr,dir));
 const up=L.filter(r=>r[6]>0).length,dn=L.filter(r=>r[6]<0).length;
 $('sum').innerHTML=`<b>${L.length}</b>銘柄（上昇 <b class="u">${up}</b>・下落 <b class="d">${dn}</b>）／対象のADR ${B.length}銘柄・${md(D.asof)}終値（米国東部時間）`;
 const key=sk,desc=sd!=='asc';
 L.sort((a,b)=>{let x=a[key],y=b[key];if(key===6&&sd==='abs'){x=Math.abs(x);y=Math.abs(y);}
  if(x==null)return 1;if(y==null)return -1;if(typeof x==='string')return desc?y.localeCompare(x):x.localeCompare(y);return desc?y-x:x-y;});
 const mx=Math.max(1,...L.slice(0,lim).map(r=>Math.abs(r[6])));
 $('tb').tHead.innerHTML='<tr>'+COLS.map(c=>`<th data-k="${c.k}" class="${c.k===sk?'on':''}" style="${c.k===0||c.k===2||c.k===3||c.k===10?'text-align:left':''}">${c.l}${c.k===sk?(sk===6&&sd==='abs'?' ±':desc?' ▼':' ▲'):''}</th>`).join('')+'</tr>';
 $('tb').tHead.querySelectorAll('th').forEach(th=>th.onclick=()=>{const k=+th.dataset.k;
  if(k===sk){sd=k===6?(sd==='abs'?'desc':sd==='desc'?'asc':'abs'):(sd==='desc'?'asc':'desc');}else{sk=k;sd=k===6?'abs':(k===0||k===2||k===10?'asc':'desc');}
  ST('sk',sk);ST('sd',sd);draw();});
 $('tb').tBodies[0].innerHTML=L.slice(0,lim).map(r=>`<tr><td class="nm"><a href="./one/${encodeURIComponent(r[0])}.html" title="株式分析ダッシュボード"><b>${esc(r[0])}</b><span>${esc(r[1])}</span></a></td>
<td class="big">${sg(r[6])}%<span class="bar" style="width:${Math.round(Math.abs(r[6])/mx*46)}px;background:var(--${r[6]>=0?'up':'dn'})"></span></td>
  
  <td class="px big"><a href="./${encodeURIComponent(r[0])}.html" title="チャートを開く">${usd(r[4])}</a></td><td>${sg(r[5],r[4]!=null&&r[4]<1?4:2)}</td>
  <td>${num(r[7])}</td><td>${num(r[8],1)}</td><td>${num(r[9],1)}</td>
  <td class="l">${esc(r[2])}</td><td class="l">${r[3]===1?'<span class="tg on">ADR</span>':'<span class="tg" title="銘柄名にADRの表記は無いが、外国企業の米国上場株（ADRなど）">外国</span>'}</td><td class="l">${esc(r[10]||'')}</td></tr>`).join('')
  ||`<tr><td colspan="10" class="empty">条件に合う銘柄はありません</td></tr>`;
 $('more').innerHTML=L.length>lim?`<button id="mb">さらに表示（残り ${L.length-lim}）</button>`:'';
 if(L.length>lim)$('mb').onclick=()=>{lim+=200;draw();};}
['cty','only','liq'].forEach(id=>$(id).onchange=()=>{const e=$(id);ST(id,e.type==='checkbox'?(e.checked?'1':'0'):e.value);lim=200;draw();});
draw();
// ---- 東証との価格比較
function spark(h){if(!h||h.length<2)return '';const W=120,H=30,v=h.map(x=>x[1]),lo=Math.min(0,...v),hi=Math.max(0,...v),rg=hi-lo||1;
 const X=i=>(i/(h.length-1)*W).toFixed(1),Y=y=>(H-2-(y-lo)/rg*(H-4)).toFixed(1);
 return `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" style="vertical-align:middle"><title>東証比(%)の推移 ${md(h[0][0])}〜${md(h[h.length-1][0])}</title>
 <line x1="0" x2="${W}" y1="${Y(0)}" y2="${Y(0)}" stroke="var(--line)" stroke-dasharray="2 2"/>
 <polyline fill="none" stroke="var(--fg2)" stroke-width="1.4" points="${h.map((x,i)=>X(i)+','+Y(x[1])).join(' ')}"/>
 <circle cx="${X(h.length-1)}" cy="${Y(v[v.length-1])}" r="2.4" fill="var(--${v[v.length-1]>=0?'up':'dn'})"/></svg>`;}
const JC=[{l:'銘柄',k:'tse',t:'l'},{l:'東証比',k:'diffp'},{l:'東証 終値<small>（前日比）</small>',k:'tse_chg'},{l:'ADR 円換算<small>(東証1株)</small>',k:'yen'},
 {l:'ADR 終値<small>（前日比）</small>',k:'adr_chg'},{l:'ADR 売買代金<small>(百万$)</small>',k:'adr_val'},{l:'ADR 1株＝東証',k:'ratio'},{l:'東証比の推移<small>(40日)</small>',k:null}];
let jk=ST('jk')||'diffp',jd=ST('jd')||'desc',jm=ST('jm')||'all';
$('jliq').checked=ST('jliq')==='1';
function drawJP(){const P=D.P;if(!P.length){$('jsum').textContent='比較できる銘柄がありません';return;}
 const q=($('jq').value||'').normalize('NFKC').toLowerCase().trim(),liq=$('jliq').checked;
 const MK=[['all','すべて'],['上場','NYSE上場'],['OTC','店頭(OTC)']];
 const base=P.filter(p=>(!q||(p.tse+' '+p.us+' '+p.name).normalize('NFKC').toLowerCase().includes(q))&&(!liq||p.adr_val>=0.1));
 $('jmk').innerHTML='<span>市場</span>'+MK.map(([k,l])=>`<button class="chip${k===jm?' on':''}" data-m="${k}">${l}<small>${base.filter(p=>k==='all'||p.mk===k).length}</small></button>`).join('');
 $('jmk').querySelectorAll('.chip').forEach(b=>b.onclick=()=>{jm=b.dataset.m;ST('jm',jm);drawJP();});
 const L=base.filter(p=>jm==='all'||p.mk===jm);
 L.sort((a,b)=>{let x=a[jk],y=b[jk];if(x==null)return 1;if(y==null)return -1;if(typeof x==='string')return jd==='desc'?y.localeCompare(x):x.localeCompare(y);return jd==='desc'?y-x:x-y;});
 const p0=P.find(p=>p.mk==='上場')||P[0],up=L.filter(p=>p.diffp>0).length;
 $('jsum').innerHTML=`<b>${L.length}</b>銘柄（東証比プラス <b class="u">${up}</b>・マイナス <b class="d">${L.length-up}</b>）／ADR ${md(p0.adr_date)}終値（米国）× ドル円 <b>${p0.fx.toFixed(2)}</b> を東証の直近の終値（${md(p0.tse_date)}）と比較。東証比がプラス＝ADRのほうが高い（翌日の東証は高く始まりやすい）`;
 $('jt').tHead.innerHTML='<tr>'+JC.map(c=>`<th data-k="${c.k||''}" class="${c.k===jk?'on':''}" style="${c.t==='l'?'text-align:left':''}${c.k?'':';text-align:center;cursor:default'}">${c.l}${c.k===jk?(jd==='desc'?' ▼':' ▲'):''}</th>`).join('')+'</tr>';
 $('jt').tHead.querySelectorAll('th').forEach(th=>{const k=th.dataset.k;if(!k)return;th.onclick=()=>{if(k===jk)jd=jd==='desc'?'asc':'desc';else{jk=k;jd=k==='tse'?'asc':'desc';}ST('jk',jk);ST('jd',jd);drawJP();};});
 const r=v=>v>=1?(Math.round(v*100)/100)+'株':'1/'+Math.round(1/v)+'株';
 $('jt').tBodies[0].innerHTML=L.map(p=>`<tr><td class="nm"><a href="../../../株分析/data/charts/one/${p.tse}.html" data-jp="${p.tse}" title="東証版のダッシュボード"><b>${p.tse}</b><span>${esc(p.name)}</span></a><br><small><a href="${p.mk==='上場'?'./one/'+encodeURIComponent(p.us)+'.html':'https://finance.yahoo.com/quote/'+encodeURIComponent(p.us)}" style="color:var(--mut)"${p.mk==='上場'?'':' target="_blank" rel="noopener"'}>ADR ${esc(p.us)}</a> <span class="tg${p.mk==='上場'?' on':''}">${p.mk==='上場'?'NYSE':'OTC'}</span></small></td>
  <td class="big" style="font-size:15px">${sg(p.diffp)}%<br><small>${sg(p.diff,1)}円</small></td>
  <td class="big">${num(p.tse_close,p.tse_close<1000?1:0)}<small> 円</small><br><small>${md(p.tse_date)}（${sg(p.tse_chg)}%）</small></td>
  <td class="big">${num(p.yen,1)}<small> 円</small><br><small>ドル円 ${p.fx.toFixed(2)}</small></td>
  <td class="px big">${p.mk==='上場'?`<a href="./${encodeURIComponent(p.us)}.html" title="チャートを開く">${usd(p.adr)}</a>`:usd(p.adr)}<br><small>${md(p.adr_date)}（${sg(p.adr_chg)}%）</small></td>
  <td>${p.adr_vol?num(p.adr_val,2):'<span class="na" title="この日は取引がなく、前の値段のまま">取引なし</span>'}</td>
  <td>${r(p.ratio)}</td><td class="sp" style="text-align:center">${spark(p.hist)}</td></tr>`).join('')||'<tr><td colspan="8" class="empty">条件に合う銘柄はありません</td></tr>';
 if(D.jp)$('jt').querySelectorAll('a[data-jp]').forEach(a=>a.href=D.jp+'one/'+a.dataset.jp+'.html');}
$('jq').oninput=drawJP;$('jliq').onchange=()=>{ST('jliq',$('jliq').checked?'1':'0');drawJP();};
drawJP();
$('sub').textContent=`米国上場のADR・外国企業 ${R.length}銘柄の前日比と、日本企業ADRの東証比（${md(D.asof)}終値・作成 ${D.built}）`;
tab(location.hash==='#jp'?'jp':location.hash==='#mv'?'mv':(ST('tab')||'mv'));
$('theme').addEventListener('click',()=>{const d=document.documentElement;
 const cur=d.getAttribute('data-theme')||(matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light');
 const n=cur==='dark'?'light':'dark';d.setAttribute('data-theme',n);try{localStorage.setItem('fdb-theme',n)}catch(e){}});
</script></body></html>"""

NOTE = ("対象：銘柄名に ADR の表記がある銘柄（区分「ADR」）と、表記は無いが本社が米国・カナダ以外で決算の通貨がドル以外の会社"
        "（TSM・TM・MUFG・ASML など。区分「外国」）。決算がドル建ての大型 ADR（NVS・HSBC・AZN など）は個別に加えています。"
        "前日比は直近の取引日の終値と前の取引日の終値の比較です。銘柄名を押すと株式分析ダッシュボード、株価を押すとチャートを開きます。<br>"
        "東証比：ADR 終値 × ドル円 ÷（ADR 1株が東証の何株にあたるか）を、東証の直近の終値と比べた値です。"
        "ドル円は ADR と同じ日の Yahoo の終値（JPY=X）。株数の比率は直近15取引日の値段から求めたものです（手で決めた銘柄を除く）。"
        "店頭（OTC）の ADR は取引が少なく、売買代金が小さい銘柄や「取引なし」の日の値段は参考程度に見てください。"
        "東証が休場の日は前の営業日の終値と比べます。データはすべて無料（Yahoo Finance・NASDAQ Trader）です。")


def main():
    kind, sec = adr_set()
    rows, asof = build_list(kind, sec)
    pairs = build_pairs()
    try:
        import make_home
        t = make_home.TMPL
        head = t[t.index("<script>(function(){var m="):t.index("</style>") + len("</style>")]
    except Exception as ex:
        print(f"トップ画面の見た目を読めませんでした: {ex}")
        head = ""
    data = {"S": rows, "P": pairs, "asof": asof, "built": datetime.datetime.now().strftime("%m/%d %H:%M")}
    jp_url = (BASE / "tickers" / "jp_site_url.txt")
    if jp_url.exists():
        data["jp"] = jp_url.read_text().strip().rstrip("/") + "/"
    page = (PAGE.replace("__HEAD__", head).replace("__NOTE__", NOTE)
            .replace("__DATA__", json.dumps(data, ensure_ascii=False, separators=(",", ":"))))
    out = SITE / "adr.html"
    out.write_text(page, encoding="utf-8")
    # トップ画面のカード用
    mv = [r for r in rows if r[6] is not None]
    summ = {"asof": asof, "n": len(mv),
            "up5": sum(1 for r in mv if r[6] >= 5), "dn5": sum(1 for r in mv if r[6] <= -5),
            "n3": sum(1 for r in mv if abs(r[6]) >= 3), "n1": sum(1 for r in mv if abs(r[6]) >= 1),
            "jp": [{"us": p["us"], "tse": p["tse"], "name": p["name"], "diffp": p["diffp"]} for p in pairs]}
    (SITE / "adr_summary.json").write_text(json.dumps(summ, ensure_ascii=False), encoding="utf-8")
    print(f"ADRページを作成: {out}（{len(rows)}銘柄・ADR表記 {sum(1 for r in rows if r[3]==1)}・東証比較 {len(pairs)}組・{out.stat().st_size/1024:.0f} KB）")
    for p in pairs[:0]:
        print(f"  {p['us']:5s} {p['tse']} 比率{p['ratio']:g}（中央値 {p['med']}） ADR円換算 {p['yen']:.1f} 東証 {p['tse_close']} 東証比 {p['diffp']:+.2f}%")


if __name__ == "__main__":
    main()

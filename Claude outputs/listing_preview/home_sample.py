"""トップページの試作。make_home.py の見本出力（KB_HOME_OUT）を読み、銘柄一覧にまとめた6枚のカードを
外して、検索の下に「銘柄一覧」の入口を置く。本番では make_home.py のひな形に同じ変更を入れる。
使い方: python3 home_sample.py 見本.html 銘柄一覧.html watch_common.js 出力.html"""
import re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from home_icons import CSS as ICSS, icon

src, lst, kw, out = map(Path, sys.argv[1:])
t, L = src.read_text(encoding="utf-8"), lst.read_text(encoding="utf-8")
US = "米国株分析ホーム" in t
URL = f"https://shigehiro04-maker.github.io/{'us' if US else 'kabu'}-charts/"
GONE = ("watch", "one/index", "charts", "patterns", "fundamentals", "signals")
t = re.sub(r'file://[^"\']*?/data/charts/', URL, t).replace("'./usdjpy_data.json'", f"'{URL}usdjpy_data.json'").replace("'./live_indices.json'", f"'{URL}live_indices.json'")
t = re.sub(r'<script src="[^"]*watch\.js"></script>', lambda m: "<script>" + kw.read_text(encoding="utf-8") + "</script>", t)

# 「銘柄を見る」の付箋をやめ、残る決算カレンダーは「市場全体」の先頭へ
sec = re.search(r'<section class="tp" id="tab-stock".*?</section>\n', t, re.S)
cards = re.findall(r'<a class="card".*?</a>', sec[0], re.S)
keep = [c for c in cards if not any(f'{URL}{g}.html' in c for g in GONE)]
assert len(cards) - len(keep) == 6 and len(keep) == 1, (len(cards), len(keep))
t = t.replace(sec[0], "")
h = '<div class="grp">市場全体を見る <small>指数・業種・需給の地合い</small></div>\n<div class="grid">\n'
assert t.count(h) == 1
t = t.replace(h, h.replace("地合い", "地合い・決算の予定") + keep[0] + "\n")
# 並び：相場の確認順（利用者の指定）。カードの後ろに付くスクリプトは、カードと一緒に動かす
ORDER = ["indices", "heatmap", "sentiment", "jukyu", "adr", "sector", "leadlag", "ai_yosou", "valuation", "kessan"]
sec = re.search(r'(<section class="tp" id="tab-all".*?<div class="grid">\n)(.*?)(</div>\n</section>)', t, re.S)
part = [x for x in re.split(r'(?=<a class="card")', sec[2]) if x.strip()]
key = lambda c: re.search(r'href="[^"]*/([a-z_]+)\.html"', c)[1]
assert len(part) == (8 if US else 9) and {key(c) for c in part} <= set(ORDER), [key(c) for c in part]
t = t.replace(sec[0], sec[1] + "".join(c.rstrip("\n") + "\n" for c in sorted(part, key=lambda c: ORDER.index(key(c)))) + sec[3])

n = re.search(r'([\d,]+)銘柄・金額は', L)[1]
day = re.search(r'(\d{4})-(\d\d)-(\d\d) 終値', L)
me = f"./銘柄一覧_試作_{'米国版' if US else '東証版'}.html"
entry = f'''<nav class="ls" aria-label="銘柄を見る">
<a href="{me}">{icon("list")}<b>銘柄一覧</b><span>{n}銘柄<span class="lm">・{int(day[2])}/{int(day[3])}終値</span></span><i>ひらく →</i></a>
<a href="{me}#list=1">{icon("watch")}<b>監視リスト</b><span id="lsw">この端末に保存</span><i>ひらく →</i></a>
</nav>
'''
t = t.replace('<nav class="tabs" id="tabs"', entry + '<nav class="tabs" id="tabs"', 1)
css = '''/* 銘柄一覧の入口（検索の下にいつも出す） */
.ls{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:16px}
.ls a{display:flex;align-items:baseline;gap:4px 16px;min-width:0;padding:18px 24px;background:var(--card);border-radius:14px;color:inherit;text-decoration:none}
.ls a:hover{background:color-mix(in srgb,var(--fg) 7%,var(--card))}
.ls b{font-size:19px;font-weight:800;letter-spacing:.02em;white-space:nowrap}.ls span{min-width:0;font-size:12.5px;color:var(--mut);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ls i{margin-left:auto;font-style:normal;font-size:12.5px;font-weight:700;white-space:nowrap}
a:focus-visible,button:focus-visible{outline:2px solid var(--acc);outline-offset:-2px}
@media(max-width:760px){.ls{gap:8px;margin-top:12px}.ls a{flex-direction:column;padding:13px 14px}.ls b{font-size:16px}.ls span{max-width:100%}.ls i{display:none}}
'''
t = t.replace("</style>", css + ICSS + "</style>", 1)
t, k = re.subn(r'(<a class="card"[^>]*href="[^"]*/([a-z_]+)\.html"[^>]*>)', lambda m: m[1] + icon(m[2]), t)
assert k == (8 if US else 11), k
i, j = t.index("// 監視銘柄カード"), t.index("// 目次の付箋")
t = t[:i] + "(function(){const K=window.KW;if(!K)return;const L=K.own();$('lsw').textContent=L.length?K.count()+'銘柄・'+L.map(l=>l.t).join('、'):'まだありません';})();\n" + t[j:]
assert not any(f'{URL}{g}.html' in t for g in GONE), "古い一覧へのリンクが残っている"
out.write_text(t, encoding="utf-8")
print(out.name, len(t))

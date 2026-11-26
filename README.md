# 米国株分析（データ取得）

東証株分析（~/株分析）の米国株版です。米国に上場している **普通株すべて（NYSE・NASDAQ・NYSE American など 約5,800銘柄）** について、
東証版と同じ範囲のデータを **無料のデータ元だけ** で取得し、同じ形の CSV に保存します。

| データ | データ元（すべて無料・登録不要） | 東証版で対応するもの |
|---|---|---|
| 銘柄一覧（新規上場・上場廃止の反映） | NASDAQ Trader 公式シンボル一覧 | JPX 上場銘柄一覧 |
| 日足 10年分（始値・高値・安値・終値・出来高） | Yahoo Finance（yfinance） | 同じ |
| 決算（年次4期＋四半期）・投資指標 | Yahoo Finance fundamentals-timeseries | 同じ |
| 業種（11セクター・約145業種）・国・従業員数・会社概要 | Yahoo Finance quoteSummary | JPX 33業種・会社概要 |
| 大株主（機関投資家 上位10社）・内部者/機関の保有比率 | Yahoo Finance（13F ベース） | EDINET 大株主の状況 |
| いまの株数・浮動株・**空売り残高**（月2回） | Yahoo Finance（FINRA 公表値） | 需給（信用残・空売り） |
| 次回決算発表日・配当権利落ち日 | Yahoo Finance | 決算発表予定日 |

対象は普通株と ADR（米国預託証券）です。ETF・優先株・ワラント・ライツ・ユニット・社債類と、
Yahoo の種別が株式でないもの（クローズドエンド型ファンド等）は除外します。

---

## 保存されるファイル

```
~/米国株分析/
├── data/
│   ├── prices/AAPL.csv            銘柄ごとの日足 date,open,high,low,close,volume（ファイル名は銘柄コード（BRK.B は BRK.B.csv））
│   └── daily/2026-11-12.csv       その日の全銘柄一覧 code,name,market,date,open,high,low,close,volume
├── tickers/
│   ├── us_tickers.csv             対象銘柄 code,yahoo,name,market,adr
│   ├── us_sectors.csv             業種 code,yahoo,sector,industry,country,quote_type
│   └── us_excluded.csv            株式でないため外した銘柄
├── fundamentals/
│   ├── fundamentals_latest.csv    1行=1銘柄（最新期・投資指標）… 東証版と同じ列＋業種(詳細)・最新四半期・ADR・指標の出どころ
│   ├── fundamentals_by_year.csv   1行=銘柄×決算期（直近4期）… 東証版と同じ列
│   ├── fundamentals_by_quarter.csv 1行=銘柄×四半期（直近8四半期まで）
│   ├── earnings_updates.csv       新しい本決算を検知した銘柄の記録
│   ├── company_profile.csv        会社URL・事業概要（英文）・国・従業員数
│   ├── shares_quote.csv           いまの株数・浮動株・空売り残高・空売り比率・内部者/機関保有比率・最終分割
│   ├── shareholders.json / .csv   機関投資家 上位10社
│   ├── earnings_calendar.csv      次回決算日・配当権利落ち日・配当支払日
│   └── failed.csv                 決算データが取れなかった銘柄
└── logs/
```

日付はすべて **米国東部時間の取引日** です。金額は「通貨」列の通貨（ほとんど USD。外国企業は TWD・EUR など）。

---

## 東証版との違い

- **時価総額** は米国の慣行どおり「自己株式を除く発行済株式数（全種類合計）× 終値」。
- **PER・PBR・PSR・配当利回り** は「時価総額 ÷ 純利益・自己資本・売上高・配当支払総額」で計算します。ADR（TSM など）や種類株（BRK.B など）でも単位がずれません。時価総額が Yahoo と30%以上違う銘柄は Yahoo の値を使います（`指標の出どころ` が「Yahoo時価総額」）。EPS・BPS は決算どおり（ADR は原株1株あたり・財務の通貨）。
- **財務が USD 以外の外国企業** は、時価総額を為替（Yahoo の為替レート）で財務の通貨に換算して計算します。
- **経常利益** は日本固有の区分なので持ちません（東証版と同じく税引前利益）。
- **四半期** は米国企業が四半期ごとに 10-Q を出すため、東証版より多く保存しています。
- 信用残・投資部門別は米国に同じ制度が無いため、代わりに **空売り残高**（FINRA、月2回）を取っています。

---

## 手動で実行するとき

```bash
cd ~/米国株分析
PY=~/株分析/.venv/bin/python      # 東証版の Python 環境を共用しています

$PY us_update_tickers.py                       # 銘柄一覧の更新
$PY us_fetch_stocks.py                         # 株価の日次更新（直近1か月を取り直して追記）
$PY us_fetch_stocks.py --init --skip-existing  # 株価CSVが無い銘柄だけ10年分
$PY us_fetch_stocks.py --init                  # 全銘柄10年分を取り直す（約10分）
$PY us_fetch_profile.py                        # 業種・会社概要・株数・空売り・大株主・決算予定（7日以上前の分だけ）
$PY us_fetch_fundamentals.py --due-only        # 新しい決算が出ているはずの銘柄だけ取り直す
$PY us_fetch_fundamentals.py --rebuild-only    # 通信せず最新の終値で指標を計算し直す
$PY us_fetch_fundamentals.py --refresh         # 全銘柄の決算を取り直す（約1時間）
```

## 自動更新

```bash
bash ~/米国株分析/install_schedule.sh
```

で、**火〜土の朝7:30**（米国市場の引け後）と Mac のログイン時に `run_daily.sh` が動きます。

| 曜日 | 動作 |
|---|---|
| 毎回 | 銘柄一覧 → 株価（不足分）→ 新規上場銘柄の10年分 → 終値で投資指標を再計算 |
| 水曜 | 上に加え、業種・株数・空売り・大株主・決算予定日を取り直し、新しい決算が出ているはずの銘柄の財務を取り直す |

株価の日次更新では、取り直した直近の値が保存済みと2%以上ずれた銘柄（分割・大口配当）だけ10年分を取り直すので、
系列が途切れません。

## 注意

- Yahoo Finance は非公式APIです。短時間に大量に取ると一時的に弾かれます（HTTP 429）。
  その場合は時間をおいて再実行してください。取得済みの分はキャッシュされているので続きから進みます。
- 事業概要は英文のままです。東証版のように日本語の要約を付ける場合は `company_profile.csv` の「事業概要」列に入れます（再取得しても消えません）。

---

## ボード（東証株分析と同じ画面一式）

`run_site.sh`（通信なし・約8分）が `data/charts/` に作ります。日次更新（`run_daily.sh`）の最後でも毎回作り直します。
入口は **`data/charts/index.html`**（トップ画面）。

| ボード | ファイル | 中身・東証版との違い |
|---|---|---|
| トップ画面 | index.html | 地合い（米国全市場・NYSE・NASDAQ・時価総額上位100/500）、セクター別騰落、各ボードへの入口、銘柄検索、監視銘柄 |
| 株式分析ダッシュボード | one/<ティッカー>.html | シグナル・チャート・ファンダ・空売り・株主構成（13F の機関上位10社）を1画面に |
| チャート一覧・個別チャート | charts.html, <ティッカー>.html | 東証版と同じ（価格はドル表示） |
| チャート形状検索 | patterns.html | 同じ |
| スクリーニング | fundamentals.html（かんたん表示 fundamentals_simple.html） | **金額は円換算**（1ドル＝最新レート）で東証版と同じ基準・スコア。株価・EPS・BPS はドル。規模は時価総額の区分（超大型2,000億ドル〜／大型100億〜／中型20億〜／小型）。信用残のランキングは無し |
| 売買シグナル | signals.html | 同じ |
| 業績ダッシュボード | gyoseki/<ティッカー>.html | 通期＋四半期（10-Q）。金額はドル（外国企業もドル換算）。会社予想は米国に無いので無し |
| ヒートマップ | heatmap.html | タブは 時価総額上位500（S&P500 の目安）・上位100・NYSE・NASDAQ・NYSE American・全市場 |
| 理論株価 | valuation.html | 7手法は同じ。無リスク金利は米10年国債、税率25%、永久成長率2%、小型株の上乗せはドル基準。財務がドル以外の外国企業・ADR は対象外 |
| 需給（空売り） | jukyu.html | 米国に信用残の制度が無いので、空売り残高（FINRA・月2回）・空売り日数・機関/内部者の保有比率で需給スコアを出す（`需給分析/us_jukyu.py`） |

東証版に固有のボード（日経225 入れ替え予想・寄り前ギャップ・業種モメンタム・日米リードラグ・ドル円・株価指数・セクターローテーション）は作っていません（ドル円・米国の指数・米国の業種は東証版のページにあります）。

### しくみ
- 生成スクリプト（make_*.py・compute_*.py・analyze_fundamentals.py・ヒートマップ/・理論株価/・screening_config/）は東証版の複製に米国株用の手直しを入れたものです。東証版を直しても自動では反映されません。
- `us_prepare_site.py` が、東証版のスクリプトが読む形のファイルを作ります：`tickers/tse_tickers.csv`・`sectors.csv`（市場・11セクターの日本語名・規模）、`fundamentals/site/`（金額を円換算したスクリーニング用）、`fundamentals/site_usd/`（外国企業もドルにそろえた銘柄ページ・理論株価用）。
- 株価CSVのファイル名は銘柄コード（BRK.B は `BRK.B.csv`）にそろえました（2026-11-13）。
- 監視銘柄・お気に入りはブラウザに保存されます。東証版と同じサイトに置いても混ざらないよう、保存名を分けています。

### 貸借対照表と事業概要（日本語）（2026-11-13 追加）
- **貸借対照表**：`us_fetch_balance.py` が Yahoo の年次（最大4期）を `fundamentals/balance_sheet.json` に保存（全銘柄で約30分。日次更新では決算を取り直した銘柄と30日以上前の銘柄だけ、最長20分）。株式分析ダッシュボードと業績ダッシュボードの「貸借対照表」グラフに出ます（外国企業はドル換算）。
- **事業概要（日本語）**：`us_biz_ja.py` が `company_profile.csv` の「事業概要」列に入れます。時価総額の大きい約500社は手書きの要約（`fundamentals/biz_ja_manual.tsv`、行を足せば反映）、それ以外は業種・国・従業員数から作る短い説明です。「事業概要」を自分で書き換えた銘柄は上書きしません。

---

## アナリスト予想（2026-11-14 追加）

Yahoo Finance（無料）が集計している証券会社アナリストの予想を、1銘柄1リクエストで取ります。

- **取得**：`us_fetch_analyst.py`（全銘柄で約30分。`run_daily.sh` が水曜に全銘柄を取り直し、他の日は新規銘柄だけ）
  - 目標株価（平均・中央値・高値・安値）、投資判断の人数分布（今月〜3か月前）、EPS・売上高の予想（今四半期・来四半期・今期・来期）、
    EPS 予想の推移（7〜90日前）と修正件数、過去4四半期の決算サプライズ、格上げ・格下げの履歴
  - `fundamentals/analyst.csv`（1行=1銘柄）、`fundamentals/analyst.json`（銘柄ページ用の詳細）、`fundamentals/raw_analyst/`（生データ）
  - `fundamentals/analyst_history/<日付>.csv.gz`：取得した日の控え。過去の予想は Yahoo に残らないので手元にためる（公開しない）
  - `--rebuild-only` は通信せず、最新の終値で上昇余地を計算し直す（`run_site.sh` が毎回実行）
- **ランキング**：`アナリスト予想/us_analyst_page.py` → `data/charts/analyst.html`（上昇余地・投資判断・EPS 予想の修正・成長率・決算サプライズ・格上げ。市場／規模／アナリスト人数で絞り込み、業種別、読み方）。トップ画面にカードあり
- **株式分析ダッシュボード**：`make_one_screen.py` がページ最下部に「アナリスト予想」のカードを出す。
  `ANALYST_ONLY = {"AAPL"}` のあいだは試作の1銘柄だけ。全銘柄に出すときは `None` にする
- 注意：カバーするアナリストがいない銘柄（小型株・SPAC）は空。EPS は Yahoo の表示通貨（ADR はドル）、売上高は決算の通貨（TSM は TWD）。
  上昇余地が200%を超える銘柄は目標株価が古いとみて「上昇余地が大きい」ランキングから外している
- 変更前のファイルは `*.pre_analyst`
- 2026-11-15：ランキングの独立ページをやめ、スクリーニング（fundamentals.html）の「アナリスト予想」タブに表だけを入れた（`make_fundamental_dashboard.py` が `アナリスト予想/*analyst_page.py` の `build()` を読む）。上部の絞り込み（市場・業種など）が効く。`fundamentals.html#analyst` で直接開ける。`analyst.html` は転送ページ

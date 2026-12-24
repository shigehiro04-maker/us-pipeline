#!/bin/bash
# 米国株の日次更新（launchd から火〜土の朝7:30＝米国市場の引け後、およびログイン時に呼ばれます）
#   0) 銘柄一覧の更新（NASDAQ Trader の公式一覧。新規上場・上場廃止を反映）
#   1) 株価CSVの取得（直近1か月を取り直して追記。分割・大口配当でずれた銘柄は10年分を取り直す）
#   1a) 新しく一覧に入った銘柄の過去10年分
#   2) 業種・会社概要・株数・空売り・大株主・決算予定日（水曜だけ取り直す。他の日は通信なし）
#   3) ファンダメンタル（水曜＝新しい決算が出ているはずの銘柄だけ取り直す。他の日は終値でCSVを作り直す）
#   3d) マーケット概況用の指数・金利・為替・商品
#   4) ボード一式（マーケット概況・チャート・スクリーニング・売買シグナル・ダッシュボード・ヒートマップ・理論株価・需給・トップ）→ run_site.sh
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR" || exit 1
# Python は東証版の環境を共用（yfinance・curl_cffi・pandas 入り）。独立させたいときは setup.sh を参照
PY="${US_PY:-$HOME/株分析/.venv/bin/python}"
[ -x "$DIR/.venv/bin/python" ] && PY="$DIR/.venv/bin/python"
mkdir -p logs
LOG="logs/run_daily.log"
note() { echo "[$(date '+%F %T')] $1" >> "$LOG"; }

LOCK="$DIR/logs/run_daily.lock"
[ -n "$(find "$LOCK" -maxdepth 0 -mmin +360 2>/dev/null)" ] && rmdir "$LOCK" 2>/dev/null
if ! mkdir "$LOCK" 2>/dev/null; then note "前回の処理が実行中のためスキップ"; exit 0; fi
trap 'rmdir "$LOCK" 2>/dev/null' EXIT

for i in $(seq 1 10); do
  /usr/bin/curl -s -m 10 -o /dev/null https://query1.finance.yahoo.com/ && break
  note "ネットワーク待機中 ($i/10)"; sleep 30
done
note "開始"

# 0) 銘柄一覧
"$PY" us_update_tickers.py >> logs/tickers.log 2>&1 || note "銘柄一覧の更新に失敗（保存済みの一覧で続行。logs/tickers.log）"

# 1) 株価
"$PY" us_fetch_stocks.py > /dev/null 2>&1 || note "株価の取得に失敗（logs/fetch_*.log）"

# 1a) 新規銘柄の過去分
if [ -s tickers/missing_prices.txt ]; then
  "$PY" us_fetch_stocks.py --init --skip-existing > /dev/null 2>&1 || note "新規銘柄の株価取得に失敗"
fi

# 1b) 株価の点検と修正（分割の調整漏れ・0以下の株価。結果は fundamentals/verify/price_fix.csv。2026-12-22）
"$PY" us_check_prices.py >> logs/price_check.log 2>&1 || note "株価の点検に失敗（logs/price_check.log）"

FLOG="logs/fundamentals_$(date +%F).log"
# 2) 業種・会社概要・株数・空売り・大株主・決算予定日
if [ "$(date +%u)" = "3" ] || [ "$1" = "--weekly" ]; then
  "$PY" us_fetch_profile.py --max-age-days 6 >> "$FLOG" 2>&1 || note "銘柄情報の取得に失敗（$FLOG）"
else
  "$PY" us_fetch_profile.py --max-age-days 9999 >> "$FLOG" 2>&1 || note "銘柄情報の取得に失敗（$FLOG）"   # 新規銘柄だけ取る
fi

# 3) ファンダメンタル
if [ "$(date +%u)" = "3" ] || [ "$1" = "--weekly" ]; then MODE="--due-only"; else MODE="--max-age-days 9999"; fi
"$PY" us_fetch_fundamentals.py $MODE >> "$FLOG" 2>&1 || note "ファンダメンタルの更新に失敗（$FLOG）"

# 3a) 貸借対照表（決算を取り直した銘柄と、30日以上前の銘柄だけ。最長20分）
"$PY" us_fetch_balance.py --minutes 20 >> "$FLOG" 2>&1 || note "貸借対照表の取得に失敗（$FLOG）"

# 3a') アナリスト予想（目標株価・投資判断・業績予想。水曜に全銘柄を取り直す・約30分。他の日は新規銘柄だけ）
if [ "$(date +%u)" = "3" ] || [ "$1" = "--weekly" ]; then
  "$PY" us_fetch_analyst.py --max-age-days 6 >> "$FLOG" 2>&1 || note "アナリスト予想の取得に失敗（$FLOG）"
else
  "$PY" us_fetch_analyst.py --max-age-days 9999 >> "$FLOG" 2>&1 || note "アナリスト予想の取得に失敗（$FLOG）"
fi

# 3a''') 決算カレンダーの元データ（決算日が近い銘柄の次回決算日・EPS 予想と実績を Yahoo から。sec_contact.txt があれば SEC の決算 8-K も。数分。2026-11-24）
"$PY" us_fetch_earnings.py >> "$FLOG" 2>&1 || note "決算カレンダーのデータ取得に失敗（$FLOG）"

# 3a'') 関連銘柄（Yahoo の「よく一緒に見られている銘柄」。水曜に全銘柄・約20分。他の日は新規銘柄だけ。2026-11-18）
if [ "$(date +%u)" = "3" ] || [ "$1" = "--weekly" ]; then CO_AGE=6; else CO_AGE=9999; fi
"$PY" "$HOME/株分析/fetch_related_yahoo.py" --market us --max-age-days $CO_AGE >> "$FLOG" 2>&1 || note "関連銘柄の取得に失敗（$FLOG）"

# 3b) 5分足（直近1か月を取り、手元と合わせて20営業日分を保存。チャートの5日・10日に使う。約10分）
"$PY" fetch_intraday.py >> logs/intraday.log 2>&1 || note "5分足の取得に失敗（logs/intraday.log）"

# 3c) 監視銘柄の初期設定の一覧表＝指数の採用銘柄（NYダウ・NASDAQ総合・NASDAQ100・S&P500・SOX。入れ替えを自動で反映。数秒）
"$PY" fetch_index_members.py >> logs/index_members.log 2>&1 || note "指数の採用銘柄の取得に失敗（logs/index_members.log）"

# 3d) マーケット概況に使う指数・金利・為替・商品（NYダウ・S&P500・NASDAQ・SOX・VIX・米10年金利・ドル円・原油・金など。十数秒）
"$PY" fetch_market.py >> logs/market.log 2>&1 || note "指数・金利・為替の取得に失敗（logs/market.log。概況は手元の日付までで作る）"
"$PY" fetch_otc_adr.py >> logs/otc_adr.log 2>&1 || note "日本企業の店頭ADRの取得に失敗（logs/otc_adr.log。ADRの東証比較は前回の株価で作る）"

# 3e) 主要指数ダッシュボード（米国の株価指数・VIX・金利・為替・商品・日経平均、騰落レシオ。約1分）→ data/charts/indices.html
bash "$DIR/主要指数/run_indices.sh" || note "主要指数ダッシュボードの更新に失敗（logs/indices_*.log）"

# 3f) 市場の心理（Fear & Greed 風）を最新の引けで作り直す。主要指数/data の S&P500・VIX を使うので 3e の後
#     ニュース・決算の文章はクラウドの us_sentiment.yml が別に作る（2026-12-21）
"$PY" sentiment/fetch_market_sentiment.py >> logs/sentiment_market.log 2>&1 || note "市場の心理の計算に失敗（logs/sentiment_market.log。前回の値で作る）"

# 3g) AI予想（機械学習・時系列AIで全銘柄と主要指数の翌営業日〜3か月先。SEC・FINRA の材料も更新。約15分。2026-12-22）
#     主要指数（3e）の後、ボード一式（スクリーニング・ダッシュボード）の前。詳細は logs/ai_yosou_daily.log。
bash "$HOME/株分析/AI予想/run_daily_ai.sh" us

# 3h) 決算を SEC の公式データで点検し、Yahoo にまだ無い期を補い、誤りを直す（3g が更新した sec.parquet を使う。約1分。2026-12-22）
"$PY" us_sec_fill.py --fetch >> "$FLOG" 2>&1 || note "SEC での決算の点検・補完に失敗（$FLOG）"
"$PY" us_capex_fix.py --fetch >> "$FLOG" 2>&1 || note "フリーCF の直しに失敗（$FLOG）"

# 4) ボード一式（通信なし・約8分）。出力は data/charts/
bash "$DIR/run_site.sh" || note "ボードの作成に失敗（logs/site_*.log）"

# 5) GitHub Pages（us-charts）へ公開。初回に deploy_github.sh を一度実行してあれば自動で走る
if [ -d "$DIR/data/charts/.git" ]; then
  bash "$DIR/deploy_github.sh" >> logs/deploy.log 2>&1 \
    || { sleep 60; bash "$DIR/deploy_github.sh" >> logs/deploy.log 2>&1; } \
    || note "GitHub Pages への公開に失敗（logs/deploy.log）"
fi

find logs -name '*.log' -mtime +30 ! -name run_daily.log ! -name tickers.log -delete 2>/dev/null
note "終了"

#!/bin/bash
# 米国株のボード一式（東証株分析と同じ構成）を作り直す。通信なし・約8分。run_daily.sh の最後に呼ばれる。
#   手動: bash ~/米国株分析/run_site.sh
#   出力は data/charts/（トップ画面 index.html から各ボードへ）
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR" || exit 1
PY="${US_PY:-$HOME/株分析/.venv/bin/python}"
[ -x "$DIR/.venv/bin/python" ] && PY="$DIR/.venv/bin/python"
[ -x "$PY" ] || PY="python3"
mkdir -p logs
LOG="logs/site_$(date +%F).log"
step() {   # step 名前 コマンド…   失敗しても次へ進む（失敗は run_daily.log に1行残す）
  local name="$1"; shift
  echo "===== $(date '+%T') $name" >> "$LOG"
  "$@" >> "$LOG" 2>&1 || echo "[$(date '+%F %T')] ボード作成: ${name}に失敗（$LOG）" >> logs/run_daily.log
}
step "決算の点検・補完（SEC、保存済みのデータ）" "$PY" us_sec_fill.py
step "事業概要（日本語）"      "$PY" us_biz_ja.py
step "銘柄・業種・換算データ"   "$PY" us_prepare_site.py
step "ベータ"                 "$PY" compute_beta.py
step "新高値"                 "$PY" compute_new_high.py
step "テクニカル"             "$PY" compute_technical.py
step "テクニカル追加分"        "$PY" compute_technical_extra.py
step "需給（空売り）"          "$PY" 需給分析/us_jukyu.py
step "アナリスト予想（上昇余地の再計算）" "$PY" us_fetch_analyst.py --rebuild-only
step "アナリスト予想ランキング"  "$PY" アナリスト予想/us_analyst_page.py
step "スコア（標準）"          "$PY" analyze_fundamentals.py --no-excel
step "スコア（金融を除く）"     "$PY" analyze_fundamentals.py --no-financial-safety --no-excel --out fundamentals/analysis_nofin
step "スクリーニング"          "$PY" make_fundamental_dashboard.py --src fundamentals/analysis_nofin/dashboard_data.json \
                                 --out data/charts/fundamentals.html --title "米国株スクリーニング" --badge "金融の安全性・収益性は評価しない"
step "スクリーニング（かんたん）" "$PY" make_fundamental_simple.py --src fundamentals/analysis_nofin/dashboard_data.json \
                                 --out data/charts/fundamentals_simple.html --full-url fundamentals.html
step "理論株価"               "$PY" 理論株価/valuation.py
step "理論株価（はっしゃん式）"  "$PY" 理論株価/hashang_metrics.py
step "理論株価（ページ）"       "$PY" 理論株価/report_valuation.py
step "チャート"               "$PY" make_all_charts.py
step "チャート形状検索"         "$PY" make_pattern_page.py
step "売買シグナル"            "$PY" make_signal_dashboard.py
step "業績ダッシュボード"        "$PY" make_company_dashboards.py
step "会社情報（従業員・同業他社）" "$PY" "$HOME/株分析/make_company_links.py" --market us
step "センチメント（ページ・銘柄ごとの要約）" "$PY" sentiment/make_sentiment.py   # データはクラウドの us_sentiment.yml（2026-12-21）
step "株式分析ダッシュボード"     "$PY" make_one_screen.py
step "ヒートマップ"            "$PY" ヒートマップ/make_heatmap.py
step "マーケット概況"         "$PY" make_market.py
step "ADR（前日比・東証比）"     "$PY" make_adr.py
step "S&P500 の利益（東証版の相場の四季で使用）" "$PY" us_sp500_eps.py
step "全銘柄データの点検"      "$PY" data_check.py
step "銘柄一覧"              "$PY" make_listing.py             # 各ページの一覧表を1つにまとめたページ（2026-12-23）
step "トップ画面"              "$PY" make_home.py
step "古い一覧ページの転送"     "$PY" make_listing.py --redirect  # チャート一覧・監視銘柄など6ページ → 銘柄一覧
echo "===== $(date '+%T') 完了" >> "$LOG"

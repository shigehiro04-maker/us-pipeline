#!/bin/bash
# ==============================================================================
# run_indices.sh — 米国株分析の主要指数ダッシュボード（data/charts/indices.html）を作る（2026-11-16）
# ==============================================================================
#   作り方は東証版と共通（~/株分析/株価指数/ の fetch_indices.py・make_dashboard.py を KB_IDX_MARKET=us で使う）。
#   米国の株価指数・VIX・米10年金利・ドル円・原油・金・ビットコイン・日経平均の日足（Yahoo など・無料）を
#   主要指数/data/ にためて、ページを作る。騰落レシオ（ダウ・S&P500・NASDAQ100）は fetch_us_breadth.py で更新。
#   run_daily.sh の 3e から毎回呼ぶ（約1分）。単体: bash ~/米国株分析/主要指数/run_indices.sh
#   ログ: ~/米国株分析/logs/indices_YYYYMM.log
# ==============================================================================
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"   # 米国株分析/主要指数
BASE="$(dirname "$HERE")"                               # 米国株分析
JP="$HOME/株分析/株価指数"
PY="${US_PY:-$HOME/株分析/.venv/bin/python}"
[ -x "$PY" ] || PY="$(command -v python3)"
mkdir -p "$BASE/logs" "$HERE/data"
LOG="$BASE/logs/indices_$(date +%Y%m).log"
echo "================ $(date '+%F %T') ================" >> "$LOG"
"$PY" -u "$JP/fetch_us_breadth.py" >> "$LOG" 2>&1 || echo "米国の騰落レシオの更新に失敗（前回分を使用）" >> "$LOG"
KB_IDX_MARKET=us "$PY" -u "$JP/fetch_indices.py" --outdir "$HERE/data" --html "$BASE/data/charts/indices.html" --home ./index.html >> "$LOG" 2>&1
rc=$?
echo "終了コード: $rc" >> "$LOG"
exit $rc

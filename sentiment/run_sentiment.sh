#!/bin/bash
# センチメントの取得と点数化（Mac で実行。launchd から呼ぶ）
#   bash run_sentiment.sh daily   … S&P500・NASDAQ100・NYダウ・SOX の採用銘柄＋daily_extra.txt（毎日 18:00。約1時間）
#   bash run_sentiment.sh all     … 全銘柄（日曜 10:00。ニュース約8時間＋決算の文章。初回は決算の文章も時間がかかる）
# どちらも最後に市場の心理・Reddit の話題度を取り直し、ページ用のデータを作る（make_sentiment.py）。
# 公開はクラウドの日次更新で行う（見た目の確認後に組み込む）。
set -uo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; ROOT="$(dirname "$HERE")"
PY="$HOME/株分析/.venv/bin/python"
export PYTHONUNBUFFERED=1 TRANSFORMERS_VERBOSITY=error HF_HUB_DISABLE_PROGRESS_BARS=1
MODE="${1:-daily}"
LOG="$ROOT/logs/sentiment_$(date +%Y%m%d)_$MODE.log"; mkdir -p "$ROOT/logs"
LOCK="$ROOT/logs/sentiment.lock"
note() { echo "[$(date '+%F %T')] $1" | tee -a "$LOG"; }
if ! mkdir "$LOCK" 2>/dev/null; then
  # 12時間より古いロックは前回の異常終了の残りとみなす
  if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +720 2>/dev/null)" ]; then rmdir "$LOCK"; mkdir "$LOCK"
  else note "別のセンチメント処理が実行中のため見送り（$MODE）"; exit 0; fi
fi
trap 'rmdir "$LOCK" 2>/dev/null' EXIT
caffeinate -i -w $$ &   # 実行中はスリープしない
cd "$HERE"
note "開始（$MODE）"
"$PY" fetch_news_sentiment.py --set "$MODE" >> "$LOG" 2>&1 && note "ニュース: 完了" || note "ニュース: 失敗"
"$PY" fetch_filing_sentiment.py --set "$MODE" >> "$LOG" 2>&1 && note "決算の文章: 完了" || note "決算の文章: 失敗"
"$PY" fetch_market_sentiment.py >> "$LOG" 2>&1 && note "市場の心理・Reddit: 完了" || note "市場の心理・Reddit: 失敗"
"$PY" make_sentiment.py >> "$LOG" 2>&1 && note "ページ用データ: 完了" || note "ページ用データ: 失敗"
note "終了（$MODE）"

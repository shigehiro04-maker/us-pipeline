#!/bin/bash
# センチメントの取得を launchd に登録する（2026-12-21、利用者の了承済み）
#   毎日 18:00 … run_sentiment.sh daily（日曜は全銘柄の回があるので、そちらが動いていれば見送り）
#   日曜 10:00 … run_sentiment.sh all
# Mac が眠っていた時刻の分は、起きたときに launchd が実行する。
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mk() {  # ラベル 引数 予定（plist の StartCalendarInterval の中身）
  local P="$HOME/Library/LaunchAgents/$1.plist"
  cat > "$P" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$1</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$DIR/run_sentiment.sh</string><string>$2</string></array>
  <key>StartCalendarInterval</key><array>$3</array>
  <key>StandardOutPath</key><string>$(dirname "$DIR")/logs/sentiment_launchd.out</string>
  <key>StandardErrorPath</key><string>$(dirname "$DIR")/logs/sentiment_launchd.err</string>
</dict></plist>
EOF
  launchctl unload "$P" 2>/dev/null; launchctl load "$P" && echo "登録しました: $1（$2）"
}
mk com.usstockfetch.sentiment.daily daily "<dict><key>Hour</key><integer>18</integer><key>Minute</key><integer>0</integer></dict>"
mk com.usstockfetch.sentiment.weekly all "<dict><key>Weekday</key><integer>0</integer><key>Hour</key><integer>10</integer><key>Minute</key><integer>0</integer></dict>"

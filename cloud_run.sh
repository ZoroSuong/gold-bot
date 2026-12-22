#!/usr/bin/env bash
# Checks the market once with both paper bots and writes STATUS.md.
PY="${PYTHON:-python3}"
failed=0

check() {
  for attempt in 1 2 3; do
    "$PY" "$1" paper --once && return
    sleep $((attempt * 10))
  done
  failed=1
}

check bot.py
check fast_bot.py

{
  echo "# Gold paper bots (fake money)"
  echo
  echo "Last checked $(date -u '+%Y-%m-%d %H:%M') UTC$([ "$failed" = 1 ] && echo ', WITH ERRORS')"
  echo
  echo '```'
  echo "FAST BOT (practice signal, not proven to make money)"
  "$PY" fast_bot.py status
  echo
  echo "SLOW BOT"
  "$PY" bot.py status
  echo '```'
} > STATUS.md
cat STATUS.md
"$PY" site_data.py $([ "$failed" = 1 ] && echo failed) || failed=1
exit "$failed"

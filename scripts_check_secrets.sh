#!/bin/sh
# Local guard: block a commit that contains an obvious credential literal.
# Usage: sh scripts_check_secrets.sh            (scans git history, all branches)
#        sh scripts_check_secrets.sh --staged   (scans staged changes only)
PATTERN='gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{20,}|BEGIN [A-Z ]*PRIVATE KEY'
if [ "$1" = "--staged" ]; then
  git diff --cached -U0 | grep -nE "^\+.*($PATTERN)" && { echo "BLOCKED: 暂存改动里疑似密钥，别提交"; exit 1; }
else
  git log --all -p | grep -nE "$PATTERN" && { echo "BLOCKED: 历史里发现疑似密钥"; exit 1; }
fi
echo "OK: 未发现疑似密钥"

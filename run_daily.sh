#!/usr/bin/env bash
# launchd 每日入口: 抓取 + 渲染 + 部署
#
# 每次跑会:
#   1. 进 ~/flight_monitor
#   2. .venv/bin/python run.py 抓默认日期 (覆盖 latest.json + history 追加 + 重新渲染 index.html)
#   3. ./deploy.sh 推到 Cloudflare Pages
#
# 日志: /Users/bytedance/flight_monitor/data/run_daily.log
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

# PATH 兜底,launchd 默认 PATH 很穷,有些命令找不到
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

LOG="$DIR/data/run_daily.log"
mkdir -p "$DIR/data"

{
  echo ""
  echo "========================================================"
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] daily run start"
  echo "========================================================"

  # 抓取 + 渲染 + 追加 history
  ./.venv/bin/python run.py

  # 部署
  ./deploy.sh

  echo "[$(date '+%Y-%m-%d %H:%M:%S')] daily run done"
} >> "$LOG" 2>&1

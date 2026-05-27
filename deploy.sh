#!/usr/bin/env bash
# 部署 index.html 到 GitHub Pages (gh-pages 分支)
#
# 第一次使用前需要做:
#   1. gh auth login        (一次性 GitHub OAuth)
#   2. gh repo create flight-monitor --public  (创建仓库, 必须 public 才能免费 Pages)
#   3. 在 ~/flight_monitor/ 跑 git init / 推一次 main
#   4. ./deploy.sh 会自动创建 gh-pages orphan 分支并推
#
# 之后每次部署只需运行本脚本 (或 launchd 自动跑)。
#
# 部署后, 公网 URL 形如: https://USERNAME.github.io/flight-monitor/
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
DEPLOY_BRANCH="gh-pages"
WORKTREE="$PROJECT_DIR/.gh-pages-worktree"

cd "$PROJECT_DIR"

# 确保在 git repo 里
if [ ! -d .git ]; then
  echo "❌ Not a git repo. 先跑 git init 并 push 一次 main。"
  exit 1
fi

# 第一次: 创建 orphan gh-pages 分支
if ! git ls-remote --heads origin "$DEPLOY_BRANCH" | grep -q "$DEPLOY_BRANCH"; then
  echo "[一次性] 创建 orphan $DEPLOY_BRANCH 分支..."
  git checkout --orphan "$DEPLOY_BRANCH"
  git rm -rf . 2>/dev/null || true
  echo "<!doctype html><meta http-equiv=refresh content=0;url=./index.html>" > index.html
  git add index.html
  git commit -m "init gh-pages"
  git push -u origin "$DEPLOY_BRANCH"
  git checkout main 2>/dev/null || git checkout master
fi

# 用 worktree 切到 gh-pages 干活,不污染当前分支
rm -rf "$WORKTREE"
git fetch origin "$DEPLOY_BRANCH"
git worktree add "$WORKTREE" "$DEPLOY_BRANCH"

# 同步要发布的文件 — 只 index.html + 一份 latest.json 备查
cp "$PROJECT_DIR/index.html" "$WORKTREE/index.html"
mkdir -p "$WORKTREE/data"
cp "$PROJECT_DIR/data/latest.json" "$WORKTREE/data/" 2>/dev/null || true

# 提交 + 推送
cd "$WORKTREE"
git add -A
if git diff --cached --quiet; then
  echo "(no changes to deploy)"
else
  git commit -m "Deploy $(date '+%Y-%m-%d %H:%M:%S')"
  git push origin "$DEPLOY_BRANCH"
fi

# 清理 worktree
cd "$PROJECT_DIR"
git worktree remove "$WORKTREE" --force

# 显示公网 URL
REMOTE_URL=$(git config --get remote.origin.url)
# 解析 owner/repo, 兼容 git@github.com:owner/repo.git 和 https://github.com/owner/repo.git
OWNER_REPO=$(echo "$REMOTE_URL" | sed -E 's#.*[:/]([^:/]+/[^/]+)\.git$#\1#')
OWNER=$(echo "$OWNER_REPO" | cut -d/ -f1)
REPO=$(echo "$OWNER_REPO" | cut -d/ -f2)
echo ""
echo "✅ Deployed. 公网 URL: https://${OWNER}.github.io/${REPO}/"
echo "   (首次推送后, GitHub Pages 通常需要 1-2 分钟生效)"

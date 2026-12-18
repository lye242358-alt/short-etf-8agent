#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"

REPO_NAME="${1:-short-etf-8agent}"

echo "==> 当前 GitHub CLI 登录状态："
gh auth status

LOGIN="$(gh api user --jq '.login')"
LOGIN_LOWER="$(echo "$LOGIN" | tr '[:upper:]' '[:lower:]')"
echo "==> 即将发布至 GitHub 账号: $LOGIN / 仓库名: $REPO_NAME"

# 自动将 README.md 与 docs/app.js 中的示例账号更新为当前真实 GitHub 账号
python3 - <<PY
from pathlib import Path
login = "${LOGIN}"
login_lower = "${LOGIN_LOWER}"
repo = "${REPO_NAME}"

for rel in ("README.md", "docs/app.js", "docs/index.html"):
    p = Path(rel)
    if p.is_file():
        txt = p.read_text(encoding="utf-8")
        txt = txt.replace("https://yangchi-spike7.github.io/short-etf-8agent/", f"https://{login_lower}.github.io/{repo}/")
        txt = txt.replace("https://github.com/Yangchi-spike7/short-etf-8agent", f"https://github.com/{login}/{repo}")
        txt = txt.replace("https://github.com/Yangchi-spike7", f"https://github.com/{login}/{repo}")
        p.write_text(txt, encoding="utf-8")
PY

if ! git diff --quiet; then
  git add README.md docs/app.js docs/index.html
  git commit -m "chore: bind GitHub Pages & repository URLs to ${LOGIN}/${REPO_NAME}"
fi

if gh repo view "${LOGIN}/${REPO_NAME}" >/dev/null 2>&1; then
  echo "==> 远端仓库 ${LOGIN}/${REPO_NAME} 已存在，直接推送更新..."
  git remote remove origin >/dev/null 2>&1 || true
  git remote add origin "https://github.com/${LOGIN}/${REPO_NAME}.git"
  git push -u origin main
else
  echo "==> 正在创建公开仓库 ${LOGIN}/${REPO_NAME} 并推送代码..."
  gh repo create "${REPO_NAME}" --public --source=. --remote=origin --push \
    --description "A股短线(20日)行业ETF量化漏斗(v4.4 夏普1.05) × 前三大重仓穿透 × 八角色智能体SHA256取证决策终端"
fi

echo "==> 正在开启 GitHub Pages (GitHub Actions workflow 模式)..."
gh api -X POST "repos/${LOGIN}/${REPO_NAME}/pages" -f build_type="workflow" >/dev/null 2>&1 \
  || gh api -X PUT "repos/${LOGIN}/${REPO_NAME}/pages" -f build_type="workflow" >/dev/null 2>&1 \
  || true

# 触发一次 Pages 部署工作流确保首次开启后立即上线
gh workflow run daily-update-and-pages.yml --repo "${LOGIN}/${REPO_NAME}" >/dev/null 2>&1 || true

echo ""
echo "✅ 发布完成！"
echo "🔗 GitHub 仓库链接 : https://github.com/${LOGIN}/${REPO_NAME}"
echo "🌐 在线看板网址    : https://${LOGIN_LOWER}.github.io/${REPO_NAME}/  (约 30~60 秒 Actions 部署完成后生效)"

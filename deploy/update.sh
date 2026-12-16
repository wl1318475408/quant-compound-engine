#!/usr/bin/env bash
# 更新到最新代码并重启（root 运行，不影响 data/ 里的持仓与推送配置）
# 用法：bash deploy/update.sh
# 可选环境变量：APP_DIR / SERVICE / BRANCH / TRIES
set -uo pipefail

APP_DIR="${APP_DIR:-/opt/quant-engine}"
SERVICE="${SERVICE:-quant-engine}"
BRANCH="${BRANCH:-master}"
TRIES="${TRIES:-3}"

[ "$(id -u)" = "0" ] || { echo "请用 root 运行：sudo bash $0"; exit 1; }
[ -d "$APP_DIR/.git" ] || { echo "未找到 $APP_DIR，请先运行 install.sh"; exit 1; }

git config --global --add safe.directory "$APP_DIR" 2>/dev/null || true
git -C "$APP_DIR" config http.version HTTP/1.1 2>/dev/null || true

# 服务器到 GitHub 偶发 TLS 中断，失败后自动退避重试
echo "拉取最新代码（最多 $TRIES 次）……"
ok=0
for i in $(seq 1 "$TRIES"); do
  if git -C "$APP_DIR" fetch --depth 1 origin "$BRANCH"; then
    ok=1
    break
  fi
  echo "  第 $i 次失败，$((i * 3)) 秒后重试……"
  sleep $((i * 3))
done

if [ "$ok" != "1" ]; then
  echo
  echo "拉取失败：服务器到 GitHub 网络不稳定（常见 GnuTLS/curl 超时）。"
  echo "改用从本机上传，在你的 Windows PowerShell 里执行："
  echo "  cd <本地项目目录>"
  echo "  .\\deploy\\deploy.ps1"
  exit 1
fi

git -C "$APP_DIR" reset --hard "origin/$BRANCH"
chown -R quant:quant "$APP_DIR"

echo "重启服务……"
systemctl restart "$SERVICE"
sleep 2
systemctl is-active --quiet "$SERVICE" && echo "服务运行中" || {
  journalctl -u "$SERVICE" -n 30 --no-pager
  exit 1
}

echo "当前版本：$(git -C "$APP_DIR" log -1 --format='%h %s')"

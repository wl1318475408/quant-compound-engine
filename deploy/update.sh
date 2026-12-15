#!/usr/bin/env bash
# 更新到最新代码并重启（root 运行，不影响 data/ 里的持仓与推送配置）
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/quant-engine}"
SERVICE="quant-engine"

[ "$(id -u)" = "0" ] || { echo "请用 root 运行：sudo bash $0"; exit 1; }
[ -d "$APP_DIR/.git" ] || { echo "未找到 $APP_DIR，请先运行 install.sh"; exit 1; }

echo "拉取最新代码……"
git -C "$APP_DIR" fetch --depth 1 origin master
git -C "$APP_DIR" reset --hard origin/master
chown -R quant:quant "$APP_DIR"

echo "重启服务……"
systemctl restart "$SERVICE"
sleep 2
systemctl is-active --quiet "$SERVICE" && echo "服务运行中" || {
  journalctl -u "$SERVICE" -n 30 --no-pager
  exit 1
}

echo "当前版本：$(git -C "$APP_DIR" log -1 --format='%h %s')"

#!/usr/bin/env bash
# 一键部署（Ubuntu / Debian，root 运行）
#   bash /opt/quant-engine/deploy/install.sh
# 可重复执行：已存在的代码会更新、已存在的配置不会覆盖
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/quant-engine}"
REPO="${REPO:-https://github.com/wl1318475408/quant-compound-engine.git}"
SERVICE="quant-engine"
ENV_FILE="/etc/quant-engine.env"
LOG_FILE="/var/log/quant-engine.log"

log()  { printf '\033[32m[OK]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[!]\033[0m %s\n'  "$*"; }
die()  { printf '\033[31m[X]\033[0m %s\n'  "$*"; exit 1; }

[ "$(id -u)" = "0" ] || die "请用 root 运行：sudo bash $0"

log "安装依赖（python3 / git / curl）"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y -qq >/dev/null 2>&1 || warn "apt update 有告警，继续"
apt-get install -y -qq python3 git curl ca-certificates >/dev/null 2>&1 || die "依赖安装失败"

command -v python3 >/dev/null || die "未装上 python3"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' \
  || die "Python 版本过低（$(python3 -V 2>&1)），需要 3.9+，请换 Ubuntu 22.04 镜像"
log "Python $(python3 -V 2>&1 | awk '{print $2}')"

log "设置时区 Asia/Shanghai（盯盘时段判断依赖它）"
timedatectl set-timezone Asia/Shanghai 2>/dev/null \
  || warn "时区设置失败，请手动执行：timedatectl set-timezone Asia/Shanghai"

log "准备运行用户 quant（不用 root 跑服务）"
id -u quant >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin quant

if [ -d "$APP_DIR/.git" ]; then
  log "更新已有代码"
  git -C "$APP_DIR" fetch --depth 1 origin master >/dev/null 2>&1 || die "拉取代码失败，检查服务器能否访问 GitHub"
  git -C "$APP_DIR" reset --hard origin/master >/dev/null
else
  log "拉取代码到 $APP_DIR"
  mkdir -p "$(dirname "$APP_DIR")"
  git clone --depth 1 "$REPO" "$APP_DIR" >/dev/null 2>&1 || die "git clone 失败，检查网络或仓库地址"
fi

# root 操作 quant 属主的仓库会被 git 拒绝（dubious ownership）
git config --global --add safe.directory "$APP_DIR" 2>/dev/null || true
git -C "$APP_DIR" config http.version HTTP/1.1 2>/dev/null || true

mkdir -p "$APP_DIR/data"
touch "$LOG_FILE"

if [ ! -f "$ENV_FILE" ]; then
  log "生成配置 $ENV_FILE"
  CODE=$(python3 -c 'import random;print("%06d"%random.randint(0,999999))')
  sed "s/^SMS_FIXED_CODE=.*/SMS_FIXED_CODE=$CODE/" "$APP_DIR/deploy/env.example" > "$ENV_FILE"

  PHONE=""
  if [ -t 0 ]; then
    read -r -p "请输入你的手机号（登录白名单，直接回车可跳过）：" PHONE || true
  fi
  if [ -n "${PHONE:-}" ]; then
    sed -i "s/^ALLOWED_PHONES=.*/ALLOWED_PHONES=$PHONE/" "$ENV_FILE"
    sed -i "s/^ADMIN_PHONES=.*/ADMIN_PHONES=$PHONE/" "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    mkdir -p "$APP_DIR/data"
    DATA_DIR="$APP_DIR/data" python3 "$APP_DIR/tools/manage_access.py" --init "$PHONE" --note "所有者" >/dev/null 2>&1 \
      && log "已初始化访问白名单（所有者 $PHONE）"
  else
    sed -i "s/^ALLOWED_PHONES=.*/ALLOWED_PHONES=/" "$ENV_FILE"
    warn "未设置手机号白名单：任何人拿到固定码都能登录，请尽快编辑 $ENV_FILE"
  fi
  chmod 600 "$ENV_FILE"
  FIXED_CODE="$CODE"
else
  log "沿用已有配置 $ENV_FILE"
  FIXED_CODE=$(grep -E '^SMS_FIXED_CODE=' "$ENV_FILE" | cut -d= -f2- || true)
fi

chown -R quant:quant "$APP_DIR"
chown quant:quant "$LOG_FILE"

log "注册 systemd 服务（开机自启 + 崩溃自动重启）"
install -m 644 "$APP_DIR/deploy/quant-engine.service" "/etc/systemd/system/$SERVICE.service"
install -m 644 "$APP_DIR/deploy/quant-scan.service" "/etc/systemd/system/quant-scan.service"
install -m 644 "$APP_DIR/deploy/quant-scan.timer" "/etc/systemd/system/quant-scan.timer"
systemctl daemon-reload
systemctl enable "$SERVICE" >/dev/null 2>&1 || true
systemctl restart "$SERVICE"
systemctl enable --now quant-scan.timer >/dev/null 2>&1 \
  && log "已启用收盘扫描定时器（交易日 15:40 扫全市场）" \
  || warn "定时器启用失败，可手动：systemctl enable --now quant-scan.timer"
sleep 2

systemctl is-active --quiet "$SERVICE" || {
  journalctl -u "$SERVICE" -n 30 --no-pager || true
  die "服务启动失败，见上方日志"
}
log "服务已运行"

PORT=$(grep -E '^PORT=' "$ENV_FILE" | cut -d= -f2- || true); PORT=${PORT:-3000}
HEALTH=$(curl -fsS --max-time 5 "http://127.0.0.1:$PORT/api/health" || true)
[ -n "$HEALTH" ] || die "健康检查失败，执行：journalctl -u $SERVICE -n 50"
log "健康检查通过：$HEALTH"

if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
  ufw allow "$PORT"/tcp >/dev/null 2>&1 && log "已放行 ufw $PORT/tcp" || warn "ufw 放行失败，请手动 ufw allow $PORT/tcp"
fi

IP=$(curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null || true)
[ -n "$IP" ] || IP=$(hostname -I 2>/dev/null | awk '{print $1}')

cat <<EOF

==============================================================
 部署完成
==============================================================
  访问地址  : http://${IP:-服务器公网IP}:$PORT
  登录手机号: 白名单里的号（没填则任意 11 位手机号都能进）
  固定验证码: ${FIXED_CODE:-见 $ENV_FILE}
  配置文件  : $ENV_FILE
  数据目录  : $APP_DIR/data
  日志      : $LOG_FILE
--------------------------------------------------------------
  常用命令:
    systemctl status $SERVICE
    systemctl restart $SERVICE
    journalctl -u $SERVICE -n 50
    bash $APP_DIR/deploy/update.sh      # 更新到最新代码
==============================================================
 最后一步：云厂商控制台 → 防火墙 → 放行 TCP $PORT
==============================================================
EOF

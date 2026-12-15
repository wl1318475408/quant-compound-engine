# 云端部署指南（VPS）

从买服务器到手机能访问，全部步骤。**照着做即可，不需要懂 Linux。**

预计耗时：购买 10 分钟 + 部署 5 分钟。

---

## 一、买服务器（按步骤点即可）

### 1. 选哪家

- 阿里云「轻量应用服务器」：<https://www.aliyun.com/product/swas>
- 腾讯云「轻量应用服务器」：<https://cloud.tencent.com/product/lighthouse>

两家都可以，选熟悉的即可。**不要买 ECS / CVM 这类云服务器**（配置项太多、更贵），轻量应用服务器足够。

### 2. 怎么选配置

| 项目 | 选这个 | 原因 |
|---|---|---|
| 地域 | 离你近的（杭州 / 上海 / 北京 / 广州） | 延迟低；纯 IP 访问不需要备案 |
| 镜像 | **Ubuntu 22.04 LTS** | 自带 Python 3.10，本项目直接能跑 |
| 套餐 | **2 核 2G**、40~60GB SSD、3Mbps 以上 | 1 核 1G 也能跑，2G 更稳（避免盯盘线程被 OOM 杀掉） |
| 时长 | 先买 1 个月或 1 年 | 试通再续费 |

价格以购买页为准（新用户首年通常有较大优惠，续费价更高）。**不要把这句当成报价承诺**，下单前自己核对页面。

### 3. 下单时要做的三件事

1. **设置 root 密码**（或勾选自动生成，记下来）；
2. 确认镜像为 `Ubuntu 22.04`；
3. 付款后进入控制台 → 实例详情，记下 **公网 IP**（形如 `47.96.xxx.xxx`）。

### 4. 放行端口（必做，否则外面打不开）

控制台 → 该实例 → **防火墙 / 安全组** → 添加规则：

| 端口 | 协议 | 说明 |
|---|---|---|
| 3000 | TCP | 平台端口（先用 IP 直连） |
| 80、443 | TCP | 以后挂域名 / HTTPS 时用，可先不加 |

> 服务器内部的 ufw 若开着也要放行：`ufw allow 3000/tcp`（install.sh 会自动处理）。

---

## 二、连上服务器

Windows 上按 `Win + R` → `cmd` → 回车，输入：

```bat
ssh root@你的公网IP
```

第一次会问 `Are you sure you want to continue connecting?` → 输入 `yes` 回车 → 再输入你设置的 root 密码（**输入时屏幕不显示是正常的**）。

看到 `root@xxxx:~#` 就成功了。

---

## 三、一键部署（复制粘贴三行）

```bash
apt update -y && apt install -y git curl
git clone https://github.com/wl1318475408/quant-compound-engine.git /opt/quant-engine
bash /opt/quant-engine/deploy/install.sh
```

脚本会依次完成：

1. 安装 Python 3 / git；
2. 把**服务器时区设为 Asia/Shanghai**（这一步很关键，否则盯盘时段判断会错）；
3. 创建系统用户 `quant`，专用账户运行，不用 root；
4. 生成 `/etc/quant-engine.env` 配置，并**随机生成一个 6 位固定验证码**打印在屏幕上；
5. 注册 systemd 服务，开机自启、崩溃自动重启；
6. 启动并做健康检查。

看到 `部署完成` 和健康检查返回 `{"ok": true...}` 就好了。

访问：`http://你的公网IP:3000`

登录：手机号填**你自己想要的号**（首次会写入），验证码填脚本打印的那个 6 位固定码。

---

## 四、登录与安全（务必看完）

云端和本机不同，公网谁都能访问。`install.sh` 默认已开启两道保护：

| 开关 | 作用 |
|---|---|
| `SMS_FIXED_CODE` | 验证码固定为你设的 6 位，**且不再回显到页面上**；别人看不到码就登不进 |
| `ALLOWED_PHONES` | 手机号白名单，只允许你填的号登录，其余直接拒绝 |

编辑配置：

```bash
nano /etc/quant-engine.env
```

```ini
PORT=3000
HOST=0.0.0.0
DEV_MODE=1
SMS_FIXED_CODE=你想要的6位数字
ALLOWED_PHONES=你的手机号
```

改完重启：

```bash
systemctl restart quant-engine
```

> `DEV_MODE=1` 是必须的：你没有接短信服务商，`DEV_MODE=0` 会导致登录直接报错。
> 固定码 + 白名单已经能挡住陌生人，但**不要把固定码发给别人**。

### 想更安全：挂域名 + HTTPS

有域名的话（国内服务器绑域名需要备案，纯 IP 不需要）：

```bash
apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | tee /etc/apt/sources.list.d/caddy-stable.list
apt update && apt install -y caddy
nano /etc/caddy/Caddyfile     # 内容见 deploy/Caddyfile 模板
systemctl reload caddy
```

Caddy 会自动申请并续期 HTTPS 证书，之后用 `https://你的域名` 访问。

---

## 五、配微信推送

两种方式，任选：

**方式 A：网页里配（推荐）**

登录 → 「短线持仓监控」→「推送设置」→ 粘贴 Server酱 SendKey 或 PushPlus token → 保存 → 测试推送。

**方式 B：命令行**

```bash
cd /opt/quant-engine
python3 tools/setup_notify.py --status
python3 tools/setup_notify.py --phone 你的手机号 --serverchan SCT你的key --test
```

---

## 六、日常维护

```bash
systemctl status quant-engine        # 看运行状态
systemctl restart quant-engine       # 重启
journalctl -u quant-engine -n 50     # 看最近日志（或 tail -f /var/log/quant-engine.log）
bash /opt/quant-engine/deploy/update.sh   # 拉最新代码并重启
```

**数据在哪**：`/opt/quant-engine/data/`
- `watch.json`：你的持仓登记与提醒记录
- `notify.json`：微信推送密钥
- `users.json` / `sessions.json`：登录账号与会话

备份（在你自己电脑上执行）：

```bat
scp -r root@你的公网IP:/opt/quant-engine/data ./quant-data-backup
```

**卸载**：

```bash
systemctl disable --now quant-engine
rm -rf /opt/quant-engine /etc/quant-engine.env /etc/systemd/system/quant-engine.service
userdel quant
```

---

## 七、排错

| 现象 | 处理 |
|---|---|
| 浏览器打不开 `IP:3000` | 控制台防火墙没放行 3000；或服务没起（`systemctl status quant-engine`） |
| 页面能开但登录报"该手机号未授权" | `/etc/quant-engine.env` 里的 `ALLOWED_PHONES` 没包含你输入的号 |
| 登录时说验证码不对 | 固定码以配置文件为准；点一次「获取验证码」后再填，有效期 300 秒 |
| 盯盘不刷新 / 时间不对 | 时区没设对：`timedatectl set-timezone Asia/Shanghai` 后重启服务 |
| 微信收不到 | 网页点「测试推送」看报错；Server酱免费版有日限额 |
| 服务器重启后要手动开 | 正常不会，`systemctl is-enabled quant-engine` 应为 `enabled` |
| 内存吃紧 / 服务被杀 | 升到 2G 内存，或在同一台机器上加 swap：`fallocate -l 2G /swap && chmod 600 /swap && mkswap /swap && swapon /swap` |

---

## 八、和本机版的区别

| 项 | 本机（start.bat） | 云端（VPS） |
|---|---|---|
| 访问方式 | 只有本机能看 | 任何设备通过公网 IP / 域名访问 |
| 盯盘是否持续 | 电脑关机就停 | 7×24 持续（systemd 守护） |
| 登录安全 | 开发模式验证码回显 | 固定码 + 手机号白名单 |
| 数据 | `D:\...\data` | `/opt/quant-engine/data` |
| 费用 | 0 | 服务器租金 |

**唯一不能变的两件事**：行情仍是腾讯 Level-1 延时数据；买卖仍需你在券商 App 手动操作。

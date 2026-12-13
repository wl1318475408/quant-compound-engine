# -*- coding: utf-8 -*-
"""实盘交易网关：QMT(xtquant) / 通用 HTTP 网关 + 强制风控闸门

═══════════════════════════════════════════════════════════════════════
 读之前先明确一件事：
 实盘下单不是"写段代码就能通"的事。A 股个人要下真实委托，必须同时具备：
   ① 券商账户已开通「程序化交易 / 量化交易」权限（多数券商需临柜或线上单独申请，
      部分券商有资金门槛，且需签署程序化交易风险揭示书、完成交易所报备）；
   ② 券商指定的客户端在本机运行并已登录（QMT 需保持 mini 客户端在线）；
   ③ 券商给你的资金账号 + 该账号的量化权限；
   ④ 本机安装对应的 SDK（QMT 为 xtquant）。
 以上四项缺一，任何代码都连不上。本模块的作用是：这四项齐备后，
 把委托真正发到券商柜台，并在发送前强制执行风控闸门。
 本项目默认 LIVE_TRADING=0，实盘通道处于物理关闭状态。
═══════════════════════════════════════════════════════════════════════

安全设计（为什么默认关闭、为什么不能静默降级）：
  - 只有 LIVE_TRADING=1 且 BROKER=qmt|http 时才允许实盘；
  - 连接必须显式调用 connect()，且由用户在页面上完成人脸/短信二次确认；
  - 实盘模式下若连接失败，**直接报错，绝不自动回落到模拟撮合**——
    静默降级会让你以为成交了其实没有，这是实盘系统最危险的事故；
  - 每笔委托都过 RiskGuard：金额上限、单日买入上限、笔数上限、标的白名单、
    价格偏离、交易时段、单票集中度、防重复点击。
"""
import hashlib
import hmac
import json
import os
import threading
import time
import urllib.request
import uuid

# ---------------------------------------------------------------- 异常


class BrokerError(Exception):
    """券商网关返回的业务错误（可直接展示给用户）"""


class BrokerNotConnected(BrokerError):
    pass


class RiskRejected(BrokerError):
    pass


# ---------------------------------------------------------------- 风控
class RiskGuard:
    """实盘风控闸门。所有阈值可被环境变量覆盖，但**不允许关闭**。"""

    def __init__(self):
        self.max_order_amount = float(os.getenv("MAX_ORDER_AMOUNT", "20000"))
        self.max_daily_buy = float(os.getenv("MAX_DAILY_BUY", "50000"))
        self.max_daily_orders = int(os.getenv("MAX_DAILY_ORDERS", "20"))
        self.max_price_deviation = float(os.getenv("MAX_PRICE_DEVIATION", "0.03"))
        self.max_position_ratio = float(os.getenv("MAX_POSITION_RATIO", "0.35"))
        self.whitelist = [c.strip().upper() for c in os.getenv("TRADE_WHITELIST", "").split(",") if c.strip()]
        self._day = ""
        self._count = 0
        self._buy_amount = 0.0
        self._last = {}
        self._lock = threading.Lock()

    def _roll(self):
        today = time.strftime("%Y-%m-%d")
        if self._day != today:
            self._day, self._count, self._buy_amount = today, 0, 0.0

    def limits(self):
        return {
            "单笔金额上限": self.max_order_amount,
            "单日买入上限": self.max_daily_buy,
            "单日委托笔数上限": self.max_daily_orders,
            "价格偏离上限": self.max_price_deviation,
            "单票集中度上限": self.max_position_ratio,
            "标的白名单": self.whitelist or "未设置（不限）",
        }

    def check(self, code, side, shares, price, quote, total_asset, position_value):
        with self._lock:
            self._roll()
            now = time.localtime()
            hm = now.tm_hour * 100 + now.tm_min
            if now.tm_wday >= 5:
                raise RiskRejected("当前为周末，非交易时段")
            if not ((930 <= hm <= 1130) or (1300 <= hm <= 1500)):
                raise RiskRejected("当前非交易时段（9:30-11:30 / 13:00-15:00）")
            if self.whitelist and code.upper() not in self.whitelist:
                raise RiskRejected("标的 %s 不在 TRADE_WHITELIST 白名单内" % code)
            amount = shares * price
            if amount > self.max_order_amount:
                raise RiskRejected("单笔金额 %.0f 元超过上限 %.0f 元" % (amount, self.max_order_amount))
            if side == "sell" and shares % 100 != 0:
                raise RiskRejected("卖出必须为 100 股整数倍")
            if side == "buy" and shares % 100 != 0:
                raise RiskRejected("买入必须为 100 股整数倍")
            if side == "sell" and position_value <= 0:
                raise RiskRejected("无可卖持仓")
            if quote:
                last = quote.get("price") or 0
                if last and abs(price / last - 1) > self.max_price_deviation:
                    raise RiskRejected("委托价 %.3f 偏离最新价 %.3f 超过 %.0f%%" %
                                       (price, last, self.max_price_deviation * 100))
                if side == "buy" and quote.get("limit_up") and price > quote["limit_up"] + 1e-6:
                    raise RiskRejected("委托价高于涨停价 %.2f" % quote["limit_up"])
                if side == "sell" and quote.get("limit_down") and price < quote["limit_down"] - 1e-6:
                    raise RiskRejected("委托价低于跌停价 %.2f" % quote["limit_down"])
            if side == "buy" and total_asset > 0:
                if (position_value + amount) / total_asset > self.max_position_ratio:
                    raise RiskRejected("单票集中度将超过 %.0f%%（风控上限）" % (self.max_position_ratio * 100))
                if self._buy_amount + amount > self.max_daily_buy:
                    raise RiskRejected("单日买入累计 %.0f 元将超过上限 %.0f 元" %
                                       (self._buy_amount + amount, self.max_daily_buy))
            if self._count + 1 > self.max_daily_orders:
                raise RiskRejected("单日委托笔数已达上限 %d 笔" % self.max_daily_orders)
            key = code + side
            if time.time() - self._last.get(key, 0) < 3:
                raise RiskRejected("3 秒内重复提交同一标的，已拦截（防误触）")

    def commit(self, code, side, amount):
        with self._lock:
            self._roll()
            self._count += 1
            if side == "buy":
                self._buy_amount += amount
            self._last[code + side] = time.time()


# ---------------------------------------------------------------- 基类
class LiveBroker:
    name = "base"

    def connect(self):
        raise NotImplementedError

    def connected(self):
        raise NotImplementedError

    def asset(self):
        raise NotImplementedError

    def positions(self):
        raise NotImplementedError

    def orders(self):
        raise NotImplementedError

    def place_order(self, code, side, shares, price):
        raise NotImplementedError

    def cancel(self, order_id):
        raise NotImplementedError

    def close(self):
        pass


# ---------------------------------------------------------------- QMT
class QmtBroker(LiveBroker):
    """迅投 QMT（国金 / 国盛 / 华泰 / 中泰 / 中信建投 等券商版）实盘接入

    前置条件（缺一不可）：
      1. pip install xtquant
      2. 券商版 QMT 已安装并**保持 mini 客户端登录在线**
      3. .env 中配置 QMT_PATH（mini 客户端的 userdata_mini 目录）与 QMT_ACCOUNT_ID
      4. 券商已为该资金账号开通程序化交易权限
    """

    name = "qmt"

    def __init__(self):
        self.path = os.getenv("QMT_PATH", "").strip()
        self.account_id = os.getenv("QMT_ACCOUNT_ID", "").strip()
        self.price_type = os.getenv("QMT_PRICE_TYPE", "fix").lower()   # fix / latest
        self._trader = None
        self._acc = None
        self._callback_events = []
        self._lock = threading.Lock()

    # ---------- 环境自检 ----------
    def selfcheck(self):
        checks = []

        def add(name, ok, detail):
            checks.append({"item": name, "ok": bool(ok), "detail": detail})

        try:
            import xtquant  # noqa: F401
            add("xtquant SDK", True, "已安装")
        except ImportError:
            add("xtquant SDK", False, "未安装，执行 pip install xtquant")
        add("QMT_PATH", bool(self.path) and os.path.isdir(self.path),
            self.path or "未配置（指向 mini 客户端 userdata_mini 目录）")
        add("资金账号", bool(self.account_id), self.account_id or "未配置 QMT_ACCOUNT_ID")
        add("Python 版本", os.sys.version_info >= (3, 8),
            "%d.%d（需 3.9+；xtquant 250807 已在 3.12 实测可导入）"
            % (os.sys.version_info[0], os.sys.version_info[1]))
        add("实盘开关", os.getenv("LIVE_TRADING") == "1",
            "LIVE_TRADING=%s" % os.getenv("LIVE_TRADING", "0"))
        return checks

    def connect(self):
        if os.getenv("LIVE_TRADING") != "1":
            raise BrokerNotConnected("实盘开关未开启（需要 LIVE_TRADING=1）")
        try:
            from xtquant.xttrader import XtQuantTrader, XtQuantTraderCallback
            from xtquant.xttype import StockAccount
        except ImportError:
            raise BrokerNotConnected("未安装 xtquant，请先执行：pip install xtquant")
        if not self.path or not os.path.isdir(self.path):
            raise BrokerNotConnected("QMT_PATH 无效：%s（应指向 mini 客户端 userdata_mini）" % self.path)
        if not self.account_id:
            raise BrokerNotConnected("未配置 QMT_ACCOUNT_ID（券商资金账号）")

        outer = self

        class _Cb(XtQuantTraderCallback):
            def on_stock_order(self, order):
                outer._callback_events.append({"type": "order", "order_id": getattr(order, "order_id", None),
                                               "code": getattr(order, "stock_code", ""),
                                               "status": getattr(order, "order_status", None),
                                               "ts": time.time()})

            def on_stock_trade(self, trade):
                outer._callback_events.append({"type": "trade", "code": getattr(trade, "stock_code", ""),
                                               "volume": getattr(trade, "traded_volume", 0),
                                               "price": getattr(trade, "traded_price", 0),
                                               "ts": time.time()})

            def on_order_error(self, err):
                outer._callback_events.append({"type": "error", "id": getattr(err, "order_id", None),
                                               "msg": getattr(err, "error_msg", ""), "ts": time.time()})

            def on_disconnected(self):
                outer._callback_events.append({"type": "disconnected", "ts": time.time()})
                outer._trader = None

        trader = XtQuantTrader(self.path, int(time.time()) % 100000000)
        trader.register_callback(_Cb())
        trader.start()
        rc = trader.connect()
        if rc != 0:
            raise BrokerNotConnected("QMT 连接失败（code=%s）：请确认 mini 客户端已登录、路径正确" % rc)
        acc = StockAccount(self.account_id, "STOCK")
        rc2 = trader.subscribe(acc)
        if rc2 != 0:
            raise BrokerNotConnected("账户订阅失败（code=%s）：请确认资金账号与量化权限" % rc2)
        self._trader, self._acc = trader, acc
        return {"connected": True, "account": self.account_id, "path": self.path}

    def connected(self):
        return self._trader is not None

    def _need(self):
        if not self.connected():
            raise BrokerNotConnected("实盘通道未连接，请先完成券商连接")
        return self._trader, self._acc

    # ---------- 查询 ----------
    def asset(self):
        t, a = self._need()
        x = t.query_stock_asset(a)
        if x is None:
            raise BrokerError("券商未返回资产信息")
        return {"cash": float(x.cash), "frozen_cash": float(getattr(x, "frozen_cash", 0)),
                "market_value": float(x.market_value), "total_asset": float(x.total_asset)}

    def positions(self):
        t, a = self._need()
        rows = []
        for p in (t.query_stock_positions(a) or []):
            vol = int(p.volume)
            if vol <= 0:
                continue
            rows.append({"code": p.stock_code, "shares": vol,
                         "available": int(getattr(p, "can_use_volume", 0)),
                         "avg_cost": float(getattr(p, "open_price", 0)),
                         "market_value": float(getattr(p, "market_value", 0))})
        return rows

    def orders(self):
        t, a = self._need()
        out = []
        for o in (t.query_stock_orders(a) or []):
            out.append({"order_id": o.order_id, "code": o.stock_code,
                        "side": "buy" if o.order_type in (23, 0) else "sell",
                        "shares": int(o.order_volume), "price": float(o.price),
                        "traded": int(getattr(o, "traded_volume", 0)),
                        "status": int(getattr(o, "order_status", 0)),
                        "remark": getattr(o, "order_remark", ""),
                        "time": getattr(o, "order_time", "")})
        return out

    # ---------- 交易 ----------
    def place_order(self, code, side, shares, price):
        t, a = self._need()
        from xtquant import xtconstant
        order_type = xtconstant.STOCK_BUY if side == "buy" else xtconstant.STOCK_SELL
        ptype = xtconstant.FIX_PRICE if self.price_type == "fix" else xtconstant.LATEST_PRICE
        oid = t.order_stock(a, code, order_type, int(shares), ptype, float(price),
                            "quant-compound", ("%s-%s" % (side, code))[:24])
        if oid is None or oid < 0:
            raise BrokerError("券商拒单（返回码 %s）：请检查可用资金/持仓、涨跌停、账户状态" % oid)
        return {"order_id": oid, "code": code, "side": side, "shares": int(shares),
                "price": float(price), "status": "已报", "mode": "live", "channel": "qmt"}

    def cancel(self, order_id):
        t, a = self._need()
        rc = t.cancel_order_stock(a, int(order_id))
        if rc != 0:
            raise BrokerError("撤单失败（code=%s）" % rc)
        return {"ok": True, "order_id": order_id}

    def close(self):
        try:
            if self._trader:
                self._trader.stop()
        except Exception:
            pass
        self._trader = None


# ---------------------------------------------------------------- 通用 HTTP 网关
class HttpGatewayBroker(LiveBroker):
    """通用券商 HTTP 网关适配（华鑫奇点 / 中泰 XTP 的 REST 封装 / 券商自建网关）

    各券商字段与签名不同，这里给出**可运行的最小实现**：
      - 请求：POST {BROKER_GATEWAY}/order，Header 带 HMAC-SHA256 签名
      - 签名串：METHOD + PATH + timestamp + body，与你券商文档对齐即可
    你只需要按自家网关文档改 `_sign()` 与 `_map()` 两处。
    """

    name = "http"

    def __init__(self):
        self.base = (os.getenv("BROKER_GATEWAY") or "").rstrip("/")
        self.key = os.getenv("BROKER_GATEWAY_KEY", "")
        self.secret = os.getenv("BROKER_GATEWAY_SECRET", "")
        self.account = os.getenv("BROKER_ACCOUNT_ID", "")
        self._ok = False

    def selfcheck(self):
        return [
            {"item": "网关地址", "ok": bool(self.base), "detail": self.base or "未配置 BROKER_GATEWAY"},
            {"item": "API Key/Secret", "ok": bool(self.key and self.secret),
             "detail": "已配置" if self.key and self.secret else "未配置"},
            {"item": "资金账号", "ok": bool(self.account), "detail": self.account or "未配置 BROKER_ACCOUNT_ID"},
            {"item": "实盘开关", "ok": os.getenv("LIVE_TRADING") == "1",
             "detail": "LIVE_TRADING=%s" % os.getenv("LIVE_TRADING", "0")},
        ]

    def _sign(self, method, path, ts, body):
        msg = "%s%s%s%s" % (method, path, ts, body)
        return hmac.new(self.secret.encode(), msg.encode(), hashlib.sha256).hexdigest()

    def _call(self, method, path, payload=None):
        if not self.base:
            raise BrokerNotConnected("未配置 BROKER_GATEWAY")
        body = json.dumps(payload or {}, separators=(",", ":"))
        ts = str(int(time.time() * 1000))
        req = urllib.request.Request(self.base + path, data=body.encode() if method == "POST" else None,
                                     method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("X-Api-Key", self.key)
        req.add_header("X-Timestamp", ts)
        req.add_header("X-Signature", self._sign(method, path, ts, body))
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                obj = json.loads(r.read().decode())
        except Exception as e:
            raise BrokerError("券商网关请求失败：%s" % e)
        if obj.get("code") not in (0, 200, "0", "200"):
            raise BrokerError("券商网关返回错误：%s" % (obj.get("msg") or obj))
        return obj.get("data") or {}

    def connect(self):
        if os.getenv("LIVE_TRADING") != "1":
            raise BrokerNotConnected("实盘开关未开启（需要 LIVE_TRADING=1）")
        d = self._call("POST", "/account/login", {"account": self.account})
        self._ok = bool(d.get("ok", True))
        return {"connected": self._ok, "account": self.account}

    def connected(self):
        return self._ok

    def asset(self):
        d = self._call("GET", "/account/asset")
        return {"cash": float(d.get("cash", 0)), "market_value": float(d.get("market_value", 0)),
                "total_asset": float(d.get("total_asset", 0)), "frozen_cash": float(d.get("frozen_cash", 0))}

    def positions(self):
        return [{"code": p["code"], "shares": int(p["shares"]),
                 "available": int(p.get("available", p["shares"])),
                 "avg_cost": float(p.get("avg_cost", 0)),
                 "market_value": float(p.get("market_value", 0))}
                for p in self._call("GET", "/account/positions").get("items", [])]

    def orders(self):
        return self._call("GET", "/account/orders").get("items", [])

    def place_order(self, code, side, shares, price):
        d = self._call("POST", "/order", {"account": self.account, "code": code,
                                          "side": side, "shares": int(shares), "price": float(price)})
        return {"order_id": d.get("order_id") or ("gw_" + uuid.uuid4().hex[:10]), "code": code,
                "side": side, "shares": int(shares), "price": float(price),
                "status": "已报", "mode": "live", "channel": "http"}

    def cancel(self, order_id):
        return self._call("POST", "/order/cancel", {"account": self.account, "order_id": order_id})


# ---------------------------------------------------------------- 工厂
_LIVE = {"obj": None}
_guard = RiskGuard()


def risk_guard():
    return _guard


def create_live_broker(mode):
    if mode == "qmt":
        return QmtBroker()
    if mode in ("http", "gateway"):
        return HttpGatewayBroker()
    raise BrokerError("不支持的 BROKER 模式：%s（可选 paper / qmt / http）" % mode)


def live_broker():
    """进程内单例"""
    if _LIVE["obj"] is None:
        mode = os.getenv("BROKER", "paper").lower()
        if mode == "paper":
            return None
        _LIVE["obj"] = create_live_broker(mode)
    return _LIVE["obj"]


def reset_live_broker():
    """断开并丢弃当前实盘连接（下次调用 live_broker() 会重建）"""
    obj = _LIVE.get("obj")
    if obj is not None:
        try:
            obj.close()
        except Exception:
            pass
    _LIVE["obj"] = None

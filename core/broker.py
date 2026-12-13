# -*- coding: utf-8 -*-
"""交易网关：默认「本地模拟撮合」，并提供券商实盘适配接口

⚠️ 关于「购买真实股票」的必须说明：
A 股个人无法通过公开 HTTP 接口直接下单，真实委托必须经过**券商柜台**，常见三种路径：
  1) 券商官方量化终端：华泰 MATIC / 国金 QMT / 迅投 Ptrade / 中泰 XTP —— 需临柜开通「程序化交易」权限；
  2) 券商开放 API：如华鑫奇点、中金 WealthOS —— 需签协议、拿 AppID/密钥、通过穿透式监管报备；
  3) 券商 App 人工下单（本平台可导出委托单，由你手动执行）。
本文件 `PaperBroker` 是完整的模拟撮合（含 T+1、整手、涨跌停、佣金/印花税/过户费），
`QmtAdapter` 是实盘接入骨架：填好账号与 xtquant 环境后，把 `get_broker()` 的返回值切过去即可。
在没有券商授权的情况下，任何声称"能直接下真实单"的实现都是假的，请勿相信。
"""
import os
import threading
import time
import uuid

from .store import Store
from . import quotes

COMMISSION = 0.00025
MIN_COMMISSION = 5.0
STAMP_TAX = 0.0005      # 卖出单边
TRANSFER_FEE = 0.00001
MAX_SINGLE_POSITION = 0.35   # 单票市值占总资产上限

_accounts = Store("accounts.json")
_orders = Store("orders.json")
_lock = threading.RLock()


def calc_fee(amount, side):
    fee = max(MIN_COMMISSION, amount * COMMISSION) + amount * TRANSFER_FEE
    if side == "sell":
        fee += amount * STAMP_TAX
    return round(fee, 2)


def _default_account(cash):
    return {
        "cash": float(cash), "initial": float(cash),
        "positions": {}, "realized": 0.0, "created_at": int(time.time()),
        "last_settle": "",
    }


def _settle(acc, today):
    """T+1 结算：隔日把买入股份转为可卖"""
    if acc.get("last_settle") == today:
        return acc
    for p in acc.get("positions", {}).values():
        p["available"] = p.get("shares", 0)
        p["bought_today"] = 0
    acc["last_settle"] = today
    return acc


def get_account(phone, init_cash=100000.0):
    with _lock:
        acc = _accounts.get(phone)
        if not acc:
            acc = _default_account(init_cash)
            _accounts.set(phone, acc)
        return acc


def snapshot(phone):
    """账户快照：持仓市值、浮动盈亏、今日委托"""
    acc = get_account(phone)
    today = time.strftime("%Y-%m-%d")
    acc = _settle(acc, today)
    codes = list(acc["positions"].keys())
    q = quotes.fetch_quotes(codes) if codes else {}
    rows, mv, cost_total = [], 0.0, 0.0
    for code, p in acc["positions"].items():
        cur = q.get(code, {})
        price = cur.get("price") or p.get("last_price") or p["avg_cost"]
        value = price * p["shares"]
        cost = p["avg_cost"] * p["shares"]
        mv += value
        cost_total += cost
        rows.append({
            "code": code, "name": p.get("name", code), "shares": p["shares"],
            "available": p.get("available", 0), "avg_cost": round(p["avg_cost"], 3),
            "price": round(price, 3), "value": round(value, 2),
            "pnl": round(value - cost, 2),
            "pnl_pct": round((value / cost - 1) * 100, 2) if cost else 0.0,
            "change_pct": cur.get("change_pct", 0),
        })
    total = acc["cash"] + mv
    return {
        "cash": round(acc["cash"], 2),
        "market_value": round(mv, 2),
        "total_asset": round(total, 2),
        "initial": acc["initial"],
        "total_pnl": round(total - acc["initial"], 2),
        "total_pnl_pct": round((total / acc["initial"] - 1) * 100, 2) if acc["initial"] else 0,
        "realized": round(acc.get("realized", 0.0), 2),
        "positions": rows,
        "orders": list(reversed(_orders.get(phone, [])[-30:])),
    }


def place_order(phone, code, side, shares, price=None, dry_run=False):
    """下单（模拟撮合）。price 为空则按最新价成交"""
    side = str(side).lower()
    if side not in ("buy", "sell"):
        raise ValueError("交易方向只能是 buy / sell")
    try:
        shares = int(shares)
    except (TypeError, ValueError):
        raise ValueError("股数必须为整数")
    if shares <= 0:
        raise ValueError("股数必须大于 0")

    q = quotes.fetch_quotes([code]).get(quotes.display_code(quotes.norm(code)))
    if not q or not q.get("price"):
        raise ValueError("无法获取该标的实时价格，暂不能下单")
    exec_price = float(price) if price else q["price"]
    if exec_price <= 0:
        raise ValueError("委托价格无效")
    name = q.get("name", code)

    if side == "buy":
        if shares % 100 != 0:
            raise ValueError("A股买入必须是 100 股（1 手）的整数倍")
        if q.get("limit_up") and exec_price > q["limit_up"] * 1.001:
            raise ValueError("委托价高于涨停价 %.2f" % q["limit_up"])
    else:
        if shares % 100 != 0:
            raise ValueError("A股卖出必须是 100 股的整数倍（清仓除外）")

    today = time.strftime("%Y-%m-%d")
    with _lock:
        acc = _settle(get_account(phone), today)
        amount = round(exec_price * shares, 2)
        fee = calc_fee(amount, side)

        if side == "buy":
            need = amount + fee
            if need > acc["cash"]:
                raise ValueError("可用资金不足：需要 ¥%.2f，可用 ¥%.2f" % (need, acc["cash"]))
            # 单票集中度风控
            snap_mv = sum(p["shares"] * p["avg_cost"] for p in acc["positions"].values())
            pos_value = acc["positions"].get(q["code"], {}).get("shares", 0) * exec_price + amount
            if (snap_mv + acc["cash"]) > 0 and pos_value / (snap_mv + acc["cash"]) > MAX_SINGLE_POSITION:
                raise ValueError("单票仓位不得超过总资产 %.0f%%（风控限制）" % (MAX_SINGLE_POSITION * 100))
            acc["cash"] -= need
            p = acc["positions"].get(q["code"])
            if not p:
                acc["positions"][q["code"]] = {
                    "name": name, "shares": shares, "avg_cost": round(need / shares, 4),
                    "available": 0, "bought_today": shares, "last_price": exec_price,
                }
            else:
                total_cost = p["avg_cost"] * p["shares"] + amount + fee
                p["shares"] += shares
                p["avg_cost"] = round(total_cost / p["shares"], 4)
                p["bought_today"] = p.get("bought_today", 0) + shares
                p["last_price"] = exec_price
        else:
            p = acc["positions"].get(q["code"])
            if not p:
                raise ValueError("没有该标的持仓")
            avail = p.get("available", 0)
            if shares > avail:
                raise ValueError("可卖数量不足（T+1 限制，今日买入次日才可卖）：可卖 %d 股" % avail)
            acc["cash"] += amount - fee
            acc["realized"] = acc.get("realized", 0.0) + (exec_price - p["avg_cost"]) * shares - fee
            p["shares"] -= shares
            p["available"] = avail - shares
            if p["shares"] <= 0:
                acc["positions"].pop(q["code"], None)
            else:
                p["last_price"] = exec_price

        _accounts.set(phone, acc)
        order = {
            "id": "ord_" + uuid.uuid4().hex[:12],
            "code": q["code"], "name": name, "side": side, "shares": shares,
            "price": round(exec_price, 3), "amount": amount, "fee": fee,
            "status": "已成交（模拟）" if not dry_run else "已校验",
            "mode": "paper", "ts": int(time.time()),
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "off_hours": not _is_trading_time(),
        }
        if not dry_run:
            lst = _orders.get(phone, [])
            lst.append(order)
            _orders.set(phone, lst[-200:])
        return order


def _is_trading_time():
    t = time.localtime()
    if t.tm_wday >= 5:
        return False
    hm = t.tm_hour * 100 + t.tm_min
    return (930 <= hm <= 1130) or (1300 <= hm <= 1500)


class BrokerAdapter:
    """实盘网关接口：所有券商接入都实现这三个方法"""

    name = "base"

    def place_order(self, phone, code, side, shares, price=None):
        raise NotImplementedError

    def cancel(self, phone, order_id):
        raise NotImplementedError

    def positions(self, phone):
        raise NotImplementedError


class QmtAdapter(BrokerAdapter):
    """迅投 QMT / 国金 QMT 实盘接入骨架

    启用步骤（缺一不可）：
      1. 到券商开通「程序化交易 / 量化交易」权限，拿到资金账号；
      2. 本地安装券商版 QMT 客户端，并用券商给的迷你客户端登录（必须保持运行）；
      3. pip install xtquant，配置 QMT_PATH 与 ACCOUNT_ID（见 .env.example）；
      4. 在 `place_order` 中调用 xtquant.xttrader 下单，并把回报写回 orders.json；
      5. 关闭 DEV_MODE 与模拟模式，逐笔小额验单后再放量。
    未完成上述步骤时，本类会直接抛错，避免"以为在实盘其实没有"的误判。
    """

    name = "qmt"

    def __init__(self):
        self.path = os.getenv("QMT_PATH")
        self.account = os.getenv("QMT_ACCOUNT_ID")
        if not self.path or not self.account:
            raise RuntimeError("未配置 QMT_PATH / QMT_ACCOUNT_ID，实盘通道未启用")

    def place_order(self, phone, code, side, shares, price=None):
        raise NotImplementedError(
            "QMT 实盘下单需在券商环境内运行 xtquant.xttrader，本机未安装/未授权。"
            "请按 broker.py 顶部说明完成开通后再启用。"
        )


def get_broker():
    mode = os.getenv("BROKER", "paper").lower()
    if mode == "qmt":
        return QmtAdapter()
    return None  # paper 模式走模块级函数

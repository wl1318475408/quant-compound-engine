# -*- coding: utf-8 -*-
"""交易网关：模拟撮合（默认）+ 券商实盘（BROKER=qmt|http）

⚠️ 关于「购买真实股票」的必须说明：
A 股个人无法通过公开 HTTP 接口直接下单，真实委托必须经过**券商柜台**，常见三种路径：
  1) 券商官方量化终端：华泰 MATIC / 国金 QMT / 迅投 Ptrade / 中泰 XTP —— 需临柜开通「程序化交易」权限；
  2) 券商开放 API：如华鑫奇点、中金 WealthOS —— 需签协议、拿 AppID/密钥、通过穿透式监管报备；
  3) 券商 App 人工下单（本平台可导出委托单，由你手动执行）。

本文件的两条通道：
  · paper：本文件内的模拟撮合（T+1、整手、涨跌停、佣金/印花税/过户费）；
  · live ：委派给 core/broker_live.py 的 QMT / 通用 HTTP 网关，并强制过 RiskGuard 风控。
实盘连接失败时**直接报错，绝不静默回落到模拟撮合**——静默降级会让你以为成交了其实没有。
"""
import os
import threading
import time
import uuid

from .store import Store
from . import quotes
from .broker_live import (BrokerError, BrokerNotConnected, RiskRejected,  # noqa: F401
                          live_broker, risk_guard)

COMMISSION = 0.00025
MIN_COMMISSION = 5.0
STAMP_TAX = 0.0005      # 卖出单边
TRANSFER_FEE = 0.00001
MAX_SINGLE_POSITION = 0.35   # 单票市值占总资产上限

# 迅投 QMT 委托状态码 -> 中文
QMT_STATUS = {
    48: "未报", 49: "待报", 50: "已报", 51: "已报待撤", 52: "部成待撤",
    53: "部撤", 54: "已撤", 55: "部成", 56: "已成", 57: "废单",
}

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
    """账户快照。实盘模式下从券商柜台取；连不上就明确报错，不伪造数据"""
    live = get_broker()
    if live is not None:
        return _live_snapshot(phone, live)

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
        "mode": "paper",
        "connected": True,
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


_baseline = Store("live_baseline.json")


def _fmt_time(v):
    """把券商返回的各种时间格式统一成 YYYY-MM-DD HH:MM:SS"""
    if v in (None, ""):
        return ""
    if isinstance(v, str):
        s = v.strip()
        if len(s) == 14 and s.isdigit():            # 20261213103000
            return "%s-%s-%s %s:%s:%s" % (s[:4], s[4:6], s[6:8], s[8:10], s[10:12], s[12:14])
        if len(s) == 8 and s.isdigit():             # 103000
            return time.strftime("%Y-%m-%d ") + s[:2] + ":" + s[2:4] + ":" + s[4:6]
        return s
    try:
        x = float(v)
    except (TypeError, ValueError):
        return str(v)
    if x > 1e11:
        x /= 1000.0
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(x))


def _live_snapshot(phone, live):
    """实盘账户快照：数据全部来自券商柜台，取不到就如实标记未连接，不伪造"""
    snap = {
        "mode": "live",
        "channel": getattr(live, "name", "live"),
        "connected": False,
        "error": "",
        "cash": 0.0, "frozen_cash": 0.0, "market_value": 0.0, "total_asset": 0.0,
        "initial": 0.0, "total_pnl": 0.0, "total_pnl_pct": 0.0, "realized": 0.0,
        "positions": [], "orders": [],
        "risk_limits": risk_guard().limits(),
    }
    try:
        if not live.connected():
            snap["error"] = "实盘通道未连接：请先登录券商客户端，再点击「连接券商」"
            return snap
        asset = live.asset() or {}
        pos_rows = live.positions() or []
        live_orders = live.orders() or []
    except Exception as e:
        snap["error"] = "读取券商账户失败：%s" % e
        return snap

    snap["connected"] = True
    codes = [p.get("code", "") for p in pos_rows if p.get("code")]
    q = quotes.fetch_quotes(codes) if codes else {}

    rows, mv = [], 0.0
    for p in pos_rows:
        code = p.get("code", "")
        shares = int(p.get("shares", 0) or 0)
        if shares <= 0:
            continue
        cur = q.get(quotes.display_code(quotes.norm(code)), {}) if code else {}
        avg = float(p.get("avg_cost") or 0)
        price = float(cur.get("price") or 0) or (float(p.get("market_value") or 0) / shares) or avg
        value = float(p.get("market_value") or 0) or price * shares
        cost = avg * shares
        mv += value
        rows.append({
            "code": code, "name": cur.get("name") or code, "shares": shares,
            "available": int(p.get("available", shares) or 0), "avg_cost": round(avg, 3),
            "price": round(price, 3), "value": round(value, 2),
            "pnl": round(value - cost, 2),
            "pnl_pct": round((value / cost - 1) * 100, 2) if cost else 0.0,
            "change_pct": cur.get("change_pct", 0),
        })

    cash = float(asset.get("cash") or 0)
    total = float(asset.get("total_asset") or 0) or (cash + mv)
    # 实盘账户的真实本金在券商对账单里，这里只记录「接入本平台后」的基准
    base = _baseline.get(phone)
    if not base:
        base = {"total": round(total, 2), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
        _baseline.set(phone, base)

    orders = []
    for o in live_orders[-40:]:
        st = o.get("status")
        st_txt = QMT_STATUS.get(st, st) if isinstance(st, int) else (st or "")
        orders.append({
            "id": str(o.get("order_id") or o.get("id") or ""),
            "code": o.get("code", ""),
            "name": q.get(quotes.display_code(quotes.norm(o["code"])), {}).get("name", o.get("code", ""))
            if o.get("code") else "",
            "side": o.get("side", "buy"),
            "shares": int(o.get("shares", 0) or 0),
            "price": round(float(o.get("price") or 0), 3),
            "amount": round(float(o.get("price") or 0) * int(o.get("shares", 0) or 0), 2),
            "status": str(st_txt),
            "mode": "live",
            "time": _fmt_time(o.get("time")) or time.strftime("%Y-%m-%d %H:%M:%S"),
        })
    orders.reverse()

    snap.update({
        "cash": round(cash, 2),
        "frozen_cash": round(float(asset.get("frozen_cash") or 0), 2),
        "market_value": round(mv, 2),
        "total_asset": round(total, 2),
        "initial": round(float(base.get("total") or total), 2),
        "baseline_at": base.get("at", ""),
        "total_pnl": round(total - float(base.get("total") or total), 2),
        "total_pnl_pct": round((total / float(base["total"]) - 1) * 100, 2) if base.get("total") else 0,
        "positions": rows,
        "orders": orders,
    })
    return snap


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

    live = get_broker()
    if live is not None:
        return _live_place(live, phone, code, side, shares, price, dry_run)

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


def _live_place(live, phone, code, side, shares, price=None, dry_run=False):
    """实盘下单：强制过风控闸门 -> 发到券商柜台。任何失败都向上抛，绝不回落模拟"""
    if not live.connected():
        raise BrokerNotConnected("实盘通道未连接：请先登录券商客户端并点击「连接券商」")

    q = quotes.fetch_quotes([code]).get(quotes.display_code(quotes.norm(code)))
    if not q or not q.get("price"):
        raise ValueError("无法获取该标的实时价格，暂不能下单")
    exec_price = round(float(price) if price else q["price"], 3)
    if exec_price <= 0:
        raise ValueError("委托价格无效")
    code_disp = q.get("code") or quotes.display_code(quotes.norm(code))
    name = q.get("name", code_disp)

    if shares % 100 != 0:
        raise ValueError("A股委托必须是 100 股（1 手）的整数倍")

    try:
        asset = live.asset() or {}
        pos = live.positions() or []
    except Exception as e:
        raise BrokerError("读取券商资产失败，已阻止下单：%s" % e)

    total_asset = float(asset.get("total_asset") or 0)
    position_value = sum(
        float(p.get("shares", 0) or 0) * exec_price
        for p in pos if quotes.display_code(quotes.norm(p.get("code", ""))) == code_disp
    )
    amount = round(exec_price * shares, 2)

    guard = risk_guard()
    guard.check(code_disp, side, shares, exec_price, q, total_asset, position_value)

    if dry_run:
        return {"code": code_disp, "name": name, "side": side, "shares": shares,
                "price": exec_price, "amount": amount, "status": "已通过风控校验",
                "mode": "live", "ts": int(time.time())}

    res = live.place_order(code_disp, side, shares, exec_price) or {}
    guard.commit(code_disp, side, amount)

    order = {
        "id": str(res.get("order_id", "")),
        "order_id": res.get("order_id"),
        "code": code_disp, "name": name, "side": side, "shares": shares,
        "price": exec_price, "amount": amount, "fee": 0.0,
        "status": res.get("status") or "已报（券商）",
        "mode": "live", "channel": res.get("channel") or getattr(live, "name", "live"),
        "ts": int(time.time()),
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "off_hours": not _is_trading_time(),
    }
    lst = _orders.get(phone, [])
    lst.append(order)
    _orders.set(phone, lst[-200:])
    return order


def broker_status():
    """实盘通道体检表：页面「券商连接」面板与命令行自检共用"""
    mode = (os.getenv("BROKER") or "paper").lower()
    out = {
        "mode": mode,
        "live_enabled": mode != "paper" and os.getenv("LIVE_TRADING") == "1",
        "connected": False,
        "ready": mode == "paper",
        "channel": None,
        "checks": [],
        "limits": {},
        "error": "",
    }
    if mode == "paper":
        out["checks"] = [{"item": "交易模式", "ok": True, "detail": "paper：本地模拟撮合，不产生真实委托"}]
        out["limits"] = risk_guard().limits()
        return out
    try:
        b = live_broker()
        out["channel"] = getattr(b, "name", mode)
        out["checks"] = b.selfcheck() if hasattr(b, "selfcheck") else []
        out["connected"] = bool(b.connected())
        out["limits"] = risk_guard().limits()
        bad = [c["item"] for c in out["checks"] if not c.get("ok")]
        out["ready"] = not bad
        if not out["live_enabled"]:
            out["error"] = "LIVE_TRADING 未设为 1，实盘下单被物理关闭"
        elif bad:
            out["error"] = "实盘前置条件未满足：" + "、".join(bad)
    except Exception as e:
        out["error"] = str(e)
        out["checks"].append({"item": "初始化", "ok": False, "detail": str(e)})
    return out


def connect_broker():
    """显式连接券商柜台（仅实盘模式）"""
    mode = (os.getenv("BROKER") or "paper").lower()
    if mode == "paper":
        raise ValueError("当前为模拟撮合模式，无需连接券商；实盘请设置 BROKER=qmt 或 BROKER=http")
    if os.getenv("LIVE_TRADING") != "1":
        raise BrokerNotConnected("实盘开关未开启：请在 .env / 环境变量中设置 LIVE_TRADING=1 后重启服务")
    live_broker().connect()
    return broker_status()


def disconnect_broker():
    from .broker_live import reset_live_broker
    reset_live_broker()
    return broker_status()


def get_broker():
    """实盘网关单例；paper 模式返回 None（走本文件的模拟撮合）"""
    mode = (os.getenv("BROKER") or "paper").lower()
    if mode == "paper":
        return None
    return live_broker()

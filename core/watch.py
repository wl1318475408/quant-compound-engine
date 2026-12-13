# -*- coding: utf-8 -*-
"""短线持仓监控引擎：每分钟盯盘 + 阈值判断 + 微信推送

工作方式：
  1. 你手动在券商买入后，把「代码 / 成交价 / 股数」登记进来（页面上点「登记买入」）；
  2. 后台线程在交易时段每 60 秒拉一次实时行情（非交易时段 5 分钟），刷新最高价与移动止损；
  3. 按下面的固定公式判断，触发即写提醒 + 推微信。

卖出公式（全部以「成本价 cost」和「风险单位 risk」为基准）：
    risk  = clamp(1.5 × ATR14, cost×3%, cost×7%)     单笔最大亏损额度
    SL0   = cost − risk                              初始止损
    TP1   = cost + 1×risk                            第一目标：卖一半
    TP2   = cost + 2×risk                            第二目标：清仓
    移动止损：
        浮盈 ≥ 1R  → SL 上移到 cost（保本）
        浮盈 ≥ 1.5R → SL 上移到 最高价 − 1.5×ATR
    时间止损：持有 ≥ 7 个自然日且浮盈 < 0.5% → 提示换股
    破位提醒：跌破 MA20 → 趋势转弱（建议减半仓）
    组合风控：所有持仓浮亏合计 ≥ 总资金的 3% → 紧急降仓提醒

级别：urgent（立即卖）/ warn（准备卖）/ info（仅供参考，不推送）
"""
import os
import threading
import time
import uuid

from . import notify, quotes
from .store import Store

_store = Store("watch.json")
_lock = threading.RLock()
_mcache = {}
_started = {"on": False}
_last_tick = {"ts": 0}

CFG = {
    "poll": int(os.getenv("WATCH_POLL", "60")),            # 交易时段轮询秒数
    "poll_idle": int(os.getenv("WATCH_POLL_IDLE", "300")),  # 非交易时段轮询秒数
    "max_sl_pct": float(os.getenv("WATCH_MAX_SL", "0.07")),
    "min_risk_pct": float(os.getenv("WATCH_MIN_RISK", "0.03")),
    "atr_mult": float(os.getenv("WATCH_ATR_MULT", "1.5")),
    "time_stop_days": int(os.getenv("WATCH_TIME_STOP", "7")),
    "portfolio_warn": float(os.getenv("WATCH_PORTFOLIO_WARN", "0.03")),
    "dedup_min": int(os.getenv("WATCH_DEDUP_MIN", "30")),
}

RULES = [
    {"key": "stop", "formula": "现价 ≤ 移动止损线（初始为 成本−risk）", "level": "urgent", "action": "立即清仓"},
    {"key": "tp2", "formula": "现价 ≥ 成本 + 2×risk", "level": "urgent", "action": "全部卖出"},
    {"key": "tp1", "formula": "现价 ≥ 成本 + 1×risk", "level": "warn", "action": "卖出一半，剩余止损提到成本"},
    {"key": "ma20", "formula": "现价 < MA20 × 0.995", "level": "warn", "action": "趋势转弱，建议减半仓"},
    {"key": "trail", "formula": "浮盈为正 且 现价 ≤ 最高价 − 1.5×ATR", "level": "warn", "action": "利润回吐，考虑先卖"},
    {"key": "time", "formula": "持有 ≥ 7 天 且 浮盈 < 0.5%", "level": "info", "action": "效率低，考虑换股"},
    {"key": "portfolio", "formula": "持仓浮亏合计 ≥ 总资金 3%", "level": "urgent", "action": "整体降仓"},
]


def _is_trading_time():
    t = time.localtime()
    if t.tm_wday >= 5:
        return False
    hm = t.tm_hour * 100 + t.tm_min
    return (930 <= hm <= 1130) or (1300 <= hm <= 1500)


def _acct(phone):
    return _store.get(phone) or {"positions": [], "alerts": [], "capital": 100000.0}


def _metrics(code):
    """MA20 / MA60 / ATR14 / 20 日最低，缓存 30 分钟"""
    now = time.time()
    hit = _mcache.get(code)
    if hit and now - hit[0] < 1800:
        return hit[1]
    dates, o, h, l, c, v = quotes.fetch_kline(code, 120)
    n = len(c)
    ma20 = sum(c[-20:]) / min(20, n) if n else 0
    ma60 = sum(c[-60:]) / min(60, n) if n else 0
    trs = []
    for i in range(max(1, n - 14), n):
        pc = c[i - 1]
        trs.append(max(h[i] - l[i], abs(h[i] - pc), abs(l[i] - pc)))
    atr = sum(trs) / len(trs) if trs else 0.0
    m = {"ma20": round(ma20, 3), "ma60": round(ma60, 3), "atr": round(atr, 3),
         "ll20": round(min(l[-20:]), 3) if n else 0.0, "close": round(c[-1], 3),
         "date": dates[-1] if dates else ""}
    _mcache[code] = (now, m)
    return m


def _days(buy_date):
    try:
        return max(0, int((time.time() - time.mktime(time.strptime(buy_date, "%Y-%m-%d"))) // 86400))
    except (ValueError, TypeError):
        return 0


def add_position(phone, code, shares, cost=None, buy_date=None, note=""):
    code = quotes.display_code(quotes.norm(code))
    try:
        shares = int(shares)
    except (TypeError, ValueError):
        raise ValueError("股数必须是整数")
    if shares <= 0:
        raise ValueError("股数必须大于 0")
    q = quotes.fetch_quotes([code]).get(code) or {}
    price = float(cost) if cost else float(q.get("price") or 0)
    if price <= 0:
        raise ValueError("无法获取该标的成交价，请手动填写")
    m = _metrics(code)
    atr = m["atr"] or price * 0.03
    risk = min(max(atr * CFG["atr_mult"], price * CFG["min_risk_pct"]), price * CFG["max_sl_pct"])
    pos = {
        "id": "w_" + uuid.uuid4().hex[:10],
        "code": code, "name": q.get("name") or code,
        "shares": shares, "cost": round(price, 3),
        "buy_date": buy_date or time.strftime("%Y-%m-%d"),
        "risk": round(risk, 3),
        "sl": round(price - risk, 3),
        "tp1": round(price + risk, 3),
        "tp2": round(price + 2 * risk, 3),
        "peak": round(price, 3), "last_price": round(price, 3),
        "status": "holding", "closed_at": "", "close_price": 0.0,
        "note": note or "", "pushed": {},
        "atr": m["atr"], "ma20": m["ma20"], "ma60": m["ma60"],
    }
    with _lock:
        acct = _acct(phone)
        acct["positions"].append(pos)
        acct["updated"] = int(time.time())
        _store.set(phone, acct)
    return pos


def remove_position(phone, pid):
    with _lock:
        acct = _acct(phone)
        acct["positions"] = [p for p in acct["positions"] if p.get("id") != pid]
        _store.set(phone, acct)
    return {"ok": True}


def close_position(phone, pid, price=None):
    with _lock:
        acct = _acct(phone)
        for p in acct["positions"]:
            if p.get("id") == pid:
                px = float(price) if price else float(p.get("last_price") or p["cost"])
                p["status"] = "closed"
                p["close_price"] = round(px, 3)
                p["closed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
                p["close_pnl"] = round((px - p["cost"]) * p["shares"], 2)
                _store.set(phone, acct)
                return p
    raise ValueError("没有这条持仓记录")


def set_capital(phone, capital):
    with _lock:
        acct = _acct(phone)
        acct["capital"] = float(capital or 0)
        _store.set(phone, acct)
    return {"capital": acct["capital"]}


def _evaluate(p, price, m):
    """返回 (level, rule, text, new_sl, new_peak)"""
    cost, risk = p["cost"], max(p["risk"], 0.01)
    peak = max(float(p.get("peak") or price), price)
    sl = float(p.get("sl") or cost - risk)
    ret = price / cost - 1
    days = _days(p.get("buy_date") or time.strftime("%Y-%m-%d"))
    atr = m.get("atr") or risk / 1.5

    if price >= cost + risk:
        sl = max(sl, cost)
    if peak - cost >= 1.5 * risk:
        sl = max(sl, peak - 1.5 * atr)

    if price <= sl:
        kind = "移动止损" if sl > cost else ("保本止损" if abs(sl - cost) < 1e-6 else "初始止损")
        return ("urgent", "stop", "%s触发（%.2f），按纪律立即卖出" % (kind, sl), sl, peak)
    if price >= p["tp2"]:
        return ("urgent", "tp2", "达到 2R 目标 %.2f，全部卖出锁定利润" % p["tp2"], sl, peak)
    if price >= p["tp1"]:
        return ("warn", "tp1", "达到 1R 目标 %.2f，建议卖出一半并把止损提到成本" % p["tp1"], sl, peak)
    if m.get("ma20") and price < m["ma20"] * 0.995:
        return ("warn", "ma20", "跌破 MA20（%.2f），趋势转弱，建议减半仓" % m["ma20"], sl, peak)
    if ret > 0 and peak - price >= 1.5 * atr:
        return ("warn", "trail", "自最高价 %.2f 回撤超 1.5×ATR，利润回吐" % peak, sl, peak)
    if days >= CFG["time_stop_days"] and ret < 0.005:
        return ("info", "time", "持有 %d 天仍无明显盈利，考虑换股" % days, sl, peak)
    return ("", "", "", sl, peak)


def _push(phone, acct, p, level, rule, text, price):
    now = time.time()
    key = rule
    last = (p.get("pushed") or {}).get(key, 0)
    if now - last < CFG["dedup_min"] * 60:
        return False
    p.setdefault("pushed", {})[key] = now
    tag = "【紧急卖出】" if level == "urgent" else "【准备卖出】"
    title = "%s%s %s" % (tag, p["name"], p["code"])
    pnl = (price - p["cost"]) * p["shares"]
    body = "\n".join([
        "现价：%.3f   成本：%.3f" % (price, p["cost"]),
        "盈亏：%+.2f 元（%+.2f%%）" % (pnl, (price / p["cost"] - 1) * 100),
        "股数：%d   市值：%.2f" % (p["shares"], price * p["shares"]),
        "触发：%s" % text,
        "止损线：%.3f   目标：%.3f / %.3f" % (p["sl"], p["tp1"], p["tp2"]),
        "时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"),
        "",
        "按你自己的判断执行，本提醒不构成投资建议。",
    ])
    res = notify.send(phone, title, body)
    acct.setdefault("alerts", []).append({
        "ts": int(now), "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "level": level, "rule": rule, "code": p["code"], "name": p["name"],
        "price": round(price, 3), "text": text,
        "pushed": bool(res.get("sent")), "channels": res.get("results", []),
    })
    del acct["alerts"][:-200]
    return True


def tick(force=False):
    """刷新所有用户的持仓并判定信号；返回本次新增提醒数"""
    if not force and not _is_trading_time():
        return 0
    _last_tick["ts"] = int(time.time())
    n = 0
    for phone, acct in list(_store.all().items()):
        holds = [p for p in acct.get("positions", []) if p.get("status", "holding") == "holding"]
        if not holds:
            continue
        q = quotes.fetch_quotes([p["code"] for p in holds])
        total_pnl = 0.0
        with _lock:
            for p in holds:
                cur = q.get(p["code"]) or {}
                price = float(cur.get("price") or p.get("last_price") or p["cost"])
                p["last_price"] = round(price, 3)
                try:
                    m = _metrics(p["code"])
                except Exception:
                    m = {"atr": p.get("atr") or 0, "ma20": p.get("ma20") or 0}
                level, rule, text, sl, peak = _evaluate(p, price, m)
                p["sl"], p["peak"] = round(sl, 3), round(peak, 3)
                p["pnl"] = round((price - p["cost"]) * p["shares"], 2)
                p["pnl_pct"] = round((price / p["cost"] - 1) * 100, 2)
                total_pnl += p["pnl"]
                p["signal"] = {"level": level, "rule": rule, "text": text, "price": round(price, 3)} if level else None
                if level in ("urgent", "warn") and _push(phone, acct, p, level, rule, text, price):
                    n += 1
            cap = float(acct.get("capital") or 0)
            if cap > 0 and total_pnl <= -cap * CFG["portfolio_warn"]:
                key = "portfolio:%s" % time.strftime("%Y-%m-%d")
                if not (acct.get("pushed_portfolio") or {}).get(key):
                    notify.send(phone, "【紧急】组合回撤超 %.0f%%" % (CFG["portfolio_warn"] * 100),
                                "当前持仓合计浮亏 %.2f 元，占总资金 %.2f%%。\n建议整体降仓，先卖出跌破止损的标的。"
                                % (total_pnl, -total_pnl / cap * 100))
                    acct.setdefault("pushed_portfolio", {})[key] = time.time()
                    acct.setdefault("alerts", []).append({
                        "ts": int(time.time()), "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "level": "urgent", "rule": "portfolio", "code": "", "name": "组合",
                        "price": 0, "text": "持仓合计浮亏 %.0f 元，超过总资金 %.0f%%"
                                            % (-total_pnl, CFG["portfolio_warn"] * 100),
                        "pushed": True,
                    })
                    n += 1
            acct["updated"] = int(time.time())
            _store.set(phone, acct)
    return n


def snapshot(phone):
    acct = _acct(phone)
    holds = [p for p in acct.get("positions", []) if p.get("status", "holding") == "holding"]
    q = quotes.fetch_quotes([p["code"] for p in holds]) if holds else {}
    rows, mv, pnl_sum = [], 0.0, 0.0
    for p in holds:
        cur = q.get(p["code"]) or {}
        price = float(cur.get("price") or p.get("last_price") or p["cost"])
        pnl = (price - p["cost"]) * p["shares"]
        mv += price * p["shares"]
        pnl_sum += pnl
        rows.append({
            "id": p["id"], "code": p["code"], "name": p["name"], "shares": p["shares"],
            "cost": p["cost"], "price": round(price, 3),
            "change_pct": cur.get("change_pct", 0),
            "pnl": round(pnl, 2), "pnl_pct": round((price / p["cost"] - 1) * 100, 2),
            "sl": p["sl"], "tp1": p["tp1"], "tp2": p["tp2"], "peak": p["peak"],
            "days": _days(p.get("buy_date") or ""),
            "buy_date": p.get("buy_date", ""),
            "signal": p.get("signal"),
            "to_sl_pct": round((p["sl"] / price - 1) * 100, 2),
            "to_tp1_pct": round((p["tp1"] / price - 1) * 100, 2),
        })
    cap = float(acct.get("capital") or 100000)
    return {
        "positions": rows,
        "closed": [p for p in acct.get("positions", []) if p.get("status") == "closed"][-20:][::-1],
        "alerts": (acct.get("alerts") or [])[-40:][::-1],
        "capital": cap,
        "market_value": round(mv, 2),
        "pnl": round(pnl_sum, 2),
        "pnl_pct": round(pnl_sum / cap * 100, 2) if cap else 0,
        "exposure": round(mv / cap * 100, 2) if cap else 0,
        "meta": {
            "poll": CFG["poll"], "poll_idle": CFG["poll_idle"],
            "trading": _is_trading_time(),
            "last_tick": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(_last_tick["ts"]))
            if _last_tick["ts"] else "",
            "rules": RULES,
            "params": {k: CFG[k] for k in ("max_sl_pct", "min_risk_pct", "atr_mult",
                                           "time_stop_days", "portfolio_warn")},
        },
        "notify": notify.public_config(phone),
    }


def start():
    """启动后台盯盘线程（进程内只启动一次）"""
    if _started["on"]:
        return
    _started["on"] = True

    def loop():
        while True:
            try:
                tick()
            except Exception as e:  # 单次失败不影响后续
                print("[watch] %s" % e)
            time.sleep(CFG["poll"] if _is_trading_time() else CFG["poll_idle"])

    threading.Thread(target=loop, name="watch-engine", daemon=True).start()

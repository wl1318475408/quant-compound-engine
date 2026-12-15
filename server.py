# -*- coding: utf-8 -*-
"""复利引擎 · 本地量化交易平台服务端（Python 3.9+ 标准库，零第三方依赖）

启动：python server.py [--port 3000]
访问：http://127.0.0.1:3000
"""
import argparse
import json
import mimetypes
import os
import posixpath
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import (access, auth, broker, indicators, notify, quotes,  # noqa: E402
                  screen, universe, watch)

BASE = os.path.dirname(os.path.abspath(__file__))
PUBLIC = os.path.join(BASE, "public")

# ---------------- 标的池 ----------------
POOL = [
    ("600519.SH", "贵州茅台", "食品饮料"), ("000333.SZ", "美的集团", "家用电器"),
    ("002415.SZ", "海康威视", "计算机"), ("600036.SH", "招商银行", "银行"),
    ("600276.SH", "恒瑞医药", "医药生物"), ("600900.SH", "长江电力", "公用事业"),
    ("601318.SH", "中国平安", "非银金融"), ("601899.SH", "紫金矿业", "有色金属"),
    ("002594.SZ", "比亚迪", "汽车"), ("300750.SZ", "宁德时代", "电力设备"),
    ("601138.SH", "工业富联", "电子"), ("300059.SZ", "东方财富", "非银金融"),
    ("000858.SZ", "五粮液", "食品饮料"), ("601088.SH", "中国神华", "煤炭"),
]
POOL_NAMES = {c: (n, s) for c, n, s in POOL}

_analysis_cache = {"date": "", "ts": 0, "data": None}
_cache_lock = threading.Lock()

_onepiece = {}
_onepiece_lock = threading.Lock()


def analyze_one(code):
    """按需分析任意一只 A 股（全市场搜索/点击进来时用），结果缓存 60 秒"""
    sym = quotes.norm(code)
    code = quotes.display_code(sym)
    now = time.time()
    with _onepiece_lock:
        hit = _onepiece.get(code)
        if hit and now - hit[0] < 60:
            return hit[1]

    live = {}
    try:
        live = quotes.fetch_quotes([code])
    except Exception:
        pass
    q = live.get(code) or {}
    info = universe.lookup(code)
    name = info.get("name") or q.get("name") or code
    sector = info.get("sector") or ""

    dates, o, h, l, c, v = quotes.fetch_kline(code, 300)
    stock = indicators.analyze(code, name, sector, dates, o, h, l, c, v)
    if q:
        if q.get("price"):
            stock["last"]["close"] = q["price"]
        stock["last"]["chg"] = q.get("change_pct") or stock["last"]["chg"]
        stock["last"]["open"] = q.get("open") or stock["last"]["open"]
        stock["last"]["high"] = q.get("high") or stock["last"]["high"]
        stock["last"]["low"] = q.get("low") or stock["last"]["low"]
        stock["quote"] = q
        if stock["plan"].get("lot_cost") and q.get("price"):
            stock["plan"]["lot_cost"] = round(q["price"] * 100, 0)
    with _onepiece_lock:
        if len(_onepiece) > 800:
            _onepiece.clear()
        _onepiece[code] = (now, stock)
    return stock


def build_analysis(force=False):
    """拉取全池日K -> 计算指标与评分，按交易日缓存 60 秒"""
    with _cache_lock:
        now = time.time()
        if not force and _analysis_cache["data"] and now - _analysis_cache["ts"] < 60:
            return _analysis_cache["data"]

    stocks, errors = [], []
    for code, name, sector in POOL:
        try:
            dates, o, h, l, c, v = quotes.fetch_kline(code, 300)
            stocks.append(indicators.analyze(code, name, sector, dates, o, h, l, c, v))
        except Exception as e:  # 单只失败不影响整体
            errors.append({"code": code, "error": str(e)})

    stocks.sort(key=lambda x: -x["score"]["total"])
    try:
        live = quotes.fetch_quotes([s["code"] for s in stocks])
    except Exception:
        live = {}
    for s in stocks:
        q = live.get(s["code"])
        if q:
            s["last"]["close"] = q["price"] or s["last"]["close"]
            s["last"]["chg"] = q["change_pct"]
            s["last"]["open"] = q["open"]
            s["last"]["high"] = q["high"] or s["last"]["high"]
            s["last"]["low"] = q["low"] or s["last"]["low"]
            s["quote"] = q
            if s["plan"].get("lot_cost"):
                s["plan"]["lot_cost"] = round(q["price"] * 100, 0)

    data = {
        "meta": {
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "last_trade_date": max((s["last"]["date"] for s in stocks), default=""),
            "count": len(stocks),
            "pool_errors": errors,
            "source": "腾讯财经 实时快照 + 前复权日K（Level-1 延时行情）",
        },
        "stocks": stocks,
    }
    with _cache_lock:
        _analysis_cache.update({"ts": now, "data": data})
    return data


class Handler(BaseHTTPRequestHandler):
    server_version = "QuantCompound/1.0"

    # ---------- 基础 ----------
    def log_message(self, fmt, *args):
        sys.stdout.write("  %s\n" % (fmt % args))

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _err(self, msg, code=400):
        self._json({"ok": False, "error": str(msg)}, code)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            raise ValueError("请求体不是合法 JSON")

    def _token(self):
        t = self.headers.get("X-Token")
        if t:
            return t
        a = self.headers.get("Authorization") or ""
        return a[7:] if a.lower().startswith("bearer ") else None

    def _phone(self):
        s = auth.session_of(self._token())
        return s["phone"] if s else None

    # ---------- 路由 ----------
    def do_GET(self):
        try:
            u = urllib.parse.urlparse(self.path)
            path, qs = u.path, urllib.parse.parse_qs(u.query)

            if path == "/":
                return self._static("login.html")
            if path == "/app":
                return self._static("index.html")
            if path == "/api/health":
                return self._json({"ok": True, "ts": time.strftime("%Y-%m-%d %H:%M:%S")})
            if path == "/api/me":
                phone = self._phone()
                if not phone:
                    return self._err("未登录或登录已过期", 401)
                return self._json({"ok": True, "phone": phone, "nickname": "用户" + phone[-4:]})
            if path == "/api/pool":
                phone = self._phone()
                if not phone:
                    return self._err("未登录", 401)
                force = qs.get("refresh", ["0"])[0] == "1"
                return self._json({"ok": True, "data": build_analysis(force)})
            if path == "/api/universe":
                if not self._phone():
                    return self._err("未登录", 401)
                return self._json({"ok": True, "data": universe.ensure(background=True)})
            if path == "/api/market":
                if not self._phone():
                    return self._err("未登录", 401)
                return self._json({"ok": True, "data": universe.market_page(
                    page=qs.get("page", ["1"])[0],
                    size=qs.get("size", ["20"])[0],
                    sort=qs.get("sort", ["change_pct"])[0],
                    order=qs.get("order", ["desc"])[0],
                )})
            if path == "/api/search":
                if not self._phone():
                    return self._err("未登录", 401)
                kw = qs.get("q", [""])[0]
                limit = max(1, min(50, int(qs.get("limit", ["20"])[0] or 20)))
                rows = universe.search(kw, limit)
                if rows:
                    try:
                        live = quotes.fetch_quotes([r["code"] for r in rows])
                    except Exception:
                        live = {}
                    for r in rows:
                        q = live.get(r["code"])
                        if q:
                            r["price"] = q["price"]
                            r["change_pct"] = q["change_pct"]
                            r["amount"] = q["amount"]
                            r["turnover"] = q["turnover"]
                return self._json({"ok": True, "data": {"q": kw, "count": len(rows), "rows": rows}})
            if path == "/api/analyze":
                if not self._phone():
                    return self._err("未登录", 401)
                code = qs.get("code", [""])[0]
                if not code:
                    return self._err("缺少 code 参数", 400)
                return self._json({"ok": True, "data": analyze_one(code)})
            if path == "/api/scan/top":
                if not self._phone():
                    return self._err("未登录", 401)
                n = int(qs.get("n", ["100"])[0] or 100)
                return self._json({"ok": True, "data": screen.top(n)})
            if path == "/api/scan/status":
                if not self._phone():
                    return self._err("未登录", 401)
                return self._json({"ok": True, "data": screen.status()})
            if path == "/api/kline":
                if not self._phone():
                    return self._err("未登录", 401)
                code = qs.get("code", [""])[0]
                days = max(70, min(300, int(qs.get("days", ["180"])[0] or 180)))
                dates, o, h, l, c, v = quotes.fetch_kline(code, days)
                return self._json({"ok": True, "code": code, "dates": dates,
                                   "ohlc": [[o[i], c[i], l[i], h[i]] for i in range(len(c))],
                                   "vol": [round(x / 1e4, 2) for x in v]})
            if path == "/api/quotes":
                if not self._phone():
                    return self._err("未登录", 401)
                codes = [x for x in qs.get("codes", [""])[0].split(",") if x]
                result = quotes.fetch_quotes(codes)
                return self._json({"ok": True, "quotes": result, "count": len(result),
                                   "server_time": time.strftime("%Y-%m-%d %H:%M:%S")})
            if path == "/api/account":
                phone = self._phone()
                if not phone:
                    return self._err("未登录", 401)
                return self._json({"ok": True, "data": broker.snapshot(phone)})
            if path == "/api/watch":
                phone = self._phone()
                if not phone:
                    return self._err("未登录", 401)
                return self._json({"ok": True, "data": watch.snapshot(phone)})
            if path == "/api/notify/config":
                phone = self._phone()
                if not phone:
                    return self._err("未登录", 401)
                return self._json({"ok": True, "data": notify.public_config(phone)})
            if path == "/api/access":
                phone = self._phone()
                if not phone:
                    return self._err("未登录", 401)
                admin = access.is_admin(phone)
                data = {"admin": admin, "info": access.info()}
                if admin:
                    data["list"] = access.public_list()
                return self._json({"ok": True, "data": data})
            if path.startswith("/api/"):
                return self._err("接口不存在", 404)
            return self._static(path.lstrip("/"))
        except ValueError as e:
            self._err(e, 400)
        except Exception as e:
            traceback.print_exc()
            self._err("服务端异常：%s" % e, 500)

    def do_POST(self):
        try:
            path = urllib.parse.urlparse(self.path).path
            b = self._body()

            if path == "/api/auth/sms/send":
                phone = b.get("phone") or self._phone()
                return self._json({"ok": True, "data": auth.send_sms(phone)})

            if path == "/api/auth/sms/login":
                return self._json({"ok": True, "data": auth.sms_login(b.get("phone"), b.get("code"))})

            if path == "/api/auth/face/enroll":
                auth.face_enroll(b.get("phone"), b.get("descriptor"), b.get("frames"))
                return self._json({"ok": True, "data": {"enrolled": True}})

            if path == "/api/auth/face/login":
                return self._json({"ok": True, "data": auth.face_verify(b.get("phone"), b.get("descriptor"))})

            if path == "/api/auth/face/confirm":
                phone = self._phone()
                if not phone:
                    return self._err("登录已过期，请重新登录", 401)
                r = auth.face_verify(phone, b.get("descriptor"))
                return self._json({"ok": True, "data": {"trade_ticket": r["trade_ticket"],
                                                        "similarity": r["similarity"],
                                                        "channel": "face"}})

            if path == "/api/auth/sms/confirm":
                phone = self._phone()
                if not phone:
                    return self._err("登录已过期，请重新登录", 401)
                return self._json({"ok": True, "data": auth.sms_ticket(phone, b.get("code"))})

            if path == "/api/auth/logout":
                return self._json(auth.logout(self._token()))

            if path == "/api/watch/add":
                phone = self._phone()
                if not phone:
                    return self._err("登录已过期", 401)
                pos = watch.add_position(phone, b.get("code"), b.get("shares"),
                                         b.get("cost"), b.get("buy_date"), b.get("note"))
                return self._json({"ok": True, "data": pos})

            if path == "/api/watch/remove":
                phone = self._phone()
                if not phone:
                    return self._err("登录已过期", 401)
                return self._json({"ok": True, "data": watch.remove_position(phone, b.get("id"))})

            if path == "/api/watch/close":
                phone = self._phone()
                if not phone:
                    return self._err("登录已过期", 401)
                return self._json({"ok": True, "data": watch.close_position(phone, b.get("id"), b.get("price"))})

            if path == "/api/watch/capital":
                phone = self._phone()
                if not phone:
                    return self._err("登录已过期", 401)
                return self._json({"ok": True, "data": watch.set_capital(phone, b.get("capital"))})

            if path == "/api/access/add":
                phone = self._phone()
                if not phone:
                    return self._err("登录已过期", 401)
                if not access.is_admin(phone):
                    return self._err("只有管理员可以管理白名单", 403)
                return self._json({"ok": True, "data": access.add(b.get("phone"), b.get("note"))})

            if path == "/api/access/reset":
                phone = self._phone()
                if not phone:
                    return self._err("登录已过期", 401)
                if not access.is_admin(phone):
                    return self._err("只有管理员可以管理白名单", 403)
                return self._json({"ok": True, "data": access.reset_code(b.get("phone"))})

            if path == "/api/access/remove":
                phone = self._phone()
                if not phone:
                    return self._err("登录已过期", 401)
                if not access.is_admin(phone):
                    return self._err("只有管理员可以管理白名单", 403)
                return self._json({"ok": True, "data": access.remove(b.get("phone"))})

            if path == "/api/notify/config":
                phone = self._phone()
                if not phone:
                    return self._err("登录已过期", 401)
                return self._json({"ok": True, "data": notify.save_config(phone, b)})

            if path == "/api/notify/test":
                phone = self._phone()
                if not phone:
                    return self._err("登录已过期", 401)
                return self._json({"ok": True, "data": notify.test(phone)})

            if path == "/api/scan/start":
                phone = self._phone()
                if not phone:
                    return self._err("登录已过期", 401)
                if not access.is_admin(phone):
                    return self._err("只有管理员可以触发全市场扫描", 403)
                limit = b.get("limit")
                return self._json({"ok": True, "data": screen.start_async(limit)})

            if path == "/api/order":
                phone = self._phone()
                if not phone:
                    return self._err("登录已过期", 401)
                # 无论模拟还是实盘，都必须先核销一次性交易票据（人脸/短信二次确认）
                auth.consume_ticket(b.get("ticket"))
                order = broker.place_order(phone, b.get("code"), b.get("side"), b.get("shares"))
                return self._json({"ok": True, "data": order})

            if path.startswith("/api/"):
                return self._err("接口不存在", 404)
            return self._err("不支持的请求", 404)
        except ValueError as e:
            self._err(e, 400)
        except Exception as e:
            traceback.print_exc()
            self._err("服务端异常：%s" % e, 500)

    # ---------- 静态文件 ----------
    def _static(self, rel):
        rel = urllib.parse.unquote(rel).lstrip("/") or "login.html"
        safe = posixpath.normpath(rel).replace("\\", "/")
        if safe.startswith("../") or safe.startswith("/") or ":" in safe:
            return self._err("非法路径", 400)
        full = os.path.join(PUBLIC, safe)
        if not os.path.isfile(full):
            return self._send(404, "404 Not Found", "text/plain; charset=utf-8")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            self._send(200, f.read(), ctype)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.getenv("PORT", "3000")))
    ap.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    a = ap.parse_args()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    watch.start()
    threading.Thread(target=universe.ensure, kwargs={"background": True}, daemon=True).start()
    print("=" * 62)
    print("  复利引擎 Quant Compound Engine · 本地服务已启动")
    print("  地址: http://%s:%d" % (a.host, a.port))
    print("  模式: 行情=腾讯/东财L1延时 | 交易=平台内模拟撮合 | 登录=手机号+人脸")
    print("  全市场: 标的清单后台预热（约 5900 只），扫描结果见 data/scan.json")
    print("  盯盘: 交易时段每 %d 秒刷新持仓，触发止损/止盈即推送微信（WATCH_POLL 可改）" % watch.CFG["poll"])
    print("  可用环境变量: DEV_MODE=1 PORT HOST DATA_DIR WATCH_POLL")
    print("=" * 62)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        srv.shutdown()


if __name__ == "__main__":
    main()

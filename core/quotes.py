# -*- coding: utf-8 -*-
"""实时行情与日K线数据层（腾讯财经为主，新浪财经兜底）

- 实时快照：https://qt.gtimg.cn/q=sh600519,sz000333   （约 3~5 秒级刷新，Level-1 延时行情）
- 日K前复权：https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh600519,day,,,320,qfq
- 兜底快照：https://hq.sinajs.cn/list=sh600519 （需 Referer）

说明：免费公开行情接口仅用于个人研究，不含 Level-2 与逐笔数据；
如需券商级实时行情，请把 DATA_PROVIDER 换成 iFinD / 券商行情网关（见 README 的接入点）。
"""
import json
import threading
import time
import urllib.request
import urllib.error

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
QUOTE_TTL = 3.0
KLINE_TTL = 60.0

_q_cache = {}
_k_cache = {}
_lock = threading.Lock()


def norm(code):
    """把 600519 / sh600519 / 600519.SH 统一成腾讯 symbol"""
    c = str(code).strip().lower()
    if c.startswith(("sh", "sz", "bj")):
        return c
    if "." in c:
        num, mk = c.split(".")[0], c.split(".")[1].upper()
        return {"SH": "sh", "SZ": "sz", "BJ": "bj"}.get(mk, "sh") + num
    if c.startswith(("60", "68", "51", "58", "11", "5")):
        return "sh" + c
    if c.startswith(("00", "30", "12", "15", "16", "18")):
        return "sz" + c
    if c.startswith(("8", "4", "9")):
        return "bj" + c
    return "sh" + c


def display_code(sym):
    """sh600519 -> 600519.SH"""
    return sym[2:] + "." + sym[:2].upper()


def _http(url, referer=None, timeout=8):
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    return urllib.request.urlopen(req, timeout=timeout).read()


def _parse_tencent(sym, payload):
    body = payload.split('="', 1)[1].rstrip('";\n')
    f = body.split("~")
    if len(f) < 35:
        return None
    def num(idx, d=0.0):
        try:
            return float(f[idx])
        except (ValueError, IndexError):
            return d
    return {
        "symbol": sym,
        "code": display_code(sym),
        "name": f[1],
        "price": num(3),
        "prev_close": num(4),
        "open": num(5),
        "volume": int(num(6)),          # 手
        "time": f[30] if len(f) > 30 else "",
        "change": num(31),
        "change_pct": num(32),
        "high": num(33),
        "low": num(34),
        "amount": num(37) * 1e4,        # 万元 -> 元
        "turnover": num(38),            # 换手率 %
        "pe": num(39),
        "amplitude": num(43),
        "float_cap": num(44),           # 亿元
        "total_cap": num(45),           # 亿元
        "pb": num(46),
        "limit_up": num(47),
        "limit_down": num(48),
        "source": "tencent",
    }


def _parse_sina(sym, payload):
    body = payload.split('="', 1)[1].rstrip('";\n')
    f = body.split(",")
    if len(f) < 10 or not f[0]:
        return None
    def num(idx):
        try:
            return float(f[idx])
        except (ValueError, IndexError):
            return 0.0
    price, prev = num(3), num(2)
    return {
        "symbol": sym, "code": display_code(sym), "name": f[0],
        "price": price, "prev_close": prev, "open": num(1),
        "volume": int(num(8) / 100), "time": (f[30] + f[31]) if len(f) > 31 else "",
        "change": round(price - prev, 2),
        "change_pct": round((price / prev - 1) * 100, 2) if prev else 0.0,
        "high": num(4), "low": num(5), "amount": num(9),
        "turnover": 0, "pe": 0, "amplitude": 0,
        "float_cap": 0, "total_cap": 0, "pb": 0,
        "limit_up": round(prev * 1.1, 2), "limit_down": round(prev * 0.9, 2),
        "source": "sina",
    }


def fetch_quotes(codes):
    """批量实时快照，返回 {display_code: quote}"""
    syms = [norm(c) for c in codes]
    now = time.time()
    out, miss = {}, []
    with _lock:
        for s in syms:
            hit = _q_cache.get(s)
            if hit and now - hit[0] < QUOTE_TTL:
                out[hit[1]["code"]] = hit[1]
            else:
                miss.append(s)
    if not miss:
        return out

    fetched = {}
    try:
        raw = _http("https://qt.gtimg.cn/q=" + ",".join(miss)).decode("gbk", "ignore")
        for line in raw.split(";"):
            line = line.strip()
            if "=" not in line or not line.startswith("v_"):
                continue
            sym = line[2:line.index("=")]
            q = _parse_tencent(sym, line)
            if q:
                fetched[sym] = q
    except (urllib.error.URLError, OSError, ValueError):
        pass

    todo = [s for s in miss if s not in fetched]
    if todo:
        try:
            req_raw = _http("https://hq.sinajs.cn/list=" + ",".join(todo),
                            referer="https://finance.sina.com.cn").decode("gbk", "ignore")
            for line in req_raw.split(";"):
                line = line.strip()
                if "=" not in line or not line.startswith("var hq_str_"):
                    continue
                sym = line[len("var hq_str_"):line.index("=")]
                q = _parse_sina(sym, line)
                if q:
                    fetched[sym] = q
        except (urllib.error.URLError, OSError, ValueError):
            pass

    with _lock:
        for s, q in fetched.items():
            _q_cache[s] = (now, q)
            out[q["code"]] = q
    return out


def fetch_kline(code, days=300):
    """日K前复权，返回 (dates, open, high, low, close, volume[手])"""
    sym = norm(code)
    now = time.time()
    with _lock:
        hit = _k_cache.get(sym)
        if hit and now - hit[0] < KLINE_TTL and len(hit[1][0]) >= min(days, 120):
            return hit[1]

    url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,,%d,qfq"
           % (sym, max(days, 120)))
    raw = _http(url).decode("utf-8", "ignore")
    obj = json.loads(raw)
    node = obj.get("data", {}).get(sym) or {}
    rows = node.get("qfqday") or node.get("day") or []
    if not rows:
        raise RuntimeError("未获取到 %s 的日K数据" % sym)

    dates, o, h, l, c, v = [], [], [], [], [], []
    for r in rows[-days:]:
        try:
            dates.append(r[0])
            o.append(float(r[1]))
            c.append(float(r[2]))
            h.append(float(r[3]))
            l.append(float(r[4]))
            v.append(float(r[5]))
        except (ValueError, IndexError):
            continue
    data = (dates, o, h, l, c, v)
    with _lock:
        _k_cache[sym] = (now, data)
    return data

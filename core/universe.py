# -*- coding: utf-8 -*-
"""全市场 A 股清单与全市场实时行情（新浪财经公开接口 + 本地缓存，零第三方依赖）

- 标的清单：vip.stock.finance.sina.com.cn 的 Market_Center.getHQNodeData（node=hs_a，
  含沪深主板/创业板/科创板/北交所，约 5600 只），每天缓存到 data/universe.json。
- 全市场行情：同一接口支持「按任意字段排序 + 分页」，所以涨幅榜、成交额榜、分页浏览
  都是全市场口径，不是本地小池子。
- 搜索：在本地清单里按代码或名称模糊匹配，再用腾讯快照补最新价。

对外统一用 display code（600519.SH / 000001.SZ / 920000.BJ）。
"""
import json
import threading
import time
import urllib.request

from . import store

SINA_BASE = ("http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
             "Market_Center.getHQNodeData?page=%d&num=%d&sort=%s&asc=%d"
             "&node=hs_a&symbol=&_s_r_a=page")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/120.0.0.0 Safari/537.36")
REFERER = "http://finance.sina.com.cn"

# 前端排序键 -> 新浪排序字段
SORT_FIELDS = {
    "change_pct": "changepercent", "price": "trade", "amount": "amount",
    "volume": "volume", "turnover": "turnoverratio", "pe": "per", "pb": "pb",
    "total_cap": "mktcap", "float_cap": "nmc", "code": "symbol",
}
PAGE_TTL = 3.0          # 行情分页缓存（秒）

_db = store.Store("universe.json")
_lock = threading.RLock()
_mem = {"list": None, "day": "", "updated": ""}
_idx = {}
_pages = {}
_building = {"running": False, "done": 0, "total": 0, "error": ""}


def _reindex():
    global _idx
    _idx = {x["code"]: x for x in (_mem["list"] or [])}


def lookup(code):
    """按 display code 取名称/行业；没有就返回空壳"""
    want = display_of(code)
    ensure()
    hit = _idx.get(want)
    if hit:
        return dict(hit)
    return {"code": want, "name": "", "sector": ""}


def _http(url, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": REFERER})
    return urllib.request.urlopen(req, timeout=timeout).read()


def _num(v):
    if v in (None, "", "-"):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def sym_of(code):
    """600519 -> sh600519；000001 -> sz000001；920000 -> bj920000"""
    c = str(code).split(".")[0].strip()
    if c[:1] == "6":
        return "sh" + c
    if c[:1] in ("0", "3"):
        return "sz" + c
    return "bj" + c


def display_of(code):
    """600519 -> 600519.SH"""
    c = str(code).split(".")[0].strip()
    return c + "." + sym_of(c)[:2].upper()


def _sina_page(page=1, num=100, sort="symbol", asc=1):
    url = SINA_BASE % (page, num, sort, asc)
    last = None
    for i in range(3):
        try:
            raw = _http(url)
            txt = raw.decode("gbk", "ignore").strip()
            if not txt or txt in ("null", "[]"):
                return []
            return json.loads(txt)
        except Exception as e:      # 偶发限流/超时，退避重试
            last = e
            time.sleep(0.4 * (i + 1))
    if last:
        raise last
    return []


def _row_to_quote(r):
    sym = (r.get("symbol") or "").strip()
    code = display_of(r.get("code") or sym[2:])
    price = _num(r.get("trade"))
    prev = _num(r.get("settlement"))
    vol = _num(r.get("volume")) or 0.0
    return {
        "code": code,
        "symbol": sym,
        "name": (r.get("name") or "").strip(),
        "sector": "",
        "price": price,
        "change": _num(r.get("pricechange")),
        "change_pct": _num(r.get("changepercent")),
        "prev_close": prev,
        "open": _num(r.get("open")),
        "high": _num(r.get("high")),
        "low": _num(r.get("low")),
        "volume": int(vol / 100),                          # 股 -> 手
        "amount": _num(r.get("amount")) or 0.0,            # 元
        "turnover": _num(r.get("turnoverratio")),          # %
        "volume_ratio": None,
        "pe": _num(r.get("per")),
        "pb": _num(r.get("pb")),
        "total_cap": round((_num(r.get("mktcap")) or 0) / 1e4, 2),   # 万元 -> 亿元
        "float_cap": round((_num(r.get("nmc")) or 0) / 1e4, 2),
        "suspended": not price,
        "source": "sina",
        "ts": (r.get("ticktime") or "").strip(),
    }


def _today():
    return time.strftime("%Y-%m-%d")


def _build(force_day=""):
    """分页拉取全部 A 股清单并落盘（约 56 次请求，十几秒）"""
    with _lock:
        if _building["running"]:
            return
        _building.update({"running": True, "done": 0, "error": ""})
    try:
        rows, page = [], 1
        while page <= 120:
            part = _sina_page(page, 100, "symbol", 1)
            if not part:
                break
            rows.extend(part)
            _building["done"] = len(rows)
            page += 1
            time.sleep(0.06)
        items, seen = [], set()
        for r in rows:
            sym = (r.get("symbol") or "").strip()
            name = (r.get("name") or "").strip()
            if len(sym) < 8 or not name:
                continue
            code = display_of(r.get("code") or sym[2:])
            if code in seen:
                continue
            seen.add(code)
            items.append({"code": code, "name": name, "sector": ""})
        if len(items) < 1000:
            raise RuntimeError("清单条数异常：%d" % len(items))
        items.sort(key=lambda x: x["code"])
        day = force_day or _today()
        _db.set("universe", {"day": day, "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                             "count": len(items), "items": items})
        with _lock:
            _mem.update({"list": items, "day": day,
                         "updated": time.strftime("%Y-%m-%d %H:%M:%S")})
            _reindex()
        _building["total"] = len(items)
    except Exception as e:
        _building["error"] = str(e)
        raise
    finally:
        with _lock:
            _building["running"] = False


def ensure(force=False, background=False):
    """确保清单可用：优先内存 -> 磁盘 -> 现场拉取（跨天则后台刷新，不阻塞请求）"""
    if not force:
        with _lock:
            if _mem["list"] and _mem["day"] == _today():
                return _meta()
        obj = _db.get("universe") or {}
        items = obj.get("items") or []
        if len(items) >= 1000:
            with _lock:
                _mem.update({"list": items, "day": obj.get("day", ""),
                             "updated": obj.get("updated", "")})
                _reindex()
            if obj.get("day") != _today():
                threading.Thread(target=_build, daemon=True).start()
            return _meta()
    if background:
        threading.Thread(target=_build, daemon=True).start()
        return _meta()
    _build()
    return _meta()


def _meta():
    with _lock:
        return {
            "count": len(_mem["list"] or []),
            "day": _mem["day"],
            "updated": _mem["updated"],
            "building": _building["running"],
            "progress": {"done": _building["done"], "total": _building["total"],
                         "error": _building["error"]},
        }


def all_list():
    ensure()
    with _lock:
        return list(_mem["list"] or [])


def sectors():
    cnt = {}
    for x in all_list():
        if x.get("sector"):
            cnt[x["sector"]] = cnt.get(x["sector"], 0) + 1
    return sorted(cnt.items(), key=lambda kv: -kv[1])


def search(q, limit=30):
    """按代码/名称模糊搜索全市场标的（600519、茅台、300 都行）"""
    q = (q or "").strip().upper()
    if not q:
        return []
    hit = []
    for x in all_list():
        name = x["name"].upper()
        code = x["code"]
        if q in code or q in name:
            score = 0 if code.startswith(q) else (1 if name.startswith(q) else 2)
            hit.append((score, code, x))
    hit.sort(key=lambda t: (t[0], t[1]))
    return [x for _, _, x in hit[:limit]]


def _merge_live(row, q):
    """新浪负责全市场排序，当前页价格字段以腾讯快照为准"""
    merged = dict(row)
    for key in ("price", "change", "change_pct", "prev_close", "open", "high", "low",
                "volume", "amount", "turnover", "pe", "pb", "total_cap", "float_cap"):
        value = q.get(key)
        if key == "price" and not value:
            continue
        if value is not None:
            merged[key] = value
    full_ts = q.get("ts") or ""
    merged.update({
        "source": q.get("source") or "tencent",
        "ts": full_ts[11:] if len(full_ts) >= 19 else full_ts,
        "quote_time": full_ts,
        "suspended": not merged.get("price"),
    })
    return merged


def _with_live(data):
    """每次请求都刷新当前页快照，即使排行榜分页命中缓存也不返回旧价格"""
    from . import quotes

    out = dict(data)
    rows = out.get("rows") or []
    if not rows:
        out.update({"live_rows": 0, "quote_time": ""})
        return out
    try:
        live = quotes.fetch_quotes([r["code"] for r in rows])
    except Exception:
        live = {}
    merged = [_merge_live(r, live[r["code"]]) if r["code"] in live else dict(r) for r in rows]
    out["rows"] = merged
    out["live_rows"] = sum(1 for r in merged if r.get("quote_time"))
    out["quote_time"] = max((r.get("quote_time") or "" for r in merged), default="")
    out["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    out["source"] = ("腾讯财经 L1 快照 + 新浪全市场排序" if out["live_rows"]
                     else "新浪财经 L1 快照（个股快照暂未连接）")
    return out


def market_page(page=1, size=20, sort="change_pct", order="desc"):
    """全市场行情分页：新浪服务端排序，当前页腾讯快照实时补价"""
    page = max(1, int(page or 1))
    size = max(5, min(100, int(size or 20)))
    sort = sort if sort in SORT_FIELDS else "change_pct"
    order = "asc" if str(order).lower() == "asc" else "desc"
    key = (page, size, sort, order)
    now = time.time()
    with _lock:
        hit = _pages.get(key)
        if hit and now - hit[0] < PAGE_TTL:
            out = dict(hit[1])
            out["cached"] = True
            return _with_live(out)
    rows = _sina_page(page, size, SORT_FIELDS[sort], 0 if order == "desc" else 1)
    # 总条数取清单规模（新浪分页不返回 total）
    total = _meta()["count"] or 5581
    data = {
        "total": total,
        "page": page,
        "size": size,
        "pages": (total + size - 1) // size if total else 0,
        "sort": sort,
        "order": order,
        "rows": [_row_to_quote(r) for r in rows],
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source": "新浪财经 L1 延时行情",
        "cached": False,
    }
    with _lock:
        if len(_pages) > 400:
            _pages.clear()
        _pages[key] = (now, data)
    return _with_live(data)

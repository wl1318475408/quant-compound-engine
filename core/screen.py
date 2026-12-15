# -*- coding: utf-8 -*-
"""全市场收盘扫描：把 5000+ 只 A 股的日K算成五因子评分，落盘 data/scan.json

- 由 systemd timer 每个交易日 15:30 触发（见 deploy/quant-scan.timer），
  也可在页面点「立即扫描」或命令行 `python3 tools/scan_all.py` 手动跑。
- 断点续跑：按代码记录已完成项，进程中断后再次运行会跳过，不会从头再来。
- 同一时间只允许一个扫描进程，避免把行情源打爆。
"""
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import indicators, quotes, store, universe

_db = store.Store("scan.json")
_lock = threading.Lock()
_state = {"running": False, "done": 0, "total": 0, "failed": 0,
          "started": "", "error": "", "date": ""}
_cache = {"mtime": 0.0, "data": {}}

LAST_KEYS = ("close", "chg", "open", "high", "low", "amp",
             "ma5", "ma10", "ma20", "ma60", "rsi", "ret20", "ret60",
             "atr_pct", "bias20", "vr")


def _record(a):
    """只保留评分/交易计划/关键指标，体积足够小（约 1KB/只）"""
    L = a["last"]
    return {
        "code": a["code"], "name": a["name"], "sector": a["sector"],
        "date": L["date"], "close": L["close"], "chg": L["chg"],
        "score": a["score"], "grade": a["grade"], "plan": a["plan"],
        "signals": a["signals"][:6],
        "last": {k: L.get(k) for k in LAST_KEYS},
    }


def _load():
    """带 mtime 缓存地读 scan.json（服务端每次请求都读 5MB 太浪费）"""
    try:
        m = os.path.getmtime(_db.path)
    except OSError:
        return {}
    with _lock:
        if _cache["mtime"] == m and _cache["data"]:
            return _cache["data"]
    obj = _db.all()
    with _lock:
        _cache.update({"mtime": m, "data": obj})
    return obj


def _one(item):
    dates, o, h, l, c, v = quotes.fetch_kline(item["code"], 300)
    a = indicators.analyze(item["code"], item["name"], item["sector"], dates, o, h, l, c, v)
    return _record(a)


def run(limit=None, workers=4, delay=0.1, codes=None, progress=None):
    """同步执行全市场扫描；返回最终状态"""
    with _lock:
        if _state["running"]:
            return dict(_state)
        _state.update({"running": True, "done": 0, "total": 0, "failed": 0,
                       "started": time.strftime("%Y-%m-%d %H:%M:%S"), "error": ""})
    try:
        universe.ensure()
        pool = universe.all_list()
        if codes:
            want = {universe.display_of(c) for c in codes}
            pool = [x for x in pool if x["code"] in want]
        today = time.strftime("%Y-%m-%d")
        cur = _load().get("scan") or {}
        if cur.get("date") != today:
            cur = {"date": today, "items": {}, "finished_at": ""}
            _db.set("scan", cur)
            with _lock:
                _cache.update({"mtime": 0.0, "data": {"scan": cur}})
        items = cur.get("items") or {}
        todo = [x for x in pool if x["code"] not in items]
        if limit:
            todo = todo[:int(limit)]
        with _lock:
            _state["total"] = len(pool)
            _state["done"] = len(items)
            _state["date"] = today

        lock = threading.Lock()
        saved = {"n": 0}

        def flush():
            with lock:
                snap = dict(items)
            _db.set("scan", {"date": today, "items": snap, "finished_at": "",
                             "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                             "total": len(pool)})
            with _lock:
                _cache["mtime"] = 0.0

        def task(item):
            try:
                rec = _one(item)
            except Exception:
                with lock:
                    _state["failed"] += 1
                    _state["done"] += 1
                return
            with lock:
                items[rec["code"]] = rec
                _state["done"] += 1
                saved["n"] += 1
                need = saved["n"] % 60 == 0
            if need:
                flush()
            if delay:
                time.sleep(delay)

        with ThreadPoolExecutor(max_workers=max(1, int(workers))) as ex:
            list(ex.map(task, todo))

        flush()
        _db.set("scan", {"date": today, "items": dict(items),
                         "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                         "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                         "total": len(pool)})
        with _lock:
            _cache.update({"mtime": 0.0, "data": {}})
    except Exception as e:
        with _lock:
            _state["error"] = str(e)
    finally:
        with _lock:
            _state["running"] = False
        if progress:
            progress(dict(_state))
    return dict(_state)


def start_async(limit=None, workers=4):
    """页面「立即扫描」用：后台线程跑，不阻塞请求"""
    with _lock:
        if _state["running"]:
            return {"started": False, "reason": "已有扫描任务在跑", **status()}
    threading.Thread(target=run, kwargs={"limit": limit, "workers": workers},
                     daemon=True).start()
    return {"started": True, **status()}


def status():
    obj = _load().get("scan") or {}
    items = obj.get("items") or {}
    out = {
        "date": obj.get("date", ""),
        "done": len(items),
        "total": obj.get("total", 0) or universe._meta()["count"],
        "updated_at": obj.get("updated_at", ""),
        "finished_at": obj.get("finished_at", ""),
        "running": _state["running"],
        "started": _state["started"],
        "error": _state["error"],
    }
    return out


def top(n=100, min_score=0.0):
    """按综合评分排序，返回前 N 只（供榜单与前端矩阵使用）"""
    obj = _load().get("scan") or {}
    items = list((obj.get("items") or {}).values())
    items.sort(key=lambda x: -((x.get("score") or {}).get("total") or 0))
    rows = [x for x in items if ((x.get("score") or {}).get("total") or 0) >= min_score]
    return {
        "date": obj.get("date", ""),
        "updated_at": obj.get("updated_at", ""),
        "finished_at": obj.get("finished_at", ""),
        "scanned": len(items),
        "total": obj.get("total", 0),
        "rows": rows[:max(1, min(500, int(n or 100)))],
    }

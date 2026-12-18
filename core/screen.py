# -*- coding: utf-8 -*-
"""全市场收盘扫描：把 5000+ 只 A 股的日K算成五因子评分，落盘 data/scan.json

- 由 systemd timer 每个交易日 15:30 触发（见 deploy/quant-scan.timer），
  也可在页面点「立即扫描」或命令行 `python3 tools/scan_all.py` 手动跑。
- 断点续跑：按代码记录已完成项，进程中断后再次运行会跳过，不会从头再来。
- 同一时间只允许一个扫描进程，避免把行情源打爆。
"""
import os  # 导入 os 模块，用于取文件修改时间等系统操作
import threading  # 导入 threading 模块，提供互斥锁 Lock 与线程 Thread（类比 Java 的 Lock / Thread）
import time  # 导入 time 模块，提供 strftime 格式化时间、sleep 休眠
from concurrent.futures import ThreadPoolExecutor  # 从标准库导入线程池执行器（≈ Java 的 ExecutorService / ThreadPoolExecutor）

from . import indicators, quotes, store, universe  # 从当前包导入四个模块（前面的点号表示同级包）：指标计算 indicators、行情抓取 quotes、数据存储 store、股票池 universe

_db = store.Store("scan.json")  # 模块级全局变量（下划线开头是「私有」约定，≈ Java 的 private static）：创建读写 scan.json 文件的存储对象
_lock = threading.Lock()  # 模块级互斥锁，保护下面 _state、_cache 的跨线程读写（≈ Java 的 synchronized / ReentrantLock）
_state = {"running": False, "done": 0, "total": 0, "failed": 0,
          "started": "", "error": "", "date": ""}  # 扫描状态字典（dict ≈ Java 的 HashMap）；False 首字母大写，相当于 Java 的 false；这里记录是否在跑、已完成/总数/失败数、开始时间、错误信息、扫描日期
_cache = {"mtime": 0.0, "data": {}}  # scan.json 的内存缓存字典：mtime 是文件最后修改时间戳，data 是文件内容（{} 表示空字典）

LAST_KEYS = ("close", "chg", "open", "high", "low", "amp",
             "ma5", "ma10", "ma20", "ma60", "rsi", "ret20", "ret60",
             "atr_pct", "bias20", "vr")  # 元组 tuple（≈ Java 的不可变数组/record）：记录每只股票要保留的关键指标字段名（收盘、涨跌、开高低、振幅、5/10/20/60日均线、RSI、20/60日涨幅、ATR百分比、20日乖离率、量比）；圆括号内可跨行书写，不需要续行符


def _record(a):  # 定义模块内私有函数 _record（def ≈ Java 的方法声明，用缩进代替大括号）；实参 a 是 analyze() 返回的完整分析结果字典
    """只保留评分/交易计划/关键指标，体积足够小（约 1KB/只）"""
    L = a["last"]  # 用键 "last" 从字典 a 中取出最新一根K线的指标字典，赋给局部变量 L
    return {  # 返回一个新字典（多行字典字面量）
        "code": a["code"], "name": a["name"], "sector": a["sector"],  # 保留股票代码、名称、所属板块
        "date": L["date"], "close": L["close"], "chg": L["chg"],  # 保留最新交易日、收盘价、涨跌幅
        "score": a["score"], "grade": a["grade"], "plan": a["plan"],  # 保留综合评分、评级、交易计划（含目标价/止损价等）
        "signals": a["signals"][:6],  # 只取信号列表前 6 条：list[起始:结束] 是切片，省略结束表示到末尾（≈ Java 的 subList(0, 6)，但越界也不报错）
        "last": {k: L.get(k) for k in LAST_KEYS},  # 字典推导式（≈ Java Stream 的 map + collect 成 Map）：遍历 LAST_KEYS 中每个键 k，映射为 L.get(k)；get 取不到时返回 None（≈ null）而不抛异常
    }  # 结束字典字面量


def _load():  # 定义私有函数 _load：读取 scan.json，并用文件修改时间做缓存
    """带 mtime 缓存地读 scan.json（服务端每次请求都读 5MB 太浪费）"""
    try:  # try 开始异常保护块（try/except ≈ Java 的 try/catch）
        m = os.path.getmtime(_db.path)  # 调用 os.path.getmtime：实参 _db.path 是 scan.json 的文件路径，返回该文件最后修改时间戳（浮点秒数），赋给 m
    except OSError:  # 捕获 OSError（≈ Java 的 catch (IOException e)）：文件不存在或无权限时走这里
        return {}  # 返回空字典，表示还没有任何扫描结果
    with _lock:  # with 语句获取锁并自动释放（with ≈ Java 的 try-with-resources）：进入块时加锁、离开块时解锁
        if _cache["mtime"] == m and _cache["data"]:  # and ≈ Java 的 &&：文件修改时间没变 且 缓存数据非空（空字典在条件中为假）
            return _cache["data"]  # 直接返回缓存内容，避免重复解析磁盘文件
    obj = _db.all()  # 调用存储对象的 all() 方法（无实参），读取整个 scan.json 并解析成 Python 字典对象，赋给 obj
    with _lock:  # 再次加锁，防止多线程同时改缓存
        _cache.update({"mtime": m, "data": obj})  # 调用字典的 update 方法：用 {"mtime":..., "data":...} 批量更新缓存中对应的键值
    return obj  # 返回刚读取的内容


def _one(item):  # 定义私有函数 _one：处理单只股票；实参 item 是股票池中的信息字典（含 code、name、sector 等）
    dates, o, h, l, c, v = quotes.fetch_kline(item["code"], 300)  # 调用行情模块的 fetch_kline：实参 item["code"] 是股票代码、300 是取最近 300 根日K线；返回值把日期、开盘、最高、最低、收盘、成交量六个列表依次解包（≈ Java 的 record 逐字段取出）赋给六个变量
    a = indicators.analyze(item["code"], item["name"], item["sector"], dates, o, h, l, c, v)  # 调用指标模块的 analyze：实参依次为代码、名称、板块、日期序列、开盘价序列、最高价序列、最低价序列、收盘价序列、成交量序列；返回完整分析结果字典 a
    return _record(a)  # 调用 _record（实参 a 即上面的完整分析结果）精简后返回


def run(limit=None, workers=4, delay=0.1, codes=None, progress=None):  # 定义全市场扫描主函数；参数 limit 本次最多扫几只（None ≈ null，表示不限）、workers 并发线程数、delay 每只之间的休眠秒数、codes 指定股票代码列表、progress 进度回调函数
    """同步执行全市场扫描；返回最终状态"""
    with _lock:  # 加锁检查是否已有扫描在运行
        if _state["running"]:  # 若状态中 running 为真（True ≈ true），说明已有任务在跑
            return dict(_state)  # 调用 dict() 复制一份状态字典返回（不直接返回原对象，避免外部误改内部状态）
        _state.update({"running": True, "done": 0, "total": 0, "failed": 0,
                       "started": time.strftime("%Y-%m-%d %H:%M:%S"), "error": ""})  # 批量更新状态：标记运行中、计数清零、用 time.strftime 按给定格式生成当前时间字符串作为开始时间（≈ SimpleDateFormat）、清空错误信息
    try:  # 开始异常保护块（try/except ≈ try/catch）
        universe.ensure()  # 调用股票池模块的 ensure()（无实参），确保本地股票池数据已就绪
        pool = universe.all_list()  # 调用 all_list()（无实参）取得全部股票信息列表（list ≈ Java 的 ArrayList）
        if codes:  # if 判断 codes 是否为真（非空列表且非 None）
            want = {universe.display_of(c) for c in codes}  # 集合推导式（≈ Stream map + collect(toSet)）：对 codes 中每个 c 调用 universe.display_of 转成规范代码，收集为集合 want（set ≈ HashSet，查找 O(1)）
            pool = [x for x in pool if x["code"] in want]  # 列表推导式（≈ Stream filter + collect(toList)）：只保留代码在 want 集合中的股票；in ≈ Java 的 contains
        today = time.strftime("%Y-%m-%d")  # 调用 time.strftime 生成今天的日期字符串（格式 YYYY-MM-DD）赋给 today
        cur = _load().get("scan") or {}  # 调用 _load() 读结果，取其中 "scan" 键；若为 None 或空则用 {} 兜底（or ≈「左侧为假就取右侧」）
        if cur.get("date") != today:  # 若已有结果的日期不是今天（!= 同 Java）
            cur = {"date": today, "items": {}, "finished_at": ""}  # 新建当天空白结果：日期、空明细字典、未完成标记
            _db.set("scan", cur)  # 调用存储对象 set 方法落盘：实参 "scan" 是键名、cur 是要写入的内容
            with _lock:  # 加锁更新内存缓存
                _cache.update({"mtime": 0.0, "data": {"scan": cur}})  # 把缓存时间戳归零（强制下次重读磁盘），并同步缓存内容
        items = cur.get("items") or {}  # 取出明细字典 items（没有就用空字典兜底）
        todo = [x for x in pool if x["code"] not in items]  # 列表推导式过滤：只留下尚未扫描过的股票（not in ≈ !contains），实现断点续跑
        if limit:  # 若指定了上限 limit（非 None 且非 0）
            todo = todo[:int(limit)]  # 切片取待办列表前 limit 个（int(limit) 转整数）；省略起始下标表示从头开始
        with _lock:  # 加锁写入全局状态
            _state["total"] = len(pool)  # 调用 len() 求列表长度（≈ Java 的 size()），记录总目标数
            _state["done"] = len(items)  # 已完成数 = 已有明细条数
            _state["date"] = today  # 记录本次扫描日期

        lock = threading.Lock()  # 函数内局部互斥锁，保护 items、计数等共享数据（与全局 _lock 分开，减小锁竞争）
        saved = {"n": 0}  # 用字典包一个计数器（数字本身不可变，放进字典才能在嵌套函数里修改）；n 表示距离上次落盘后新增的条数

        def flush():  # 定义局部函数 flush：把当前 items 的快照写入磁盘
            with lock:  # 加锁拷贝，保证拷贝期间 items 不被其他线程改动
                snap = dict(items)  # 调用 dict() 浅拷贝一份 items 快照，赋给 snap
            _db.set("scan", {"date": today, "items": snap, "finished_at": "",
                             "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),  # 记录本次落盘的更新时间
                             "total": len(pool)})  # 调用存储的 set 写盘：键 "scan"，值是含日期、快照明细、未完成标记、更新时间、总数的新字典
            with _lock:  # 加锁修改缓存
                _cache["mtime"] = 0.0  # 缓存时间戳归零，让后续读取重新从磁盘加载

        def task(item):  # 定义局部函数 task：线程池中处理单只股票；实参 item 是股票池中的信息字典
            try:  # try/except ≈ try/catch
                rec = _one(item)  # 调用 _one 计算该股的精简结果记录 rec（实参 item 为股票信息）
            except Exception:  # 捕获任意 Exception（异常对象未命名），单只失败不影响整体扫描
                with lock:  # 加锁改计数
                    _state["failed"] += 1  # 失败数加 1（+= 同 Java）
                    _state["done"] += 1  # 已处理数加 1
                return  # 提前返回，跳过后续记录逻辑
            with lock:  # 加锁更新共享数据
                items[rec["code"]] = rec  # 以代码为键把结果存入明细字典（≈ HashMap.put）
                _state["done"] += 1  # 已处理数加 1
                saved["n"] += 1  # 新增计数加 1
                need = saved["n"] % 60 == 0  # 判断新增数是否为 60 的倍数（% 取模，== 相等比较，结果为布尔值），每 60 只落盘一次
            if need:  # 若需要落盘
                flush()  # 调用上面的 flush() 保存快照
            if delay:  # 若设置了间隔 delay（非 0）
                time.sleep(delay)  # 调用 time.sleep，实参 delay 是休眠秒数，让当前线程暂停以降低行情源压力

        with ThreadPoolExecutor(max_workers=max(1, int(workers))) as ex:  # with 创建线程池并自动关闭（≈ Java try-with-resources 的 ExecutorService）：max_workers 指定最大线程数，max(1, int(workers)) 保证至少 1 个；as ex 起别名
            list(ex.map(task, todo))  # 调用线程池的 map：把 task 函数并行应用到 todo 的每一项（≈ Stream 并行 map）；list() 会强制取完所有结果，从而阻塞等待全部任务完成

        flush()  # 全部处理完后再落盘一次
        _db.set("scan", {"date": today, "items": dict(items),
                         "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),  # 记录全部完成的时刻
                         "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),  # 记录最近更新时间
                         "total": len(pool)})  # 调用 _db.set 写入最终结果：键 "scan"，含日期、全部明细、完成时间、更新时间、总数
        with _lock:  # 加锁刷新缓存
            _cache.update({"mtime": 0.0, "data": {}})  # 缓存时间戳归零、内容清空，使下次读取重新加载最新文件
    except Exception as e:  # 捕获外层任意异常，异常对象绑定到变量 e
        with _lock:  # 加锁记录错误信息
            _state["error"] = str(e)  # 调用 str() 把异常转成字符串，存入错误字段
    finally:  # finally 块无论是否异常都会执行（≈ Java 的 finally）
        with _lock:  # 加锁
            _state["running"] = False  # 标记扫描已结束
        if progress:  # 若传入了进度回调函数 progress
            progress(dict(_state))  # 调用回调，实参是状态字典的拷贝，供调用方打印或推送进度
    return dict(_state)  # 调用 dict() 复制状态字典并返回


def start_async(limit=None, workers=4):  # 定义异步启动函数；参数 limit 本次最多扫几只（None ≈ null 表示不限）、workers 并发线程数
    """页面「立即扫描」用：后台线程跑，不阻塞请求"""
    with _lock:  # 加锁检查并读取状态
        if _state["running"]:  # 若已有扫描在跑
            return {"started": False, "reason": "已有扫描任务在跑", **status()}  # 返回字典：started 为 False（≈ false）、reason 是提示文字、**status() 把 status() 返回字典的所有键值展开合并进来（≈ Java 的 Map 合并/展开参数）
    threading.Thread(target=run, kwargs={"limit": limit, "workers": workers},
                     daemon=True).start()  # 创建后台线程（≈ new Thread）：target 是线程要执行的函数 run，kwargs 是以字典形式传给 run 的关键字实参 limit/workers，daemon=True 设为守护线程（主进程退出时自动结束）；再调用 start() 启动
    return {"started": True, **status()}  # 返回字典：started 为 True，并合并 status() 的结果


def status():  # 定义 status 函数：汇总并返回当前扫描状态
    obj = _load().get("scan") or {}  # 调用 _load() 读结果，取其中 "scan" 键，没有则用空字典兜底
    items = obj.get("items") or {}  # 取出明细字典 items（没有则空字典）
    out = {  # 构造要返回的状态字典 out
        "date": obj.get("date", ""),  # 扫描日期；get 第二个实参是缺省值（键不存在时返回，≈ Map.getOrDefault）
        "done": len(items),  # 已完成数量 = 明细条数
        "total": obj.get("total", 0) or universe._meta()["count"],  # 总目标数；结果里没记（0 在条件中为假）就退回用 universe._meta() 返回的元信息字典里的 count 字段
        "updated_at": obj.get("updated_at", ""),  # 最近一次落盘更新时间
        "finished_at": obj.get("finished_at", ""),  # 全部完成时间（未完成则为空串）
        "running": _state["running"],  # 当前是否正在扫描（内存状态）
        "started": _state["started"],  # 本次开始时间（内存状态）
        "error": _state["error"],  # 错误信息（内存状态）
    }  # 结束 out 字典
    return out  # 返回状态字典


def top(n=100, min_score=0.0):  # 定义 top 函数：取评分最高的前 n 只；参数 n 返回条数上限（默认 100）、min_score 最低总分门槛（默认 0.0）
    """按综合评分排序，返回前 N 只（供榜单与前端矩阵使用）"""
    obj = _load().get("scan") or {}  # 调用 _load() 读结果，取 "scan" 对象（没有则空字典）
    items = list((obj.get("items") or {}).values())  # 取 items 字典的所有值，并调用 list() 转成列表（.values() ≈ HashMap.values()）
    items.sort(key=lambda x: -((x.get("score") or {}).get("total") or 0))  # 调用列表的 sort 原地排序（默认升序）；key 是排序键函数，lambda x: ... 是匿名函数（≈ Java 的 lambda，x 是当前元素）；负号实现降序，层层 or 0 兜底防止字段缺失
    rows = [x for x in items if ((x.get("score") or {}).get("total") or 0) >= min_score]  # 列表推导式过滤：只保留总分 >= min_score 的项（>= 同 Java）
    return {  # 返回汇总字典
        "date": obj.get("date", ""),  # 扫描日期
        "updated_at": obj.get("updated_at", ""),  # 最近更新时间
        "finished_at": obj.get("finished_at", ""),  # 全部完成时间
        "scanned": len(items),  # 已扫描的股票总数
        "total": obj.get("total", 0),  # 计划扫描总数
        "rows": rows[:max(1, min(500, int(n or 100)))],  # 切片取前 k 条：min(500, ...) 封顶 500、max(1, ...) 保底 1，int(n or 100) 表示 n 为空/0 时取 100
    }  # 结束返回字典

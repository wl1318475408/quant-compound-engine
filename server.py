# -*- coding: utf-8 -*-
"""复利引擎 · 本地量化交易平台服务端（Python 3.9+ 标准库，零第三方依赖）

启动：python server.py [--port 3000]
访问：http://127.0.0.1:3000
"""
# 上面三引号包起来的是"模块文档字符串"(docstring)，相当于 Java 里给包/类写的说明文档，只是说明文字，不参与运行逻辑
import argparse  # 导入 argparse 模块：解析命令行参数（类似 Java 里手动解析 main(String[] args)）
import json  # 导入 json 模块：Python 对象与 JSON 字符串互转，类似 Java 的 Jackson
import mimetypes  # 导入 mimetypes 模块：按文件扩展名猜 MIME 类型（如 .html -> text/html），用于静态文件响应头
import os  # 导入 os 模块：路径拼接、读环境变量等系统操作
import posixpath  # 导入 posixpath 模块：以 Linux 风格（正斜杠 /）处理路径，用来规范化静态文件相对路径
import sys  # 导入 sys 模块：解释器相关功能，如标准输出 sys.stdout、模块搜索路径 sys.path
import threading  # 导入 threading 模块：多线程，本文件用到 Lock 互斥锁和 Thread 线程
import time  # 导入 time 模块：获取时间戳、格式化时间
import traceback  # 导入 traceback 模块：打印完整异常堆栈，类似 Java 的 e.printStackTrace()
import urllib.parse  # 导入 urllib.parse 模块：解析 URL 的路径和查询参数，以及 URL 解码
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # from 导入：从 http.server 模块只取两个类（类似 Java 的 import xxx.BaseHTTPRequestHandler），BaseHTTPRequestHandler=请求处理器基类，ThreadingHTTPServer=多线程 HTTP 服务器

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # 把本文件所在目录插入模块搜索路径最前面（类似 Java 启动时 -cp 加入当前目录）：os.path.abspath(__file__)=本文件的绝对路径，os.path.dirname(...)=取其所在目录，0=插到列表索引 0（最优先）；__file__ 是 Python 内置变量，表示当前脚本文件路径

from core import (access, auth, broker, indicators, notify, quotes,  # noqa: E402
                  screen, universe, watch)
# 上一行是一个被拆成两行的 from 导入：括号 (...) 让 import 可以跨行书写（Python 特有，Java 不能用括号续行）；从同目录 core 包导入 9 个模块，access=白名单/权限，auth=登录认证，broker=模拟交易，indicators=技术指标，notify=消息通知，quotes=行情，screen=全市场扫描，universe=股票清单，watch=盯盘；行尾 # noqa: E402 是给代码检查工具的指令（忽略"import 不在文件顶部"的告警），不是运行代码

BASE = os.path.dirname(os.path.abspath(__file__))  # 取本文件所在目录的绝对路径（实参 __file__ 经 abspath 转绝对路径，再经 dirname 取目录），存入全局常量 BASE
PUBLIC = os.path.join(BASE, "public")  # 调用 os.path.join 拼接路径：实参 BASE=项目目录、"public"=子目录名；得到前端静态文件目录的完整路径，存入 PUBLIC

# ---------------- 标的池 ----------------
POOL = [  # 定义全局常量 POOL：list（类似 Java 的 ArrayList），每个元素是一个三元组 tuple（不可变，类似 Java 的 record），依次为 (代码, 名称, 行业)
    ("600519.SH", "贵州茅台", "食品饮料"), ("000333.SZ", "美的集团", "家用电器"),  # 两个三元组元组：("600519.SH"=代码, "贵州茅台"=名称, "食品饮料"=行业) 与 ("000333.SZ", "美的集团", "家用电器")
    ("002415.SZ", "海康威视", "计算机"), ("600036.SH", "招商银行", "银行"),  # 三元组：海康威视、招商银行及各自行业
    ("600276.SH", "恒瑞医药", "医药生物"), ("600900.SH", "长江电力", "公用事业"),  # 三元组：恒瑞医药、长江电力及各自行业
    ("601318.SH", "中国平安", "非银金融"), ("601899.SH", "紫金矿业", "有色金属"),  # 三元组：中国平安、紫金矿业及各自行业
    ("002594.SZ", "比亚迪", "汽车"), ("300750.SZ", "宁德时代", "电力设备"),  # 三元组：比亚迪、宁德时代及各自行业
    ("601138.SH", "工业富联", "电子"), ("300059.SZ", "东方财富", "非银金融"),  # 三元组：工业富联、东方财富及各自行业
    ("000858.SZ", "五粮液", "食品饮料"), ("601088.SH", "中国神华", "煤炭"),  # 三元组：五粮液、中国神华及各自行业
]
POOL_NAMES = {c: (n, s) for c, n, s in POOL}  # 字典推导式（类似 Java Stream 的 collect(toMap)）：遍历 POOL 每个三元组并解构为 c=代码、n=名称、s=行业，生成 dict（类似 HashMap<String, Object>），key=代码，value=(名称, 行业) 二元组

_analysis_cache = {"date": "", "ts": 0, "data": None}  # 全池分析结果的缓存 dict（类似 HashMap<String,Object>）："date"=交易日空串、"ts"=时间戳 0、"data"=None（相当于 Java 的 null），键值是混合类型，所以用 Object 类比
_cache_lock = threading.Lock()  # 创建互斥锁，保护 _analysis_cache 的并发读写（类似 Java 的 new ReentrantLock()；配合 with 自动加锁/解锁）

_onepiece = {}  # 空 dict（类似 new HashMap<>()）：缓存"单只股票按需分析"结果，key=展示用股票代码，value=(时间戳, 分析结果) 二元组
_onepiece_lock = threading.Lock()  # 保护 _onepiece 的互斥锁


def analyze_one(code):  # 定义模块级函数（相当于 Java 的 static 方法，没有 self）；def 是定义函数关键字，参数 code=外部传入的股票代码字符串；行尾冒号相当于 Java 的左大括号 {，函数体靠缩进表示
    """按需分析任意一只 A 股（全市场搜索/点击进来时用），结果缓存 60 秒"""  # 函数文档字符串（docstring），相当于方法上的 Javadoc 注释，用三引号包裹的一行文字
    sym = quotes.norm(code)  # 调用 quotes 模块的 norm 方法，实参 code=用户传入的原始股票代码；作用：规范成标准代码格式，返回值存入变量 sym
    code = quotes.display_code(sym)  # 调用 quotes 模块的 display_code 方法，实参 sym=上一步规范化后的代码；作用：转成展示/缓存用代码（如 600519.SH），返回值重新赋给 code
    now = time.time()  # 调用 time 模块的 time 方法（无实参），返回当前 Unix 时间戳（秒，浮点数），存入 now
    with _onepiece_lock:  # with 语句：进入缩进块前自动获取锁，离开时自动释放（相当于 Java 的 try { lock.lock(); ... } finally { lock.unlock(); }）；行尾冒号=左大括号
        hit = _onepiece.get(code)  # 调用 dict 的 get 方法，实参 code=股票代码（作为 key）；查到返回 (时间戳, 结果) 元组，查不到返回 None（不会抛异常，类似 Java Map.get）
        if hit and now - hit[0] < 60:  # 条件：hit 非空 且 当前时间戳 now 减去缓存时间 hit[0]（元组第 0 个元素，Python 用下标 [] 取元素）小于 60 秒
            return hit[1]  # 缓存未过期：返回 hit[1]（元组第 1 个元素，即缓存的分析结果 dict），函数结束

    live = {}  # 初始化空 dict（类似 new HashMap<>()）：稍后存实时行情快照
    try:  # try 块开始（类似 Java 的 try { ... }），下面的缩进块是"可能出错的代码"
        live = quotes.fetch_quotes([code])  # 调用 quotes.fetch_quotes 方法，实参是 [code]=只包含一个代码的 list（类似 ArrayList）；作用：批量拉取实时行情，返回 dict（key=代码，value=行情 dict），存入 live
    except Exception:  # 捕获任意 Exception 异常（类似 Java 的 catch (Exception e)，这里不写 as e 表示不关心异常对象）；缩进块是异常后要执行的代码
        pass  # pass 是 Python 的空语句占位符（类似 Java 里一对空大括号 {} 或空 ;），表示这里什么都不做，吞掉异常继续往下走

    q = live.get(code) or {}  # 调用 live 的 get 方法，实参 code=股票代码，取该股行情；`or {}` 表示取到 None/空值时兜底为空 dict（and/or 短路求值，类似 Java 的 Optional.orElse(new HashMap<>())）
    info = universe.lookup(code)  # 调用 universe 模块的 lookup 方法，实参 code=股票代码；作用：在股票基本资料库查该股信息，返回 dict 存入 info
    name = info.get("name") or q.get("name") or code  # 依次取资料里的 name、行情里的 name、最后兜底用代码本身；`a or b or c` 返回第一个"非空/真值"的表达式（类似 Java 的 optional 链式默认值）
    sector = info.get("sector") or ""  # 取所属行业板块，取不到则兜底为空字符串 ""（空串在 Python 中为假值）

    dates, o, h, l, c, v = quotes.fetch_kline(code, 300)  # 调用 quotes.fetch_kline 方法，实参 code=股票代码、300=拉取最近 300 根日K；返回 6 个元素的元组，用"解构赋值"一次性拆给 6 个变量（类似把 record 拆成 6 个字段）：dates=日期列表，o=开盘价列表，h=最高价列表，l=最低价列表，c=收盘价列表，v=成交量列表
    stock = indicators.analyze(code, name, sector, dates, o, h, l, c, v)  # 调用 indicators.analyze 方法，实参共 9 个、按位置依次对应：code=股票代码、name=股票名称、sector=行业板块、dates=日期列表、o=开盘列表、h=最高列表、l=最低列表、c=收盘列表、v=成交量列表；作用：计算技术指标与综合评分，返回分析结果 dict 存入 stock
    if q:  # 如果 q 非空（成功取到实时行情），执行缩进块里的字段覆盖逻辑
        if q.get("price"):  # 调用 dict 的 get 方法，实参 "price"=字段名，若最新价存在且非 0 则成立
            stock["last"]["close"] = q["price"]  # 用实时最新价覆盖最后一根K线的收盘价；stock["last"]["close"] 是两层 dict 连续下标取值（类似 map.get("last").get("close")）
        stock["last"]["chg"] = q.get("change_pct") or stock["last"]["chg"]  # 用实时涨跌幅 change_pct 覆盖最后一个涨跌幅，取不到则保留原值 stock["last"]["chg"]
        stock["last"]["open"] = q.get("open") or stock["last"]["open"]  # 用实时开盘价覆盖，取不到（None/0）则保留原开盘价
        stock["last"]["high"] = q.get("high") or stock["last"]["high"]  # 用实时最高价覆盖，取不到则保留原最高价
        stock["last"]["low"] = q.get("low") or stock["last"]["low"]  # 用实时最低价覆盖，取不到则保留原最低价
        stock["quote"] = q  # 把整份实时行情 dict 挂到分析结果的 "quote" 字段上，方便前端展示
        if stock["plan"].get("lot_cost") and q.get("price"):  # 两个条件都成立：交易计划 plan 里有 lot_cost（一手成本）字段且非 0，且实时行情有 price（最新价）
            stock["plan"]["lot_cost"] = round(q["price"] * 100, 0)  # 调用内置函数 round 做四舍五入，实参 q["price"] * 100=最新价乘 100（A股一手=100股）、0=保留 0 位小数；返回值重新赋给一手成本字段
    with _onepiece_lock:  # 再次加锁（with 自动获取/释放），准备写缓存
        if len(_onepiece) > 800:  # 调用内置函数 len 计算 dict 中键值对数量（类似 Map.size()），大于 800 时
            _onepiece.clear()  # 调用 dict 的 clear 方法（无实参）清空所有缓存，防止内存无限增长（类似 Map.clear()）
        _onepiece[code] = (now, stock)  # 写入缓存：key=code，value=(now, stock) 二元组（tuple 类似 Java 的不可变 record）；dict 赋值等价于 hashMap.put(code, tuple)
    return stock  # 返回分析结果 dict，函数结束


def build_analysis(force=False):  # 定义函数，参数 force 带默认值 False（类似 Java 的默认参数/重载，不传时取 False；True/False 首字母大写，对应 Java 的 true/false）；force=是否强制刷新缓存
    """拉取全池日K -> 计算指标与评分，按交易日缓存 60 秒"""  # 函数文档字符串（相当于 Javadoc）
    with _cache_lock:  # 加锁访问缓存（with 自动获取/释放，类似 try-finally 包住 lock/unlock）
        now = time.time()  # 调用 time.time()（无实参）取当前时间戳，存入 now
        if not force and _analysis_cache["data"] and now - _analysis_cache["ts"] < 60:  # 三个条件同时成立：not force=不强制刷新、缓存里 data 非空、当前时间与缓存时间戳 _analysis_cache["ts"] 相差小于 60 秒
            return _analysis_cache["data"]  # 命中缓存：直接返回缓存的数据 dict（提前 return，相当于 Java 的 if (...) return ...），跳过后面所有重算

    stocks, errors = [], []  # 多元赋值：同时创建两个空 list（stocks 存成功的个股，errors 存失败的记录），等价于 stocks = []; errors = []
    for code, name, sector in POOL:  # 增强 for-each 循环（类似 Java 的 for (var x : POOL)）；POOL 每个元素是三元组，这里用解构一次性取出 code=代码、name=名称、sector=行业
        try:  # try 块开始：单只股票的拉取/分析可能抛异常
            dates, o, h, l, c, v = quotes.fetch_kline(code, 300)  # 调用 quotes.fetch_kline，实参 code=股票代码、300=取最近 300 根日K；返回的 6 元组解构为 dates=日期列表与 o/h/l/c/v=开/高/低/收/量列表
            stocks.append(indicators.analyze(code, name, sector, dates, o, h, l, c, v))  # 内层调用 indicators.analyze：实参 code=代码、name=名称、sector=行业、dates/o/h/l/c/v=上面取到的六个列表，返回该股分析结果 dict；外层调用 stocks 这个 list 的 append 方法，实参=该结果，追加到列表末尾（类似 ArrayList.add）
        except Exception as e:  # 单只失败不影响整体  ← 捕获任意 Exception 并绑定到变量 e（类似 Java 的 catch (Exception e)）
            errors.append({"code": code, "error": str(e)})  # 调用 errors 这个 list 的 append 方法（实参是一个 dict）："code"=当前股票代码、"error"=str(e) 把异常转成字符串；记录后继续下一轮循环

    stocks.sort(key=lambda x: -x["score"]["total"])  # 调用 list 的 sort 方法就地排序（类似 Collections.sort）；关键字实参 key=一个 lambda 匿名函数（类似 Java 的 x -> ...），形参 x 是列表中的每个个股 dict，返回 -x["score"]["total"] 即总分取负，实现按总分从高到低降序
    try:  # try 块开始：批量拉实时行情可能失败
        live = quotes.fetch_quotes([s["code"] for s in stocks])  # 调用 quotes.fetch_quotes，实参是列表推导式（类似 Java Stream 的 .map(...).collect(...)）：遍历 stocks 中每个 s，取 s["code"] 组装成代码列表；返回实时行情 dict 存入 live
    except Exception:  # 捕获任意异常（不关心异常对象）
        live = {}  # 拉取失败时兜底为空 dict，保证后面循环里 .get 不报错
    for s in stocks:  # 增强 for-each：遍历排序后的每个个股 dict，变量为 s
        q = live.get(s["code"])  # 调用 live 的 get 方法，实参 s["code"]=该股代码，取出对应实时行情；没有则返回 None
        if q:  # 若取到了实时行情
            s["last"]["close"] = q["price"] or s["last"]["close"]  # 收盘价优先取实时价 q["price"]，为空则保留原收盘价
            s["last"]["chg"] = q["change_pct"]  # 用实时涨跌幅覆盖最后一个涨跌幅字段
            s["last"]["open"] = q["open"]  # 用实时开盘价覆盖
            s["last"]["high"] = q["high"] or s["last"]["high"]  # 最高价优先取实时值，为空保留原值
            s["last"]["low"] = q["low"] or s["last"]["low"]  # 最低价优先取实时值，为空保留原值
            s["quote"] = q  # 把实时行情 dict 挂到该股分析结果的 "quote" 字段
            if s["plan"].get("lot_cost"):  # 若交易计划 dict 里的 lot_cost（一手成本）字段存在且非 0
                s["plan"]["lot_cost"] = round(q["price"] * 100, 0)  # 调用内置 round：实参 q["price"] * 100=最新价乘 100 股（一手）、0=保留 0 位小数；更新一手成本

    data = {  # 构造最终返回给前端的大 dict（类似组装一个 JSON 对象），赋值给 data
        "meta": {  # "meta" 字段：元信息子 dict
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),  # 调用 time.strftime，实参 "%Y-%m-%d %H:%M:%S"=时间格式串（未传时间元组时默认格式化当前本地时间），返回形如 2026-01-01 09:30:00 的字符串
            "last_trade_date": max((s["last"]["date"] for s in stocks), default=""),  # 调用内置函数 max 求最大值：实参是生成器表达式（类似 Java Stream 的惰性 map），遍历每只股票取 s["last"]["date"]（最后交易日）；default="" 表示集合为空时返回空串，避免报错；即取全池最新的交易日
            "count": len(stocks),  # 调用内置 len 取 stocks 列表长度（类似 List.size()），即成功分析的股票数
            "pool_errors": errors,  # 把失败记录列表 errors 放进来
            "source": "腾讯财经 实时快照 + 前复权日K（Level-1 延时行情）",  # 数据来源说明文本（字符串原样保留）
        },
        "stocks": stocks,  # "stocks" 字段：排序并补完实时价后的个股分析结果列表
    }
    with _cache_lock:  # 再次加锁（with 自动获取/释放），准备更新缓存
        _analysis_cache.update({"ts": now, "data": data})  # 调用 dict 的 update 方法，实参 {"ts": now, "data": data} 是要合并的键值对：更新缓存时间戳 ts 与缓存数据 data（类似 Map.putAll）
    return data  # 返回组装好的数据 dict


class Handler(BaseHTTPRequestHandler):  # 定义类 Handler 并继承 BaseHTTPRequestHandler（类似 Java 的 class Handler extends BaseHTTPRequestHandler）；括号里写父类，Python 支持多继承；行尾冒号=左大括号 {
    server_version = "QuantCompound/1.0"  # 类属性（类似 Java 的 static 字段），HTTP 响应头 Server 会带上这个版本标识

    # ---------- 基础 ----------
    def log_message(self, fmt, *args):  # 重写父类方法：记录访问日志（父类默认写 stderr，这里改成自己输出）；self=当前实例，相当于 Java 的 this；fmt=日志格式字符串；*args 表示任意多个位置参数（类似 Java 的可变参数 Object... args），收集成一个 tuple
        sys.stdout.write("  %s\n" % (fmt % args))  # 调用 sys.stdout（标准输出流）的 write 方法，实参是 "  %s\n" % (fmt % args)：先用 % 运算符把格式串 fmt 与参数元组 args 格式化（类似 String.format），\n 是换行符，结果写入标准输出

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):  # 定义方法 _send：发送完整 HTTP 响应；self=this；code=HTTP 状态码；body=响应体（str 或 bytes）；ctype=Content-Type 响应头，默认值 "application/json; charset=utf-8"；extra=额外响应头 dict，默认值 None（相当于 null）
        if isinstance(body, str):  # 调用内置函数 isinstance 判断 body 是否为 str 类型（类似 Java 的 instanceof），是则进入缩进块
            body = body.encode("utf-8")  # 调用 str 的 encode 方法，实参 "utf-8"=编码方式，把字符串转成 bytes 字节串（HTTP 只能发字节，类似 Java 的 getBytes(UTF_8)）
        self.send_response(code)  # 调用父类方法 send_response，实参 code=状态码，写出 HTTP 状态行（如 HTTP/1.1 200 OK）
        self.send_header("Content-Type", ctype)  # 调用父类方法 send_header 写一个响应头：实参 "Content-Type"=头名、ctype=头值（如 application/json; charset=utf-8）
        self.send_header("Content-Length", str(len(body)))  # 再写响应头 Content-Length：实参 str(len(body)) = 先 len(body) 取字节长度、再 str 转成字符串，告诉客户端响应体有多少字节
        self.send_header("Cache-Control", "no-store")  # 写响应头 Cache-Control: no-store，禁止浏览器缓存接口响应
        for k, v in (extra or {}).items():  # 增强 for-each 遍历额外响应头：`extra or {}` 表示 extra 为 None 时用空 dict 兜底；.items() 返回 (键, 值) 二元组序列（类似 Java 的 Map.entrySet()），解构为 k=头名、v=头值
            self.send_header(k, v)  # 调用父类方法 send_header：实参 k=头名、v=头值，逐个写入额外响应头
        self.end_headers()  # 调用父类方法 end_headers（无实参），写出响应头结束的空行，响应头部分到此结束
        self.wfile.write(body)  # self.wfile 是底层输出流；调用其 write 方法，实参 body=字节串响应体，把内容发给客户端

    def _json(self, obj, code=200):  # 定义方法 _json：把对象序列化成 JSON 返回；self=this；obj=任意要转 JSON 的 Python 对象（dict/list 等）；code=HTTP 状态码，默认 200
        self._send(code, json.dumps(obj, ensure_ascii=False))  # 调用同类方法 _send（相当于 this._send）：第 1 个实参 code=状态码，第 2 个实参是 json.dumps(obj, ensure_ascii=False) 的结果——json.dumps 把 obj 转成 JSON 字符串（类似 Jackson writeValueAsString），ensure_ascii=False 让中文原样输出不转成 \uXXXX 转义；ctype 和 extra 用默认值

    def _err(self, msg, code=400):  # 定义方法 _err：返回统一格式的错误响应；self=this；msg=错误消息（可为字符串或异常对象）；code=HTTP 状态码，默认 400
        self._json({"ok": False, "error": str(msg)}, code)  # 调用 this._json：第 1 个实参是 dict {"ok": False, "error": str(msg)}（ok=False 表示失败，error=str(msg) 把消息统一转成字符串），第 2 个位置实参 code=状态码

    def _body(self):  # 定义方法 _body：读取并解析 POST 请求体里的 JSON；self=this，无其他参数
        n = int(self.headers.get("Content-Length") or 0)  # self.headers 是请求头 dict（大小写不敏感）；调用其 get 方法，实参 "Content-Length"=请求体字节数头名，取不到时 `or 0` 兜底；再用内置 int 把字符串转成整数存入 n
        if not n:  # 若 n 为 0（没有请求体）
            return {}  # 直接返回空 dict（类似 new HashMap<>()）
        raw = self.rfile.read(n)  # self.rfile 是请求输入流；调用其 read 方法，实参 n=要读取的字节数，返回 bytes 字节串存入 raw
        try:  # try 块开始：解析 JSON 可能失败
            return json.loads(raw.decode("utf-8"))  # 先调用 raw 的 decode 方法，实参 "utf-8"=按 UTF-8 把字节串解码成字符串；再调用 json.loads 把 JSON 字符串解析成 Python 对象（dict/list，类似 Jackson readValue），并作为返回值
        except ValueError:  # 捕获 ValueError（JSON 非法时 json.loads 会抛这个异常，类似 Java 的 JsonProcessingException）
            raise ValueError("请求体不是合法 JSON")  # raise 相当于 Java 的 throw：抛出一个新的 ValueError，实参是错误文案；异常向上冒泡到路由里的 except 统一处理

    def _token(self):  # 定义方法 _token：从请求头取出登录令牌；self=this
        t = self.headers.get("X-Token")  # 调用请求头 dict 的 get 方法，实参 "X-Token"=自定义令牌头名；取到存入 t，取不到是 None
        if t:  # 如果取到了非空令牌
            return t  # 直接返回该令牌，方法结束
        a = self.headers.get("Authorization") or ""  # 再取标准 Authorization 头（形如 "Bearer xxx"），取不到时 `or ""` 兜底为空串，存入 a
        return a[7:] if a.lower().startswith("bearer ") else None  # 三目表达式（相当于 Java 的 条件 ? 值1 : 值2）：a.lower() 转小写后，若以 "bearer "（7 个字符）开头则执行切片 a[7:] 取第 7 位之后的内容（Python 字符串切片，去掉 "Bearer " 前缀），否则返回 None

    def _phone(self):  # 定义方法 _phone：根据令牌查出当前登录用户的手机号；self=this
        s = auth.session_of(self._token())  # 调用 auth.session_of：实参 self._token()=本请求的登录令牌；作用：查该令牌对应的会话，返回会话 dict 或 None，存入 s
        return s["phone"] if s else None  # 三目表达式：s 存在则返回会话 dict 里的 "phone" 字段（手机号），否则返回 None，表示未登录

    # ---------- 路由 ----------
    def do_GET(self):  # 重写父类方法：所有 HTTP GET 请求都会进入这里；self=当前请求处理实例（this）
        try:  # try 块开始：整个 GET 路由逻辑统一兜底捕获异常
            u = urllib.parse.urlparse(self.path)  # 调用 urllib.parse.urlparse 解析请求路径 self.path（如 "/api/pool?refresh=1"），返回结果对象存入 u（含 path、query 等属性）
            path, qs = u.path, urllib.parse.parse_qs(u.query)  # 多元赋值：u.path=纯路径部分（不含 ? 及之后），urllib.parse.parse_qs(u.query) 把查询串解析成 dict，且每个 value 都是 list（如 {"refresh": ["1"]}），整体存入 qs

            if path == "/":  # 若访问根路径 "/"
                return self._static("login.html")  # 调用 this._static 返回静态文件，实参 "login.html"=相对 public 目录的文件名（登录页）
            if path == "/app":  # 若访问 "/app"
                return self._static("index.html")  # 调用 this._static 返回静态文件，实参 "index.html"=主应用页面
            if path == "/api/health":  # 健康检查接口
                return self._json({"ok": True, "ts": time.strftime("%Y-%m-%d %H:%M:%S")})  # 调用 this._json 返回 dict：ok=True 表示服务存活，ts=time.strftime 格式化的当前本地时间字符串（实参仅格式串，默认取当前时间）
            if path == "/api/me":  # 当前登录用户信息接口
                phone = self._phone()  # 调用 this._phone()（无实参）取当前登录手机号，未登录为 None
                if not phone:  # 若没取到手机号（未登录或令牌失效）
                    return self._err("未登录或登录已过期", 401)  # 调用 this._err：实参 "未登录或登录已过期"=错误文案、401=HTTP 状态码（未认证）
                return self._json({"ok": True, "phone": phone, "nickname": "用户" + phone[-4:]})  # 返回 dict：phone=手机号，nickname="用户"+phone[-4:]（负数切片，取手机号末尾 4 个字符拼成昵称）
            if path == "/api/pool":  # 标的池分析数据接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("未登录", 401)  # 返回 401 错误
                force = qs.get("refresh", ["0"])[0] == "1"  # 调用查询参数 dict qs 的 get 方法，实参 "refresh"=参数名、["0"]=默认值（因 parse_qs 的值是 list）；[0] 取列表首个元素并与 "1" 比较，相等得到 True（强制刷新）；结果存入 force
                return self._json({"ok": True, "data": build_analysis(force)})  # 调用 this._json 返回 dict：ok=True，data=build_analysis(force) 的全池分析结果（实参 force=是否强制刷新缓存）
            if path == "/api/universe":  # 全市场股票清单接口
                if not self._phone():  # 调用 this._phone() 鉴权，返回 None 时条件为真（未登录）
                    return self._err("未登录", 401)  # 返回 401
                return self._json({"ok": True, "data": universe.ensure(background=True)})  # 返回 dict：data=universe.ensure(...) 的结果（确保全市场清单存在），实参 background=True 是关键字参数（类似 Java 的具名参数，表示后台预热、不阻塞等待）
            if path == "/api/market":  # 全市场行情分页接口
                if not self._phone():  # 未登录校验
                    return self._err("未登录", 401)  # 返回 401
                return self._json({"ok": True, "data": universe.market_page(  # 返回 dict：ok=True，data=universe.market_page(...) 的分页行情结果；下面四行是同一调用的关键字实参（括号内换行续写）
                    page=qs.get("page", ["1"])[0],  # 关键字实参 page=页码，取查询参数 "page"，默认 ["1"] 后取 [0] 得字符串 "1"
                    size=qs.get("size", ["20"])[0],  # 关键字实参 size=每页条数，取查询参数 "size"，默认 "20"
                    sort=qs.get("sort", ["change_pct"])[0],  # 关键字实参 sort=排序字段，取查询参数 "sort"，默认 "change_pct"（涨跌幅）
                    order=qs.get("order", ["desc"])[0],  # 关键字实参 order=排序方向，取查询参数 "order"，默认 "desc"（降序）
                )})  # 结束 universe.market_page 调用，同时结束外层 self._json 的实参 dict
            if path == "/api/search":  # 股票搜索接口
                if not self._phone():  # 未登录校验
                    return self._err("未登录", 401)  # 返回 401
                kw = qs.get("q", [""])[0]  # 取查询参数 "q"=搜索关键词，默认空串，[0] 取列表首元素存入 kw
                limit = max(1, min(50, int(qs.get("limit", ["20"])[0] or 20)))  # 取查询参数 "limit" 默认 "20"；`or 20` 在空串时兜底；int 转整数；min(50, ...) 限制上限 50，max(1, ...) 限制下限 1（嵌套调用夹逼），结果存入 limit=返回条数上限
                rows = universe.search(kw, limit)  # 调用 universe.search：实参 kw=关键词、limit=最多返回条数；返回匹配的股票列表（每项是 dict）存入 rows
                if rows:  # 若搜索到了结果（非空列表为真）
                    try:  # try 块：补实时行情，失败不影响搜索
                        live = quotes.fetch_quotes([r["code"] for r in rows])  # 调用 quotes.fetch_quotes，实参是列表推导式：遍历 rows 每项 r 取 r["code"] 组成代码列表；返回行情 dict 存入 live
                    except Exception:  # 捕获任意异常
                        live = {}  # 失败时兜底空 dict
                    for r in rows:  # 增强 for-each：遍历每条搜索结果 r
                        q = live.get(r["code"])  # 调用 live.get，实参 r["code"]=该股代码，取实时行情
                        if q:  # 若取到行情
                            r["price"] = q["price"]  # 给结果补上最新价 price
                            r["change_pct"] = q["change_pct"]  # 补上涨跌幅 change_pct
                            r["amount"] = q["amount"]  # 补上成交额 amount
                            r["turnover"] = q["turnover"]  # 补上换手率 turnover
                return self._json({"ok": True, "data": {"q": kw, "count": len(rows), "rows": rows}})  # 返回 dict：data 里 q=关键词、count=len(rows) 结果数、rows=结果列表
            if path == "/api/analyze":  # 单只股票按需分析接口
                if not self._phone():  # 未登录校验
                    return self._err("未登录", 401)  # 返回 401
                code = qs.get("code", [""])[0]  # 取查询参数 "code"=股票代码，默认空串
                if not code:  # 若没传代码（空串为假）
                    return self._err("缺少 code 参数", 400)  # 返回 400 参数错误，实参 "缺少 code 参数"=错误文案
                return self._json({"ok": True, "data": analyze_one(code)})  # 返回 dict：data=analyze_one(code) 的单只股票分析结果（实参 code=股票代码）
            if path == "/api/scan/top":  # 全市场扫描排行接口
                if not self._phone():  # 未登录校验
                    return self._err("未登录", 401)  # 返回 401
                n = int(qs.get("n", ["100"])[0] or 100)  # 取查询参数 "n" 默认 "100"，空串时 `or 100` 兜底，再 int 转整数，存入 n=取前几名
                return self._json({"ok": True, "data": screen.top(n)})  # 返回 dict：data=screen.top(n) 的扫描排行结果（实参 n=取前 n 名）
            if path == "/api/scan/status":  # 扫描任务状态接口
                if not self._phone():  # 未登录校验
                    return self._err("未登录", 401)  # 返回 401
                return self._json({"ok": True, "data": screen.status()})  # 返回 dict：data=screen.status()（无实参）扫描任务进度状态
            if path == "/api/kline":  # K线数据接口
                if not self._phone():  # 未登录校验
                    return self._err("未登录", 401)  # 返回 401
                code = qs.get("code", [""])[0]  # 取查询参数 "code"=股票代码，默认空串
                days = max(70, min(300, int(qs.get("days", ["180"])[0] or 180)))  # 取查询参数 "days" 默认 "180"，空串兜底 180，int 转整数，用 min(300, ...) 和 max(70, ...) 夹在 70~300 之间，存入 days=返回的K线根数
                dates, o, h, l, c, v = quotes.fetch_kline(code, days)  # 调用 quotes.fetch_kline：实参 code=股票代码、days=K线天数；返回 6 元组解构为 dates=日期列表和 o/h/l/c/v=开/高/低/收/量列表
                return self._json({"ok": True, "code": code, "dates": dates,  # 返回的 dict 开始：ok=True、code=股票代码、dates=日期列表；下面两行仍在该 dict 内（括号内换行）
                                   "ohlc": [[o[i], c[i], l[i], h[i]] for i in range(len(c))],  # ohlc 字段=列表推导式（类似 Java Stream 的 map）：range(len(c)) 生成 0..len(c)-1 的整数序列（类似 for 循环下标），对每个 i 用下标取 [开, 收, 低, 高] 组成四元素 list（图表库要求的顺序）
                                   "vol": [round(x / 1e4, 2) for x in v]})  # vol 字段=列表推导式：遍历成交量列表 v 的每个 x，调用 round(x / 1e4, 2) 除以 1e4（10000，科学计数法）并保留 2 位小数，换算成"万"单位
            if path == "/api/quotes":  # 批量实时行情接口
                if not self._phone():  # 未登录校验
                    return self._err("未登录", 401)  # 返回 401
                codes = [x for x in qs.get("codes", [""])[0].split(",") if x]  # 取查询参数 "codes"（逗号分隔的代码串，默认空串），调用字符串的 split(",") 方法按逗号切成列表；再用列表推导式 + 条件 if x 过滤掉空串（类似 Stream.filter），结果存入 codes
                result = quotes.fetch_quotes(codes)  # 调用 quotes.fetch_quotes，实参 codes=代码列表；返回行情 dict 存入 result
                return self._json({"ok": True, "quotes": result, "count": len(result),  # 返回 dict 开始：ok=True、quotes=行情字典、count=len(result) 行情条数
                                   "server_time": time.strftime("%Y-%m-%d %H:%M:%S")})  # server_time=当前服务器时间字符串，结束该 dict
            if path == "/api/account":  # 账户/模拟持仓快照接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("未登录", 401)  # 返回 401
                return self._json({"ok": True, "data": broker.snapshot(phone)})  # 返回 dict：data=broker.snapshot(phone) 账户快照（实参 phone=当前用户手机号）
            if path == "/api/watch":  # 盯盘持仓快照接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("未登录", 401)  # 返回 401
                return self._json({"ok": True, "data": watch.snapshot(phone)})  # 返回 dict：data=watch.snapshot(phone) 盯盘快照（实参 phone=当前用户手机号）
            if path == "/api/notify/config":  # 通知配置读取接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("未登录", 401)  # 返回 401
                return self._json({"ok": True, "data": notify.public_config(phone)})  # 返回 dict：data=notify.public_config(phone) 脱敏后的推送配置（实参 phone=当前用户手机号）
            if path == "/api/access":  # 白名单/权限信息接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("未登录", 401)  # 返回 401
                admin = access.is_admin(phone)  # 调用 access.is_admin，实参 phone=当前用户手机号；返回是否管理员的布尔值存入 admin
                data = {"admin": admin, "info": access.info()}  # 组装 dict：admin=是否管理员；info=access.info()（无实参）白名单/权限说明信息
                if admin:  # 若是管理员（True）
                    data["list"] = access.public_list()  # 追加 "list" 字段=access.public_list()（无实参）白名单列表，仅管理员可见
                return self._json({"ok": True, "data": data})  # 返回 dict：data=上面组装的 data
            if path.startswith("/api/"):  # 调用字符串 startswith 方法，实参 "/api/"：若路径以 "/api/" 开头（说明是未匹配到的接口，类似 Java 的 startsWith）
                return self._err("接口不存在", 404)  # 返回 404 接口不存在
            return self._static(path.lstrip("/"))  # 其他路径一律当静态文件处理：调用 this._static，实参 path.lstrip("/")=去掉开头的所有 "/" 后的相对路径（lstrip 去掉左侧指定字符）
        except ValueError as e:  # 捕获 ValueError（如参数转数字失败），绑定 e（类似 catch (ValueError e)）
            self._err(e, 400)  # 调用 this._err：实参 e=异常对象（_err 内部会 str(e) 当消息）、400=状态码；未写 return 也直接结束方法
        except Exception as e:  # 捕获其余所有异常，绑定 e
            traceback.print_exc()  # 调用 traceback 模块的 print_exc（无实参），把完整异常堆栈打印到标准错误（类似 e.printStackTrace()）
            self._err("服务端异常：%s" % e, 500)  # 调用 this._err：实参 "服务端异常：%s" % e = 用 % 把异常信息代入占位符 %s（类似 String.format），500=服务器内部错误状态码

    def do_POST(self):  # 重写父类方法：所有 HTTP POST 请求都会进入这里；self=this
        try:  # try 块开始：整个 POST 路由统一兜底捕获异常
            path = urllib.parse.urlparse(self.path).path  # 调用 urllib.parse.urlparse 解析 self.path，再取 .path 属性得到纯路径（POST 不需要查询参数），存入 path
            b = self._body()  # 调用 this._body()（无实参）读取并解析 JSON 请求体，得到 dict 存入 b

            if path == "/api/auth/sms/send":  # 发送短信验证码接口
                phone = b.get("phone") or self._phone()  # 调用请求体 dict b 的 get 方法取 "phone" 字段（要发短信的手机号）；取不到时回退用当前登录手机号 self._phone()；结果存入 phone
                return self._json({"ok": True, "data": auth.send_sms(phone)})  # 返回 dict：data=auth.send_sms(phone) 的发送结果（实参 phone=目标手机号）

            if path == "/api/auth/sms/login":  # 短信验证码登录接口
                return self._json({"ok": True, "data": auth.sms_login(b.get("phone"), b.get("code"))})  # 返回 dict：data=auth.sms_login(...) 的登录会话（实参 b.get("phone")=请求体里的手机号、b.get("code")=请求体里的短信验证码）

            if path == "/api/auth/face/enroll":  # 人脸录入（注册人脸）接口
                auth.face_enroll(b.get("phone"), b.get("descriptor"), b.get("frames"))  # 调用 auth.face_enroll：实参 b.get("phone")=手机号、b.get("descriptor")=人脸特征向量、b.get("frames")=多帧采样特征；作用：保存该用户的人脸特征（无返回值，且不需要使用返回值）
                return self._json({"ok": True, "data": {"enrolled": True}})  # 返回 dict：data 里 enrolled=True 表示录入成功

            if path == "/api/auth/face/login":  # 人脸登录接口
                return self._json({"ok": True, "data": auth.face_verify(b.get("phone"), b.get("descriptor"))})  # 返回 dict：data=auth.face_verify(...) 的人脸校验结果（实参 b.get("phone")=手机号、b.get("descriptor")=本次人脸特征）

            if path == "/api/auth/face/confirm":  # 人脸二次确认（下单前）接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 若未登录或会话过期
                    return self._err("登录已过期，请重新登录", 401)  # 返回 401，实参 "登录已过期，请重新登录"=错误文案
                r = auth.face_verify(phone, b.get("descriptor"))  # 调用 auth.face_verify：实参 phone=当前登录手机号、b.get("descriptor")=本次人脸特征；返回结果 dict（含 trade_ticket 交易票据、similarity 相似度）存入 r
                return self._json({"ok": True, "data": {"trade_ticket": r["trade_ticket"],  # 返回 dict 开始：data 里 trade_ticket=r["trade_ticket"] 一次性交易票据（下单时核销用）
                                                        "similarity": r["similarity"],  # similarity=r["similarity"] 人脸比对相似度分数
                                                        "channel": "face"}})  # channel="face" 表示本次二次确认渠道是人脸

            if path == "/api/auth/sms/confirm":  # 短信二次确认（下单前）接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 若未登录或会话过期
                    return self._err("登录已过期，请重新登录", 401)  # 返回 401
                return self._json({"ok": True, "data": auth.sms_ticket(phone, b.get("code"))})  # 返回 dict：data=auth.sms_ticket(...) 校验短信验证码后签发的交易票据（实参 phone=手机号、b.get("code")=短信验证码）

            if path == "/api/auth/logout":  # 退出登录接口
                return self._json(auth.logout(self._token()))  # 调用 auth.logout（实参 self._token()=当前登录令牌）注销会话，并把它的返回值直接交给 this._json 原样输出（注意这里不套 {"ok":True,"data":...} 外壳）

            if path == "/api/watch/add":  # 盯盘：新增/加仓持仓接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("登录已过期", 401)  # 返回 401
                pos = watch.add_position(phone, b.get("code"), b.get("shares"),  # 调用 watch.add_position 新增持仓：实参依次 phone=手机号、b.get("code")=股票代码、b.get("shares")=持股数量，剩余实参在下一行
                                         b.get("cost"), b.get("buy_date"), b.get("note"))  # 继续传实参：b.get("cost")=买入成本价、b.get("buy_date")=买入日期、b.get("note")=备注；返回值=新增后的持仓记录 dict，存入 pos
                return self._json({"ok": True, "data": pos})  # 返回 dict：data=新增的持仓记录 pos

            if path == "/api/watch/remove":  # 盯盘：删除持仓接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("登录已过期", 401)  # 返回 401
                return self._json({"ok": True, "data": watch.remove_position(phone, b.get("id"))})  # 返回 dict：data=watch.remove_position(...) 删除结果（实参 phone=手机号、b.get("id")=要删除的持仓 id）

            if path == "/api/watch/close":  # 盯盘：平仓接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("登录已过期", 401)  # 返回 401
                return self._json({"ok": True, "data": watch.close_position(phone, b.get("id"), b.get("price"))})  # 返回 dict：data=watch.close_position(...) 平仓结果（实参 phone=手机号、b.get("id")=持仓 id、b.get("price")=平仓成交价）

            if path == "/api/watch/capital":  # 盯盘：设置总资金接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("登录已过期", 401)  # 返回 401
                return self._json({"ok": True, "data": watch.set_capital(phone, b.get("capital"))})  # 返回 dict：data=watch.set_capital(...) 保存结果（实参 phone=手机号、b.get("capital")=用户填写的总资金）

            if path == "/api/access/add":  # 白名单：添加用户接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("登录已过期", 401)  # 返回 401
                if not access.is_admin(phone):  # 调用 access.is_admin(phone) 判断是否管理员，返回 False 时条件为真
                    return self._err("只有管理员可以管理白名单", 403)  # 返回 403（已登录但无权限）
                return self._json({"ok": True, "data": access.add(b.get("phone"), b.get("note"))})  # 返回 dict：data=access.add(...) 添加结果（实参 b.get("phone")=要加入白名单的手机号、b.get("note")=备注）

            if path == "/api/access/reset":  # 白名单：重置用户验证码接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("登录已过期", 401)  # 返回 401
                if not access.is_admin(phone):  # 管理员校验：不是管理员则条件为真
                    return self._err("只有管理员可以管理白名单", 403)  # 返回 403（无权限）
                return self._json({"ok": True, "data": access.reset_code(b.get("phone"))})  # 返回 dict：data=access.reset_code(...) 重置结果（实参 b.get("phone")=目标手机号）

            if path == "/api/access/remove":  # 白名单：移除用户接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("登录已过期", 401)  # 返回 401
                if not access.is_admin(phone):  # 管理员校验：不是管理员则条件为真
                    return self._err("只有管理员可以管理白名单", 403)  # 返回 403（无权限）
                return self._json({"ok": True, "data": access.remove(b.get("phone"))})  # 返回 dict：data=access.remove(...) 移除结果（实参 b.get("phone")=目标手机号）

            if path == "/api/notify/config":  # 通知配置保存接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("登录已过期", 401)  # 返回 401
                return self._json({"ok": True, "data": notify.save_config(phone, b)})  # 返回 dict：data=notify.save_config(...) 保存结果（实参 phone=手机号、b=整个请求体 dict 作为配置内容）

            if path == "/api/notify/test":  # 通知测试发送接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("登录已过期", 401)  # 返回 401
                return self._json({"ok": True, "data": notify.test(phone)})  # 返回 dict：data=notify.test(phone) 测试推送结果（实参 phone=手机号，给该用户发一条测试通知）

            if path == "/api/scan/start":  # 触发全市场扫描接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("登录已过期", 401)  # 返回 401
                if not access.is_admin(phone):  # 管理员校验：不是管理员则条件为真
                    return self._err("只有管理员可以触发全市场扫描", 403)  # 返回 403（无权限）
                limit = b.get("limit")  # 从请求体 dict b 取 "limit" 字段（扫描只数上限，可不传，不传时为 None），存入 limit
                return self._json({"ok": True, "data": screen.start_async(limit)})  # 返回 dict：data=screen.start_async(limit) 后台异步扫描的启动结果（实参 limit=扫描数量上限）

            if path == "/api/order":  # 下单接口
                phone = self._phone()  # 取当前登录手机号
                if not phone:  # 未登录
                    return self._err("登录已过期", 401)  # 返回 401
                # 无论模拟还是实盘，都必须先核销一次性交易票据（人脸/短信二次确认）
                auth.consume_ticket(b.get("ticket"))  # 调用 auth.consume_ticket：实参 b.get("ticket")=请求体里的交易票据；作用：校验并作废这张一次性票据（无返回值；校验失败会抛异常，被外层 except 捕获返回错误）
                order = broker.place_order(phone, b.get("code"), b.get("side"), b.get("shares"))  # 调用 broker.place_order 下单：实参 phone=手机号、b.get("code")=股票代码、b.get("side")=买卖方向、b.get("shares")=股数；返回委托结果 dict 存入 order
                return self._json({"ok": True, "data": order})  # 返回 dict：data=下单结果 order

            if path.startswith("/api/"):  # 调用字符串 startswith("/api/")：路径以 /api/ 开头但前面都没匹配到
                return self._err("接口不存在", 404)  # 返回 404 接口不存在
            return self._err("不支持的请求", 404)  # 非 /api/ 前缀的 POST 一律不支持，返回 404
        except ValueError as e:  # 捕获 ValueError（参数/业务校验失败），绑定 e
            self._err(e, 400)  # 调用 this._err：实参 e=异常对象作为错误消息、400=参数错误状态码
        except Exception as e:  # 捕获其余所有异常，绑定 e
            traceback.print_exc()  # 调用 traceback.print_exc()（无实参），打印完整异常堆栈
            self._err("服务端异常：%s" % e, 500)  # 返回 500 错误，实参 "服务端异常：%s" % e = 格式化后的异常文本

    # ---------- 静态文件 ----------
    def _static(self, rel):  # 定义方法 _static：返回 public 目录下的静态文件；self=this；rel=相对 public 的请求路径（如 "index.html"、"js/app.js"）
        rel = urllib.parse.unquote(rel).lstrip("/") or "login.html"  # 调用 urllib.parse.unquote（实参 rel）做 URL 解码；再调用字符串 lstrip("/") 去掉开头所有 "/"；结果为空串时 `or "login.html"` 兜底为登录页，重新赋给 rel
        safe = posixpath.normpath(rel).replace("\\", "/")  # 调用 posixpath.normpath(rel) 规范化路径（消去 "." 和 ".."），再调用字符串 replace 把反斜杠全替换成正斜杠（防 Windows 路径穿越），结果存入 safe
        if safe.startswith("../") or safe.startswith("/") or ":" in safe:  # 任一成立即非法：以 "../" 开头（向上越级）、以 "/" 开头（绝对路径）、或含 ":"（Windows 盘符）；in 运算是成员判断（类似 containsKey）
            return self._err("非法路径", 400)  # 调用 this._err 拒绝请求：实参 "非法路径"=错误文案、400=状态码（防目录穿越攻击）
        full = os.path.join(PUBLIC, safe)  # 调用 os.path.join 拼路径：实参 PUBLIC=public 目录常量、safe=安全相对路径；得到磁盘完整路径存入 full
        if not os.path.isfile(full):  # 调用 os.path.isfile(full) 判断是否为已存在的文件，不是则条件为真
            return self._send(404, "404 Not Found", "text/plain; charset=utf-8")  # 调用 this._send 返回 404：实参 404=状态码、"404 Not Found"=响应体文本、"text/plain; charset=utf-8"=Content-Type 头值
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"  # 调用 mimetypes.guess_type(full) 按文件名猜 MIME 类型，返回 (类型, 编码) 元组；[0] 取类型；猜不到时 or 兜底 "application/octet-stream"（通用二进制流）；结果存入 ctype
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):  # 若类型是文本类（startswith 判断前缀）或者是 JS/JSON 两种之一（in 元组判断成员），则进入缩进块
            ctype += "; charset=utf-8"  # 复合赋值 ctype += ... 等价于 ctype = ctype + ...：在类型后追加 "; charset=utf-8"，让浏览器按 UTF-8 解码
        with open(full, "rb") as f:  # with 语句打开文件：open(full, "rb") 实参 full=完整路径、"rb"=只读二进制模式；as f 把文件对象绑定到变量 f；离开 with 块自动关闭文件（类似 Java 的 try-with-resources）
            self._send(200, f.read(), ctype)  # 先调用 f.read()（无实参）读出全部字节，再调用 this._send：实参 200=成功状态码、读出的 bytes=响应体、ctype=Content-Type 头值


def main():  # 定义程序主入口函数（无参数）
    ap = argparse.ArgumentParser()  # 实例化命令行参数解析器对象（类似 Java 里自己解析 args），存入 ap
    ap.add_argument("--port", type=int, default=int(os.getenv("PORT", "3000")))  # 给解析器加参数 --port：实参 "--port"=参数名、type=int 表示解析后转成整数、default=int(os.getenv("PORT", "3000")) 表示默认值取环境变量 PORT（os.getenv(变量名, 默认值)）再转 int，默认 3000
    ap.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))  # 加参数 --host：默认值取环境变量 HOST，取不到则 "127.0.0.1"（只允许本机访问）
    a = ap.parse_args()  # 调用解析器的 parse_args()（无实参，解析命令行 sys.argv），返回命名空间对象存入 a，后面用 a.host / a.port 取属性值
    srv = ThreadingHTTPServer((a.host, a.port), Handler)  # 实例化多线程 HTTP 服务器：第 1 个实参是元组 (a.host, a.port)=绑定的地址和端口，第 2 个实参 Handler=请求处理类；实例存入 srv
    watch.start()  # 调用 watch 模块的 start()（无实参），启动盯盘后台刷新线程
    threading.Thread(target=universe.ensure, kwargs={"background": True}, daemon=True).start()  # 创建并启动后台线程：threading.Thread 的实参 target=线程要执行的函数 universe.ensure、kwargs={"background": True}=以关键字参数形式传给它（等价于 ensure(background=True)）、daemon=True=守护线程（主进程退出就跟着结束，类似 Java 的 setDaemon(true)）；最后调用 .start() 启动线程
    print("=" * 62)  # 调用内置函数 print 输出：实参 "=" * 62 是字符串重复 62 次（Python 字符串乘法，类似 Java 的 "=".repeat(62)）
    print("  复利引擎 Quant Compound Engine · 本地服务已启动")  # 输出启动标题行（print 把实参字符串打到标准输出并自动换行）
    print("  地址: http://%s:%d" % (a.host, a.port))  # 输出访问地址：% 运算符用元组 (a.host, a.port) 依次替换 %s（字符串占位）和 %d（整数占位），类似 String.format
    print("  模式: 行情=腾讯/东财L1延时 | 交易=平台内模拟撮合 | 登录=手机号+人脸")  # 输出当前运行模式说明
    print("  全市场: 标的清单后台预热（约 5900 只），扫描结果见 data/scan.json")  # 输出全市场清单预热说明
    print("  盯盘: 交易时段每 %d 秒刷新持仓，触发止损/止盈即推送微信（WATCH_POLL 可改）" % watch.CFG["poll"])  # 输出盯盘轮询间隔：%d 被 watch.CFG["poll"]（配置 dict 里 key 为 "poll" 的值）替换
    print("  可用环境变量: DEV_MODE=1 PORT HOST DATA_DIR WATCH_POLL")  # 输出可配置的环境变量列表
    print("=" * 62)  # 再输出一条 62 个 "=" 组成的分隔线
    try:  # try 块开始
        srv.serve_forever()  # 调用 srv 的 serve_forever()（无实参），进入循环不断处理请求并阻塞，类似 Java 里服务器 accept 主循环
    except KeyboardInterrupt:  # 捕获 KeyboardInterrupt：用户按 Ctrl+C 中断程序时 Python 会抛这个异常
        print("\n已停止")  # 输出换行符 \n 加"已停止"提示
        srv.shutdown()  # 调用 srv.shutdown()（无实参），停止服务器循环

if __name__ == "__main__":  # 模块入口判断：__name__ 是 Python 自动设置的模块名，直接运行本文件时等于 "__main__"，被其他文件 import 时是模块名；相当于 Java 的 public static void main 入口
    main()  # 条件成立时调用上面定义的 main 函数启动服务

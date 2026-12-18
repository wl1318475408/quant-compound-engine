# -*- coding: utf-8 -*-  # 文件编码声明：告诉 Python 本文件按 UTF-8 读取（保留原有声明）
"""全市场 A 股清单与全市场实时行情（新浪财经公开接口 + 本地缓存，零第三方依赖）

- 标的清单：vip.stock.finance.sina.com.cn 的 Market_Center.getHQNodeData（node=hs_a，
  含沪深主板/创业板/科创板/北交所，约 5600 只），每天缓存到 data/universe.json。
- 全市场行情：同一接口支持「按任意字段排序 + 分页」，所以涨幅榜、成交额榜、分页浏览
  都是全市场口径，不是本地小池子。
- 搜索：在本地清单里按代码或名称模糊匹配，再用腾讯快照补最新价。

对外统一用 display code（600519.SH / 000001.SZ / 920000.BJ）。
"""  # 三引号包裹的模块文档字符串（docstring），类似 Java 的类级 Javadoc，原样保留
import json  # import 类似 Java 的 import：导入标准库 json 模块，用于解析/序列化 JSON（类似 Jackson/Gson）
import threading  # 导入 threading 模块：提供 Lock/RLock 互斥锁（类似 Java 的 synchronized / ReentrantLock）和 Thread 线程
import time  # 导入时间模块：time.time() 取当前时间戳（秒，浮点），time.strftime(...) 格式化当前时间（类似 SimpleDateFormat）
import urllib.request  # 导入 urllib.request 子模块：发 HTTP 请求（Request 构造请求、urlopen 执行），类似 Java 的 HttpURLConnection

from . import store  # 相对导入：从当前包（core 包，点号 "." 表示当前所在包）导入 store 模块；类似 Java 的同包 import，store 提供本地 JSON 持久化

SINA_BASE = ("http://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"  # 常量：新浪全市场清单接口地址模板，圆括号包住跨行字符串，相邻字面量自动拼接
             "Market_Center.getHQNodeData?page=%d&num=%d&sort=%s&asc=%d"  # 占位符依次是：页码 %d、每页条数 %d、排序字段 %s、升降序 %d（0=降序 1=升序）
             "&node=hs_a&symbol=&_s_r_a=page")  # node=hs_a 表示沪深京全部 A 股；其余为固定参数
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "  # 常量：伪造浏览器 User-Agent 请求头（括号内跨行字符串自动拼接）
      "Chrome/120.0.0.0 Safari/537.36")  # User-Agent 第二段
REFERER = "http://finance.sina.com.cn"  # 常量：新浪接口要求的 Referer 请求头（防盗链校验，类似浏览器告诉服务器"从哪个页面跳转过来"）

# 前端排序键 -> 新浪排序字段  # 原有注释保留
SORT_FIELDS = {  # 字典常量：dict 类似 HashMap<String, String>，key=前端传入的排序字段名，value=新浪接口认识的真实字段名
    "change_pct": "changepercent", "price": "trade", "amount": "amount",  # 涨跌幅->changepercent；最新价->trade；成交额->amount
    "volume": "volume", "turnover": "turnoverratio", "pe": "per", "pb": "pb",  # 成交量->volume；换手率->turnoverratio；市盈率->per；市净率->pb
    "total_cap": "mktcap", "float_cap": "nmc", "code": "symbol",  # 总市值->mktcap；流通市值->nmc；代码->symbol
}  # 字典结束
PAGE_TTL = 8.0          # 行情分页缓存（秒）：与前端 5 秒轮询配合，避免每轮都回源  # 原有注释保留

_db = store.Store("universe.json")  # 实例化本地存储对象（类似 Java 的 new Store("universe.json")）：读写 data 目录下的 universe.json 文件
_lock = threading.RLock()  # 可重入锁（类似 Java 的 ReentrantLock）：同一线程可重复获取同一把锁不卡死；with _lock: 加锁/自动解锁，类似 synchronized 块
_mem = {"list": None, "day": "", "updated": ""}  # 内存中的清单状态 dict（类似 HashMap<String,Object>）：list=清单条目列表，day=清单日期，updated=更新时间；None 类似 null
_idx = {}  # 索引字典：key=展示代码（如 600519.SH），value=清单条目 dict，用于按代码 O(1) 查找，类似 HashMap<String, Map>
_pages = {}  # 行情分页缓存：key=(页码, 每页条数, 排序字段, 升降序) 四元组（tuple 不可变，可作为 HashMap 的 key），value=(写入时间戳, 结果 dict)
_building = {"running": False, "done": 0, "total": 0, "error": ""}  # 后台构建清单的进度状态 dict：running=是否正在拉取，done=已拉取条数，total=总条数，error=错误信息


def _reindex():  # 定义函数：根据 _mem["list"] 重建代码索引 _idx
    global _idx  # global 关键字声明"下面要重新赋值的是模块级全局变量 _idx"（Python 要求函数内修改模块变量必须声明 global；类似 Java 里改静态字段，但 Java 不用声明）
    _idx = {x["code"]: x for x in (_mem["list"] or [])}  # 字典推导式：遍历清单（_mem["list"] 为 None 时用空列表兜底），生成 {代码: 条目} 字典；等价于 Java 的 list.stream().collect(Collectors.toMap(x -> x.get("code"), x -> x))


def lookup(code):  # 定义函数：按展示代码查名称/行业；code=展示代码或纯数字代码
    """按 display code 取名称/行业；没有就返回空壳"""  # 函数文档字符串，原样保留
    want = display_of(code)  # 调用 display_of 规范化成展示代码（唯一实参 code=传入的代码），如 600519.SH
    ensure()  # 调用 ensure() 确保清单已加载（无实参；会自动从内存/磁盘/网络准备数据）
    hit = _idx.get(want)  # 从索引字典按代码取值，取不到返回 None（dict.get 不抛异常，类似 map.get）
    if hit:  # 命中（dict 非空为真）
        return dict(hit)  # dict(hit) 复制一份新字典再返回（类似 new HashMap<>(hit)），防止调用方误改内部索引对象
    return {"code": want, "name": "", "sector": ""}  # 没找到就返回"空壳"字典：代码保留，名称和行业为空串


def _http(url, timeout=10):  # 定义函数：发 HTTP GET 请求；url=请求地址，timeout=超时秒数（默认 10，带默认值的参数类似 Java 的重载默认值）
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": REFERER})  # 构造请求对象：实参 url=地址；headers=请求头字典（User-Agent + Referer）
    return urllib.request.urlopen(req, timeout=timeout).read()  # urlopen 执行请求：实参 req=请求对象、timeout=超时秒数，返回响应对象；.read() 读取响应体 bytes（类似 byte[]）


def _num(v):  # 定义函数：把接口返回的字符串安全转成浮点数，转不了返回 None；v=原始值
    if v in (None, "", "-"):  # in：判断 v 是否等于 tuple 里的任意一个（None 类似 null，""空串，"-" 表示缺失的占位符）
        return None  # 空值直接返回 None（类似 null）
    try:  # try 块开始
        return float(v)  # float(v) 转浮点（类似 Double.parseDouble），成功即返回
    except (TypeError, ValueError):  # 捕获：TypeError=类型不能转数字（如 None、dict），ValueError=字符串不是合法数字
        return None  # 失败统一返回 None


def sym_of(code):  # 定义函数：把纯数字代码转成带市场前缀的 symbol；code=代码
    """600519 -> sh600519；000001 -> sz000001；920000 -> bj920000"""  # 函数文档字符串，原样保留
    c = str(code).split(".")[0].strip()  # str(code) 转字符串；.split(".") 按点切分取第 [0] 段（去掉 .SH 之类后缀）；.strip() 去首尾空白（类似 trim）
    if c[:1] == "6":  # 切片 c[:1] 取第 1 个字符；以 6 开头是沪市
        return "sh" + c  # 加 sh 前缀返回（字符串 + 拼接）
    if c[:1] in ("0", "3"):  # in tuple：第 1 个字符是 0 或 3 即为深市（00 主板、30 创业板）
        return "sz" + c  # 加 sz 前缀返回
    return "bj" + c  # 其余（如 8/4/9 开头）归为北交所，加 bj 前缀


def display_of(code):  # 定义函数：把代码转成对外统一的展示代码；code=代码
    """600519 -> 600519.SH"""  # 函数文档字符串，原样保留
    c = str(code).split(".")[0].strip()  # 转字符串、按点切掉后缀、去空白，得到纯数字部分
    return c + "." + sym_of(c)[:2].upper()  # 调用 sym_of(c) 得到如 sh600519（实参 c=纯数字），切片 [:2] 取前缀 sh，.upper() 转大写，再拼成 600519.SH


def _sina_page(page=1, num=100, sort="symbol", asc=1):  # 定义函数：取新浪清单/行情接口的一页数据；page=页码默认1，num=每页条数默认100，sort=排序字段默认symbol，asc=升降序默认1（升序）
    url = SINA_BASE % (page, num, sort, asc)  # 百分号格式化：用右侧 tuple 的 (page, num, sort, asc) 依次替换模板里的 %d、%d、%s、%d
    last = None  # 记录最后一次异常，初始 None
    for i in range(3):  # range(3) 生成 0、1、2 三个数字，即最多重试 3 次（类似 for (int i=0; i<3; i++)）
        try:  # try 块
            raw = _http(url)  # 调用 _http：实参 url=拼好的地址，timeout 用默认 10 秒；返回 bytes
            txt = raw.decode("gbk", "ignore").strip()  # 按 GBK 解码成字符串（新浪接口返回 GBK 编码），"ignore" 忽略非法字节；strip() 去首尾空白
            if not txt or txt in ("null", "[]"):  # not txt 空串为真；txt 等于 "null" 或 "[]" 也是无数据
                return []  # 返回空 list，表示没有更多数据
            return json.loads(txt)  # json.loads 把 JSON 文本解析成 list/dict 并返回（类似 Jackson 的 readValue）
        except Exception as e:      # 偶发限流/超时，退避重试  # except 捕获任意异常并绑定为 e（类似 Java 的 catch (Exception e)）；原有注释保留
            last = e  # 记住这次异常
            time.sleep(0.4 * (i + 1))  # sleep 休眠（类似 Thread.sleep，但单位是秒）；第 i 次失败就等 0.4*(i+1) 秒，逐次加长
    if last:  # 3 次都失败且确实有异常记录
        raise last  # raise 把最后那个异常重新抛出（类似 Java 的 throw last，Python 允许直接抛出异常对象）
    return []  # 理论上不会走到这里，兜底返回空列表


def _row_to_quote(r):  # 定义函数：把新浪返回的一行 dict 转成统一的行情 dict；r=原始行 dict
    sym = (r.get("symbol") or "").strip()  # r.get("symbol") 取 symbol 字段（取不到返回 None）；None 时用 "" 兜底（or）；strip() 去空白
    code = display_of(r.get("code") or sym[2:])  # 优先用行里的 code 字段，没有就切掉 symbol 前 2 位前缀（sym[2:]）作为代码；再调用 display_of 规范化成展示代码（唯一实参=该值）
    price = _num(r.get("trade"))  # 调用 _num 把 "trade"（最新价）转成浮点，失败返回 None（实参 r.get("trade")）
    prev = _num(r.get("settlement"))  # 调用 _num 把 "settlement"（昨收价）转成浮点
    vol = _num(r.get("volume")) or 0.0  # 调用 _num 转成交量；结果为 None 时用 0.0 兜底（None 为假，or 取右侧）
    return {  # 返回统一结构的行情 dict（类似 Map<String,Object>）
        "code": code,  # 展示代码，如 600519.SH
        "symbol": sym,  # 带市场前缀的 symbol，如 sh600519
        "name": (r.get("name") or "").strip(),  # 名称：取不到用空串兜底，并去掉首尾空白
        "sector": "",  # 行业：此接口没有，填空串
        "price": price,  # 最新价（可能为 None）
        "change": _num(r.get("pricechange")),  # 调用 _num 转 "pricechange" 涨跌额
        "change_pct": _num(r.get("changepercent")),  # 调用 _num 转 "changepercent" 涨跌幅 %
        "prev_close": prev,  # 昨收价，用上面算好的变量
        "open": _num(r.get("open")),  # 调用 _num 转 "open" 今开价
        "high": _num(r.get("high")),  # 调用 _num 转 "high" 最高价
        "low": _num(r.get("low")),  # 调用 _num 转 "low" 最低价
        "volume": int(vol / 100),                          # 股 -> 手  # vol 单位是股，除以 100 换算成手，int() 截断取整（类似 (int) 强转）
        "amount": _num(r.get("amount")) or 0.0,            # 元  # 调用 _num 转成交额，None 用 0.0 兜底，单位元
        "turnover": _num(r.get("turnoverratio")),          # %  # 调用 _num 转换手率
        "volume_ratio": None,  # 量比：接口没有，填空 None（类似 null）
        "pe": _num(r.get("per")),  # 调用 _num 转市盈率 "per"
        "pb": _num(r.get("pb")),  # 调用 _num 转市净率 "pb"
        "total_cap": round((_num(r.get("mktcap")) or 0) / 1e4, 2),   # 万元 -> 亿元  # 调用 _num 转总市值（万元），None 用 0 兜底，1e4=10000.0 除以它换算成亿元，round(...,2) 保留 2 位小数（类似 Math.round 到小数位）
        "float_cap": round((_num(r.get("nmc")) or 0) / 1e4, 2),  # 同理：_num 转流通市值 "nmc"（万元）-> 除以 1e4 成亿元 -> 保留 2 位小数
        "suspended": not price,  # not 取反：price 为 None/0.0 时为 True，表示停牌（没有最新价即视为停牌）
        "source": "sina",  # 数据来源标记
        "ts": (r.get("ticktime") or "").strip(),  # 行情时间：取 "ticktime" 字段，为空用空串兜底，去首尾空白
    }  # 字典结束


def _today():  # 定义函数：返回今天的日期字符串
    return time.strftime("%Y-%m-%d")  # strftime 按格式把当前时间格式化成字符串：%Y=四位年、%m=月、%d=日；类似 new SimpleDateFormat("yyyy-MM-dd").format(new Date())


def _build(force_day=""):  # 定义函数：分页拉取全市场 A 股清单并落盘；force_day=可选的指定日期字符串（默认空串，表示用今天）
    """分页拉取全部 A 股清单并落盘（约 56 次请求，十几秒）"""  # 函数文档字符串，原样保留
    with _lock:  # with 语句：进入时自动获取可重入锁、离开时自动释放（异常也释放），类似 synchronized(lock){...}
        if _building["running"]:  # 已经在构建中
            return  # 直接返回，避免重复拉取（并发保护）
        _building.update({"running": True, "done": 0, "error": ""})  # dict.update 批量更新进度状态：标记运行中、已拉取 0 条、清空错误（类似 map.putAll）
    try:  # try 块开始：整个拉取流程包在里面
        rows, page = [], 1  # 同时赋值：rows=累积全部原始行的 list；page=当前页码从 1 开始
        while page <= 120:  # while 循环（同 Java while）：最多翻 120 页，防止死循环
            part = _sina_page(page, 100, "symbol", 1)  # 调用 _sina_page 取一页：实参 page=当前页码，100=每页条数，sort="symbol" 按代码排序，asc=1 升序；返回本页 list
            if not part:  # 本页为空列表（没有更多数据）
                break  # break 跳出 while 循环（同 Java break）
            rows.extend(part)  # list.extend 把 part 里所有元素追加到 rows 末尾（类似 ArrayList.addAll）
            _building["done"] = len(rows)  # 更新进度：已拉取条数=当前 rows 长度（len 类似 size()）
            page += 1  # 页码加 1（Python 没有 i++，用 +=；注意 page += 1 不能写成 page++）
            time.sleep(0.06)  # 每页之间休眠 0.06 秒（类似 Thread.sleep(60)），降低对上游接口压力、避免被限流
        items, seen = [], set()  # items=清洗后的清单 list，seen=已出现代码的 set（去重，类似 HashSet）
        for r in rows:  # 增强 for 循环遍历所有原始行（类似 Java 的 for-each）
            sym = (r.get("symbol") or "").strip()  # 取 symbol 字段，None 用空串兜底，去空白
            name = (r.get("name") or "").strip()  # 取 name 字段，None 用空串兜底，去空白
            if len(sym) < 8 or not name:  # sym 长度不足 8（如 sh600519 应为 8 位）或 名称为空
                continue  # 跳过这条无效数据（类似 Java continue）
            code = display_of(r.get("code") or sym[2:])  # 优先用 code 字段，没有就 sym[2:]（切掉前 2 位市场前缀）；调用 display_of 转展示代码（唯一实参=该值）
            if code in seen:  # code 已在去重集合中（in 类似 contains）
                continue  # 重复数据跳过
            seen.add(code)  # 加入去重集合（类似 HashSet.add）
            items.append({"code": code, "name": name, "sector": ""})  # 末尾追加一条清单条目 dict：展示代码、名称、行业（空串占位）
        if len(items) < 1000:  # 清洗后条数少于 1000，明显异常（全市场应有几千只）
            raise RuntimeError("清单条数异常：%d" % len(items))  # raise 抛异常（类似 throw new RuntimeException）；%d 被 len(items) 替换
        items.sort(key=lambda x: x["code"])  # sort 原地排序（类似 Collections.sort）；key=lambda x: x["code"] 是 lambda 表达式（类似 Java 的 x -> x.getCode()），告诉排序按每个元素的 "code" 字段比较（这里即按代码字符串升序）
        day = force_day or _today()  # force_day 为空串时调用 _today() 取今天日期（or 取第一个为真的操作数）
        _db.set("universe", {"day": day, "updated": time.strftime("%Y-%m-%d %H:%M:%S"),  # 调用 _db.set 把清单写入本地 JSON：第 1 个实参 "universe"=存储键名，第 2 个实参=数据 dict；这里是 day 日期 和 updated 更新时间（strftime 格式化到秒）
                             "count": len(items), "items": items})  # 数据 dict 剩余字段：count=条数，items=清单列表（续上一行，括号内换行）
        with _lock:  # 加锁更新内存状态
            _mem.update({"list": items, "day": day,  # dict.update 批量更新内存：list=新清单，day=清单日期
                         "updated": time.strftime("%Y-%m-%d %H:%M:%S")})  # updated=当前时间字符串（续上一行）
            _reindex()  # 调用 _reindex() 重建代码索引（无实参）
        _building["total"] = len(items)  # 更新构建进度的总数
    except Exception as e:  # except 捕获任意异常并绑定 e（类似 Java 的 catch (Exception e)）
        _building["error"] = str(e)  # str(e) 取异常信息字符串（类似 e.getMessage()），记入进度状态
        raise  # 不带异常的 raise：把当前异常原样重新抛出（类似 Java 的 throw e），让调用方感知失败
    finally:  # finally 块：无论上面成功还是异常都会执行（同 Java finally）
        with _lock:  # 加锁
            _building["running"] = False  # 无论成功失败都标记为"不在运行"


def ensure(force=False, background=False):  # 定义函数：确保清单可用；force=是否强制重建（默认 False），background=是否不阻塞、放到后台线程构建（默认 False）
    """确保清单可用：优先内存 -> 磁盘 -> 现场拉取（跨天则后台刷新，不阻塞请求）"""  # 函数文档字符串，原样保留
    if not force:  # 非强制重建时，先尝试走缓存
        with _lock:  # 加锁读内存状态
            if _mem["list"] and _mem["day"] == _today():  # 内存里已有清单 且 清单日期就是今天
                return _meta()  # 调用 _meta() 返回元信息 dict（无实参），直接结束
        obj = _db.get("universe") or {}  # 调用 _db.get 从本地 JSON 读键 "universe" 的数据，取不到返回 None，用空 dict 兜底（or）
        items = obj.get("items") or []  # 取 items 列表，取不到用空 list 兜底
        if len(items) >= 1000:  # 磁盘上的清单条数足够（有效）
            with _lock:  # 加锁写内存
                _mem.update({"list": items, "day": obj.get("day", ""),  # dict.update 写入内存：list=磁盘清单，day=磁盘日期（get 取不到默认空串）
                             "updated": obj.get("updated", "")})  # updated=磁盘更新时间（续上一行）
                _reindex()  # 调用 _reindex() 重建索引
            if obj.get("day") != _today():  # 磁盘清单不是今天的（跨天了）
                threading.Thread(target=_build, daemon=True).start()  # 创建后台线程并启动：实参 target=_build 指定线程执行的函数（类似 Java 的 new Thread(this::build)），daemon=True 设为守护线程（主程序退出时自动结束，不阻塞进程）；.start() 启动
            return _meta()  # 返回元信息（不等后台刷新完成，避免阻塞请求）
    if background:  # 进入这里说明要么 force=True，要么上面也没拿到有效清单；如果调用方要求后台构建
        threading.Thread(target=_build, daemon=True).start()  # 起守护线程执行 _build（不阻塞当前请求）
        return _meta()  # 立即返回当前元信息
    _build()  # 同步执行构建（会阻塞当前线程直到拉取完成）
    return _meta()  # 返回元信息


def _meta():  # 定义函数：返回清单的元信息 dict
    with _lock:  # 加锁读取状态，保证读取时数据一致
        return {  # 返回元信息字典
            "count": len(_mem["list"] or []),  # 清单条数：_mem["list"] 为 None 时用空列表兜底再取长度
            "day": _mem["day"],  # 清单日期
            "updated": _mem["updated"],  # 更新时间
            "building": _building["running"],  # 是否正在后台构建
            "progress": {"done": _building["done"], "total": _building["total"],  # 嵌套 dict：构建进度 done=已拉取条数，total=总条数
                         "error": _building["error"]},  # 构建错误信息（续上一行）
        }  # 外层字典结束


def all_list():  # 定义函数：返回全市场清单列表
    ensure()  # 调用 ensure() 确保清单已准备好（无实参）
    with _lock:  # 加锁读取
        return list(_mem["list"] or [])  # list(...) 复制一份新列表再返回（类似 new ArrayList<>(source)），避免调用方改动内部数据；None 时用空列表兜底


def sectors():  # 定义函数：统计各行业板块的标的数量，按数量降序返回
    cnt = {}  # 计数字典：key=行业名，value=数量，类似 HashMap<String, Integer>
    for x in all_list():  # 遍历调用 all_list() 得到的全部清单条目（all_list 无实参）
        if x.get("sector"):  # 取条目的 "sector" 字段，非空才统计
            cnt[x["sector"]] = cnt.get(x["sector"], 0) + 1  # 计数 +1：cnt[x["sector"]] 是下标取值并赋值（类似 map.get(key)/map.put(key, value)）；cnt.get(x["sector"], 0) 取当前计数、取不到默认 0（类似 getOrDefault），加 1 后再写回
    return sorted(cnt.items(), key=lambda kv: -kv[1])  # cnt.items() 得到 (行业, 数量) 二元组列表（类似 entrySet）；sorted 返回排序后的新列表，key=lambda kv: -kv[1]（lambda 类似 kv -> -kv.getValue()）表示按数量取负数排序即数量从大到小（降序），结果每项是 (行业, 数量) 元组


def search(q, limit=30):  # 定义函数：按代码或名称模糊搜索；q=搜索关键字，limit=最多返回条数（默认 30）
    """按代码/名称模糊搜索全市场标的（600519、茅台、300 都行）"""  # 函数文档字符串，原样保留
    q = (q or "").strip().upper()  # 关键字为 None 用空串兜底，strip() 去空白，upper() 转大写（实现不区分大小写匹配）
    if not q:  # 空关键字
        return []  # 返回空列表
    hit = []  # 命中的候选列表，元素是 (score, code, 条目dict) 三元组（tuple 类似不可变 record）
    for x in all_list():  # 遍历全部清单条目（all_list 无实参）
        name = x["name"].upper()  # 取条目的 "name" 字段转大写，便于与关键字做大写匹配
        code = x["code"]  # 取条目的展示代码
        if q in code or q in name:  # 关键字是代码的子串 或 是名称的子串（in 类似 contains；or 类似 ||）
            score = 0 if code.startswith(q) else (1 if name.startswith(q) else 2)  # 嵌套三元表达式：代码以关键字开头得 0 分（最优先）；否则名称以关键字开头得 1 分；否则 2 分
            hit.append((score, code, x))  # 追加一个三元组（类似 new Candidate(score, code, x)）
    hit.sort(key=lambda t: (t[0], t[1]))  # 原地排序：key=lambda t: (t[0], t[1]) 按 (分数, 代码) 这个 tuple 做字典序比较（分数小在前，同分按代码升序）
    return [x for _, _, x in hit[:limit]]  # 先切片 hit[:limit] 取前 limit 个；列表推导式把每个三元组解包成 (_, _, x)（下划线 "_" 是约定用不上的占位变量名），只保留第三项条目 dict 组成新 list 返回


def market_page(page=1, size=20, sort="change_pct", order="desc"):  # 定义函数：取全市场行情分页；page=页码默认1，size=每页条数默认20，sort=排序字段默认涨跌幅，order=排序方向默认降序
    """全市场行情分页：新浪服务端排序 + 分页，价格与行情时间均取新浪本页快照

    注意：不再对当前页额外叠加腾讯快照。新浪本页已带价格与逐票 ticktime，
    少一次上游请求，把腾讯配额留给「今天买什么」和持仓盯盘。
    """  # 函数文档字符串（跨行），原样保留
    page = max(1, int(page or 1))  # 调用 max 取较大值（类似 Math.max）：把 page 转 int（page 为 None/0 时用 1 兜底），下限 1，防止非法页码
    size = max(5, min(100, int(size or 20)))  # 嵌套调用：int(size or 20) 转整数（空则 20）-> min(100, ...) 上限 100（类似 Math.min）-> max(5, ...) 下限 5，把每页条数限制在 5~100
    sort = sort if sort in SORT_FIELDS else "change_pct"  # 三元表达式：sort 在排序字段映射表 SORT_FIELDS 的键里（in dict 默认判断键）就保留，否则回落为默认 "change_pct"
    order = "asc" if str(order).lower() == "asc" else "desc"  # 大小写不敏感判断：转字符串转小写后等于 "asc" 则 "asc"，否则一律 "desc"
    key = (page, size, sort, order)  # 构造缓存键：四元组 tuple（不可变，可哈希，类似 Java 的 record 作 HashMap key）
    now = time.time()  # 当前时间戳，用于缓存有效期判断
    with _lock:  # 加锁读缓存
        hit = _pages.get(key)  # 从分页缓存取该 key 对应的 (时间戳, 结果dict)，取不到 None
        if hit and now - hit[0] < PAGE_TTL:  # 命中缓存 且 缓存年龄（now - 写入时间 hit[0]）小于 8 秒有效期
            out = dict(hit[1])  # dict(...) 浅拷贝一份结果字典（类似 new HashMap<>(hit[1])），避免修改缓存里的原对象
            out["cached"] = True  # 标记本次响应来自缓存
            out["server_time"] = time.strftime("%Y-%m-%d %H:%M:%S")  # 刷新服务器当前时间字符串（格式化到秒）
            return out  # 返回缓存结果
    rows = _sina_page(page, size, SORT_FIELDS[sort], 0 if order == "desc" else 1)  # 调用 _sina_page 取一页行情：实参 page=页码，size=每页条数，SORT_FIELDS[sort]=把前端排序键翻译成新浪字段名（字典按键取值），asc=降序传 0、升序传 1（三元表达式）；返回原始行 list
    quotes_rows = [_row_to_quote(r) for r in rows]  # 列表推导式：对每行 r 调用 _row_to_quote(r)（实参 r=原始行 dict）转成统一行情 dict，组成新 list；等价于 Java 的 rows.stream().map(this::rowToQuote).collect(toList())
    # 总条数取清单规模（新浪分页不返回 total）  # 原有注释保留
    total = _meta()["count"] or 5581  # 调用 _meta() 取元信息字典再取 "count" 字段；为 0 时用 5581 兜底（全市场规模默认值）
    times = [r["ts"] for r in quotes_rows if r.get("ts")]  # 列表推导式：筛出有非空 "ts" 字段的行，取其时间字符串组成列表（类似 stream().filter().map().collect()）
    data = {  # 构造返回给前端的完整结果 dict
        "total": total,  # 总条数
        "page": page,  # 当前页码
        "size": size,  # 每页条数
        "pages": (total + size - 1) // size if total else 0,  # 三元表达式：total 非 0 时用向上取整公式 (total+size-1)//size 计算总页数（// 是整除，类似 Java 整数除法），否则 0 避免除零
        "sort": sort,  # 排序字段回显
        "order": order,  # 排序方向回显
        "rows": quotes_rows,  # 本页行情数据列表
        "live_rows": sum(1 for r in quotes_rows if r.get("price")),  # 生成器表达式 sum(1 for r in ... if ...)：遍历行情行，统计 price 非空的条数（类似 stream().filter(...).count()）；sum 对生成器求和
        "quote_time": max(times) if times else "",  # 三元表达式：times 非空则用 max 取最大时间字符串（时间格式固定，字典序最大即最新），否则空串
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),  # 数据更新时间（当前时间）
        "server_time": time.strftime("%Y-%m-%d %H:%M:%S"),  # 服务器时间（当前时间）
        "source": "新浪财经 L1 快照（全市场排序）",  # 数据来源说明
        "cached": False,  # 本次是实时拉取，非缓存
    }  # 结果字典结束
    with _lock:  # 加锁写缓存
        if len(_pages) > 400:  # 缓存条数超过 400
            _pages.clear()  # 清空缓存（类似 map.clear()），防止内存无限增长
        _pages[key] = (now, data)  # 写入缓存：key=四元组，value=(时间戳, 结果 dict)
    return data  # 返回结果

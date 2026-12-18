# -*- coding: utf-8 -*-  # 文件编码声明：告诉 Python 本文件按 UTF-8 读取（Python 3 默认即 UTF-8，保留原有声明）
"""实时行情与日K线数据层（腾讯财经为主，新浪财经兜底）

- 实时快照：https://qt.gtimg.cn/q=sh600519,sz000333   （约 3~5 秒级刷新，Level-1 延时行情）
- 日K前复权：https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh600519,day,,,320,qfq
- 兜底快照：https://hq.sinajs.cn/list=sh600519 （需 Referer）

说明：免费公开行情接口仅用于个人研究，不含 Level-2 与逐笔数据；
如需券商级实时行情，请把 DATA_PROVIDER 换成 iFinD / 券商行情网关（见 README 的接入点）。
"""  # 三引号包裹的是模块文档字符串（docstring），相当于 Java 的包/类级 Javadoc，原样保留
import json  # import 相当于 Java 的 import：导入标准库 json 模块，用来把 JSON 文本解析成 dict/list（类似 Jackson/Gson 的反序列化）
import threading  # 导入线程模块：后面用 threading.Lock() 做互斥锁（类似 Java 的 synchronized / ReentrantLock），用 threading.Thread 起线程
import time  # 导入时间模块：time.time() 返回当前 Unix 时间戳（单位秒，浮点数），类似 System.currentTimeMillis() / 1000.0
import urllib.request  # 导入 urllib 下的 request 子模块：发 HTTP 请求（Request 构造请求、urlopen 执行请求），类似 Java 的 HttpURLConnection
import urllib.error  # 导入 urllib 的 error 子模块：提供 URLError 异常类，供 try/except 捕获网络错误

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"  # 全局常量：伪装成浏览器的 User-Agent 请求头；Python 约定全大写表示常量（类似 Java 的 static final String），避免接口拒绝非浏览器请求
QUOTE_TTL = 2.0  # 实时快照内存缓存的有效期（秒）：2 秒内同一个代码重复查询直接返回缓存，不再请求上游
KLINE_TTL = 60.0  # 日K线内存缓存的有效期（秒）：60 秒内同一只股票不重复请求日K接口
SOURCE_COOLDOWN = 240.0     # 某个日K源被限流后，冷却这么久再试  # 单位秒：某个源报错后，4 分钟内不再尝试它
_down = {}  # 日K数据源冷却表：dict 类似 HashMap<String, Double>；key=数据源名（"tencent"/"eastmoney"/"sina"），value=解禁时间戳（到该时间点之前都跳过这个源）

_q_cache = {}  # 实时快照缓存：dict 类似 HashMap<String, Tuple>；key=带市场前缀的 symbol（如 "sh600519"），value=(写入时间戳, 快照dict) 二元组；tuple 类似不可变的 record/数组
_k_cache = {}  # 日K缓存：key=symbol，value=(写入时间戳, 六元组(dates, open, high, low, close, volume))
_lock = threading.Lock()  # 全局互斥锁（类似 Java 的 ReentrantLock/Lock）：多线程读写下划线缓存 dict 时用 with 加锁，防止并发读写导致数据错乱


def norm(code):  # def 定义函数（这里的函数相当于 Java 的 static 方法，不需要写在类里）；参数不写类型；Python 靠缩进划分代码块、冒号 ":" 相当于 Java 的左大括号 "{"；code 是入参，任意类型，返回统一后的 symbol
    """把 600519 / sh600519 / 600519.SH 统一成腾讯 symbol"""  # 函数体第一句字符串是函数的 docstring（文档注释，类似 Javadoc），原样保留
    c = str(code).strip().lower()  # str(code) 转字符串（类似 String.valueOf）；.strip() 去首尾空白（类似 trim）；.lower() 转小写（类似 toLowerCase），结果存入新变量 c
    if c.startswith(("sh", "sz", "bj")):  # str.startswith 判断是否以指定前缀开头（类似 startsWith）；这里传的是 tuple（不可变数组），表示"只要以其中任意一个前缀开头就为真"
        return c  # 已经带 sh/sz/bj 前缀，直接返回小写后的 symbol，函数到此结束
    if "." in c:  # in 运算符：判断子串 "." 是否出现在字符串 c 里（类似 c.contains(".")）
        num, mk = c.split(".")[0], c.split(".")[1].upper()  # c.split(".") 按点号切分成 list（类似 split 得到的数组），[0] 取第 1 段（纯数字）、[1].upper() 取第 2 段并转大写（市场后缀 SH/SZ/BJ）；逗号分隔两个变量写在同一行，等价于 Java 的 num=...; mk=...;
        return {"SH": "sh", "SZ": "sz", "BJ": "bj"}.get(mk, "sh") + num  # 花括号字面量是 dict（类似 HashMap<String,String>），.get(mk, "sh") 取键 mk 对应的值、取不到则返回默认值 "sh"（类似 getOrDefault）；再用 + 拼上纯数字，得到如 sh600519
    if c.startswith(("60", "68", "51", "58", "11", "5")):  # 按号段判断沪市：60 沪市主板、68 科创板、51/58/11/5 沪市基金等
        return "sh" + c  # 字符串用 + 拼接，前面加 sh 前缀返回
    if c.startswith(("00", "30", "12", "15", "16", "18")):  # 按号段判断深市：00 深市主板、30 创业板、12/15/16/18 深市基金等
        return "sz" + c  # 加 sz 前缀返回
    if c.startswith(("8", "4", "9")):  # 以 8、4、9 开头判断为北交所（如 830xxx、430xxx、920xxx）
        return "bj" + c  # 加 bj 前缀返回
    return "sh" + c  # 以上规则都没命中，默认按沪市处理


def display_code(sym):  # 定义函数：把腾讯 symbol 转成前端展示代码；sym 是带市场前缀的 symbol，如 sh600519
    """sh600519 -> 600519.SH"""  # 函数文档字符串，原样保留
    return sym[2:] + "." + sym[:2].upper()  # 切片语法：sym[2:] 取下标 2 到末尾（去掉前缀 "sh"），sym[:2] 取前 2 个字符（市场前缀），.upper() 转大写；再拼上点号（类似 substring + toUpperCase）


def format_ts(value):  # 定义函数：把数据源返回的 14 位时间戳字符串格式化成可读时间；value 是原始时间值
    """20261215150003 -> 2026-12-15 15:00:03，便于前端直接展示数据源时间"""  # 函数文档字符串，原样保留
    s = str(value or "").strip()  # Python 的 or 类似 Java 的 ||，但返回的是第一个"为真"的操作数本身：value 为 None（类似 null）或空串时取 ""；再 str() 转字符串、strip() 去首尾空白
    if len(s) == 14 and s.isdigit():  # len(s) 取字符串长度（类似 length()）；and 类似 Java 的 &&；s.isdigit() 判断是否全部是数字字符
        return "%s-%s-%s %s:%s:%s" % (s[:4], s[4:6], s[6:8], s[8:10], s[10:12], s[12:14])  # 百分号格式化（老式写法，类似 String.format）：%s 依次被右侧 tuple 里的 6 个切片替换；切片分别切出年、月、日、时、分、秒
    return s  # 不是 14 位纯数字（如空串）就原样返回


def _http(url, referer=None, timeout=8):  # 定义模块内部辅助函数（下划线开头是约定，表示私有，类似 Java 的 private）；url=请求地址，referer=可选请求头默认 None（类似 null，Python 用带默认值的参数代替 Java 的方法重载），timeout=超时秒数默认 8
    headers = {"User-Agent": UA}  # 构造请求头 dict（类似 new HashMap<>()），先放入 User-Agent 键值对
    if referer:  # 真值判断：referer 为非空字符串时条件成立（类似 referer != null && !referer.isEmpty()）
        headers["Referer"] = referer  # 往字典里追加/覆盖键 "Referer"（类似 map.put("Referer", referer)），新浪行情接口要求带这个防盗链头
    req = urllib.request.Request(url, headers=headers)  # 构造 HTTP 请求对象：实参 url=目标地址字符串，headers=上面组装好的请求头字典（关键字实参，按参数名传入）
    return urllib.request.urlopen(req, timeout=timeout).read()  # urlopen 发起请求：实参 req=请求对象，timeout=超时秒数，返回响应对象；再 .read() 读出响应体，返回 bytes（类似 byte[]）


def _parse_tencent(sym, payload):  # 定义函数：解析腾讯接口返回的一行文本；sym=带市场前缀的 symbol，payload=接口返回的原始一行字符串（形如 v_sh600519="1~贵州茅台~600519~...";）
    body = payload.split('="', 1)[1].rstrip('";\n')  # payload.split('="', 1) 按 '="' 最多切 1 次得到 list，[1] 取等号引号之后的整段；rstrip('";\n') 去掉末尾可能出现的引号、分号和换行（类似去掉尾部噪音字符）
    f = body.split("~")  # 按 ~ 切分成字段 list：腾讯行情各字段用 ~ 分隔
    if len(f) < 35:  # 字段数少于 35 说明这一行数据不完整或格式异常
        return None  # 返回 None（类似 Java 的 null），表示解析失败
    def num(idx, d=0.0):  # 在函数内部再定义一个小函数（嵌套函数，作用类似 Java 的私有辅助方法）；idx=字段下标，d=转换失败时的默认值（浮点 0.0）
        try:  # try 块开始：下面代码可能抛异常；Python 用 try/except 代替 Java 的 try/catch，用缩进代替大括号
            return float(f[idx])  # 取第 idx 个字段并转成 float（类似 Double.parseDouble），成功直接返回
        except (ValueError, IndexError):  # 捕获两种异常：ValueError=字符串不是合法数字（类似 NumberFormatException），IndexError=下标越界（类似 ArrayIndexOutOfBoundsException）；tuple 里列出多个类型等价于 Java 的多重 catch（用 | 或分多个 catch）
            return d  # 转换失败返回默认值 d，保证调用方不会因脏数据崩溃
    return {  # 返回行情快照 dict（类似 Map<String, Object>），键值按行列出
        "symbol": sym,  # 带市场前缀的 symbol，如 sh600519
        "code": display_code(sym),  # 调用 display_code 转展示代码（唯一实参 sym=本函数的 symbol），如 600519.SH
        "name": f[1],  # 下标 1 的字段是股票名称
        "price": num(3),  # 调用内部函数 num：idx=3 取第 3 个字段即最新价，失败返回默认 0.0
        "prev_close": num(4),  # num(idx=4)，昨收价
        "open": num(5),  # num(idx=5)，今开价
        "volume": int(num(6)),          # 手  # num(idx=6) 取成交量（单位手），再 int() 转整数（类似 (int) 强转），剔除小数
        "time": f[30] if len(f) > 30 else "",  # 三元表达式 a if 条件 else b（类似 Java 的 条件 ? a : b）：字段够 30 个就取 f[30] 原始时间字符串，否则空串
        "ts": format_ts(f[30] if len(f) > 30 else ""),  # 调用 format_ts 把原始时间串格式化为可读时间（唯一实参=上面同样的条件取值结果），字段不足则传空串
        "change": num(31),  # num(idx=31)，涨跌额
        "change_pct": num(32),  # num(idx=32)，涨跌幅 %
        "high": num(33),  # num(idx=33)，最高价
        "low": num(34),  # num(idx=34)，最低价
        "amount": num(37) * 1e4,        # 万元 -> 元  # num(idx=37) 取成交额（万元）；1e4 是科学计数法=10000.0，乘以它把万元换算成元
        "turnover": num(38),            # 换手率 %  # num(idx=38)
        "pe": num(39),  # num(idx=39)，市盈率
        "amplitude": num(43),  # num(idx=43)，振幅 %
        "float_cap": num(44),           # 亿元  # num(idx=44)，流通市值（亿元）
        "total_cap": num(45),           # 亿元  # num(idx=45)，总市值（亿元）
        "pb": num(46),  # num(idx=46)，市净率
        "limit_up": num(47),  # num(idx=47)，涨停价
        "limit_down": num(48),  # num(idx=48)，跌停价
        "source": "tencent",  # 标记数据来源为腾讯
    }  # 字典结束（Python 用缩进+括号闭合，无分号）


def _parse_sina(sym, payload):  # 定义函数：解析新浪接口返回的一行文本；sym=带市场前缀的 symbol，payload=原始一行字符串（形如 var hq_str_sh600519="贵州茅台,开盘,昨收,...";）
    body = payload.split('="', 1)[1].rstrip('";\n')  # 按 '="' 切 1 次取等号引号之后的部分（[1]），再用 rstrip 去掉末尾的引号/分号/换行
    f = body.split(",")  # 新浪行情字段用英文逗号分隔，按逗号切成字段 list
    if len(f) < 10 or not f[0]:  # or 类似 Java 的 ||：字段不足 10 个 或 第 0 个字段（名称）为空，说明数据无效
        return None  # 返回 None（类似 null）表示解析失败
    def num(idx):  # 内部小函数：把第 idx 个字段转数字，失败返回 0.0；idx=字段下标
        try:  # try 块
            return float(f[idx])  # 转 float 并返回
        except (ValueError, IndexError):  # 数字格式非法 或 下标越界
            return 0.0  # 兜底返回 0.0
    price, prev = num(3), num(2)  # 同时赋值两个变量：price=最新价（num(idx=3)）、prev=昨收价（num(idx=2)）
    ts = ((f[30] + " " + f[31]).strip()) if len(f) > 31 else ""  # 三元表达式：字段数 > 31 时把日期 f[30] 和时间 f[31] 用空格拼起来并去首尾空白，否则空串（外层多余括号不影响结果）
    return {  # 返回快照 dict（类似 Map<String,Object>）
        "symbol": sym, "code": display_code(sym), "name": f[0],  # symbol 原样；调用 display_code(sym) 生成展示代码；f[0] 是股票名称
        "price": price, "prev_close": prev, "open": num(1),  # 最新价、昨收价直接用上面变量；num(idx=1) 取今开价
        "volume": int(num(8) / 100), "time": ts, "ts": ts,  # num(idx=8) 是成交量（股），除以 100 换算成手再 int() 取整；时间和格式化时间都用上面拼好的 ts
        "change": round(price - prev, 2),  # round(x, 2) 四舍五入保留 2 位小数（类似 Math.round 保留位数版），这里算涨跌额
        "change_pct": round((price / prev - 1) * 100, 2) if prev else 0.0,  # 三元表达式：昨收 prev 非 0 时算涨跌幅（(最新/昨收-1)*100）并保留 2 位小数，否则返回 0.0（避免除零）
        "high": num(4), "low": num(5), "amount": num(9),  # num(idx=4) 最高价、num(idx=5) 最低价、num(idx=9) 成交额（元）
        "turnover": 0, "pe": 0, "amplitude": 0,  # 新浪该接口拿不到换手率/市盈率/振幅，统一填 0
        "float_cap": 0, "total_cap": 0, "pb": 0,  # 同样，流通市值/总市值/市净率填 0
        "limit_up": round(prev * 1.1, 2), "limit_down": round(prev * 0.9, 2),  # 用昨收 *1.1 / *0.9 近似估算涨停价/跌停价（保留 2 位小数）
        "source": "sina",  # 标记数据来源为新浪
    }  # 字典结束


def fetch_quotes(codes):  # 定义函数：批量拉取实时快照；codes=股票代码列表（可混杂 600519 / sh600519 / 600519.SH 等格式）
    """批量实时快照，返回 {display_code: quote}；超过 60 只自动分块请求"""  # 文档字符串（docstring），原样保留
    syms, seen = [], set()  # 一条语句同时初始化两个变量：syms=空 list（类似 ArrayList<String>）用于存放归一化后的 symbol，seen=空 set（类似 HashSet<String>）用于去重
    for c in codes:  # 增强 for 循环，等价于 Java 的 for (String c : codes)；用冒号+缩进体代替大括号
        s = norm(c)  # 调用 norm 归一化：实参 c=当前遍历到的代码，返回值存进 s（腾讯 symbol）
        if s not in seen:  # not in：判断 s 不在集合 seen 里（类似 !seen.contains(s)）
            seen.add(s)  # set 的 add 加入集合（类似 HashSet.add）
            syms.append(s)  # list 的 append 在末尾追加（类似 ArrayList.add），保持顺序
    out = {}  # 结果 dict：key=展示代码，value=快照 dict，类似 HashMap<String, Map<String,Object>>
    for i in range(0, len(syms), 60):  # range(起点, 终点, 步长) 生成 0,60,120... 序列；等价于 Java 的 for (int i=0; i<syms.size(); i+=60)，每批 60 只
        out.update(_fetch_batch(syms[i:i + 60]))  # 切片 syms[i:i+60] 取下标 [i, i+60) 的子列表（不含右端）；_fetch_batch 是下面的批量拉取函数，实参=该子列表；dict.update 把返回的字典合并进 out（类似 Map.putAll）
    return out  # 返回汇总后的全部快照


def _fetch_batch(syms):  # 定义函数：拉取一批 symbol 的实时快照（先查缓存，再腾讯，再新浪兜底）；syms=本批 symbol 列表
    now = time.time()  # 记录当前时间戳（秒），用于判断缓存是否过期、作为新缓存的写入时间
    out, miss = {}, []  # out=最终结果 dict；miss=需要回源请求的 symbol 列表
    with _lock:  # with 语句（上下文管理器）：进入代码块时自动加锁、离开时自动解锁（即使中途异常也解锁），类似 Java 的 synchronized(lock){...} 或 try-with-resources；_lock 是上面的全局互斥锁
        for s in syms:  # 遍历本批每个 symbol
            hit = _q_cache.get(s)  # 从实时缓存 dict 取 s 对应的值，取不到返回 None（dict.get 不抛异常，类似 map.get）
            if hit and now - hit[0] < QUOTE_TTL:  # hit 非 None 且 缓存年龄（当前时间 - 写入时间 hit[0]）小于有效期 2 秒；tuple 用下标 [0] 取第 1 个元素
                out[hit[1]["code"]] = hit[1]  # 命中缓存：tuple 下标 [1] 是快照 dict，取它的 "code" 字段做 key 写入 out
            else:  # 没命中或已过期
                miss.append(s)  # 放进待回源列表
    if not miss:  # not：逻辑取反（类似 !）；miss 为空列表说明全部命中缓存
        return out  # 直接返回结果，不发网络请求

    fetched = {}  # 存放本次从网络抓到的 symbol -> 快照 dict
    try:  # try 块开始：下面可能发生网络异常
        raw = _http("https://qt.gtimg.cn/q=" + ",".join(miss)).decode("gbk", "ignore")  # ",".join(miss) 用逗号把 miss 列表拼成一个字符串（类似 String.join），再拼接腾讯批量行情地址；_http 只传 url 实参（referer=None、timeout=8 走默认值）返回 bytes；.decode("gbk", "ignore") 按 GBK 解码成字符串，"ignore" 表示忽略无法解码的字节
        for line in raw.split(";"):  # 腾讯返回多条记录用分号分隔，按 ";" 切成多行逐条处理
            line = line.strip()  # 去掉首尾空白/换行，重新赋值给 line
            if "=" not in line or not line.startswith("v_"):  # or 类似 ||：不含等号 或 不是以 "v_" 开头的行直接忽略
                continue  # 跳过本轮循环剩余代码，进入下一次迭代（类似 Java 的 continue）
            sym = line[2:line.index("=")]  # line.index("=") 找等号下标（类似 indexOf）；切片 [2:下标] 截出等号前、去掉 "v_" 的部分，即 symbol（如 sh600519）
            q = _parse_tencent(sym, line)  # 调用腾讯解析函数：实参 sym=上面截出的 symbol，line=这一整行原始文本；返回快照 dict 或 None
            if q:  # dict 非空为"真"，表示解析成功
                fetched[sym] = q  # 记入 fetched 字典（类似 map.put）
    except (urllib.error.URLError, OSError, ValueError):  # 捕获网络错误 URLError、系统 IO 错误 OSError、值错误 ValueError（如超时、连接失败、域名解析失败）
        pass  # pass 是空语句"什么都不做"，即忽略异常继续往下走兜底逻辑（Java 的 catch 块可以写 {}，Python 必须写 pass 占位）

    todo = [s for s in miss if s not in fetched]  # 列表推导式：遍历 miss，筛出不在 fetched 里的 symbol 组成新 list；等价于 Java 的 miss.stream().filter(s -> !fetched.containsKey(s)).collect(Collectors.toList())
    if todo:  # todo 非空：说明还有腾讯没取到的票，需要走新浪兜底
        try:  # try 块
            req_raw = _http("https://hq.sinajs.cn/list=" + ",".join(todo),  # 调用 _http 抓新浪批量行情：第 1 个实参 url=新浪接口地址+逗号拼接的 todo 列表
                            referer="https://finance.sina.com.cn").decode("gbk", "ignore")  # 第 2 个实参 referer=新浪要求的 Referer 请求头地址（按关键字传参）；timeout 未传用默认 8 秒；返回 bytes 后按 GBK 解码
            for line in req_raw.split(";"):  # 按分号切成多条逐条处理
                line = line.strip()  # 去首尾空白
                if "=" not in line or not line.startswith("var hq_str_"):  # 不含等号 或 不以 "var hq_str_" 开头的行忽略
                    continue  # 跳过本轮
                sym = line[len("var hq_str_"):line.index("=")]  # len("var hq_str_") 是前缀长度；切片从该位置截到等号前，得到 symbol
                q = _parse_sina(sym, line)  # 调用新浪解析函数：实参 sym=symbol，line=整行原文；返回快照 dict 或 None
                if q:  # 解析成功
                    fetched[sym] = q  # 记入 fetched
        except (urllib.error.URLError, OSError, ValueError):  # 同上：网络/IO/解析异常
            pass  # 忽略异常，新浪也失败就只返回已有结果

    with _lock:  # 加锁写缓存和结果
        for s, q in fetched.items():  # dict.items() 返回 (键, 值) 二元组序列，可用两个变量解包遍历（类似 Java 的 entrySet() 循环）
            _q_cache[s] = (now, q)  # 写入缓存：value 是 (写入时间, 快照) 二元组
            out[q["code"]] = q  # 同时写入返回结果，key 用展示代码
    return out  # 返回本批结果


def fetch_kline(code, days=300):  # 定义函数：取某只股票的日K数据；code=代码，days=要取最近多少根K线（默认 300）
    """日K前复权，返回 (dates, open, high, low, close, volume[手])

    依次尝试腾讯（前复权）-> 东财（前复权）-> 新浪（不复权，兜底北交所/新股），
    任一源返回的样本不足 70 根就换下一个，保证全市场扫描时不因单源抖动漏票。
    """  # 函数文档字符串，原样保留（说明返回值是 6 个列表组成的 tuple）
    sym = norm(code)  # 调用 norm 归一化成腾讯 symbol（实参 code）
    now = time.time()  # 记录当前时间戳
    with _lock:  # 加锁读缓存
        hit = _k_cache.get(sym)  # 查日K缓存
        if hit and now - hit[0] < KLINE_TTL and len(hit[1][0]) >= min(days, 120):  # hit 存在 且 缓存未超 60 秒 且 缓存的日期列表 hit[1][0] 长度 >= min(days, 120)（min 取两者较小值，类似 Math.min）；条件之间是短路与（同 Java &&）
            return hit[1]  # 全部满足直接用缓存：hit[1] 是六元组 (dates, open, high, low, close, volume)

    err = None  # 记录最后一个失败原因（异常对象），初始 None
    for name, fn in (("tencent", _kline_tencent), ("eastmoney", _kline_eastmoney),  # 遍历一个 tuple，每项是 (数据源名, 对应的取数函数)；for 两个变量解包（Python 里函数可以作为值传递，类似 Java 的方法引用）
                     ("sina", _kline_sina)):  # 第三个源：新浪
        if time.time() < _down.get(name, 0):  # 该源在冷却表 _down 中且当前时间还没到解禁时间（_down.get 取不到时默认 0，即从未冷却过）
            continue  # 跳过这个源，试下一个
        try:  # try 块
            data = fn(sym, days)  # 调用当前源函数（fn 指向 _kline_tencent/_kline_eastmoney/_kline_sina 之一）：实参 sym=symbol，days=需要根数；返回六元组
        except Exception as e:  # except 捕获任意异常并绑定到变量 e（类似 Java 的 catch (Exception e)）
            _down[name] = time.time() + SOURCE_COOLDOWN  # 把该源冷却到"当前时间 + 240 秒"
            err = e  # 保存异常对象
            continue  # 换下一个源重试
        if data and len(data[4]) >= 70:  # data 非空（六元组：0日期 1开 2高 3低 4收 5量）且收盘价列表 data[4] 至少有 70 根
            with _lock:  # 加锁写缓存
                _k_cache[sym] = (now, data)  # 缓存 (时间戳, 数据)
            return data  # 达标立即返回
        err = err or RuntimeError("%s 日K样本不足（%d 根）" % (sym, len(data[4]) if data else 0))  # a or b：err 为 None 时则用右侧新建的 RuntimeError 对象（or 返回第一个为真的操作数）；% 格式化中 %s=symbol，%d=(data 非空则 len(data[4]) 否则 0)；RuntimeError 类似 Java 的 RuntimeException
    raise RuntimeError("未获取到 %s 的日K数据：%s" % (sym, err))  # raise 抛出异常（类似 Java 的 throw）；三个源都失败时抛出，附带最后错误信息


def _kline_tencent(sym, days):  # 定义函数：从腾讯接口取日K（前复权）；sym=symbol，days=根数
    url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,,%d,qfq"  # 圆括号里是跨行字符串拼接：括号内相邻的字符串字面量会自动拼接成一个字符串
           % (sym, max(days, 120)))  # 百分号格式化：右侧 tuple (sym, max(days,120)) 依次替换 %s（代码）和 %d（条数）；max(days,120) 保证至少取 120 根（类似 Math.max）；param 里 day=日线、qfq=前复权
    raw = _http(url).decode("utf-8", "ignore")  # 调用 _http：唯一实参 url=上面拼好的地址（其余参数走默认）；返回 bytes 后按 UTF-8 解码成字符串
    obj = json.loads(raw)  # json.loads 把 JSON 字符串解析成 Python dict/list（类似 Jackson 的 objectMapper.readValue）
    node = obj.get("data", {}).get(sym) or {}  # 链式取值：先 obj.get("data", {}) 取 data 字段、取不到用空 dict 兜底（避免对 None 继续点号调用报错），再对结果 .get(sym) 取该股票的节点；若为 None 则用 {} 兜底（or）
    rows = node.get("qfqday") or node.get("day") or []  # 优先取前复权 K线列表 "qfqday"，没有则取不复权 "day"，都没有则空 list
    if not rows:  # 一条 K线都没有
        raise RuntimeError("未获取到 %s 的日K数据" % sym)  # 抛异常（% 格式化，唯一实参 sym 替换 %s）

    dates, o, h, l, c, v = [], [], [], [], [], []  # 同时拆包赋值 6 个空 list：日期、开盘、最高、最低、收盘、成交量（Java 要写 6 行）
    for r in rows[-days:]:  # 切片 rows[-days:]：从列表末尾倒数 days 个元素取到结尾（负数下标表示从尾部数）；逐个元素 r 处理
        try:  # try 块
            dates.append(r[0])  # append 追加到日期列表（类似 ArrayList.add）；r[0] 是日期字符串
            o.append(float(r[1]))  # r[1] 开盘价，转 float 后追加到开盘列表 o
            c.append(float(r[2]))  # r[2] 收盘价（腾讯列顺序是 开、收、高、低、量），追加到收盘列表 c
            h.append(float(r[3]))  # r[3] 最高价，追加到最高列表 h
            l.append(float(r[4]))  # r[4] 最低价，追加到最低列表 l
            v.append(float(r[5]))  # r[5] 成交量（手），追加到成交量列表 v
        except (ValueError, IndexError):  # 某行数字非法 或 列不够
            continue  # 跳过这一行，继续下一行
    if len(c) < 10:  # 有效收盘价不足 10 根
        raise RuntimeError("腾讯日K样本不足：%s" % sym)  # 抛异常
    return dates, o, h, l, c, v  # 返回 6 元组（tuple 不可变，类似 record），顺序：日期、开、高、低、收、量


def _kline_eastmoney(sym, days):  # 定义函数：从东方财富接口取日K（前复权）；sym=symbol，days=根数
    secid = ("1." if sym.startswith("sh") else "0.") + sym[2:]  # 三元表达式（类似 Java 的 条件 ? a : b）：以 sh 开头取 "1."，否则取 "0."；再拼上 sym[2:]（切掉 sh/sz 前缀的纯数字）；东财用 "1.600519" 这样的 secid 区分市场
    url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=%s"  # 跨行字符串拼接被括号包住，相邻字面量自动连接
           "&fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55,f56&klt=101&fqt=1&lmt=%d"  # fields1/fields2 指定返回字段（f51~f56 为 日期/开/收/高/低/量）；klt=101=日K；fqt=1=前复权；lmt=返回条数
           % (secid, max(days, 120)))  # 百分号格式化：%s 被 secid 替换，%d 被 max(days,120)（至少 120 根）替换
    raw = _http(url).decode("utf-8", "ignore")  # 调用 _http：实参 url=上面拼好的接口地址（其余用默认）；返回 bytes 后按 UTF-8 解码
    node = (json.loads(raw).get("data") or {})  # json.loads(raw) 解析 JSON 后 .get("data") 取 data 字段；为 None 时用空 dict {} 兜底（外层括号仅用于分组）
    rows = node.get("klines") or []  # 取 klines 列表，取不到用空 list 兜底
    if not rows:  # 无数据
        raise RuntimeError("未获取到 %s 的日K数据" % sym)  # 抛异常
    dates, o, h, l, c, v = [], [], [], [], [], []  # 初始化 6 个结果 list
    for r in rows[-days:]:  # 切片取最后 days 条，逐条处理
        f = r.split(",")  # 每条是 "日期,开盘,收盘,最高,最低,成交量" 的逗号字符串，切成字段 list
        try:  # try 块
            dates.append(f[0])  # f[0] 日期字符串
            o.append(float(f[1]))  # f[1] 开盘价
            c.append(float(f[2]))  # f[2] 收盘价（东财列顺序也是 开、收、高、低、量）
            h.append(float(f[3]))  # f[3] 最高价
            l.append(float(f[4]))  # f[4] 最低价
            v.append(float(f[5]))  # f[5] 成交量（手）
        except (ValueError, IndexError):  # 数字非法 或 字段不够
            continue  # 跳过该条
    return dates, o, h, l, c, v  # 返回 6 元组


def _kline_sina(sym, days):  # 定义函数：从新浪取日K（不复权，作兜底）；sym=symbol，days=根数
    """新浪日K兜底（不复权）：北交所与新股在腾讯/东财常常取不到"""  # 函数文档字符串，原样保留
    url = ("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"  # 跨行字符串拼接第一段：新浪 K线接口地址
           "?symbol=%s&scale=240&ma=no&datalen=%d" % (sym, max(days, 120)))  # symbol=代码；scale=240 表示 240 分钟即日线；ma=no 不返回均线；datalen=条数；%s/%d 被 (sym, max(days,120)) 替换
    raw = _http(url, referer="https://finance.sina.com.cn").decode("utf-8", "ignore")  # 调用 _http：第 1 个实参 url=接口地址，第 2 个实参 referer=新浪要求的防盗链 Referer 头（timeout 用默认 8 秒）；返回 bytes 后 UTF-8 解码
    rows = json.loads(raw or "[]")  # raw 为空字符串时用 "[]" 兜底（or），再交给 json.loads 解析成 list
    if not rows:  # 空列表
        raise RuntimeError("新浪未返回 %s 的日K" % sym)  # 抛异常
    dates, o, h, l, c, v = [], [], [], [], [], []  # 初始化 6 个结果 list
    for r in rows[-days:]:  # 取最后 days 条，逐条处理；这里每条 r 是 JSON 对象即 dict
        try:  # try 块
            dates.append(r["day"])  # 字典按 key "day" 取日期（与 map.get 不同，键不存在会抛 KeyError，由下面捕获）
            o.append(float(r["open"]))  # 取 "open" 开盘价转 float
            h.append(float(r["high"]))  # 取 "high" 最高价
            l.append(float(r["low"]))  # 取 "low" 最低价
            c.append(float(r["close"]))  # 取 "close" 收盘价
            v.append(float(r["volume"]) / 100.0)     # 股 -> 手  # 新浪成交量单位是股，除以 100 换算成手
        except (KeyError, ValueError):  # KeyError=字典缺少某个键（类似 Java 里 map 取不到键的场景），ValueError=转数字失败
            continue  # 跳过该条
    return dates, o, h, l, c, v  # 返回 6 元组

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
import os  # 导入标准库 os：用来读环境变量（相当于 Java 的 System.getenv）
import threading  # 导入线程库：用来创建可重入锁 RLock 和后台线程 Thread（相当于 Java 的 ReentrantLock / Thread）
import time  # 导入时间库：获取当前时间戳、格式化日期时间（相当于 Java 的 System.currentTimeMillis() + SimpleDateFormat）
import uuid  # 导入 uuid 库：生成全局唯一字符串，用来给每条持仓记录生成 id

from . import notify, quotes  # 从当前包（core）导入 notify（微信推送模块）和 quotes（行情/日K数据模块）；"." 表示当前包，类似 Java 同包直接引用类名
from .store import Store  # 从当前包的 store 模块导入 Store 类（极简 JSON 文件存储，类似一个简易 DAO）

_store = Store("watch.json")  # 创建持仓数据存储对象，数据落盘到 data/watch.json；key 是手机号，value 是该用户的账户字典
_lock = threading.RLock()  # 创建可重入锁（同一线程可重复加锁，类似 Java 的 ReentrantLock），保护多线程下的读写
_mcache = {}  # 内存字典（类似 HashMap<String, Object>）：缓存每个标的的技术指标，key=股票代码，value=(缓存时间戳, 指标字典)
_started = {"on": False}  # 用字典包一个布尔值表示"后台线程是否已启动"；Python 没有按引用传递的布尔变量，用可变字典当容器
_last_tick = {"ts": 0}  # 记录最后一次执行盯盘的时间戳（秒），同样用字典当可变容器

CFG = {  # 全局配置字典（类似 Map<String, Object>），所有参数都支持用环境变量覆盖
    "poll": int(os.getenv("WATCH_POLL", "60")),            # 交易时段轮询秒数：读环境变量 WATCH_POLL，未设置则默认字符串 "60"，int() 把字符串转成整数
    "poll_idle": int(os.getenv("WATCH_POLL_IDLE", "300")),  # 非交易时段轮询秒数：读环境变量 WATCH_POLL_IDLE，默认 "300"，再转成整数
    "max_sl_pct": float(os.getenv("WATCH_MAX_SL", "0.07")),  # 最大止损比例：WATCH_MAX_SL，默认 "0.07"（即 7%），float() 把字符串转成小数
    "min_risk_pct": float(os.getenv("WATCH_MIN_RISK", "0.03")),  # 最小风险比例：WATCH_MIN_RISK，默认 "0.03"（即 3%）
    "atr_mult": float(os.getenv("WATCH_ATR_MULT", "1.5")),  # ATR 倍数：WATCH_ATR_MULT，默认 "1.5"，用于 1.5×ATR 计算风险额度
    "time_stop_days": int(os.getenv("WATCH_TIME_STOP", "7")),  # 时间止损天数：WATCH_TIME_STOP，默认 "7" 个自然日
    "portfolio_warn": float(os.getenv("WATCH_PORTFOLIO_WARN", "0.03")),  # 组合浮亏警戒比例：WATCH_PORTFOLIO_WARN，默认 "0.03"（总资金的 3%）
    "dedup_min": int(os.getenv("WATCH_DEDUP_MIN", "30")),  # 同一条规则重复推送的冷却分钟数：WATCH_DEDUP_MIN，默认 "30" 分钟
}  # 配置字典结束（右大括号相当于 Java 对象的收尾）

RULES = [  # 规则说明列表（类似 List<Map<String, Object>>），用于前端展示"监控规则"；每个元素是一个字典
    {"key": "stop", "formula": "现价 ≤ 移动止损线（初始为 成本−risk）", "level": "urgent", "action": "立即清仓"},  # 规则1：跌破止损线 → 紧急、立即清仓
    {"key": "tp2", "formula": "现价 ≥ 成本 + 2×risk", "level": "urgent", "action": "全部卖出"},  # 规则2：达到 2R 目标 → 紧急、全部卖出
    {"key": "tp1", "formula": "现价 ≥ 成本 + 1×risk", "level": "warn", "action": "卖出一半，剩余止损提到成本"},  # 规则3：达到 1R 目标 → 警告、卖一半
    {"key": "ma20", "formula": "现价 < MA20 × 0.995", "level": "warn", "action": "趋势转弱，建议减半仓"},  # 规则4：跌破 20 日均线 → 警告、建议减半仓
    {"key": "trail", "formula": "浮盈为正 且 现价 ≤ 最高价 − 1.5×ATR", "level": "warn", "action": "利润回吐，考虑先卖"},  # 规则5：从最高价回撤超 1.5×ATR → 警告
    {"key": "time", "formula": "持有 ≥ 7 天 且 浮盈 < 0.5%", "level": "info", "action": "效率低，考虑换股"},  # 规则6：持有超时无盈利 → 仅提示（info 不推送）
    {"key": "portfolio", "formula": "持仓浮亏合计 ≥ 总资金 3%", "level": "urgent", "action": "整体降仓"},  # 规则7：组合整体浮亏超 3% → 紧急降仓
]  # RULES 列表结束


def _is_trading_time():  # 定义函数 _is_trading_time，判断当前是否处于 A 股交易时段；Python 用 def 定义方法，无返回类型声明，末尾冒号相当于 Java 的左大括号
    t = time.localtime()  # 取本地当前时间，返回 struct_time 结构（类似 Java 的 Calendar/LocalDateTime），含 tm_wday、tm_hour、tm_min 等字段
    if t.tm_wday >= 5:  # tm_wday 表示星期几：0=周一 … 4=周五，>=5 即周六、周日（周末休市）
        return False  # 返回 False（相当于 Java 的 false）：当前非交易时段；Python 用缩进代替大括号
    hm = t.tm_hour * 100 + t.tm_min  # 把"时:分"拼成一个整数，例如 9:35 → 935、13:05 → 1305，便于做区间比较
    return (930 <= hm <= 1130) or (1300 <= hm <= 1500)  # 上午 9:30~11:30 或 下午 13:00~15:00 返回 True；Python 支持链式比较 930 <= hm <= 1130（相当于 Java 的 hm >= 930 && hm <= 1130），or 相当于 Java 的 ||


def _acct(phone):  # 定义函数 _acct：按手机号读取该用户的账户数据字典
    return _store.get(phone) or {"positions": [], "alerts": [], "capital": 100000.0}  # 调用 _store.get(phone) 从 JSON 存储读该手机号的数据（读不到返回 None）；"or" 表示若为 None/空就回退到默认字典：positions=空列表(ArrayList)，alerts=空列表，capital=10 万本金；None 相当于 Java 的 null


def _metrics(code):  # 定义函数 _metrics：计算某个标的的技术指标（传入股票代码）
    """MA20 / MA60 / ATR14 / 20 日最低，缓存 30 分钟"""  # 函数文档字符串（docstring），说明本函数返回值含义：20日均线/60日均线/14日平均真实波幅/20日最低价，结果缓存 30 分钟
    now = time.time()  # 取当前 Unix 时间戳（秒，浮点数），相当于 Java 的 System.currentTimeMillis() / 1000.0
    hit = _mcache.get(code)  # 从内存缓存字典里取该代码的缓存项（读不到返回 None）
    if hit and now - hit[0] < 1800:  # 若缓存存在(hit 非 None) 且 距缓存时间(hit[0])不足 1800 秒(30 分钟)
        return hit[1]  # 直接返回缓存中的指标字典 hit[1]，不重新计算
    dates, o, h, l, c, v = quotes.fetch_kline(code, 120)  # 调用 quotes.fetch_kline(code, 120) 拉取日K线：参数1 code=股票代码，参数2 120=取最近 120 根日K；返回 6 个值(元组 tuple，相当于不可变数组/record)依次是日期列表、开盘价列表、最高价列表、最低价列表、收盘价列表、成交量列表；Python 支持多变量解包赋值
    n = len(c)  # 收盘价列表的长度，即实际拿到的 K 线根数（len 相当于 Java 的 List.size()）
    ma20 = sum(c[-20:]) / min(20, n) if n else 0  # 计算 20 日均线：c[-20:] 是列表切片(取最后 20 个收盘价，相当于 subList)，sum() 求和；min(20, n) 取 20 和 n 的较小值防止不足 20 根时除错；"if n else 0" 是条件表达式（相当于 Java 的三元运算符 n != 0 ? ... : 0），n 为 0 时结果为 0
    ma60 = sum(c[-60:]) / min(60, n) if n else 0  # 同理计算 60 日均线：取最后 60 个收盘价求平均，K 线不足时按实际根数 n 平均，n 为 0 则为 0
    trs = []  # 新建空列表（相当于 ArrayList<Double>），用来存最近 14 天的真实波幅 True Range
    for i in range(max(1, n - 14), n):  # for 循环遍历下标 i；range(起点, 终点) 生成从 max(1, n-14) 到 n-1 的整数序列，即最近 14 根K线的下标；max(1, n-14) 保证下标至少从 1 开始（因为下面要用 i-1 取前一日收盘价）
        pc = c[i - 1]  # 前一日收盘价（当前下标 i 的前一个元素）
        trs.append(max(h[i] - l[i], abs(h[i] - pc), abs(l[i] - pc)))  # 计算并追加当日的真实波幅：max(当日最高-当日最低, |当日最高-昨收|, |当日最低-昨收|)；max()/abs() 分别相当于 Java 的 Math.max/Math.abs；append 相当于 List.add
    atr = sum(trs) / len(trs) if trs else 0.0  # ATR14 = 真实波幅列表的平均值（sum 求和 / len 个数）；列表为空时取 0.0（避免除以 0）
    m = {"ma20": round(ma20, 3), "ma60": round(ma60, 3), "atr": round(atr, 3),  # 组装指标字典：round(x, 3) 四舍五入保留 3 位小数；键 ma20=20日均线、ma60=60日均线、atr=ATR14
         "ll20": round(min(l[-20:]), 3) if n else 0.0, "close": round(c[-1], 3),  # 续上行字典：ll20=最近 20 日最低价（切片取最后 20 个最低价，min 取最小，再保留 3 位），n 为 0 时为 0.0；close=最新收盘价 c[-1]，保留 3 位
         "date": dates[-1] if dates else ""}  # 续上行字典收尾：date=最后一根 K 线的日期（dates[-1]），日期列表为空时给空字符串 ""
    _mcache[code] = (now, m)  # 把 (当前时间戳, 指标字典) 作为元组(tuple，相当于不可变数组)写入内存缓存，key 为股票代码
    return m  # 返回指标字典


def _days(buy_date):  # 定义函数 _days：计算从买入日期到今天经过了多少个自然日
    try:  # try 块开始（相当于 Java 的 try { ... }），下面代码可能抛异常
        return max(0, int((time.time() - time.mktime(time.strptime(buy_date, "%Y-%m-%d"))) // 86400))  # time.strptime(buy_date, "%Y-%m-%d") 把 "2026-12-15" 按格式解析成时间结构；time.mktime(...) 转成本地时间戳（秒）；time.time() 是现在时间戳，相减得经过秒数；"//" 是整除（相当于 Java 的 / 取整），除以 86400 得天数；int() 转成整数；max(0, ...) 保证不出现负数（未来日期按 0 天算）
    except (ValueError, TypeError):  # 捕获日期格式非法或类型错误（相当于 Java 的 catch (ValueError | TypeError e)）
        return 0  # 解析失败时按持有 0 天处理


def add_position(phone, code, shares, cost=None, buy_date=None, note=""):  # 定义函数 add_position（登记买入/新增持仓）：phone=手机号，code=股票代码，shares=股数，cost=成交价（None 表示不传），buy_date=买入日期（None 表示不传），note=备注（默认空串）；默认参数相当于 Java 的方法重载/可选参数；None 相当于 Java 的 null
    code = quotes.display_code(quotes.norm(code))  # 先调用 quotes.norm(code) 把各种写法(600519 / sh600519 / 600519.SH)统一成腾讯格式 sh600519，再调用 quotes.display_code(...) 转成展示格式 600519.SH；结果重新赋给 code
    try:  # try 块开始：尝试把股数转成整数
        shares = int(shares)  # int() 把传入的股数（可能是字符串或小数）转成整数；失败会抛异常
    except (TypeError, ValueError):  # 捕获类型错误或数值错误（比如传了 "abc"）
        raise ValueError("股数必须是整数")  # raise 相当于 Java 的 throw，主动抛出异常，异常信息为中文提示
    if shares <= 0:  # 若股数小于等于 0
        raise ValueError("股数必须大于 0")  # 抛异常：股数必须为正数
    q = quotes.fetch_quotes([code]).get(code) or {}  # 调用 quotes.fetch_quotes([code]) 批量拉实时行情：参数是只含一个代码的列表（相当于 List.of(code)），返回 {展示代码: 行情字典}；.get(code) 取该代码的行情（没有则为 None）；"or {}" 表示取不到时回退为空字典，避免后面 None.get 崩溃
    price = float(cost) if cost else float(q.get("price") or 0)  # 成交价：如果调用方传了 cost 就 float(cost) 转小数；否则取行情里的现价 q.get("price")，取不到用 0；float() 相当于 Double.parseDouble
    if price <= 0:  # 若最终成交价仍 <= 0（无法确定价格）
        raise ValueError("无法获取该标的成交价，请手动填写")  # 抛异常提示用户手动填写成交价
    m = _metrics(code)  # 调用本文件 _metrics(code) 计算该标的的技术指标（参数 code=股票代码），返回含 ma20/ma60/atr/ll20/close/date 的字典
    atr = m["atr"] or price * 0.03  # 取 ATR14；若 ATR 为 0 或空，则用成交价×3% 兜底（"or" 在左值为 0 时会取右值）
    risk = min(max(atr * CFG["atr_mult"], price * CFG["min_risk_pct"]), price * CFG["max_sl_pct"])  # 计算风险单位 risk（单笔最大亏损额度）：先取 max(ATR×1.5, 价格×3%)，再用 min(..., 价格×7%) 封顶，即 clamp 公式；min/max 相当于 Math.min/Math.max
    pos = {  # 新建一条持仓记录字典（类似一个 POJO/实体对象），逐行填字段
        "id": "w_" + uuid.uuid4().hex[:10],  # 持仓唯一 id：前缀 "w_" 加上 uuid4().hex（32 位随机十六进制字符串）的前 10 位；[:10] 是切片取前 10 个字符
        "code": code, "name": q.get("name") or code,  # code=展示格式股票代码；name=行情里的股票名称，取不到则用代码代替
        "shares": shares, "cost": round(price, 3),  # shares=股数；cost=成本价，保留 3 位小数
        "buy_date": buy_date or time.strftime("%Y-%m-%d"),  # 买入日期：传了 buy_date 就用它，否则用 time.strftime 取今天的 "YYYY-MM-DD" 字符串（相当于 SimpleDateFormat.format）
        "risk": round(risk, 3),  # 风险单位（1R 对应的每股金额），保留 3 位小数
        "sl": round(price - risk, 3),  # 初始止损价 = 成本价 − risk，保留 3 位小数
        "tp1": round(price + risk, 3),  # 第一目标价 TP1 = 成本价 + 1×risk，保留 3 位小数
        "tp2": round(price + 2 * risk, 3),  # 第二目标价 TP2 = 成本价 + 2×risk，保留 3 位小数
        "peak": round(price, 3), "last_price": round(price, 3),  # peak=持仓期间最高价（初始=成本价）；last_price=最新价（初始=成本价）；均保留 3 位小数
        "status": "holding", "closed_at": "", "close_price": 0.0,  # status=状态 holding 表示持仓中；closed_at=平仓时间（初始空串）；close_price=平仓价（初始 0.0）
        "note": note or "", "pushed": {},  # note=备注（没传则为空串）；pushed=已推送记录字典（key=规则名，value=上次推送时间戳），用于去重
        "atr": m["atr"], "ma20": m["ma20"], "ma60": m["ma60"],  # 记录登记时的 ATR、20日均线、60日均线快照，供后续行情失败时使用
    }  # 持仓记录字典结束
    with _lock:  # with 语句：进入加锁上下文，自动获取锁并在退出块时自动释放（相当于 Java 的 lock.lock(); try { ... } finally { lock.unlock(); }）
        acct = _acct(phone)  # 调用本文件 _acct(phone) 读取该用户账户字典（不存在则返回默认空账户）
        acct["positions"].append(pos)  # 把新持仓追加到账户的 positions 列表末尾（append 相当于 List.add）
        acct["updated"] = int(time.time())  # 更新账户的 updated 字段为当前时间戳（整数秒）
        _store.set(phone, acct)  # 调用 _store.set(手机号, 账户字典) 把账户数据写回 JSON 文件（相当于 DAO.save）
    return pos  # 返回刚创建的持仓记录字典


def remove_position(phone, pid):  # 定义函数 remove_position：删除某用户的某条持仓记录；phone=手机号，pid=持仓 id
    with _lock:  # 加锁，退出 with 块自动释放锁
        acct = _acct(phone)  # 读取该用户的账户字典
        acct["positions"] = [p for p in acct["positions"] if p.get("id") != pid]  # 列表推导式（相当于 Java 的 Stream.filter+collect）：遍历 acct["positions"] 每个元素 p，只保留 p.get("id") != pid 的元素，生成新列表重新赋给 positions（即删掉指定 id 的那条）
        _store.set(phone, acct)  # 把修改后的账户写回 JSON 文件
    return {"ok": True}  # 返回成功标记字典（类似返回 Map.of("ok", true)）


def close_position(phone, pid, price=None):  # 定义函数 close_position：平仓/标记某条持仓已卖出；phone=手机号，pid=持仓 id，price=平仓价（None 表示不传）
    with _lock:  # 加锁
        acct = _acct(phone)  # 读取该用户账户字典
        for p in acct["positions"]:  # 遍历账户里的每条持仓（相当于增强 for-each）
            if p.get("id") == pid:  # 若该持仓的 id 与传入的 pid 匹配
                px = float(price) if price else float(p.get("last_price") or p["cost"])  # 平仓价：传了 price 就用 float(price)；否则按"最新价 last_price，取不到则用成本价 cost"兜底，再转小数
                p["status"] = "closed"  # 把状态改为 closed（已平仓）
                p["close_price"] = round(px, 3)  # 记录平仓价，保留 3 位小数
                p["closed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")  # 记录平仓时间，格式化为 "年-月-日 时:分:秒"
                p["close_pnl"] = round((px - p["cost"]) * p["shares"], 2)  # 计算已实现盈亏 = (平仓价 − 成本价) × 股数，保留 2 位小数
                _store.set(phone, acct)  # 把修改后的账户写回 JSON 文件
                return p  # 返回被平仓的那条持仓字典，并结束函数
    raise ValueError("没有这条持仓记录")  # 循环结束仍未命中：抛异常提示没有这条持仓记录


def set_capital(phone, capital):  # 定义函数 set_capital：设置该用户的总资金（用于组合风控计算）；phone=手机号，capital=总资金
    with _lock:  # 加锁
        acct = _acct(phone)  # 读取该用户账户字典
        acct["capital"] = float(capital or 0)  # 设置总资金：capital 为空或 None 时按 0 处理，再 float() 转小数
        _store.set(phone, acct)  # 写回 JSON 文件
    return {"capital": acct["capital"]}  # 返回包含设置后总资金的字典


def _evaluate(p, price, m):  # 定义函数 _evaluate：对单条持仓按规则逐条判定是否触发信号；p=持仓字典，price=当前价，m=技术指标字典
    """返回 (level, rule, text, new_sl, new_peak)"""  # docstring：说明返回 5 元组(元组相当于不可变数组/record)：级别、规则名、提示文案、更新后的止损价、更新后的最高价
    cost, risk = p["cost"], max(p["risk"], 0.01)  # 取出成本价和风险单位；risk 取 max(原 risk, 0.01) 防止为 0 导致后续比例计算异常
    peak = max(float(p.get("peak") or price), price)  # 计算新的最高价：取"历史最高价 peak（缺失则用现价）"和"当前价 price"两者的较大值；float() 转小数
    sl = float(p.get("sl") or cost - risk)  # 取当前止损价 sl（缺失则用 成本−risk 兜底），转成小数
    ret = price / cost - 1  # 计算相对成本价的收益率：现价/成本 − 1（例如 1.05 表示浮盈 5%）
    days = _days(p.get("buy_date") or time.strftime("%Y-%m-%d"))  # 调用本文件 _days(买入日期) 计算持有自然日；buy_date 缺失则用今天
    atr = m.get("atr") or risk / 1.5  # 取 ATR14；若指标里没有 ATR，则用 risk/1.5 反推一个兜底值

    if price >= cost + risk:  # 若现价 >= 成本 + 1×risk（浮盈达到 1R）
        sl = max(sl, cost)  # 把止损价至少提到成本价（保本止损）：sl = max(原sl, cost)
    if peak - cost >= 1.5 * risk:  # 若持仓最高价相对成本已盈利 >= 1.5×risk（浮盈达到 1.5R）
        sl = max(sl, peak - 1.5 * atr)  # 把止损价至少提到"最高价 − 1.5×ATR"（移动止损跟随最高价上移）

    if price <= sl:  # 若现价 <= 当前止损价：触发止损
        kind = "移动止损" if sl > cost else ("保本止损" if abs(sl - cost) < 1e-6 else "初始止损")  # 嵌套条件表达式（相当于 Java 三元）：sl > cost 叫"移动止损"；否则若 |sl − cost| < 1e-6（浮点近似相等）叫"保本止损"；否则叫"初始止损"
        return ("urgent", "stop", "%s触发（%.2f），按纪律立即卖出" % (kind, sl), sl, peak)  # 返回元组：级别 urgent(紧急)、规则名 stop、文案用 % 格式化（相当于 String.format，"%s" 填字符串 kind，"%.2f" 填保留 2 位小数的 sl）、新止损 sl、新最高价 peak
    if price >= p["tp2"]:  # 若现价 >= 第二目标价 TP2（成本+2×risk）
        return ("urgent", "tp2", "达到 2R 目标 %.2f，全部卖出锁定利润" % p["tp2"], sl, peak)  # 返回：urgent、规则 tp2、文案（%.2f 填 tp2）、止损 sl、最高价 peak
    if price >= p["tp1"]:  # 若现价 >= 第一目标价 TP1（成本+1×risk）
        return ("warn", "tp1", "达到 1R 目标 %.2f，建议卖出一半并把止损提到成本" % p["tp1"], sl, peak)  # 返回：warn(警告)、规则 tp1、文案（%.2f 填 tp1）、止损 sl、最高价 peak
    if m.get("ma20") and price < m["ma20"] * 0.995:  # 若指标里有 MA20（非 0 非空）且 现价 < MA20×0.995（明显跌破 20 日均线）
        return ("warn", "ma20", "跌破 MA20（%.2f），趋势转弱，建议减半仓" % m["ma20"], sl, peak)  # 返回：warn、规则 ma20、文案（%.2f 填 MA20）、止损 sl、最高价 peak
    if ret > 0 and peak - price >= 1.5 * atr:  # 若当前是浮盈（收益率>0）且 从最高价回撤 >= 1.5×ATR
        return ("warn", "trail", "自最高价 %.2f 回撤超 1.5×ATR，利润回吐" % peak, sl, peak)  # 返回：warn、规则 trail、文案（%.2f 填最高价 peak）、止损 sl、最高价 peak
    if days >= CFG["time_stop_days"] and ret < 0.005:  # 若持有天数 >= 配置的时间止损天数(默认7) 且 收益率 < 0.5%
        return ("info", "time", "持有 %d 天仍无明显盈利，考虑换股" % days, sl, peak)  # 返回：info(仅提示)、规则 time、文案（%d 填整数天数）、止损 sl、最高价 peak
    return ("", "", "", sl, peak)  # 以上规则都未触发：返回空级别、空规则名、空文案，以及仍然更新后的止损 sl 和最高价 peak


def _push(phone, acct, p, level, rule, text, price):  # 定义函数 _push：触发信号时推送微信并把提醒写入账户；phone=手机号，acct=账户字典，p=持仓字典，level=级别，rule=规则名，text=提示文案，price=当前价
    now = time.time()  # 取当前时间戳（秒），用于推送去重判断
    key = rule  # 去重用的 key 就是规则名（同一持仓同一条规则在冷却期内只推一次）
    last = (p.get("pushed") or {}).get(key, 0)  # 从持仓的 pushed 字典里取该规则上次推送时间，没有则默认 0（0 表示从未推送）
    if now - last < CFG["dedup_min"] * 60:  # 若距上次推送不足 dedup_min 分钟（分钟×60 换算成秒）
        return False  # 处于冷却期，本次不推送，返回 False 表示未新增提醒
    p.setdefault("pushed", {})[key] = now  # dict.setdefault(k, 默认值) 等价于"key 不存在就先放入默认空字典再返回"；这里给该规则记录本次推送时间戳
    tag = "【紧急卖出】" if level == "urgent" else "【准备卖出】"  # 推送标题前缀：urgent 用"【紧急卖出】"，否则用"【准备卖出】"（条件表达式，相当于三元运算符）
    title = "%s%s %s" % (tag, p["name"], p["code"])  # 拼推送标题 = 前缀 + 股票名称 + 股票代码（% 字符串格式化，相当于 String.format）
    pnl = (price - p["cost"]) * p["shares"]  # 计算当前浮动盈亏金额 = (现价 − 成本价) × 股数
    body = "\n".join([  # 拼推送正文："\n" 是换行符，调用字符串 join 方法把下面列表里的每行文本用换行连接成一个字符串（相当于 String.join）
        "现价：%.3f   成本：%.3f" % (price, p["cost"]),  # 正文第1行：现价、成本价（%.3f 保留 3 位小数）
        "盈亏：%+.2f 元（%+.2f%%）" % (pnl, (price / p["cost"] - 1) * 100),  # 正文第2行：盈亏金额与盈亏百分比（%+.2f 带正负号保留 2 位；%% 输出百分号字符）
        "股数：%d   市值：%.2f" % (p["shares"], price * p["shares"]),  # 正文第3行：持股数量（%d 整数）、当前市值（现价×股数）
        "触发：%s" % text,  # 正文第4行：触发的原因文案 text
        "止损线：%.3f   目标：%.3f / %.3f" % (p["sl"], p["tp1"], p["tp2"]),  # 正文第5行：止损线、第一目标价、第二目标价
        "时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"),  # 正文第6行：当前时间，格式化为 年-月-日 时:分:秒
        "",  # 正文第7行：空行，用于排版分隔
        "按你自己的判断执行，本提醒不构成投资建议。",  # 正文第8行：免责声明
    ])  # 列表结束、join 调用结束
    res = notify.send(phone, title, body)  # 调用 notify.send(手机号, 标题, 正文) 向该用户所有已配置通道（Server酱/PushPlus/企业微信）推送消息；返回字典含 sent(是否至少一个通道成功)、configured、results(各通道结果)
    acct.setdefault("alerts", []).append({  # 把这条提醒写入账户的 alerts 列表（若 alerts 不存在则先初始化为空列表再 append，等价于 List.add）
        "ts": int(now), "time": time.strftime("%Y-%m-%d %H:%M:%S"),  # ts=时间戳（整数秒）；time=格式化时间字符串
        "level": level, "rule": rule, "code": p["code"], "name": p["name"],  # 级别、规则名、股票代码、股票名称
        "price": round(price, 3), "text": text,  # 触发时价格（保留 3 位小数）、提示文案
        "pushed": bool(res.get("sent")), "channels": res.get("results", []),  # pushed=是否推送成功（bool() 转为布尔，相当于强转 boolean）；channels=各通道推送结果列表，取不到默认空列表
    })  # 提醒字典结束，append 调用结束
    del acct["alerts"][:-200]  # 删除 acct["alerts"] 列表中除了最后 200 条以外的旧记录（切片 [:-200] 是除末尾 200 条外的部分；del 相当于删除该区间元素）
    return True  # 返回 True，表示本次确实新增了一条提醒


def tick(force=False):  # 定义函数 tick：执行一轮盯盘扫描（拉行情、算指标、判定信号、推送）；force=是否强制（非交易时段也执行），默认 False
    """刷新所有用户的持仓并判定信号；返回本次新增提醒数"""  # docstring：说明函数作用与返回值（本次新增提醒条数）
    if not force and not _is_trading_time():  # 若既不是强制模式，又不在交易时段（not 相当于 Java 的 !）
        return 0  # 直接返回 0，本轮不扫描
    _last_tick["ts"] = int(time.time())  # 记录本轮扫描的时间戳（整数秒）到全局字典 _last_tick
    n = 0  # 计数器：本次新增提醒数，初始 0
    for phone, acct in list(_store.all().items()):  # 遍历所有用户：_store.all() 读取整个 JSON 文件返回 {手机号: 账户} 字典；.items() 得到键值对列表（相当于 entrySet）；list(...) 复制一份快照，避免遍历时被修改报错
        holds = [p for p in acct.get("positions", []) if p.get("status", "holding") == "holding"]  # 列表推导式筛选出该用户所有状态为 holding（持仓中）的持仓；status 缺失时默认按 holding 算
        if not holds:  # 若没有持仓中记录
            continue  # 跳过本轮后续代码，直接进入下一个用户的循环（相当于 Java 的 continue）
        q = quotes.fetch_quotes([p["code"] for p in holds])  # 调用 quotes.fetch_quotes(代码列表) 批量拉这批持仓的实时行情；入参是列表推导式生成的股票代码列表；返回 {展示代码: 行情字典}
        total_pnl = 0.0  # 该用户所有持仓的合计浮动盈亏，初始 0.0（用于组合风控）
        with _lock:  # 加锁，块结束时自动释放锁
            for p in holds:  # 逐个持仓处理
                cur = q.get(p["code"]) or {}  # 取该股票的实时行情字典，没有则用空字典兜底
                price = float(cur.get("price") or p.get("last_price") or p["cost"])  # 当前价：优先实时价，其次上次缓存价 last_price，最后成本价 cost，转小数
                p["last_price"] = round(price, 3)  # 把当前价写回持仓的 last_price 字段（保留 3 位小数）
                try:  # try 块：以下取指标可能因行情接口异常而失败
                    m = _metrics(p["code"])  # 调用本文件 _metrics(股票代码) 获取 MA20/MA60/ATR 等指标（有 30 分钟缓存）
                except Exception:  # 捕获任意异常（相当于 Java 的 catch (Exception e)），行情失败时不中断整轮扫描
                    m = {"atr": p.get("atr") or 0, "ma20": p.get("ma20") or 0}  # 异常兜底：用持仓上登记的旧 ATR、旧 MA20（没有则 0）组成指标字典
                level, rule, text, sl, peak = _evaluate(p, price, m)  # 调用本文件 _evaluate(持仓字典, 当前价, 指标字典) 判定信号；解包 5 元组得到：级别、规则名、文案、新止损价、新最高价
                p["sl"], p["peak"] = round(sl, 3), round(peak, 3)  # 把更新后的止损价、最高价写回持仓（都保留 3 位小数）；元组赋值同时给两个字段赋值
                p["pnl"] = round((price - p["cost"]) * p["shares"], 2)  # 计算该持仓的浮动盈亏金额，保留 2 位小数
                p["pnl_pct"] = round((price / p["cost"] - 1) * 100, 2)  # 计算该持仓的浮动盈亏百分比，保留 2 位小数
                total_pnl += p["pnl"]  # 累加到组合合计盈亏（+= 相当于 total_pnl = total_pnl + ...）
                p["signal"] = {"level": level, "rule": rule, "text": text, "price": round(price, 3)} if level else None  # 若触发了信号(level 非空)则写入信号字典，否则置为 None（相当于 null），用于前端展示
                if level in ("urgent", "warn") and _push(phone, acct, p, level, rule, text, price):  # 若级别是 urgent 或 warn（info 不推送），且调用本文件 _push(手机号, 账户, 持仓, 级别, 规则名, 文案, 现价) 成功新增了提醒
                    n += 1  # 新增提醒数加 1
            cap = float(acct.get("capital") or 0)  # 取该用户设置的总资金（没有则 0），转小数
            if cap > 0 and total_pnl <= -cap * CFG["portfolio_warn"]:  # 若总资金 > 0 且 合计浮亏 <= −总资金×3%（即浮亏达到或超过总资金的 3%）：触发组合风控
                key = "portfolio:%s" % time.strftime("%Y-%m-%d")  # 组合风控去重 key：按"日期"生成，例如 portfolio:2026-12-17，一天只推一次
                if not (acct.get("pushed_portfolio") or {}).get(key):  # 若该用户今天还没有推送过组合风控（pushed_portfolio 字典里没有这个 key）
                    notify.send(phone, "【紧急】组合回撤超 %.0f%%" % (CFG["portfolio_warn"] * 100),  # 调用 notify.send(手机号, 标题, 正文) 推紧急通知：标题里 %.0f%% 填 3%（配置值×100 保留 0 位小数并输出百分号）
                                "当前持仓合计浮亏 %.2f 元，占总资金 %.2f%%。\n建议整体降仓，先卖出跌破止损的标的。"  # 推送正文第 1 个实参：合计浮亏金额和占比的文字模板（%.2f 后面由 % 元组填充），\n 为换行
                                % (total_pnl, -total_pnl / cap * 100))  # % 字符串格式化：第 1 个值填 total_pnl（合计盈亏，负数），第 2 个值填 -total_pnl/cap×100（浮亏占总资金百分比，取正数）；这是上一条 notify.send(...) 的第 3 个实参正文
                    acct.setdefault("pushed_portfolio", {})[key] = time.time()  # 记录今天已推送过组合风控（写入当前时间戳），用于去重
                    acct.setdefault("alerts", []).append({  # 往账户的 alerts 列表追加一条组合风控提醒（不存在则先初始化空列表）
                        "ts": int(time.time()), "time": time.strftime("%Y-%m-%d %H:%M:%S"),  # ts=当前时间戳（整数秒）；time=格式化时间字符串
                        "level": "urgent", "rule": "portfolio", "code": "", "name": "组合",  # 级别 urgent、规则名 portfolio、代码为空串、名称"组合"
                        "price": 0, "text": "持仓合计浮亏 %.0f 元，超过总资金 %.0f%%"  # price=0；text=提醒文案模板：浮亏金额（%.0f）与超过总资金的百分比（%.0f%%）
                                            % (-total_pnl, CFG["portfolio_warn"] * 100),  # % 格式化：-total_pnl 是浮亏正数金额，CFG["portfolio_warn"]×100 是百分比（3）；这是上一行 text 字符串的格式化参数
                        "pushed": True,  # 标记该提醒已推送
                    })  # 提醒字典结束
                    n += 1  # 新增提醒数加 1
            acct["updated"] = int(time.time())  # 更新账户的 updated 字段为当前时间戳
            _store.set(phone, acct)  # 把该用户更新后的账户写回 JSON 文件
    return n  # 返回本次新增提醒总数


def snapshot(phone):  # 定义函数 snapshot：生成该用户的持仓监控页面快照数据（持仓明细、汇总、提醒、规则等）；phone=手机号
    acct = _acct(phone)  # 读取该用户账户字典
    holds = [p for p in acct.get("positions", []) if p.get("status", "holding") == "holding"]  # 列表推导式筛选出状态为 holding 的持仓中记录
    q = quotes.fetch_quotes([p["code"] for p in holds]) if holds else {}  # 若有持仓，调用 quotes.fetch_quotes(代码列表) 拉实时行情得到 {代码: 行情}；无持仓则给空字典（条件表达式）
    rows, mv, pnl_sum = [], 0.0, 0.0  # 同时初始化三个变量：rows=持仓明细列表(empty ArrayList)，mv=持仓总市值 0.0，pnl_sum=合计浮动盈亏 0.0
    for p in holds:  # 遍历每条持仓中记录
        cur = q.get(p["code"]) or {}  # 取该股票实时行情字典，没有则空字典
        price = float(cur.get("price") or p.get("last_price") or p["cost"])  # 当前价：实时价 → last_price → 成本价 依次兜底，转小数
        pnl = (price - p["cost"]) * p["shares"]  # 该持仓浮动盈亏 = (现价 − 成本价) × 股数
        mv += price * p["shares"]  # 累加持仓市值：现价×股数
        pnl_sum += pnl  # 累加浮动盈亏
        rows.append({  # 往明细列表追加一行（字典），供前端展示
            "id": p["id"], "code": p["code"], "name": p["name"], "shares": p["shares"],  # 持仓 id、代码、名称、股数
            "cost": p["cost"], "price": round(price, 3),  # 成本价、当前价（保留 3 位小数）
            "change_pct": cur.get("change_pct", 0),  # 该股今日涨跌幅（取自行情，没有则默认 0）
            "pnl": round(pnl, 2), "pnl_pct": round((price / p["cost"] - 1) * 100, 2),  # 浮动盈亏金额、浮动盈亏百分比（均保留 2 位小数）
            "sl": p["sl"], "tp1": p["tp1"], "tp2": p["tp2"], "peak": p["peak"],  # 止损价、第一目标价、第二目标价、持仓最高价
            "days": _days(p.get("buy_date") or ""),  # 调用本文件 _days(买入日期) 计算已持有自然日数
            "buy_date": p.get("buy_date", ""),  # 买入日期（取不到给空串）
            "signal": p.get("signal"),  # 上一轮盯盘产生的信号字典（没有则 None）
            "to_sl_pct": round((p["sl"] / price - 1) * 100, 2),  # 现价距离止损价的百分比（负数表示还需下跌多少才到止损），保留 2 位小数
            "to_tp1_pct": round((p["tp1"] / price - 1) * 100, 2),  # 现价距离第一目标价的百分比（正数表示还需上涨多少），保留 2 位小数
        })  # 明细字典结束、append 调用结束
    cap = float(acct.get("capital") or 100000)  # 取总资金（没有则默认 10 万），转小数
    return {  # 返回给前端的整个快照字典
        "positions": rows,  # 持仓明细列表
        "closed": [p for p in acct.get("positions", []) if p.get("status") == "closed"][-20:][::-1],  # 已平仓记录：列表推导式筛选 status=="closed"，再取最后 20 条（[-20:] 切片），再 [::-1] 反转（最新在前）
        "alerts": (acct.get("alerts") or [])[-40:][::-1],  # 提醒记录：取最后 40 条并反转（最新的在最前）
        "capital": cap,  # 总资金
        "market_value": round(mv, 2),  # 持仓总市值（保留 2 位小数）
        "pnl": round(pnl_sum, 2),  # 合计浮动盈亏（保留 2 位小数）
        "pnl_pct": round(pnl_sum / cap * 100, 2) if cap else 0,  # 合计盈亏占总资金百分比（保留 2 位小数），cap 为 0 时给 0 防止除零
        "exposure": round(mv / cap * 100, 2) if cap else 0,  # 仓位占比（市值/总资金×100，保留 2 位小数），cap 为 0 时给 0
        "meta": {  # 元信息子字典（页面展示配置与状态）
            "poll": CFG["poll"], "poll_idle": CFG["poll_idle"],  # 交易时段/非交易时段的轮询秒数
            "trading": _is_trading_time(),  # 调用本文件 _is_trading_time() 判断当前是否交易时段（True/False）
            "last_tick": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(_last_tick["ts"]))  # 上次盯盘时间：把时间戳先 time.localtime 转成本地时间结构，再 time.strftime 格式化为"年-月-日 时:分:秒"
            if _last_tick["ts"] else "",  # 条件表达式（相当于三元运算符）：若从未盯盘（ts 为 0）则给空字符串
            "rules": RULES,  # 监控规则说明列表（直接引用全局 RULES）
            "params": {k: CFG[k] for k in ("max_sl_pct", "min_risk_pct", "atr_mult",  # 字典推导式（相当于 Stream 转 Map）：遍历元组里的键名，生成 {键: CFG[键]} 只挑出这几个参数；这里取 max_sl_pct、min_risk_pct、atr_mult
                                           "time_stop_days", "portfolio_warn")},  # 键名元组续行：time_stop_days、portfolio_warn；字典推导式结束
        },  # meta 子字典结束
        "notify": notify.public_config(phone),  # 调用 notify.public_config(手机号) 获取脱敏后的推送通道配置（是否配置 Server酱等），供前端展示
    }  # 快照字典结束


def start():  # 定义函数 start：启动后台盯盘线程（进程内只启动一次，重复调用无效果）
    """启动后台盯盘线程（进程内只启动一次）"""  # docstring：说明函数作用
    if _started["on"]:  # 若已经启动过（布尔标记为 True）
        return  # 直接返回，不重复启动线程
    _started["on"] = True  # 把启动标记置为 True（先置标记防止并发重复启动）

    def loop():  # 在 start 函数内部再定义一个嵌套函数 loop（作为后台线程要执行的任务体）
        while True:  # 死循环（相当于 Java 的 while (true)），线程会一直跑下去
            try:  # try 块：下面调用 tick() 可能抛异常
                tick()  # 调用本文件 tick() 执行一轮盯盘扫描（默认 force=False，非交易时段会直接返回 0）
            except Exception as e:  # 捕获任意异常并赋给变量 e（相当于 Java 的 catch (Exception e)）；单次失败不影响后续循环
                print("[watch] %s" % e)  # 打印异常信息到控制台，%s 填 e 的字符串形式（相当于 System.out.println）
            time.sleep(CFG["poll"] if _is_trading_time() else CFG["poll_idle"])  # 休眠：交易时段休眠 poll 秒(60)，非交易时段休眠 poll_idle 秒(300)；time.sleep 相当于 Thread.sleep

    threading.Thread(target=loop, name="watch-engine", daemon=True).start()  # 创建并启动后台线程：target=loop 指定线程要执行的函数（相当于 Runnable），name="watch-engine" 是线程名，daemon=True 表示守护线程（主进程退出时随之退出，相当于 setDaemon(true)）；.start() 启动线程（相当于 Thread.start()）

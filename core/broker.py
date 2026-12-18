# -*- coding: utf-8 -*-
"""平台内模拟撮合账户

面向"想先用模拟盘练手"的场景，规则向 A 股看齐：
  · T+1：当日买入次日才可卖；
  · 买入必须 100 股（1 手）整数倍；
  · 涨停价之上不允许买入；
  · 费用：佣金万 2.5（最低 5 元）+ 过户费 0.001% + 卖出印花税 0.05%；
  · 单票市值不超过总资产 35%。

真实持仓请在页面「短线持仓监控」里手动登记，本文件不连接任何券商。
"""
import threading  # 导入线程库：用来创建可重入锁 RLock（相当于 Java 的 ReentrantLock）
import time  # 导入时间库：取当前时间戳、格式化日期时间（相当于 Java 的 System.currentTimeMillis() + SimpleDateFormat）
import uuid  # 导入 uuid 库：生成订单唯一编号

from .store import Store  # 从当前包（core）的 store 模块导入 Store 类（极简 JSON 文件存储，类似简易 DAO）
from . import quotes  # 从当前包（core）导入 quotes 模块（实时行情/日K数据）

COMMISSION = 0.00025  # 佣金费率：万分之 2.5（0.025%）
MIN_COMMISSION = 5.0  # 单笔最低佣金：5 元
STAMP_TAX = 0.0005      # 卖出单边  # 印花税税率：0.05%，只在卖出时收取
TRANSFER_FEE = 0.00001  # 过户费费率：0.001%（十万分之一），买卖双向都收
MAX_SINGLE_POSITION = 0.35   # 单票市值占总资产上限  # 单只股票市值占总资产的上限比例 35%

_accounts = Store("accounts.json")  # 模拟账户存储对象，落盘到 data/accounts.json；key=手机号，value=账户字典
_orders = Store("orders.json")  # 订单存储对象，落盘到 data/orders.json；key=手机号，value=该用户的订单列表
_lock = threading.RLock()  # 可重入锁（同一线程可重复获取，类似 Java 的 ReentrantLock），保证下单/结算的并发安全


def calc_fee(amount, side):  # 定义函数 calc_fee：计算一笔交易的费用；amount=成交金额（元），side=方向（"buy" 买入 / "sell" 卖出）
    fee = max(MIN_COMMISSION, amount * COMMISSION) + amount * TRANSFER_FEE  # 先算佣金（取 max(最低 5 元, 成交金额×0.025%)，max 相当于 Math.max）再加上过户费（成交金额×0.001%）
    if side == "sell":  # 若方向是卖出
        fee += amount * STAMP_TAX  # 再加印花税（成交金额×0.05%）；"+"= 累加，相当于 fee = fee + ...
    return round(fee, 2)  # 返回总费用，四舍五入保留 2 位小数（到分）


def _default_account(cash):  # 定义函数 _default_account：构造一个初始模拟账户字典；cash=初始资金
    return {  # 返回账户字典（类似一个 POJO 对象）
        "cash": float(cash), "initial": float(cash),  # cash=当前可用现金（转小数）；initial=初始本金（转小数，用于算总收益）
        "positions": {}, "realized": 0.0, "created_at": int(time.time()),  # positions=持仓字典 {股票代码: 持仓字典}（类似 HashMap）；realized=已实现盈亏，初始 0.0；created_at=开户时间戳（整数秒）
        "last_settle": "",  # last_settle=T+1 结算上次执行的日期字符串，初始为空（表示还没结算过）
    }  # 账户字典结束


def _settle(acc, today):  # 定义函数 _settle：执行 T+1 结算，把隔日之前买入的股份转为可卖；acc=账户字典，today=今天的 "YYYY-MM-DD" 字符串
    """T+1 结算：隔日把买入股份转为可卖"""  # docstring：说明函数作用（T+1 结算规则）
    if acc.get("last_settle") == today:  # 若今天已经结算过（last_settle 等于 today）
        return acc  # 直接返回账户字典，不重复处理
    for p in acc.get("positions", {}).values():  # 遍历所有持仓：acc.get("positions", {}) 取持仓字典（没有则空字典），.values() 取所有持仓对象（相当于 Map.values()）；for 相当于增强 for-each
        p["available"] = p.get("shares", 0)  # 把可卖数量 available 设为总持股数 shares（交易日一变，昨日及以前的持仓全部可卖）
        p["bought_today"] = 0  # 把"今日买入数量"清零
    acc["last_settle"] = today  # 记录今天已结算
    return acc  # 返回结算后的账户字典


def get_account(phone, init_cash=100000.0):  # 定义函数 get_account：按手机号取模拟账户，没有则开户（初始资金默认 10 万）；phone=手机号，init_cash=初始资金（默认参数 100000.0）
    with _lock:  # with 语句加锁，块结束自动释放（相当于 Java 的 lock.lock(); try {...} finally { lock.unlock(); }）
        acc = _accounts.get(phone)  # 调用 _accounts.get(手机号) 从 JSON 文件读该用户的账户（读不到返回 None）
        if not acc:  # 若账户不存在（None 或空字典，not 相当于 Java 的 !）
            acc = _default_account(init_cash)  # 调用本文件 _default_account(初始资金) 构造默认账户字典
            _accounts.set(phone, acc)  # 调用 _accounts.set(手机号, 账户字典) 把新账户写入 JSON 文件
        return acc  # 返回账户字典


def snapshot(phone):  # 定义函数 snapshot：生成模拟账户页面快照（现金、持仓明细、总资产、委托记录）；phone=手机号
    """模拟账户快照（现金 / 持仓 / 委托）"""  # docstring：说明返回内容
    acc = get_account(phone)  # 调用本文件 get_account(手机号) 取该用户账户（不存在则自动开户，初始 10 万）
    today = time.strftime("%Y-%m-%d")  # 取今天的日期字符串 "YYYY-MM-DD"（time.strftime 相当于 SimpleDateFormat.format）
    acc = _settle(acc, today)  # 调用本文件 _settle(账户字典, 今天日期) 做 T+1 结算并返回账户字典
    codes = list(acc["positions"].keys())  # 取出所有持仓的股票代码列表：.keys() 相当于 HashMap.keySet()，list() 把视图转成列表(ArrayList)
    q = quotes.fetch_quotes(codes) if codes else {}  # 若有持仓，调用 quotes.fetch_quotes(代码列表) 批量拉实时行情，返回 {展示代码: 行情字典}；无持仓则给空字典（条件表达式，相当于三元运算符）
    rows, mv, cost_total = [], 0.0, 0.0  # 同时初始化三个变量：rows=持仓明细列表（空 ArrayList），mv=持仓总市值 0.0，cost_total=持仓总成本 0.0
    for code, p in acc["positions"].items():  # 遍历持仓字典的每个键值对（code=股票代码，p=持仓字典）；.items() 相当于 entrySet()
        cur = q.get(code, {})  # 从行情字典取该代码的实时行情，取不到则用空字典（第二个参数是默认值 defaultValue）
        price = cur.get("price") or p.get("last_price") or p["avg_cost"]  # 当前价：优先实时价，其次上次记录价 last_price，最后成本价 avg_cost（"or" 链式兜底）
        value = price * p["shares"]  # 该持仓当前市值 = 现价 × 持股数
        cost = p["avg_cost"] * p["shares"]  # 该持仓总成本 = 持仓均价 × 持股数
        mv += value  # 累加到持仓总市值
        cost_total += cost  # 累加到持仓总成本
        rows.append({  # 往明细列表追加一行（字典），供前端展示
            "code": code, "name": p.get("name", code), "shares": p["shares"],  # 股票代码、名称（没有则用代码代替）、持股数
            "available": p.get("available", 0), "avg_cost": round(p["avg_cost"], 3),  # 可卖数量（没有则 0）、持仓均价（保留 3 位小数）
            "price": round(price, 3), "value": round(value, 2),  # 当前价（保留 3 位小数）、市值（保留 2 位小数）
            "pnl": round(value - cost, 2),  # 浮动盈亏金额 = 市值 − 成本（保留 2 位小数）
            "pnl_pct": round((value / cost - 1) * 100, 2) if cost else 0.0,  # 浮动盈亏百分比（保留 2 位小数）；cost 为 0 时给 0.0 防止除以 0（条件表达式）
            "change_pct": cur.get("change_pct", 0),  # 今日涨跌幅（取自行情，没有则 0）
        })  # 明细字典结束、append 调用结束
    total = acc["cash"] + mv  # 总资产 = 现金 + 持仓市值
    return {  # 返回给前端的快照字典
        "mode": "paper",  # 模式标记：paper=模拟盘（区别于实盘）
        "cash": round(acc["cash"], 2),  # 可用现金（保留 2 位小数）
        "market_value": round(mv, 2),  # 持仓总市值（保留 2 位小数）
        "total_asset": round(total, 2),  # 总资产（保留 2 位小数）
        "initial": acc["initial"],  # 初始本金
        "total_pnl": round(total - acc["initial"], 2),  # 总盈亏 = 总资产 − 初始本金（保留 2 位小数）
        "total_pnl_pct": round((total / acc["initial"] - 1) * 100, 2) if acc["initial"] else 0,  # 总收益率百分比（保留 2 位小数）；初始本金为 0 时给 0 防止除以 0
        "realized": round(acc.get("realized", 0.0), 2),  # 已实现盈亏（已平仓部分的盈亏，保留 2 位小数）
        "positions": rows,  # 持仓明细列表
        "orders": list(reversed(_orders.get(phone, [])[-30:])),  # 最近 30 条委托：_orders.get(手机号, []) 读该用户订单列表（默认空列表），[-30:] 切片取最后 30 条，reversed() 反转（最新的在前），list() 转回列表
    }  # 快照字典结束


def place_order(phone, code, side, shares, price=None, dry_run=False):  # 定义函数 place_order：模拟下单（买入/卖出）；phone=手机号，code=股票代码，side=方向 buy/sell，shares=股数，price=委托价（None 表示按最新价），dry_run=仅校验不落单（默认 False）
    """模拟下单。price 为空则按最新价成交"""  # docstring：说明 price 不传时按最新价成交
    side = str(side).lower()  # 把方向转成小写字符串（类似 Java 的 toLowerCase()），兼容 "BUY"/"Buy" 等写法
    if side not in ("buy", "sell"):  # 若方向不是 buy 或 sell（"in" 成员判断，相当于 List.contains / Set.contains）
        raise ValueError("交易方向只能是 buy / sell")  # raise 相当于 Java 的 throw，抛出异常提示方向非法
    try:  # try 块：尝试把股数转成整数（相当于 Java 的 try { ... }）
        shares = int(shares)  # int() 把股数转成整数，失败会抛异常
    except (TypeError, ValueError):  # 捕获类型错误/数值错误（相当于 catch (TypeError | ValueError)）
        raise ValueError("股数必须为整数")  # 抛异常：股数必须是整数
    if shares <= 0:  # 若股数 <= 0
        raise ValueError("股数必须大于 0")  # 抛异常：股数必须为正
    # 以下一行：调用链先修正代码格式再取实时行情
    q = quotes.fetch_quotes([code]).get(quotes.display_code(quotes.norm(code)))  # 内到外：quotes.norm(code) 把代码统一成 sh600519 格式；quotes.display_code(...) 转成展示格式 600519.SH；quotes.fetch_quotes([code]) 传只含一个代码的列表拉行情返回 {展示代码: 行情字典}；.get(...) 按展示代码取出该股行情字典（取不到为 None）
    if not q or not q.get("price"):  # 若行情不存在，或行情里没有价格（也就是拿不到实时价）
        raise ValueError("无法获取该标的实时价格，暂不能下单")  # 抛异常提示无法下单
    exec_price = float(price) if price else q["price"]  # 成交价：传了 price 就用 float(price) 转小数，否则用实时价 q["price"]（条件表达式）
    if exec_price <= 0:  # 若成交价 <= 0
        raise ValueError("委托价格无效")  # 抛异常：委托价格无效
    name = q.get("name", code)  # 取股票名称，取不到则用代码代替（第二个参数是默认值）

    if side == "buy":  # 买入分支：额外做 A 股买入规则校验
        if shares % 100 != 0:  # 若股数不是 100 的整数倍（% 是取余，相当于 Java 的 %；100 股 = 1 手）
            raise ValueError("A股买入必须是 100 股（1 手）的整数倍")  # 抛异常：买入必须整手
        if q.get("limit_up") and exec_price > q["limit_up"] * 1.001:  # 若行情有涨停价且 委托价 > 涨停价×1.001（留 0.1% 容差）
            raise ValueError("委托价高于涨停价 %.2f" % q["limit_up"])  # 抛异常：委托价高于涨停价（% 字符串格式化，相当于 String.format，%.2f 保留 2 位小数）
    else:  # 否则是卖出分支
        if shares % 100 != 0:  # 若卖出股数不是 100 的整数倍
            raise ValueError("A股卖出必须是 100 股的整数倍（清仓除外）")  # 抛异常：卖出也必须整手（注释说明清仓场景此处未特殊放宽）

    today = time.strftime("%Y-%m-%d")  # 取今天日期字符串，用于 T+1 结算判断
    with _lock:  # 加锁，块结束自动释放锁（相当于 Java 的 ReentrantLock.lock/unlock）
        acc = _settle(get_account(phone), today)  # 先调用本文件 get_account(手机号) 取账户，再调用本文件 _settle(账户, 今天) 做 T+1 结算；结果赋给 acc
        amount = round(exec_price * shares, 2)  # 成交金额 = 成交价 × 股数，保留 2 位小数
        fee = calc_fee(amount, side)  # 调用本文件 calc_fee(成交金额, 方向) 计算佣金+过户费(+卖出印花税)

        if side == "buy":  # 买入分支
            need = amount + fee  # 买入共需资金 = 成交金额 + 费用
            if need > acc["cash"]:  # 若所需资金大于账户可用现金
                raise ValueError("可用资金不足：需要 ¥%.2f，可用 ¥%.2f" % (need, acc["cash"]))  # 抛异常提示资金不足（两个 %.2f 分别填所需金额 need 和可用现金 acc["cash"]）
            # 单票集中度风控
            snap_mv = sum(p["shares"] * p["avg_cost"] for p in acc["positions"].values())  # 生成器表达式求和（相当于 Java Stream.mapToDouble().sum()）：遍历所有持仓，求各持仓 股数×均价 的合计（按成本计的持仓总市值）
            pos_value = acc["positions"].get(q["code"], {}).get("shares", 0) * exec_price + amount  # 买入后该股票市值：先从持仓字典取该股持仓（没有则空字典 {}）再取股数（默认 0），×成交价，再加上本次买入金额 amount
            if (snap_mv + acc["cash"]) > 0 and pos_value / (snap_mv + acc["cash"]) > MAX_SINGLE_POSITION:  # 若总资产（持仓成本市值+现金）> 0 且 该股市值占比 > 35%（and 相当于 Java 的 &&）
                raise ValueError("单票仓位不得超过总资产 %.0f%%（风控限制）" % (MAX_SINGLE_POSITION * 100))  # 抛异常：单票仓位超限（%.0f%% 填 35，%% 输出百分号）
            acc["cash"] -= need  # 扣除买入所需资金（-= 相当于 acc["cash"] = acc["cash"] - need）
            p = acc["positions"].get(q["code"])  # 取该股票的现有持仓字典（没有则 None）
            if not p:  # 若该股票还没有持仓（首次买入）
                acc["positions"][q["code"]] = {  # 新建一条持仓字典放入持仓字典，key 为股票代码（相当于 HashMap.put）
                    "name": name, "shares": shares, "avg_cost": round(need / shares, 4),  # 名称；持股数；持仓均价 = 买入总花费(含费用 need) / 股数，保留 4 位小数
                    "available": 0, "bought_today": shares, "last_price": exec_price,  # available=可卖 0（T+1 今日不可卖）；bought_today=今日买入股数；last_price=最新价（成交价）
                }  # 持仓字典结束
            else:  # 否则是加仓（已有持仓）
                total_cost = p["avg_cost"] * p["shares"] + amount + fee  # 加仓后总成本 = 原均价×原股数 + 本次成交金额 + 本次费用
                p["shares"] += shares  # 持股数累加本次买入股数
                p["avg_cost"] = round(total_cost / p["shares"], 4)  # 重新计算持仓均价 = 总成本 / 新股数，保留 4 位小数
                p["bought_today"] = p.get("bought_today", 0) + shares  # 今日买入股数累加（没有该字段则按 0 算）
                p["last_price"] = exec_price  # 更新最新价为成交价
        else:  # 卖出分支
            p = acc["positions"].get(q["code"])  # 取该股票的持仓字典
            if not p:  # 若没有该股票持仓
                raise ValueError("没有该标的持仓")  # 抛异常：无持仓可卖
            avail = p.get("available", 0)  # 取可卖数量（没有则 0）
            if shares > avail:  # 若卖出股数 > 可卖数量（T+1 限制导致今日买入的不可卖）
                raise ValueError("可卖数量不足（T+1 限制，今日买入次日才可卖）：可卖 %d 股" % avail)  # 抛异常提示可卖不足（%d 填整数 avail）
            acc["cash"] += amount - fee  # 现金增加：成交金额 − 费用
            acc["realized"] = acc.get("realized", 0.0) + (exec_price - p["avg_cost"]) * shares - fee  # 已实现盈亏累加：(成交价 − 持仓均价)×卖出股数 − 费用
            p["shares"] -= shares  # 剩余持股数减少
            p["available"] = avail - shares  # 可卖数量减少
            if p["shares"] <= 0:  # 若卖完后持股数 <= 0（清仓）
                acc["positions"].pop(q["code"], None)  # 从持仓字典删除该股票：dict.pop(key, 默认值) 相当于 Map.remove(key)，不存在也不报错
            else:  # 否则还有剩余持仓
                p["last_price"] = exec_price  # 把最新价更新为成交价

        _accounts.set(phone, acc)  # 把更新后的账户写回 accounts.json（相当于 DAO.save）
        order = {  # 构造委托/成交记录字典
            "id": "ord_" + uuid.uuid4().hex[:12],  # 订单唯一编号：前缀 "ord_" + 32 位随机十六进制的前 12 位（切片 [:12]）
            "code": q["code"], "name": name, "side": side, "shares": shares,  # 股票代码（行情里的展示代码）、名称、方向、股数
            "price": round(exec_price, 3), "amount": amount, "fee": fee,  # 成交价（保留 3 位小数）、成交金额、费用
            "status": "已成交（模拟）" if not dry_run else "已校验",  # 状态：真实落单为"已成交（模拟）"，dry_run 仅校验则为"已校验"（条件表达式）
            "mode": "paper", "ts": int(time.time()),  # mode=paper 模拟盘；ts=时间戳（整数秒）
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),  # 可读时间字符串，格式化为 年-月-日 时:分:秒
            "off_hours": not _is_trading_time(),  # 是否非交易时段下单：调用本文件 _is_trading_time() 判断，not 取反
        }  # 订单字典结束
        if not dry_run:  # 若不是 dry_run（需要真正保存订单）
            lst = _orders.get(phone, [])  # 读该用户的订单列表（没有则默认空列表）
            lst.append(order)  # 把新订单追加到列表末尾（相当于 List.add）
            _orders.set(phone, lst[-200:])  # 只保留最近 200 条（切片 [-200:]）写回 orders.json，防止文件无限增长
        return order  # 返回订单记录字典


def _is_trading_time():  # 定义函数 _is_trading_time：判断当前是否 A 股交易时段；与 watch.py 中的同名函数逻辑一致（本文件独立一份）
    t = time.localtime()  # 取本地当前时间结构（类似 Java 的 Calendar），含 tm_wday 星期、tm_hour 小时、tm_min 分钟
    if t.tm_wday >= 5:  # tm_wday 0=周一 … 4=周五，>=5 表示周六、周日
        return False  # 周末返回 False（相当于 Java 的 false）
    hm = t.tm_hour * 100 + t.tm_min  # 把"时:分"拼成整数，如 9:35 → 935
    return (930 <= hm <= 1130) or (1300 <= hm <= 1500)  # 上午 9:30~11:30 或 下午 13:00~15:00 返回 True；链式比较相当于 Java 的 &&，or 相当于 ||

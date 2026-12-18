# -*- coding: utf-8 -*-
"""访问白名单：谁可以使用这个平台

存在 data/access.json，就是本平台自带的轻量"用户库"（零依赖 JSON）：
    {
      "state": {
        "phones": [{"phone": "13821142562", "note": "所有者", "at": "2026-12-15 13:20"}],
        "updated_at": "2026-12-15 13:20"
      }
    }

规则：
  · access.json 存在 → 只有列表里的手机号能登录（列表为空 = 谁都不能进）
  · access.json 不存在 → 回退环境变量 ALLOWED_PHONES（为空 = 不限制，仅供本机使用）

管理员：
  · 环境变量 ADMIN_PHONES（逗号分隔）优先；
  · 未设置时，取白名单里的第一个手机号。
"""
# ↑ 上面三引号包起来的是「模块文档字符串」（docstring），相当于 Java 的 Javadoc，只用于说明、不参与运行，保留原样。
# ↑ 第一行 "# -*- coding: utf-8 -*-" 是编码声明，告诉 Python 用 UTF-8 读取本文件，保证中文不乱码，必须放第一行。
import os  # 导入标准库 os：操作系统能力，下面用 os.getenv 读环境变量、用 os.stat / os.chown 改文件属主（类似 Java 的 System.getenv、Files 元数据操作）
import random  # 导入标准库 random：伪随机数，下面用 random.randint 生成 6 位专属验证码
import time  # 导入标准库 time：时间函数，下面用 time.time() 取时间戳、time.strftime 把时间格式化成字符串

# 从当前包 core 的 store 模块导入两个名字：DATA_DIR（数据目录路径常量）和 Store（JSON 文件存储类）；逗号分隔一次导入多个（类似 Java 的 import a.b.C, a.b.D，写法是 from 模块 import 名字1, 名字2）；前面的点 . 表示同级包
from .store import DATA_DIR, Store

_store = Store("access.json")  # 模块级全局对象：创建 Store 实例操作 data/access.json（类似 Java 里 static final 的 DAO 单例）；实参 "access.json" 是数据文件名
_KEY = "state"  # 常量：access.json 文件里保存白名单数据的顶层键名，固定为 "state"（见上面文档里的 JSON 结构）


def _fix_owner():  # 定义私有函数（下划线开头类似 Java 的 private）：以 root 身份跑命令行时，把 access.json 的属主改回数据目录的属主，防止服务进程读不到文件
    """以 root 运行命令行管理时，把文件交还给数据目录属主（否则服务进程读不到）"""
    try:  # try 开始（同 Java 的 try）
        # 调用 getattr(对象, "属性名", 默认值) 取 os 模块的 geteuid 函数（类似反射取成员；geteuid 只有 Linux/macOS 有，Windows 上没有）；第 3 个实参 lambda: -1 是「无参匿名函数」（类似 Java 的 lambda），取不到时用它作默认值；末尾的 () 立刻调用取到的函数：root 返回 0，非 root 或 Windows 返回 -1/其他；!= 0（不等于，同 Java）表示「不是 root」时进入
        if getattr(os, "geteuid", lambda: -1)() != 0:
            return  # 不是 root 直接结束函数（相当于 Java 的 return;），不做任何处理
        st = os.stat(DATA_DIR)  # 调用 os.stat 取数据目录的元信息（实参 DATA_DIR 是数据目录路径），返回对象里有属主的 uid 和 gid
        os.chown(_store.path, st.st_uid, st.st_gid)  # 调用 os.chown 修改文件属主：第 1 个实参 _store.path 是 access.json 的完整路径，第 2 个实参 st.st_uid 是数据目录属主的用户 ID（新属主），第 3 个实参 st.st_gid 是数据目录属主的组 ID（新属组）；只有 root 才能改属主
    except Exception:  # except 相当于 catch：捕获所有普通异常（Exception 类似 Java 的 Exception），避免因系统不支持 chown 而报错
        pass  # pass 是空语句，占位用、什么都不做（Python 代码块不能为空，类似 Java 里写个空的大括号 {}）；这里含义是「改属主失败就忽略」


def _state():  # 定义私有函数：读取 access.json 里的白名单状态；还没初始化时返回 None
    return _store.get(_KEY)  # 调用 Store.get 读键 _KEY（即 "state"）的值（第 2 个参数 default 未传，默认 None）；返回状态字典或 None（None 即 null）


def _valid(p):  # 定义私有函数：校验手机号格式并返回布尔值；p 是待校验的手机号（与 auth.py 里的 _valid_phone 逻辑相同）
    p = str(p or "").strip()  # 归一化：p or "" 表示 p 为 None/空时取空串，str(...) 转字符串（类似 String.valueOf），.strip() 去首尾空格（类似 String.trim()）
    return len(p) == 11 and p.isdigit() and p[0] == "1"  # 返回判断结果：len(p) == 11 要求长度 11 位（len 类似 length()）；and 逻辑与（同 Java 的 &&，会短路）；p.isdigit() 判断是否全为数字；p[0] 取第 1 个字符（下标从 0 开始）要求是 "1"


def _env_list(name):  # 定义私有函数：读一个「逗号分隔」的环境变量并拆成手机号列表；name 是环境变量名；变量未设置或为空时返回空列表 []
    return [p.strip() for p in (os.getenv(name) or "").split(",") if p.strip()]  # 列表推导式（≈ Java Stream 的 filter + map + collect）：os.getenv(name) 读环境变量（类似 System.getenv，未设置返回 None）；or "" 把 None 变空串；.split(",") 按逗号拆成字符串列表（类似 String.split）；for p in ... 遍历每段（类似增强 for）；末尾 if p.strip() 过滤掉空段/纯空格段（相当于 filter）；p.strip() 去首尾空格后作为元素（相当于 map）；最终返回 list


def phones():  # 定义函数：返回当前白名单里的手机号列表（list，类似 ArrayList<String>）
    s = _state()  # 调用 _state 读白名单状态字典，未初始化时为 None
    if s is None:  # is None 判断「是否为 None」（即 Java 的 == null；Python 推荐用 is 判断 None，而不是用 ==）
        return _env_list("ALLOWED_PHONES")  # 白名单文件未初始化：调用 _env_list 读环境变量 ALLOWED_PHONES（实参是环境变量名），返回其中拆出的手机号列表
    return [x.get("phone") for x in s.get("phones", [])]  # 列表推导式（≈ Stream map）：遍历状态字典里的成员列表 s.get("phones", [])（取不到时用空列表 [] 兜底，避免对 None 遍历报错）；每个元素 x 是成员字典，x.get("phone") 取手机号，映射成新 list 返回


def is_allowed(phone):  # 定义函数：判断某手机号是否被允许访问平台，返回 True/False；phone 是待判断的手机号
    phone = str(phone or "").strip()  # 归一化手机号：None 变空串、转字符串、去首尾空格
    s = _state()  # 调用 _state 读白名单状态字典，未初始化时为 None
    if s is None:  # 白名单文件未初始化（is None 即 == null）
        allowed = _env_list("ALLOWED_PHONES")  # 调用 _env_list 读环境变量 ALLOWED_PHONES（实参是环境变量名），得到允许的手机号列表 allowed
        return (not allowed) or phone in allowed  # not 是逻辑取反（同 Java 的 !）；or 短路；in 判断元素是否在列表里（类似 List.contains）。含义：环境变量列表为空（not allowed 为 True）时不限制、返回 True；否则要求 phone 在 allowed 列表中
    return phone in phones()  # 白名单已由文件管理：调用 phones()（无实参）取手机号列表，用 in 判断 phone 是否在其中（列表为空则谁都进不来）


def is_admin(phone):  # 定义函数：判断某手机号是否为管理员，返回 True/False；phone 是待判断的手机号
    phone = str(phone or "").strip()  # 归一化手机号
    admins = _env_list("ADMIN_PHONES")  # 调用 _env_list 读环境变量 ADMIN_PHONES（实参是环境变量名），拆成管理员手机号列表 admins；未设置时是空列表 []
    if admins:  # 非空列表在 Python 里算「真」，即配了环境变量管理员时进入
        return phone in admins  # 用 in 判断 phone 是否在管理员列表里
    lst = phones()  # 未配环境变量：调用 phones() 取白名单手机号列表
    return bool(lst) and phone == lst[0]  # 白名单非空（bool(lst) 把列表转成布尔值，空列表为 False）且 phone 等于列表第 1 个手机号 lst[0]（下标访问第 1 个元素，类似 List.get(0)）时返回 True


def mask(phone):  # 定义函数：把手机号打码成「前 3 位 + **** + 后 4 位」用于页面展示；phone 是要打码的手机号
    phone = str(phone or "")  # None 变空串并转成字符串（这里不去空格，按原样判断长度）
    return phone if len(phone) != 11 else phone[:3] + "****" + phone[-4:]  # Python 三元表达式 A if 条件 else B（与 Java 的 条件 ? A : B 顺序相反）：长度不是 11 就原样返回；否则拼成「前 3 位 + 四个星号 + 后 4 位」；phone[:3] 是切片取前 3 个字符（类似 substring(0, 3)），phone[-4:] 是切片取倒数第 4 位到末尾（类似 substring(len-4)）；+ 拼接字符串


def gen_code():  # 定义函数：生成一个 6 位数字字符串作为专属验证码
    """生成 6 位专属验证码"""
    return "%06d" % random.randint(0, 999999)  # 调用 random.randint(0, 999999) 生成 0~999999 的随机整数（两端都包含）；"%06d" % 数字 是 % 格式化（类似 String.format("%06d", n)），用 0 左补足 6 位后返回字符串


def code_of(phone):  # 定义函数：取某个手机号的专属验证码；phone 是手机号；没有专属码或白名单未初始化时返回空字符串 ""
    """取某个手机号的专属验证码；没有则返回空串（回退全局固定码）"""
    phone = str(phone or "").strip()  # 归一化手机号
    s = _state() or {}  # 调用 _state 读状态字典；or {} 表示返回 None 时用空字典 {} 兜底（None 在 or 中算假）
    for x in s.get("phones", []):  # for...in 遍历成员列表（类似增强 for），逐个赋给 x；s.get("phones", []) 取不到成员列表时用空列表 [] 兜底
        if x.get("phone") == phone:  # 找到手机号相同的成员字典
            return x.get("code", "")  # 返回该成员的 "code" 字段；没有该字段时返回默认值 ""（字典 get 的第 2 个实参是默认值）
    return ""  # 循环遍历完都没找到，返回空串


def public_list():  # 定义函数：返回给前端「访问管理」页面展示的白名单成员列表（含手机号、打码手机号、备注、添加时间、专属验证码）
    s = _state() or {}  # 调用 _state 读状态字典，None 时用空字典 {} 兜底
    return [{  # 返回一个「列表推导式」：遍历 phones 列表，把每个成员字典 x 映射成一个新字典，多个字典组成 list（≈ Stream map + collect(toList)）
        "phone": x.get("phone", ""),  # 键 "phone"：成员手机号，取不到给空串
        "mask": mask(x.get("phone", "")),  # 键 "mask"：调用 mask 把手机号打码（实参是成员手机号，取不到给空串），用于页面展示
        "note": x.get("note", ""),  # 键 "note"：备注，取不到给空串
        "at": x.get("at", ""),  # 键 "at"：添加时间字符串，取不到给空串
        "code": x.get("code", ""),  # 键 "code"：该成员的专属验证码（管理员页面可查看），取不到给空串
    } for x in s.get("phones", [])]  # 字典字面量结束后紧跟 for ... 子句，说明整个 [...] 是列表推导式；遍历 s.get("phones", []) 取出的每个成员字典 x（列表不存在时用空列表兜底）


def info():  # 定义函数：返回白名单整体概况（是否已由文件管理、成员数量、最后更新时间）
    s = _state()  # 调用 _state 读状态字典，未初始化时为 None
    return {  # 返回概况字典
        "managed": s is not None,  # 键 "managed"：s 不是 None 表示 access.json 已初始化白名单、由文件管理（True）；否则回退环境变量（False）
        "count": len(s.get("phones", [])) if s else len(_env_list("ALLOWED_PHONES")),  # 键 "count"：成员数量；三元表达式，s 非空（已初始化）时用 len(s.get("phones", [])) 统计文件里的成员数，否则用 len(_env_list("ALLOWED_PHONES")) 统计环境变量里的手机号数
        "updated_at": (s or {}).get("updated_at", ""),  # 键 "updated_at"：最后更新时间字符串；s or {} 在 s 为 None 时用空字典兜底，再 .get("updated_at", "") 取不到给空串
    }  # 概况字典结束


def add(phone, note=""):  # 定义函数：把手机号加入白名单并生成专属验证码，返回结果字典；phone 是要添加的手机号；note 是备注，带默认值 ""（Python 默认参数类似 Java 的重载/可选参数，调用时可不传）
    phone = str(phone or "").strip()  # 归一化手机号
    if not _valid(phone):  # 调用 _valid 校验手机号（实参 phone），not 取反，格式不合法时进入
        raise ValueError("手机号必须是 11 位数字，且以 1 开头")  # 抛异常（raise 类似 Java 的 throw；ValueError 类似 IllegalArgumentException）
    s = _state() or {"phones": []}  # 调用 _state 读当前状态；为 None（未初始化）时用新字典 {"phones": []} 兜底（phones 是空列表 []）
    for x in s["phones"]:  # 遍历已有成员列表（字典用方括号 [] 按键取值，等价于 s.get("phones")）
        if x.get("phone") == phone:  # 该手机号已经存在
            return {"ok": True, "existed": True, "count": len(s["phones"]), "code": x.get("code", "")}  # 直接返回：ok 成功、existed=True 表示原本就在、count 当前成员数（len 取列表长度）、code 该成员已有的专属验证码（取不到给空串）
    code = gen_code()  # 调用 gen_code（无实参）生成一个新的 6 位专属验证码
    s["phones"].append({  # 调用列表 append 往 phones 列表尾部追加一个新成员字典（类似 ArrayList.add）
        "phone": phone,  # 键 "phone"：手机号
        "note": str(note or "").strip(),  # 键 "note"：备注；note or "" 把 None 变空串，str(...) 转字符串，.strip() 去首尾空格
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),  # 键 "at"：添加时间；调用 time.strftime 把当前时间按格式串 %Y-%m-%d %H:%M:%S 格式化成「年-月-日 时:分:秒」字符串（类似 DateTimeFormatter）
        "code": code,  # 键 "code"：本次生成的专属验证码
    })  # 右花括号结束新成员字典，右圆括号结束 append 调用
    s["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")  # 把状态字典的 updated_at 字段更新为当前时间字符串
    _store.set(_KEY, s)  # 调用 Store.set 把整个状态写回 access.json：第 1 个实参 _KEY（即 "state"）是键，第 2 个实参 s 是要保存的状态字典（会整体覆盖该键的值）
    _fix_owner()  # 调用 _fix_owner（无实参）尝试把 access.json 属主改回数据目录属主（非 root 时什么都不做）
    return {"ok": True, "existed": False, "count": len(s["phones"]), "code": code}  # 返回结果字典：existed=False 表示本次新添加、count 当前成员数、code 新生成的验证码


def reset_code(phone):  # 定义函数：给白名单里某个手机号换一个新的专属验证码，返回新验证码；phone 是手机号
    """给某个手机号换一个新验证码"""
    phone = str(phone or "").strip()  # 归一化手机号
    s = _state()  # 调用 _state 读状态字典，未初始化时为 None
    if not s:  # s 为 None 或空字典时算「假」，即白名单还没初始化
        raise ValueError("白名单还没初始化")  # 抛异常
    hit = None  # 准备变量 hit 保存命中的成员字典，初始 None
    for x in s["phones"]:  # 遍历所有成员字典
        if x.get("phone") == phone:  # 手机号匹配
            hit = x  # 记下命中的成员字典（Python 里 x 是列表中字典的引用，改 hit 就等于改 s 里的字典，类似 Java 的对象引用）
    if hit is None:  # 遍历完仍未命中（is None 即 == null）
        raise ValueError("这个手机号不在白名单里")  # 抛异常
    hit["code"] = gen_code()  # 调用 gen_code 生成新验证码，写入命中成员字典的 code 字段
    s["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")  # 更新最后修改时间字符串
    _store.set(_KEY, s)  # 调用 Store.set 写回文件：第 1 个实参 _KEY（"state"）是键，第 2 个实参 s 是状态字典
    _fix_owner()  # 修正 access.json 文件属主
    return {"ok": True, "code": hit["code"]}  # 返回成功标志与新验证码


def ensure_codes():  # 定义函数：给所有还没有专属验证码的成员补发验证码（老数据升级用），返回补发数量
    """给所有还没有专属验证码的成员补发（老数据升级用）"""
    s = _state()  # 调用 _state 读状态字典，未初始化时为 None
    if not s:  # 白名单未初始化（None 或空字典）
        return {"ok": False, "created": 0, "count": 0}  # 返回 ok=False、补发 0 个、成员总数 0
    n = 0  # 计数器：记录本次补发的数量，初始 0
    for x in s["phones"]:  # 遍历所有成员字典
        if not x.get("code"):  # 该成员没有 code 字段或为空串时（空串在 Python 里算「假」）进入
            x["code"] = gen_code()  # 直接修改该成员字典，写入新生成的验证码
            n += 1  # 计数器加 1（+= 同 Java）
    if n:  # 有补发过（n 大于 0）才需要写文件
        s["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")  # 更新最后修改时间字符串
        _store.set(_KEY, s)  # 调用 Store.set 写回文件（第 1 个实参 _KEY 是键，第 2 个实参 s 是状态字典）
        _fix_owner()  # 修正文件属主
    return {"ok": True, "created": n, "count": len(s["phones"])}  # 返回 ok、补发数量 n、成员总数（len 取列表长度）


def remove(phone):  # 定义函数：从白名单移除某个手机号，返回剩余数量；phone 是要移除的手机号
    phone = str(phone or "").strip()  # 归一化手机号
    s = _state()  # 调用 _state 读状态字典，未初始化时为 None
    if not s:  # 白名单未初始化
        raise ValueError("白名单还没初始化")  # 抛异常
    if not any(x.get("phone") == phone for x in s["phones"]):  # any(...) 接收生成器表达式，只要有任意一个元素为真就返回 True（类似 Stream.anyMatch）；not 取反：不存在任何手机号等于 phone 的成员时进入
        raise ValueError("这个手机号不在白名单里")  # 抛异常
    if len(s["phones"]) <= 1:  # 只剩 1 个或更少时不允许再删，防止把自己锁在外面
        raise ValueError("至少要保留一个手机号，否则谁都进不来")  # 抛异常
    s["phones"] = [x for x in s["phones"] if x.get("phone") != phone]  # 列表推导式（≈ Stream filter + collect）：保留手机号不等于 phone 的成员组成新列表，再赋回 s["phones"]（!= 表示不等于）
    s["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")  # 更新最后修改时间字符串
    _store.set(_KEY, s)  # 调用 Store.set 写回文件（第 1 个实参 _KEY 是键，第 2 个实参 s 是状态字典）
    _fix_owner()  # 修正文件属主
    return {"ok": True, "count": len(s["phones"])}  # 返回成功标志与剩余成员数量


def init(phone, note="所有者"):  # 定义函数：首次初始化白名单，把所有者手机号写进去（已初始化则不动）；phone 是所有者手机号，note 是备注，默认值 "所有者"
    """首次初始化：把所有者写进白名单（已存在则不动）"""
    if _state() is not None:  # 调用 _state 读状态：结果不是 None 说明白名单已经初始化过
        return {"ok": True, "existed": True, "count": len(phones())}  # 已初始化则不改动，返回 existed=True 以及当前成员数（len(phones()) 取 phones() 返回列表的长度）
    return add(phone, note)  # 未初始化：调用 add 把所有者加入白名单（第 1 个实参 phone 手机号，第 2 个实参 note 备注），并直接返回 add 的结果字典

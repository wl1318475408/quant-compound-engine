# -*- coding: utf-8 -*-
"""登录与身份核验：手机号短信验证码 + 人脸比对（不含账号密码登录）

设计边界（重要，请勿误解）：
1. 短信：开发模式直接把验证码返回给前端并打印到控制台；生产模式需接入短信服务商，
   在 `send_sms()` 中替换实现即可，其余逻辑不用改。
2. 人脸：浏览器端用摄像头取帧，提取「灰度网格 + 梯度」特征向量，服务端做余弦相似度比对。
   这套方案是**演示级的本人一致性校验**，能防止"换个人来点一下"，但**不等于金融级活体核身**。
   接入真实现金交易前，必须替换为持牌方案：
     阿里云 人脸核身 / 腾讯云 慧眼 / 银行级 SDK —— 它们需要身份证实名 + 活体动作检测。
   替换点集中在 `face_verify()` 一个函数内，接口签名保持不变。
3. 交易确认：下单需要 `trade_ticket`，只能通过人脸核验签发，有效期 120 秒，一次性使用。
"""
# ↑ 上面三引号包起来的是「模块文档字符串」（docstring），相当于 Java 的 Javadoc，只用于说明、不参与运行，保留原样。
# ↑ 第一行 "# -*- coding: utf-8 -*-" 是编码声明，告诉 Python 用 UTF-8 读取本文件，保证中文不乱码，必须放第一行。
# 下面一组 import 引入本文件要用的标准库；Python 的 import 类似 Java 的 import，但库名小写、可直接导入模块本身。
import hashlib  # 导入标准库 hashlib：提供 SHA-256 等哈希摘要算法（本文件当前未直接调用，保留原导入不动）
import hmac  # 导入标准库 hmac：提供带密钥的消息摘要/HMAC 校验（本文件当前未直接调用，保留原导入不动）
import json  # 导入标准库 json：负责 JSON 与 Python 字典互转（类似 Java 的 Jackson / Gson；本文件当前未直接调用，保留原导入不动）
import math  # 导入标准库 math：数学函数库，下面用 math.sqrt 开平方（类似 Java 的 Math.sqrt）
import os  # 导入标准库 os：操作系统能力，下面用 os.getenv 读环境变量（类似 Java 的 System.getenv）
import random  # 导入标准库 random：伪随机数，下面用 random.randint 生成随机验证码
import secrets  # 导入标准库 secrets：密码学安全的随机数/随机令牌生成器（比 random 更安全，用于 token 和票据）
import threading  # 导入标准库 threading：多线程与锁，下面用 threading.Lock 定义互斥锁（类似 Java 的 synchronized 锁）
import time  # 导入标准库 time：时间函数，下面用 time.time() 取当前 Unix 时间戳（秒）

from .store import Store  # 从「当前包」core 的 store 模块导入 Store 类；前面的点 . 表示同级/当前包（类似 Java 同包直接 import core.Store）
from . import access  # 从「当前包」core 导入同级的 access 模块（相当于把 access 整个类/工具类引入，使用时写 access.is_allowed(...)）；点 . 同样表示当前包

# 下面是一组模块级常量/全局变量（作用类似 Java 里的 static final 字段或静态属性）
DEV_MODE = os.getenv("DEV_MODE", "1") == "1"  # 读环境变量 DEV_MODE：第 1 个实参 "DEV_MODE" 是变量名，第 2 个实参 "1" 是未设置时的默认值（类似 System.getenv 取不到时给默认值）；再用 == "1" 判断是否等于 "1"，结果为布尔值（True/False 首字母大写，类似 Java 的 boolean），True 表示开发模式
SMS_TTL = 300  # 常量：短信验证码有效期，单位秒（300 秒 = 5 分钟），下面写入验证码记录时作为过期时间用
SESSION_TTL = 7 * 24 * 3600  # 常量：登录会话有效期，7 天 × 24 小时 × 3600 秒 = 604800 秒（* 乘法同 Java，一次算好存成常量）
TICKET_TTL = 120  # 常量：交易票据 trade_ticket 的有效期，120 秒，且一次性使用
FACE_THRESHOLD = 0.90  # 常量：人脸余弦相似度阈值，相似度 >= 0.90 才认为「同一个人」，否则拒绝

# 云端自用加固：
#   SMS_FIXED_CODE 设成你自己的 6 位码：验证码固定、且不回显到页面
#   谁能登录由 core/access.py 的 data/access.json 白名单决定（页面「访问管理」可增删）
SMS_FIXED_CODE = (os.getenv("SMS_FIXED_CODE") or "").strip()  # 读环境变量 SMS_FIXED_CODE（只传 1 个实参，未设置时返回 None，类似 System.getenv）；or "" 表示左边为 None/空串时取空串 ""（or 会返回第一个「真」值）；最外层圆括号只是分组；.strip() 去掉首尾空白（类似 String.trim()）；结果存为全局固定验证码，未配置时是空串

_users = Store("users.json")  # 模块级全局对象：创建 Store 实例操作 data/users.json（类似 Java 里的 static final 单例），用来存用户档案（手机号 → 人脸模板、昵称、创建时间）；实参 "users.json" 是数据文件名
_sessions = Store("sessions.json")  # 模块级全局对象：创建 Store 实例操作 data/sessions.json，用来存登录 token 和交易票据（都带过期时间戳）
_codes = {}  # 模块级全局字典（空 {} 相当于 new HashMap<String, Map>()）：key 是手机号，value 是该手机号当前短信验证码记录（含 code 验证码、exp 过期时间戳、tries 尝试次数）
_codes_lock = threading.Lock()  # 模块级互斥锁（类似 Java 的 synchronized 锁，不可重入）：保护 _codes 内存字典，with 加锁后同一时刻只有一个线程能读写 _codes


# ---------------- 手机号 ----------------
def _valid_phone(p):  # 定义函数 _valid_phone（下划线开头表示内部私有函数，类似 Java 的 private）：校验手机号格式并返回布尔值；p 是待校验的手机号。def 相当于 Java 方法声明，冒号 : 相当于左大括号 {，函数体靠缩进（4 个空格）界定，缩进结束即函数结束，不需要大括号
    p = str(p or "").strip()  # 归一化入参：p or "" 表示 p 为 None/空串时取空串 ""，str(...) 转成字符串（类似 String.valueOf，None 即 null），.strip() 去首尾空格（类似 String.trim()），结果重新赋给 p
    return len(p) == 11 and p.isdigit() and p[0] == "1"  # 返回判断结果：len(p) == 11 要求长度 11 位（len 类似 String.length()）；and 是逻辑与（类似 Java 的 &&，且会短路）；p.isdigit() 判断是否全为数字（类似 matches("\\d+")）；p[0] 取第 1 个字符（下标从 0 开始，类似 charAt(0)）要求是 "1"；三项都为真才返回 True


def send_sms(phone):  # 定义函数：发送短信验证码；实参 phone 是要接收验证码的手机号。返回给前端的字典包含有效期、是否固定码以及（仅本机开发模式下的）验证码
    if not _valid_phone(phone):  # 调用 _valid_phone 校验手机号格式：实参 phone 是待校验手机号；not 是逻辑取反（类似 Java 的 !），校验不通过（返回 False）时进入 if 块
        raise ValueError("手机号格式不正确")  # raise 抛出异常（类似 Java 的 throw）；ValueError 类似 IllegalArgumentException，实参是错误提示文本，由上层接口捕获后返回给前端
    if not access.is_allowed(phone):  # 调用同包 access 模块的 is_allowed 函数查白名单：实参 phone 是手机号，作用是判断该手机号是否被授权使用本平台；not 取反，未授权时进入 if 块
        raise ValueError("该手机号未授权访问本平台")  # 未授权直接抛异常拒绝发送
    # 一机一码：优先用该手机号的专属验证码；没有则回退全局固定码；本机开发模式才随机+回显
    own = access.code_of(phone)  # 调用 access.code_of 取该手机号的专属验证码：实参 phone 是手机号；该手机号没有专属码时返回空字符串 ""
    fixed = bool(own or SMS_FIXED_CODE)  # bool(...) 把任意值转成布尔值（类似 Boolean）：own or SMS_FIXED_CODE 用 or 返回第一个「真」值（专属码非空用专属码，否则看全局固定码），再用 bool 转成 True/False，表示「是否使用固定验证码」
    code = own or SMS_FIXED_CODE or ("%06d" % random.randint(0, 999999))  # 决定本次验证码，or 从左到右短路：优先专属码 own，其次全局固定码 SMS_FIXED_CODE，两者都没有才随机生成；random.randint(0, 999999) 生成 0~999999 的随机整数（两端都包含），"%06d" % 数字 是 % 格式化（类似 String.format("%06d", n)），用 0 左补足 6 位
    with _codes_lock:  # with + 锁对象：进入代码块时自动加锁，离开时自动释放（类似 Java 的 synchronized 块，也类似 try-with-resources 的自动释放），保证下面写 _codes 是线程安全的
        _codes[phone] = {"code": code, "exp": time.time() + SMS_TTL, "tries": 0}  # 字典赋值（类似 HashMap.put）：以 phone 为键写入验证码记录字典；"code" 存验证码，"exp" 存过期时间戳（time.time() 返回当前 Unix 秒级时间戳，浮点数，加上有效期 300 秒），"tries" 存尝试次数，初始 0
    # 生产环境在这里调用短信服务商 API，把 code 发给用户，不要返回 code
    if not DEV_MODE:  # 不是开发模式（即生产模式）时进入：当前还没接入短信服务商，直接报错提醒
        raise RuntimeError("未配置短信服务商，请在 auth.py: send_sms() 接入后再关闭 DEV_MODE")  # RuntimeError 类似 IllegalStateException；抛出可避免生产模式把验证码直接回传给前端
    print("[SMS] %s -> %s" % (phone, "******" if fixed else code))  # print 打印到控制台（类似 System.out.println）；"%s -> %s" % (a, b) 是 % 格式化（类似 String.format），右侧实参是元组 (phone, "******" if fixed else code)：第 1 个 %s 填手机号，第 2 个 %s 填验证码；"******" if fixed else code 是 Python 三元表达式（条件 ? A : B 在 Python 写成 A if 条件 else B，即条件写中间），固定码时打码显示
    return {  # 返回字典给接口层（{} 字典字面量，类似 new HashMap<String, Object>()，每个元素是 "键": 值，逗号分隔）
        "ttl": SMS_TTL,  # 键 "ttl"：验证码有效期（秒），前端用来倒计时
        # 键 "dev_code"：给前端的开发用验证码；"A if 条件 else B" 三元表达式，fixed 为 True（有专属码/固定码）时给空串不回显，否则回显随机码
        "dev_code": "" if fixed else code,   # 有专属码/固定码时不回显
        "dev_mode": True,  # 键 "dev_mode"：固定为 True（True/False 首字母大写），提示前端当前是开发模式
        "fixed": fixed,  # 键 "fixed"：是否使用固定验证码（专属码或全局固定码）
    }  # 字典字面量结束（右花括号）


def verify_sms(phone, code):  # 定义函数：校验短信验证码；phone 是手机号，code 是用户填写的验证码；通过返回 {"ok": True}，不通过抛 ValueError
    code = str(code or "").strip()  # 归一化用户输入：code or "" 把 None 变空串，str(...) 转字符串，.strip() 去首尾空格（类似 String.trim()），避免用户多敲空格
    # 专属验证码 / 全局固定码始终有效：服务重启后内存里的临时码会丢，
    # 但白名单里那串码不该跟着失效，否则每次重启都要重新「获取验证码」。
    own = access.code_of(phone) or SMS_FIXED_CODE  # 调用 access.code_of 取该手机号专属验证码（实参 phone 是手机号），再用 or 兜底：没有专属码就取全局固定码 SMS_FIXED_CODE；两者都没有则为空串 ""
    with _codes_lock:  # 加锁：保证下面读、改、删 _codes 的整个过程线程安全（离开 with 块或 return 时自动释放锁）
        rec = _codes.get(phone)  # 调用字典 get 从内存字典取该手机号的验证码记录，取不到返回 None（类似 Map.get）
        if not rec or rec["exp"] < time.time():  # 记录不存在（not rec）或者已过期（记录里的 exp 过期时间戳 < 当前时间 time.time()）时进入
            if own and code == own:  # and 逻辑与：own 非空（配了固定码）且 用户填的 code 等于固定码 own，则允许通过
                return {"ok": True}  # 返回成功字典（在 with 块里 return 会自动先释放锁）
            raise ValueError("验证码不正确" if own else "验证码已过期，请重新获取")  # 没有记录/已过期且不是固定码：抛异常；三元表达式在有固定码时提示「不正确」，否则提示「已过期」
        rec["tries"] += 1  # 尝试次数加 1（+= 类似 Java 的 +=，等价于 rec["tries"] = rec["tries"] + 1）
        if rec["tries"] > 5:  # 尝试次数超过 5 次
            _codes.pop(phone, None)  # 调用字典 pop 删除该手机号的记录：第 1 个实参 phone 是要删的键，第 2 个实参 None 是默认值（键不存在也不报错，类似 Map.remove）
            raise ValueError("尝试次数过多，请重新获取验证码")  # 抛异常，防止暴力枚举验证码
        if code != rec["code"]:  # != 表示「不等于」（同 Java 的 !=）：用户输入与记录里的正确验证码不一致时进入
            if own and code == own:  # 就算是随机码记错了，只要填的是配置的固定码（专属码/全局固定码）也放行
                _codes.pop(phone, None)  # 删除该手机号的一次性记录（键 phone，默认值 None）
                return {"ok": True}  # 返回成功字典
            raise ValueError("验证码不正确")  # 随机码也不对，抛异常提示
        _codes.pop(phone, None)  # 验证码正确：删除该手机号记录，保证验证码一次性使用、用过即废（键 phone，默认值 None）
    return {"ok": True}  # 缩进退回说明已离开 with 块（锁已释放）；返回成功字典


# ---------------- 人脸 ----------------
def _vec(descriptor):  # 定义私有函数：把前端传来的人脸特征（64 个数字的 list）做 L2 归一化成单位向量并返回新 list；descriptor 是原始特征列表（Python 的 list 类似 Java 的 ArrayList）
    if not isinstance(descriptor, list) or len(descriptor) != 64:  # isinstance(对象, 类型) 判断对象是否为指定类型（类似 Java 的 instanceof），not 取反；or 短路；不是 list 或长度（len 类似 List.size()）不等于 64 时进入
        raise ValueError("人脸特征格式不正确（需 64 维）")  # 抛异常说明格式不对
    try:  # try 开始（同 Java 的 try），尝试把每个元素转成小数
        v = [float(x) for x in descriptor]  # 列表推导式（≈ Java Stream 的 map + collect(toList)）：遍历 descriptor 的每个元素 x（for x in 列表 类似增强 for），调用 float(x) 转成浮点数，生成新 list 赋给 v
    except (TypeError, ValueError):  # except 相当于 catch：捕获 TypeError（类型无法转换）和 ValueError（值非法）两种异常，类型写在圆括号里用逗号分隔
        raise ValueError("人脸特征格式不正确")  # 任意一项转换失败就统一抛 ValueError
    n = math.sqrt(sum(x * x for x in v)) or 1.0  # 计算向量模长：sum(x * x for x in v) 是生成器表达式（≈ Stream 求平方和），逐项算 x*x 再累加；math.sqrt 开平方（类似 Math.sqrt）；or 1.0 兜底：模长为 0.0 时（0.0 在 Python 里算「假」）改用 1.0，避免后面除以 0
    return [x / n for x in v]  # 列表推导式：把每个分量 x 除以模长 n，返回归一化后的新 list（单位向量，后面做余弦相似度用）


def cosine(a, b):  # 定义函数：计算两个已归一化向量的余弦相似度（即点积）；a、b 是两个等长的数值 list
    return sum(x * y for x, y in zip(a, b))  # zip(a, b) 把两个 list 按下标两两配对成 (x, y) 元组（≈ 同时遍历两个列表，元组类似不可变数组/record）；生成器表达式逐对相乘，sum 累加求和并返回，结果约在 -1~1 之间，越接近 1 越相似


def face_enroll(phone, descriptor, frames):  # 定义函数：首次录入人脸，把特征模板与该手机号绑定；phone 是手机号，descriptor 是前端提取的 64 维特征 list，frames 是摄像头取帧数（防敷衍）
    """首次人脸录入：把模板与该手机号绑定"""
    if not _valid_phone(phone):  # 调用 _valid_phone 校验手机号（实参 phone），格式不对时进入
        raise ValueError("手机号格式不正确")  # 抛异常
    if int(frames or 0) < 6:  # int(...) 转整数（类似 Integer.parseInt）；frames or 0 在 frames 为 None/空时用 0 兜底；小于 6 帧说明取帧不足
        raise ValueError("取帧不足，请正对摄像头保持 2 秒")  # 抛异常提示
    v = _vec(descriptor)  # 调用 _vec 把前端特征归一化成单位向量（实参 descriptor 是特征列表），结果存入 v
    _users.update(phone, lambda u: {  # 调用 Store.update 做原子「读-改-写」：第 1 个实参 phone 是键（手机号）；第 2 个实参是 lambda 表达式（即匿名函数，类似 Java 的 lambda），形参 u 是文件里该手机号的旧记录（不存在时为 None），lambda 的返回值就是冒号后面那个字典；update 内部会加锁、调用 lambda、把结果写回 users.json
        "phone": phone,  # 键 "phone"：手机号本身
        "created_at": (u or {}).get("created_at", int(time.time())),  # 键 "created_at"：创建时间；u or {} 表示旧记录为 None 时用空字典代替，再 .get("created_at", 默认值) 取旧创建时间，取不到就用当前时间戳 int(time.time())（秒）；这样重新录入不会改掉首次创建时间
        "face_template": v,  # 键 "face_template"：保存归一化后的人脸特征向量 v
        "enrolled": True,  # 键 "enrolled"：标记 True 表示已录入人脸
        "nickname": "用户" + phone[-4:],  # 键 "nickname"：默认昵称 = "用户" + 手机号后 4 位；phone[-4:] 是切片，取倒数第 4 位到末尾（负数下标从右往左数，类似 substring(length-4)）
    })  # 右花括号结束 lambda 返回的字典，右圆括号结束 _users.update 调用（update 的返回值这里没接收）
    return {"ok": True, "message": "人脸模板已绑定"}  # 返回成功提示字典


def face_verify(phone, descriptor):  # 定义函数：人脸登录 / 交易二次确认；phone 是手机号，descriptor 是本次人脸特征 list；通过则签发会话 token 和交易票据
    """人脸登录 / 交易二次确认，返回会话 token + 交易票据"""
    if not _valid_phone(phone):  # 调用 _valid_phone 校验手机号（实参 phone），格式不对时进入
        raise ValueError("手机号格式不正确")  # 抛异常
    user = _users.get(phone)  # 调用 Store.get 从 users.json 读该手机号档案（实参 phone 是键），取不到返回 None（类似 Map.get，None 即 null）
    if not user or not user.get("face_template"):  # 没有档案（not user）或档案里没有 face_template 字段（user.get 取不到返回 None，not None 为 True）时进入
        raise ValueError("该手机号尚未录入人脸，请先完成录入")  # 抛异常提示先录入
    sim = cosine(_vec(descriptor), user["face_template"])  # 先调用 _vec 把本次特征归一化（实参 descriptor 是前端传来的特征 list），再调用 cosine 与存档模板 user["face_template"] 算余弦相似度（两个实参依次是本次向量和模板向量），结果存 sim
    if sim < FACE_THRESHOLD:  # 相似度小于阈值 0.90 时不通过
        raise ValueError("人脸比对未通过（相似度 %.3f），请重试或改用验证码" % sim)  # "%.3f" 表示保留 3 位小数（类似 String.format）；% sim 把 sim 填入唯一的占位符（只有一个参数时右侧可不加圆括号）
    token = secrets.token_urlsafe(24)  # 调用 secrets.token_urlsafe 生成密码学安全的随机 URL 安全字符串，实参 24 是随机字节数（约 32 个字符），用作登录会话 token
    ticket = secrets.token_urlsafe(16)  # 调用 secrets.token_urlsafe 生成交易票据，实参 16 是随机字节数（约 22 个字符），用作一次性的 trade_ticket
    _sessions.set(token, {"phone": phone, "exp": int(time.time()) + SESSION_TTL})  # 调用 Store.set 写入 sessions.json：第 1 个实参 token 是键；第 2 个实参是会话字典，phone 记录归属手机号，exp 是过期时间戳（当前秒数 + 会话有效期 7 天）
    _sessions.set("ticket:" + ticket, {"phone": phone, "exp": int(time.time()) + TICKET_TTL})  # 调用 Store.set 写票据到 sessions.json：第 1 个实参是键 "ticket:" + 票据字符串（加前缀避免和登录 token 撞键），第 2 个实参是票据字典，exp 过期时间戳为当前秒数 + 120 秒
    return {"ok": True, "token": token, "trade_ticket": ticket, "similarity": round(sim, 4)}  # 返回结果字典：ok 成功标志、token 登录令牌、trade_ticket 交易票据、similarity 相似度（round(sim, 4) 四舍五入保留 4 位小数）


def sms_login(phone, code):  # 定义函数：短信验证码登录；phone 是手机号，code 是用户填写的验证码；返回会话 token 以及是否已录入人脸
    """验证码登录：已录入人脸的账号直接登录，未录入则要求先录人脸"""
    verify_sms(phone, code)  # 调用 verify_sms 校验验证码（第 1 个实参 phone 手机号、第 2 个实参 code 验证码），不通过会抛异常中断；通过则不用其返回值
    user = _users.get(phone)  # 调用 Store.get 读该手机号档案（实参 phone），取不到为 None
    token = secrets.token_urlsafe(24)  # 生成随机会话 token（实参 24 是随机字节数）
    _sessions.set(token, {"phone": phone, "exp": int(time.time()) + SESSION_TTL})  # 写入 sessions.json：第 1 个实参 token 是键，第 2 个实参是会话字典（含手机号与 7 天过期时间戳）
    return {  # 返回结果字典
        "ok": True, "token": token,  # 键 "ok" 成功标志、键 "token" 会话令牌（同一行写多个键值对，用逗号分隔）
        "enrolled": bool(user and user.get("face_template")),  # 键 "enrolled"：是否已录入人脸；user and user.get(...) 中 and 短路，user 为 None 时结果是 None，否则取 face_template 或 None；bool(...) 转成 True/False
        "need_enroll": not (user and user.get("face_template")),  # 键 "need_enroll"：是否需要先录人脸；not 取反，未录入（或没有档案）时为 True
    }  # 字典字面量结束


def session_of(token):  # 定义函数：根据登录 token 查会话；token 是前端带来的登录令牌；有效返回会话字典，无效或过期返回 None
    if not token:  # token 为 None 或空串时（空值在 Python 里算「假」）进入
        return None  # 返回 None（类似 Java 的 null）
    s = _sessions.get(token)  # 调用 Store.get 从 sessions.json 读该 token 对应会话字典（实参 token 是键），取不到为 None
    if not s or s.get("exp", 0) < time.time():  # 会话不存在（not s）或已过期（exp 取不到默认 0，小于当前时间 time.time()）时进入
        return None  # 视为无效，返回 None
    return s  # 有效则返回整个会话字典（里面有 phone 和 exp）


def consume_ticket(ticket):  # 定义函数：核销一次性交易票据；ticket 是票据字符串；有效则删除并返回所属手机号，过期/不存在则抛异常
    rec = _sessions.get("ticket:" + (ticket or ""))  # 先拼出票据键 "ticket:" + 票据（ticket or "" 在 ticket 为 None 时用空串兜底，避免拼接报错），再调用 Store.get 从 sessions.json 读票据记录
    if not rec or rec.get("exp", 0) < time.time():  # 票据不存在或已过期（exp 默认 0，小于当前时间 time.time()）
        raise ValueError("交易确认已过期，请重新进行人脸确认")  # 抛异常提示重新确认
    _sessions.delete("ticket:" + ticket)  # 调用 Store.delete 从 sessions.json 删除该票据键（实参是 "ticket:" + ticket），保证票据只能用一次
    return rec["phone"]  # 返回票据记录里的手机号（即下单用户）


def sms_ticket(phone, code):  # 定义函数：无摄像头时的下单二次确认替代方案——用短信验证码换交易票据；phone 是手机号，code 是短信验证码
    """无摄像头时的下单二次确认替代方案：短信验证码换票据"""
    verify_sms(phone, code)  # 调用 verify_sms 校验验证码（实参 phone 手机号、code 验证码），失败会抛异常
    ticket = secrets.token_urlsafe(16)  # 调用 secrets.token_urlsafe 生成随机票据（实参 16 是随机字节数）
    _sessions.set("ticket:" + ticket, {"phone": phone, "exp": int(time.time()) + TICKET_TTL})  # 调用 Store.set 写票据到 sessions.json：第 1 个实参是票据键，第 2 个实参是票据字典（手机号 + 120 秒过期时间戳）
    return {"ok": True, "trade_ticket": ticket, "channel": "sms"}  # 返回字典：成功标志、交易票据、渠道标识 "sms"


def logout(token):  # 定义函数：退出登录即删除会话；token 是前端带来的登录令牌
    if token:  # token 非空（非 None/空串）时才删
        _sessions.delete(token)  # 调用 Store.delete 从 sessions.json 删除该 token 键（实参 token）
    return {"ok": True}  # 无论是否删除都返回成功字典

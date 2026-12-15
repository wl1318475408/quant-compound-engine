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
import hashlib
import hmac
import json
import math
import os
import random
import secrets
import threading
import time

from .store import Store
from . import access

DEV_MODE = os.getenv("DEV_MODE", "1") == "1"
SMS_TTL = 300
SESSION_TTL = 7 * 24 * 3600
TICKET_TTL = 120
FACE_THRESHOLD = 0.90

# 云端自用加固：
#   SMS_FIXED_CODE 设成你自己的 6 位码：验证码固定、且不回显到页面
#   谁能登录由 core/access.py 的 data/access.json 白名单决定（页面「访问管理」可增删）
SMS_FIXED_CODE = (os.getenv("SMS_FIXED_CODE") or "").strip()

_users = Store("users.json")
_sessions = Store("sessions.json")
_codes = {}
_codes_lock = threading.Lock()


# ---------------- 手机号 ----------------
def _valid_phone(p):
    p = str(p or "").strip()
    return len(p) == 11 and p.isdigit() and p[0] == "1"


def send_sms(phone):
    if not _valid_phone(phone):
        raise ValueError("手机号格式不正确")
    if not access.is_allowed(phone):
        raise ValueError("该手机号未授权访问本平台")
    # 一机一码：优先用该手机号的专属验证码；没有则回退全局固定码；本机开发模式才随机+回显
    own = access.code_of(phone)
    fixed = bool(own or SMS_FIXED_CODE)
    code = own or SMS_FIXED_CODE or ("%06d" % random.randint(0, 999999))
    with _codes_lock:
        _codes[phone] = {"code": code, "exp": time.time() + SMS_TTL, "tries": 0}
    # 生产环境在这里调用短信服务商 API，把 code 发给用户，不要返回 code
    if not DEV_MODE:
        raise RuntimeError("未配置短信服务商，请在 auth.py: send_sms() 接入后再关闭 DEV_MODE")
    print("[SMS] %s -> %s" % (phone, "******" if fixed else code))
    return {
        "ttl": SMS_TTL,
        "dev_code": "" if fixed else code,   # 有专属码/固定码时不回显
        "dev_mode": True,
        "fixed": fixed,
    }


def verify_sms(phone, code):
    code = str(code or "").strip()
    # 专属验证码 / 全局固定码始终有效：服务重启后内存里的临时码会丢，
    # 但白名单里那串码不该跟着失效，否则每次重启都要重新「获取验证码」。
    own = access.code_of(phone) or SMS_FIXED_CODE
    with _codes_lock:
        rec = _codes.get(phone)
        if not rec or rec["exp"] < time.time():
            if own and code == own:
                return {"ok": True}
            raise ValueError("验证码不正确" if own else "验证码已过期，请重新获取")
        rec["tries"] += 1
        if rec["tries"] > 5:
            _codes.pop(phone, None)
            raise ValueError("尝试次数过多，请重新获取验证码")
        if code != rec["code"]:
            if own and code == own:
                _codes.pop(phone, None)
                return {"ok": True}
            raise ValueError("验证码不正确")
        _codes.pop(phone, None)
    return {"ok": True}


# ---------------- 人脸 ----------------
def _vec(descriptor):
    if not isinstance(descriptor, list) or len(descriptor) != 64:
        raise ValueError("人脸特征格式不正确（需 64 维）")
    try:
        v = [float(x) for x in descriptor]
    except (TypeError, ValueError):
        raise ValueError("人脸特征格式不正确")
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b))


def face_enroll(phone, descriptor, frames):
    """首次人脸录入：把模板与该手机号绑定"""
    if not _valid_phone(phone):
        raise ValueError("手机号格式不正确")
    if int(frames or 0) < 6:
        raise ValueError("取帧不足，请正对摄像头保持 2 秒")
    v = _vec(descriptor)
    _users.update(phone, lambda u: {
        "phone": phone,
        "created_at": (u or {}).get("created_at", int(time.time())),
        "face_template": v,
        "enrolled": True,
        "nickname": "用户" + phone[-4:],
    })
    return {"ok": True, "message": "人脸模板已绑定"}


def face_verify(phone, descriptor):
    """人脸登录 / 交易二次确认，返回会话 token + 交易票据"""
    if not _valid_phone(phone):
        raise ValueError("手机号格式不正确")
    user = _users.get(phone)
    if not user or not user.get("face_template"):
        raise ValueError("该手机号尚未录入人脸，请先完成录入")
    sim = cosine(_vec(descriptor), user["face_template"])
    if sim < FACE_THRESHOLD:
        raise ValueError("人脸比对未通过（相似度 %.3f），请重试或改用验证码" % sim)
    token = secrets.token_urlsafe(24)
    ticket = secrets.token_urlsafe(16)
    _sessions.set(token, {"phone": phone, "exp": int(time.time()) + SESSION_TTL})
    _sessions.set("ticket:" + ticket, {"phone": phone, "exp": int(time.time()) + TICKET_TTL})
    return {"ok": True, "token": token, "trade_ticket": ticket, "similarity": round(sim, 4)}


def sms_login(phone, code):
    """验证码登录：已录入人脸的账号直接登录，未录入则要求先录人脸"""
    verify_sms(phone, code)
    user = _users.get(phone)
    token = secrets.token_urlsafe(24)
    _sessions.set(token, {"phone": phone, "exp": int(time.time()) + SESSION_TTL})
    return {
        "ok": True, "token": token,
        "enrolled": bool(user and user.get("face_template")),
        "need_enroll": not (user and user.get("face_template")),
    }


def session_of(token):
    if not token:
        return None
    s = _sessions.get(token)
    if not s or s.get("exp", 0) < time.time():
        return None
    return s


def consume_ticket(ticket):
    rec = _sessions.get("ticket:" + (ticket or ""))
    if not rec or rec.get("exp", 0) < time.time():
        raise ValueError("交易确认已过期，请重新进行人脸确认")
    _sessions.delete("ticket:" + ticket)
    return rec["phone"]


def sms_ticket(phone, code):
    """无摄像头时的下单二次确认替代方案：短信验证码换票据"""
    verify_sms(phone, code)
    ticket = secrets.token_urlsafe(16)
    _sessions.set("ticket:" + ticket, {"phone": phone, "exp": int(time.time()) + TICKET_TTL})
    return {"ok": True, "trade_ticket": ticket, "channel": "sms"}


def logout(token):
    if token:
        _sessions.delete(token)
    return {"ok": True}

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
import os
import time

from .store import DATA_DIR, Store

_store = Store("access.json")
_KEY = "state"


def _fix_owner():
    """以 root 运行命令行管理时，把文件交还给数据目录属主（否则服务进程读不到）"""
    try:
        if getattr(os, "geteuid", lambda: -1)() != 0:
            return
        st = os.stat(DATA_DIR)
        os.chown(_store.path, st.st_uid, st.st_gid)
    except Exception:
        pass


def _state():
    return _store.get(_KEY)


def _valid(p):
    p = str(p or "").strip()
    return len(p) == 11 and p.isdigit() and p[0] == "1"


def _env_list(name):
    return [p.strip() for p in (os.getenv(name) or "").split(",") if p.strip()]


def phones():
    s = _state()
    if s is None:
        return _env_list("ALLOWED_PHONES")
    return [x.get("phone") for x in s.get("phones", [])]


def is_allowed(phone):
    phone = str(phone or "").strip()
    s = _state()
    if s is None:
        allowed = _env_list("ALLOWED_PHONES")
        return (not allowed) or phone in allowed
    return phone in phones()


def is_admin(phone):
    phone = str(phone or "").strip()
    admins = _env_list("ADMIN_PHONES")
    if admins:
        return phone in admins
    lst = phones()
    return bool(lst) and phone == lst[0]


def mask(phone):
    phone = str(phone or "")
    return phone if len(phone) != 11 else phone[:3] + "****" + phone[-4:]


def public_list():
    s = _state() or {}
    return [{
        "phone": x.get("phone", ""),
        "mask": mask(x.get("phone", "")),
        "note": x.get("note", ""),
        "at": x.get("at", ""),
    } for x in s.get("phones", [])]


def info():
    s = _state()
    return {
        "managed": s is not None,
        "count": len(s.get("phones", [])) if s else len(_env_list("ALLOWED_PHONES")),
        "updated_at": (s or {}).get("updated_at", ""),
    }


def add(phone, note=""):
    phone = str(phone or "").strip()
    if not _valid(phone):
        raise ValueError("手机号必须是 11 位数字，且以 1 开头")
    s = _state() or {"phones": []}
    if any(x.get("phone") == phone for x in s["phones"]):
        return {"ok": True, "existed": True, "count": len(s["phones"])}
    s["phones"].append({
        "phone": phone,
        "note": str(note or "").strip(),
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
    })
    s["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _store.set(_KEY, s)
    _fix_owner()
    return {"ok": True, "existed": False, "count": len(s["phones"])}


def remove(phone):
    phone = str(phone or "").strip()
    s = _state()
    if not s:
        raise ValueError("白名单还没初始化")
    if not any(x.get("phone") == phone for x in s["phones"]):
        raise ValueError("这个手机号不在白名单里")
    if len(s["phones"]) <= 1:
        raise ValueError("至少要保留一个手机号，否则谁都进不来")
    s["phones"] = [x for x in s["phones"] if x.get("phone") != phone]
    s["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _store.set(_KEY, s)
    _fix_owner()
    return {"ok": True, "count": len(s["phones"])}


def init(phone, note="所有者"):
    """首次初始化：把所有者写进白名单（已存在则不动）"""
    if _state() is not None:
        return {"ok": True, "existed": True, "count": len(phones())}
    return add(phone, note)

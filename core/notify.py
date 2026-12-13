# -*- coding: utf-8 -*-
"""微信推送通道：Server酱 / PushPlus / 企业微信机器人（HTTPS，零第三方依赖）

配置存在 data/notify.json，按手机号隔离，只填一个通道即可：
    {"13900002222": {"serverchan": "SCT...", "pushplus": "token", "wecom": "webhook或key"}}

三个通道怎么选：
  - Server酱  https://sct.ftqq.com      免费版每日条数有限，配置最简单（SendKey）
  - PushPlus  https://www.pushplus.plus 免费额度更宽松（token）
  - 企业微信机器人：群机器人 webhook（消息进企业微信，可在微信插件里看）
"""
import json
import threading
import urllib.parse
import urllib.request

from .store import Store

_store = Store("notify.json")
_lock = threading.Lock()
UA = "Mozilla/5.0 QuantCompound/1.2"


def get_config(phone):
    return _store.get(phone) or {}


def mask(s):
    s = str(s or "")
    if not s:
        return ""
    if len(s) <= 8:
        return s[:2] + "***"
    return s[:4] + "*" * max(0, len(s) - 8) + s[-4:]


def public_config(phone):
    c = get_config(phone)
    return {
        "serverchan": mask(c.get("serverchan")),
        "pushplus": mask(c.get("pushplus")),
        "wecom": mask(c.get("wecom")),
        "enabled": bool(c.get("serverchan") or c.get("pushplus") or c.get("wecom")),
    }


def save_config(phone, data):
    with _lock:
        cur = dict(get_config(phone))
        for k in ("serverchan", "pushplus", "wecom"):
            if k in data:
                v = str(data.get(k) or "").strip()
                if v:
                    cur[k] = v
                else:
                    cur.pop(k, None)
        _store.set(phone, cur)
    return public_config(phone)


def _post_json(url, payload):
    body = json.dumps(payload, ensure_ascii=False).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", UA)
    with urllib.request.urlopen(req, timeout=8) as r:
        return r.read().decode("utf-8", "ignore")[:300]


def _send_serverchan(key, title, body):
    url = "https://sctapi.ftqq.com/%s.send" % key
    data = urllib.parse.urlencode({"title": title[:32], "desp": body}).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    req.add_header("User-Agent", UA)
    with urllib.request.urlopen(req, timeout=8) as r:
        txt = r.read().decode("utf-8", "ignore")
    if '"code":0' not in txt.replace(" ", ""):
        raise RuntimeError("Server酱返回：%s" % txt[:120])
    return "ok"


def _send_pushplus(token, title, body):
    r = _post_json("https://www.pushplus.plus/send",
                   {"token": token, "title": title, "content": body, "template": "txt"})
    if '"code":200' not in r.replace(" ", ""):
        raise RuntimeError("PushPlus返回：%s" % r[:120])
    return "ok"


def _send_wecom(hook, title, body):
    url = hook if hook.startswith("https://") else \
        "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=%s" % hook
    r = _post_json(url, {"msgtype": "text", "text": {"content": title + "\n" + body}})
    if '"errcode":0' not in r.replace(" ", ""):
        raise RuntimeError("企业微信返回：%s" % r[:120])
    return "ok"


def send(phone, title, body):
    """向该用户所有已配置通道推送，返回每个通道的结果"""
    c = get_config(phone)
    out = []
    if c.get("serverchan"):
        try:
            out.append({"channel": "serverchan", "ok": True, "detail": _send_serverchan(c["serverchan"], title, body)})
        except Exception as e:
            out.append({"channel": "serverchan", "ok": False, "detail": str(e)[:160]})
    if c.get("pushplus"):
        try:
            out.append({"channel": "pushplus", "ok": True, "detail": _send_pushplus(c["pushplus"], title, body)})
        except Exception as e:
            out.append({"channel": "pushplus", "ok": False, "detail": str(e)[:160]})
    if c.get("wecom"):
        try:
            out.append({"channel": "wecom", "ok": True, "detail": _send_wecom(c["wecom"], title, body)})
        except Exception as e:
            out.append({"channel": "wecom", "ok": False, "detail": str(e)[:160]})
    return {"sent": any(x["ok"] for x in out), "configured": bool(out), "results": out}


def test(phone):
    return send(phone,
                "【复利引擎】推送测试",
                "如果你在微信里看到这条消息，说明推送通道已经打通。\n"
                "之后持仓触发止损/止盈阈值时，会按同样的方式提醒你。")

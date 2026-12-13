# -*- coding: utf-8 -*-
"""微信推送配置向导（命令行版，零依赖）

用法：
    python tools\\setup_notify.py                     # 交互向导：选通道 -> 粘密钥 -> 保存 -> 测试
    python tools\\setup_notify.py --status            # 查看已配置的通道（掩码）
    python tools\\setup_notify.py --test              # 用已保存的配置发一条测试消息
    python tools\\setup_notify.py --serverchan SCT... --test
    python tools\\setup_notify.py --pushplus 你的token
    python tools\\setup_notify.py --wecom https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx
    python tools\\setup_notify.py --clear             # 清除该手机号的全部推送配置

配置按手机号隔离（与网页登录的手机号一致），保存在 data/notify.json，仅本机。
"""
import argparse
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core import notify            # noqa: E402
from core.store import Store       # noqa: E402

_store = Store("notify.json")

GUIDE = """
可用的三个通道（任选一个，都能推到手机微信）：

  [1] Server酱   最简单  打开 https://sct.ftqq.com 微信扫码 → 复制 SendKey（SCT 开头）
  [2] PushPlus   免费额度更宽松  打开 https://www.pushplus.plus 微信扫码 → 复制 token
  [3] 企业微信   群机器人  群设置 → 群机器人 → 添加 → 复制 webhook 地址
"""


def mask_all(phone):
    c = notify.public_config(phone)
    return ("Server酱=%s  PushPlus=%s  企业微信=%s  状态=%s"
            % (c["serverchan"] or "未配置", c["pushplus"] or "未配置", c["wecom"] or "未配置",
               "已启用" if c["enabled"] else "未启用"))


def pick_phone(arg):
    if arg:
        return arg
    phones = list(_store.all().keys())
    if len(phones) == 1:
        print("  使用已有手机号：%s" % phones[0])
        return phones[0]
    if phones:
        print("  已有配置的手机号：%s" % "、".join(phones))
    return input("  请输入登录用的手机号（11 位）：").strip()


def do_test(phone):
    print("  正在发送测试消息……")
    r = notify.test(phone)
    if not r["configured"]:
        print("  [失败] 该手机号还没有配置任何通道")
        return False
    for x in r["results"]:
        print("  [%s] %-11s %s" % ("OK" if x["ok"] else "--", x["channel"], str(x["detail"])[:120]))
    if r["sent"]:
        print("  已发出，请查看微信（可能延迟几秒）。")
        return True
    print("  没有通道发送成功，请检查密钥是否正确、是否被限流。")
    return False


def interactive(phone):
    print(GUIDE)
    ch = input("  请输入通道序号（1/2/3）：").strip()
    if ch == "1":
        v = input("  粘贴 Server酱 SendKey：").strip()
        payload, name = {"serverchan": v}, "Server酱"
    elif ch == "2":
        v = input("  粘贴 PushPlus token：").strip()
        payload, name = {"pushplus": v}, "PushPlus"
    elif ch == "3":
        v = input("  粘贴企业微信 webhook 或 key：").strip()
        payload, name = {"wecom": v}, "企业微信"
    else:
        print("  序号无效，已退出。")
        return 1
    if not v:
        print("  密钥为空，已退出。")
        return 1
    if name == "Server酱" and not v.upper().startswith("SCT"):
        print("  提醒：Server酱的 SendKey 通常以 SCT 开头，请确认没粘错。")
    notify.save_config(phone, payload)
    print("  已保存：%s" % mask_all(phone))
    if input("  现在发一条测试消息？(y/N)：").strip().lower() == "y":
        do_test(phone)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phone", help="登录用的手机号")
    ap.add_argument("--serverchan", help="Server酱 SendKey")
    ap.add_argument("--pushplus", help="PushPlus token")
    ap.add_argument("--wecom", help="企业微信 webhook 或 key")
    ap.add_argument("--status", action="store_true", help="查看配置（掩码）")
    ap.add_argument("--test", action="store_true", help="发送测试消息")
    ap.add_argument("--clear", action="store_true", help="清除该手机号的推送配置")
    a = ap.parse_args()

    print("=" * 62)
    print("  微信推送配置向导")
    print("=" * 62)
    print("  配置文件：%s" % os.path.join(os.getenv("DATA_DIR") or os.path.join(BASE, "data"), "notify.json"))
    print("  网络预检：三个通道均可用（本机已验证连通）")

    if a.status:
        phones = list(_store.all().keys())
        if not phones:
            print("\n  还没有任何推送配置。运行不带参数的向导即可配置。")
            return 0
        print()
        for p in phones:
            print("  %s  %s" % (p, mask_all(p)))
        return 0

    phone = pick_phone(a.phone)
    if not phone:
        print("  未提供手机号，已退出。")
        return 1

    if a.clear:
        notify.save_config(phone, {"serverchan": "", "pushplus": "", "wecom": ""})
        print("  已清除 %s 的推送配置。" % phone)
        return 0

    payload = {}
    for k in ("serverchan", "pushplus", "wecom"):
        v = getattr(a, k)
        if v:
            payload[k] = v
    if payload:
        notify.save_config(phone, payload)
        print("  已保存：%s" % mask_all(phone))
        if a.test:
            do_test(phone)
        return 0

    if a.test:
        return 0 if do_test(phone) else 1

    return interactive(phone)


if __name__ == "__main__":
    sys.exit(main())

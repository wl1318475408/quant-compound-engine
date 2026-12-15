# -*- coding: utf-8 -*-
"""访问白名单管理（命令行，服务器上免登录直接用）

    python3 tools/manage_access.py --list
    python3 tools/manage_access.py --add 13800000000 --note 张三
    python3 tools/manage_access.py --remove 13800000000
    python3 tools/manage_access.py --init 13821142562      # 首次初始化（写入所有者）

数据文件：data/access.json（可用 DATA_DIR 指定其他目录）
"""
import argparse
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core import access  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true", help="列出白名单（含专属验证码）")
    ap.add_argument("--add", help="加入白名单（自动生成专属验证码）")
    ap.add_argument("--remove", help="移出白名单")
    ap.add_argument("--reset", help="给指定手机号换一个新验证码")
    ap.add_argument("--ensure", action="store_true", help="给还没有验证码的老成员补发")
    ap.add_argument("--init", help="首次初始化，把该手机号设为所有者")
    ap.add_argument("--note", default="", help="备注（配合 --add）")
    a = ap.parse_args()

    print("数据文件：%s"
          % os.path.join(os.getenv("DATA_DIR") or os.path.join(BASE, "data"), "access.json"))

    if a.init:
        r = access.init(a.init, a.note or "所有者")
        print("初始化完成，当前共 %d 个手机号" % r.get("count", 0))
        if r.get("code"):
            print("所有者验证码：%s" % r["code"])
        return 0

    if a.add:
        try:
            r = access.add(a.add, a.note)
        except ValueError as e:
            print("失败：%s" % e)
            return 1
        print("%s，当前共 %d 个手机号，验证码：%s"
              % ("已存在" if r["existed"] else "已加入", r["count"], r.get("code") or "（见列表）"))
        return 0

    if a.reset:
        try:
            r = access.reset_code(a.reset)
        except ValueError as e:
            print("失败：%s" % e)
            return 1
        print("新验证码：%s" % r["code"])
        return 0

    if a.remove:
        try:
            r = access.remove(a.remove)
        except ValueError as e:
            print("失败：%s" % e)
            return 1
        print("已移除，当前共 %d 个手机号" % r["count"])
        return 0

    if a.ensure:
        r = access.ensure_codes()
        print("已补发 %d 个验证码，当前共 %d 个手机号" % (r.get("created", 0), r.get("count", 0)))
        return 0

    lst = access.public_list()
    info = access.info()
    if not info["managed"]:
        print("白名单尚未初始化（正在使用环境变量 ALLOWED_PHONES 回退）")
    print("共 %d 个：\n" % len(lst))
    for x in lst:
        print("  %s  验证码 %-6s  %-8s %s"
              % (x["mask"], x.get("code") or "—", x["note"] or "—", x["at"] or ""))
    if info.get("updated_at"):
        print("\n最后更新：%s" % info["updated_at"])
    return 0


if __name__ == "__main__":
    sys.exit(main())

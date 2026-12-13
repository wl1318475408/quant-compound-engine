# -*- coding: utf-8 -*-
"""实盘通道体检：只读检查 SDK / 路径 / 账号 / 开关 / 风控阈值，不建连、不下单

用法：
    python tools/live_check.py
    set BROKER=qmt & set LIVE_TRADING=1 & set QMT_PATH=... & set QMT_ACCOUNT_ID=...
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import broker  # noqa: E402


def main():
    st = broker.broker_status()
    print("=" * 66)
    print("  实盘通道体检 · 模式 = %s · 已连接 = %s" % (st["mode"], st["connected"]))
    print("=" * 66)
    for c in st["checks"]:
        print("  [%s] %-16s %s" % ("OK" if c["ok"] else "--", c["item"], c["detail"]))
    lim = st.get("limits") or {}
    if lim:
        print("-" * 66)
        print("  风控闸门（只能收紧，不能关闭）")
        for k, v in lim.items():
            print("    %-18s %s" % (k, v))
    print("-" * 66)
    if st["mode"] == "paper":
        print("  结论：当前是模拟撮合（paper），不会产生任何真实委托。")
        print("  要接入实盘，请按 README 第五节配置 BROKER=qmt + LIVE_TRADING=1 等四项。")
        return 0
    if st["error"]:
        print("  结论：实盘通道未就绪 —— %s" % st["error"])
        print("  修复建议：按上面 [--] 项逐条补齐后重跑本脚本。")
        return 1
    if not st.get("ready"):
        print("  结论：实盘前置条件未全部满足，暂不可连接。")
        return 1
    print("  结论：前置条件齐备，可启动 server.py 并在页面点击「连接券商」。")
    return 0


if __name__ == "__main__":
    sys.exit(main())

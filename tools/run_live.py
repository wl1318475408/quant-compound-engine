# -*- coding: utf-8 -*-
"""实盘启动器：读 qmt.config.json → 设置环境变量 → 体检 → 启动 server.py

用法：双击 start_live.bat，或执行 python tools\\run_live.py

安全约定：
  - 只有本启动器会把 LIVE_TRADING 设为 1；直接跑 server.py 永远是模拟撮合；
  - 体检不通过则拒绝启动，避免"以为在实盘其实没连上"。
"""
import json
import os
import subprocess
import sys
import threading
import time
import webbrowser

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(BASE, "qmt.config.json")
sys.path.insert(0, BASE)


def load_config():
    if not os.path.isfile(CONFIG):
        return None
    with open(CONFIG, encoding="utf-8") as f:
        return json.load(f)


def mask(acc):
    acc = str(acc)
    return acc if len(acc) <= 4 else acc[:2] + "*" * (len(acc) - 4) + acc[-2:]


def main():
    cfg = load_config()
    if not cfg:
        print("=" * 66)
        print("  未找到 qmt.config.json —— 还没有配置实盘环境")
        print("=" * 66)
        print("  先运行配置向导：")
        print("      python tools\\setup_qmt.py")
        print("  只想用模拟撮合：双击 start.bat")
        return 2

    os.environ["BROKER"] = "qmt"
    os.environ["LIVE_TRADING"] = "1"
    os.environ["QMT_PATH"] = cfg.get("qmt_path", "")
    os.environ["QMT_ACCOUNT_ID"] = cfg.get("account_id", "")
    os.environ["QMT_PRICE_TYPE"] = cfg.get("price_type", "fix")
    port = os.environ.setdefault("PORT", "3000")

    print("=" * 66)
    print("  复利引擎 · QMT 实盘启动")
    print("=" * 66)
    print("  资金账号: %s   委托类型: %s" % (mask(os.environ["QMT_ACCOUNT_ID"]),
                                          os.environ["QMT_PRICE_TYPE"]))
    print("  QMT 路径: %s" % (os.environ["QMT_PATH"] or "未配置"))
    print("-" * 66)

    from core import broker  # noqa: E402
    st = broker.broker_status()
    for c in st["checks"]:
        print("  [%s] %-12s %s" % ("OK" if c["ok"] else "--", c["item"], c["detail"]))
    print("-" * 66)

    if not st["ready"] or st["error"]:
        print("  实盘前置条件未满足，已阻止启动：")
        print("    %s" % (st["error"] or "见上方 [--] 项"))
        print("-" * 66)
        print("  处理完上述问题后重新双击 start_live.bat。")
        print("  只想看行情/做模拟交易：双击 start.bat（不会产生真实委托）。")
        return 1

    print("  体检通过，正在启动服务（实盘模式）……")
    print("  提示：券商 QMT mini 客户端必须保持登录在线，否则连接会失败。")
    print("=" * 66)

    threading.Thread(
        target=lambda: (time.sleep(2.0), webbrowser.open("http://127.0.0.1:%s" % port)),
        daemon=True,
    ).start()
    return subprocess.call([sys.executable, os.path.join(BASE, "server.py")],
                           cwd=BASE, env=os.environ.copy())


if __name__ == "__main__":
    sys.exit(main())

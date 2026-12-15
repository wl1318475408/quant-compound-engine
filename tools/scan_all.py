# -*- coding: utf-8 -*-
"""全市场收盘扫描命令行入口

用法：
  python3 tools/scan_all.py                # 扫全部 A 股（断点续跑，已扫过的跳过）
  python3 tools/scan_all.py --limit 50     # 只扫 50 只（试跑/低配机器）
  python3 tools/scan_all.py --workers 6    # 并发数（默认 4）
  python3 tools/scan_all.py --codes 600519,000001
  python3 tools/scan_all.py --reset        # 丢弃当天结果重扫
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import screen, store  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="本次最多扫多少只")
    ap.add_argument("--workers", type=int, default=4, help="并发线程数（默认 4）")
    ap.add_argument("--delay", type=float, default=0.1, help="每只之间的间隔秒数")
    ap.add_argument("--codes", default="", help="只扫指定代码，逗号分隔")
    ap.add_argument("--reset", action="store_true", help="丢弃当天扫描结果")
    a = ap.parse_args()

    if a.reset:
        store.Store("scan.json").delete("scan")
        print("已清空扫描结果，准备重新开始")
        return

    codes = [x.strip() for x in a.codes.split(",") if x.strip()] or None
    t0 = time.time()

    def tick(s):
        print("[%s] 完成 %d/%d，失败 %d%s"
              % (time.strftime("%H:%M:%S"), s["done"], s["total"], s["failed"],
                 (", 错误：%s" % s["error"]) if s["error"] else ""), flush=True)

    st = screen.run(limit=a.limit, workers=a.workers, delay=a.delay,
                    codes=codes, progress=tick)
    print("扫描结束：成功 %d / 目标 %d，失败 %d，耗时 %.1f 分钟"
          % (st["done"] - st["failed"], st["total"], st["failed"], (time.time() - t0) / 60))
    top = screen.top(10)
    for i, r in enumerate(top["rows"], 1):
        print("  %2d. %-8s %-10s 评分 %5.1f  %s" % (i, r["code"], r["name"],
                                                    r["score"]["total"], r["grade"]))


if __name__ == "__main__":
    main()

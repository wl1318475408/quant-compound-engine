# -*- coding: utf-8 -*-
"""全市场收盘扫描命令行入口

用法：
  python3 tools/scan_all.py                # 扫全部 A 股（断点续跑，已扫过的跳过）
  python3 tools/scan_all.py --limit 50     # 只扫 50 只（试跑/低配机器）
  python3 tools/scan_all.py --workers 6    # 并发数（默认 4）
  python3 tools/scan_all.py --codes 600519,000001
  python3 tools/scan_all.py --reset        # 丢弃当天结果重扫
"""
import argparse  # 导入命令行参数解析模块（相当于手动解析 String[] args 的工具）
import os  # 导入 os 模块，用于求文件/目录路径
import sys  # 导入 sys 模块，提供 sys.argv（≈ Java 的 String[] args）和 sys.path（模块搜索路径，≈ classpath）
import time  # 导入 time 模块，用于取时间戳 time()、格式化时间 strftime()

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 把项目根目录插入模块搜索路径最前面：__file__ 是当前脚本路径 → abspath 转绝对路径 → 两次 dirname 上两级到项目根目录 → insert(0, 路径) 插到首位；这样后面才能 import core

from core import screen, store  # noqa: E402  # 从 core 包导入扫描核心逻辑 screen 与存储模块 store（末尾 noqa 注释只是让代码检查工具忽略「import 不在文件顶部」的告警）


def main():  # 定义 main 入口函数（≈ Java 的 main 方法）
    ap = argparse.ArgumentParser()  # 创建命令行参数解析器对象 ap（≈ Java 的命令行解析器）
    ap.add_argument("--limit", type=int, default=None, help="本次最多扫多少只")  # 注册 --limit 选项：type=int 表示把值转成整数，default=None（≈ null）表示不传就不限，help 是帮助说明
    ap.add_argument("--workers", type=int, default=4, help="并发线程数（默认 4）")  # 注册 --workers 选项：整数，默认 4 个并发线程
    ap.add_argument("--delay", type=float, default=0.1, help="每只之间的间隔秒数")  # 注册 --delay 选项：float 浮点数，默认 0.1 秒
    ap.add_argument("--codes", default="", help="只扫指定代码，逗号分隔")  # 注册 --codes 选项：字符串，默认空串，多个代码用逗号分隔
    ap.add_argument("--reset", action="store_true", help="丢弃当天扫描结果")  # 注册 --reset 开关选项：action="store_true" 表示命令行写了该标志就是 True，没写就是 False（≈ Java 的布尔 flag）
    a = ap.parse_args()  # 调用 parse_args()（无实参）解析实际命令行参数，返回 Namespace 对象 a，用 a.limit、a.workers 等属性取值

    if a.reset:  # 若命令行带了 --reset
        store.Store("scan.json").delete("scan")  # 创建 Store 对象（实参 "scan.json" 是文件名），调用其 delete 方法删除键 "scan" 对应的扫描结果
        print("已清空扫描结果，准备重新开始")  # 调用 print 在控制台打印提示文字
        return  # 直接返回结束函数（≈ Java 的 return;）

    codes = [x.strip() for x in a.codes.split(",") if x.strip()] or None  # 列表推导式：调用 a.codes.split(",")（实参 "," 是分隔符）按逗号拆成列表，对每个元素调用 strip() 去两端空白，if 过滤掉空串；若结果为空列表（假值）则 or None 取 None，最终 codes 要么是代码列表、要么是 None
    t0 = time.time()  # 调用 time.time()（无实参）取当前时间戳（秒），记录起始时刻 t0

    def tick(s):  # 定义局部回调函数 tick：接收状态字典 s，打印一行进度
        print("[%s] 完成 %d/%d，失败 %d%s"
              % (time.strftime("%H:%M:%S"), s["done"], s["total"], s["failed"],
                 (", 错误：%s" % s["error"]) if s["error"] else ""), flush=True)  # 调用 print：字符串用 % 运算符格式化（%s 填字符串、%d 填整数，≈ String.format）；实参依次为当前时分秒、已完成数、总数、失败数，以及「有错误时拼出的错误串，否则空串」（三元表达式 值1 if 条件 else 值2 ≈ Java 的 条件 ? 值1 : 值2）；flush=True 表示立即刷新输出缓冲

    st = screen.run(limit=a.limit, workers=a.workers, delay=a.delay,
                    codes=codes, progress=tick)  # 调用 screen.run 执行同步扫描：关键字实参依次是 limit 数量上限、workers 线程数、delay 每只间隔秒数、codes 指定代码（None 表示全部）、progress 进度回调函数 tick；返回最终状态字典 st
    print("扫描结束：成功 %d / 目标 %d，失败 %d，耗时 %.1f 分钟"
          % (st["done"] - st["failed"], st["total"], st["failed"], (time.time() - t0) / 60))  # 调用 print 打印汇总：成功数 = 完成数 - 失败数、目标总数、失败数、耗时（当前时间 time.time() 减 t0 再除以 60 得分钟，%.1f 保留一位小数）
    top = screen.top(10)  # 调用 screen.top 取评分最高的前 10 只（实参 10 是条数），返回字典赋给 top
    for i, r in enumerate(top["rows"], 1):  # 遍历榜单 rows：enumerate(列表, 1) 同时给出从 1 开始的序号 i 和元素 r（≈ Java 带下标的 for 循环）；for x in xs ≈ 增强 for
        print("  %2d. %-8s %-10s 评分 %5.1f  %s" % (i, r["code"], r["name"],
                                                    r["score"]["total"], r["grade"]))  # 调用 print 打印一行：%2d 两位宽序号、%-8s 左对齐代码、%-10s 左对齐名称、%5.1f 评分、%s 评级


if __name__ == "__main__":  # Python 惯用入口判断：__name__ 是当前模块名，直接运行本脚本时为 "__main__"（≈ Java 的 main 入口）
    main()  # 调用 main() 启动程序

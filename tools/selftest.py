# -*- coding: utf-8 -*-
"""开发自检：验证行情、指标、评分链路"""
import json  # 导入 json 模块，用于把字典序列化成 JSON 字符串
import os  # 导入 os 模块，用于求文件路径
import sys  # 导入 sys 模块，提供 sys.path（模块搜索路径，≈ Java 的 classpath）

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # 把项目根目录插入模块搜索路径最前：__file__ 当前脚本路径 → abspath 转绝对路径 → 两次 dirname 上两级到项目根 → insert(0, 路径) 插入，之后才能 import core

from core import quotes, indicators  # noqa: E402  # 从 core 包导入行情模块 quotes 与指标模块 indicators（末尾 noqa 注释只是让代码检查工具忽略「import 不在文件顶部」的告警）


def main():  # 定义 main 入口函数（≈ Java 的 main 方法）
    q = quotes.fetch_quotes(["600519.SH", "000333.SZ"])  # 调用行情模块的 fetch_quotes 获取实时行情：实参是股票代码列表（list ≈ ArrayList），返回以代码为键的字典 q
    print("实时行情:", json.dumps(q, ensure_ascii=False)[:400])  # 调用 print 打印实时行情：json.dumps 把字典转成 JSON 字符串（实参 ensure_ascii=False 让中文原样输出不转义），[:400] 切片只看前 400 个字符以免刷屏
    for code in ("600519.SH", "000333.SZ", "300750.SZ"):  # for 循环（≈ Java 增强 for）遍历元组（不可变数组/record）里的三只股票代码
        dates, o, h, l, c, v = quotes.fetch_kline(code, 300)  # 调用 fetch_kline 取日K线：实参 code 是股票代码、300 是取最近 300 根；返回值依次解包为日期、开盘、最高、最低、收盘、成交量六个列表
        name = q.get(code, {}).get("name", code)  # 从行情字典 q 取该代码的信息（不存在就用空字典 {} 兜底），再取其中 "name" 字段，取不到就用代码 code 兜底（get(键, 缺省值) ≈ Map.getOrDefault）
        r = indicators.analyze(code, name, "", dates, o, h, l, c, v)  # 调用 analyze 计算五因子评分：实参依次为代码、名称、空字符串（自检不传板块）、六条K线序列；返回分析结果字典 r
        L, S = r["last"], r["score"]  # 同时取出最新K线指标字典 L 与评分字典 S（多变量同时赋值）
        print("%s %s bars=%d 收盘=%s MA20=%s MA60=%s RSI=%s 总分=%s 趋势=%s 目标=%s 止损=%s" % (
            r["code"], r["name"], len(dates), L["close"], L["ma20"], L["ma60"],
            L["rsi"], S["total"], S["trend"], r["plan"]["target"], r["plan"]["stop"]))  # 调用 print 打印汇总行：% 格式化依次填入代码、名称、K线根数 len(dates)、收盘价、20日/60日均线、RSI、总分、趋势分、目标价、止损价
        for s in r["signals"][:3]:  # 遍历信号列表前 3 条（切片 [:3] 取开头三条，≈ Java 的 subList(0, 3)）
            print("    ", s["dir"], s["text"])  # 调用 print 输出多个实参（用空格分隔）：缩进、信号方向 dir、信号文字说明 text


if __name__ == "__main__":  # Python 惯用入口判断：直接运行本文件时 __name__ 为 "__main__"（≈ Java 的 main 入口）
    main()  # 调用 main() 开始自检

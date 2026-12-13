# -*- coding: utf-8 -*-
"""开发自检：验证行情、指标、评分链路"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import quotes, indicators  # noqa: E402


def main():
    q = quotes.fetch_quotes(["600519.SH", "000333.SZ"])
    print("实时行情:", json.dumps(q, ensure_ascii=False)[:400])
    for code in ("600519.SH", "000333.SZ", "300750.SZ"):
        dates, o, h, l, c, v = quotes.fetch_kline(code, 300)
        name = q.get(code, {}).get("name", code)
        r = indicators.analyze(code, name, "", dates, o, h, l, c, v)
        L, S = r["last"], r["score"]
        print("%s %s bars=%d 收盘=%s MA20=%s MA60=%s RSI=%s 总分=%s 趋势=%s 目标=%s 止损=%s" % (
            r["code"], r["name"], len(dates), L["close"], L["ma20"], L["ma60"],
            L["rsi"], S["total"], S["trend"], r["plan"]["target"], r["plan"]["stop"]))
        for s in r["signals"][:3]:
            print("    ", s["dir"], s["text"])


if __name__ == "__main__":
    main()

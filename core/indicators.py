# -*- coding: utf-8 -*-
"""技术指标与五因子评分引擎（零依赖实现）

所有指标均基于日频 K 线（前复权）计算，口径与同花顺/通达信一致：
MA / MACD(12,26,9) / RSI14 / KDJ(9,3,3) / ATR14 / BOLL(20,2)
"""
import math

FACTOR_WEIGHT = {"trend": 0.28, "momentum": 0.22, "timing": 0.20, "volume": 0.15, "risk": 0.15}


def sma(x, n):
    r = [None] * len(x)
    s = 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            r[i] = s / n
    return r


def ema(x, n):
    r = [None] * len(x)
    k = 2.0 / (n + 1)
    prev = None
    for i, v in enumerate(x):
        prev = v if prev is None else v * k + prev * (1 - k)
        r[i] = prev
    return r


def macd(c):
    e12, e26 = ema(c, 12), ema(c, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = ema(dif, 9)
    hist = [2 * (a - b) for a, b in zip(dif, dea)]
    return dif, dea, hist


def rsi(c, n=14):
    r = [None] * len(c)
    if len(c) <= n:
        return r
    gain = loss = 0.0
    for i in range(1, n + 1):
        ch = c[i] - c[i - 1]
        gain += max(ch, 0.0)
        loss += max(-ch, 0.0)
    ag, al = gain / n, loss / n
    r[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(c)):
        ch = c[i] - c[i - 1]
        ag = (ag * (n - 1) + max(ch, 0.0)) / n
        al = (al * (n - 1) + max(-ch, 0.0)) / n
        r[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return r


def kdj(h, l, c, n=9):
    K, D, J = [None] * len(c), [None] * len(c), [None] * len(c)
    k = d = 50.0
    for i in range(len(c)):
        if i < n - 1:
            continue
        hh, ll = max(h[i - n + 1:i + 1]), min(l[i - n + 1:i + 1])
        rsv = 50.0 if hh == ll else (c[i] - ll) / (hh - ll) * 100
        k = 2 / 3 * k + 1 / 3 * rsv
        d = 2 / 3 * d + 1 / 3 * k
        K[i], D[i], J[i] = k, d, 3 * k - 2 * d
    return K, D, J


def atr(h, l, c, n=14):
    tr = []
    for i in range(len(c)):
        tr.append(h[i] - l[i] if i == 0 else max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])))
    r = [None] * len(c)
    a = sum(tr[:n]) / n
    r[n - 1] = a
    for i in range(n, len(c)):
        a = (a * (n - 1) + tr[i]) / n
        r[i] = a
    return r


def stdev(x, n):
    r = [None] * len(x)
    for i in range(n - 1, len(x)):
        w = x[i - n + 1:i + 1]
        m = sum(w) / n
        r[i] = math.sqrt(sum((v - m) ** 2 for v in w) / n)
    return r


def _clamp(v, a=0.0, b=100.0):
    return max(a, min(b, v))


def _r2(v, n=2):
    return None if v is None else round(v, n)


def analyze(code, name, sector, dates, o, h, l, c, v):
    """返回该标的的全部指标序列 + 最新快照 + 五因子评分 + 信号 + 交易计划"""
    n = len(c)
    if n < 70:
        raise ValueError("样本不足：至少需要 70 根日K")

    ma5, ma10, ma20, ma60 = sma(c, 5), sma(c, 10), sma(c, 20), sma(c, 60)
    dif, dea, hist = macd(c)
    r14 = rsi(c, 14)
    K, D, J = kdj(h, l, c)
    a14 = atr(h, l, c, 14)
    sd20 = stdev(c, 20)
    i = n - 1
    rets = [c[k] / c[k - 1] - 1 for k in range(1, n)]

    def ret(k):
        return (c[i] / c[i - k] - 1) * 100 if i - k >= 0 else 0.0

    hh20, ll20 = max(h[i - 19:i + 1]), min(l[i - 19:i + 1])
    hh60, ll60 = max(h[i - 59:i + 1]), min(l[i - 59:i + 1])
    bias20 = (c[i] / ma20[i] - 1) * 100
    vol5 = sum(v[i - 4:i + 1]) / 5
    vol20 = sum(v[i - 19:i + 1]) / 20
    vr = vol5 / vol20 if vol20 else 1.0
    atr_pct = a14[i] / c[i] * 100
    recent = rets[-20:]
    mean20 = sum(recent) / 20
    ann_vol = math.sqrt(sum((x - mean20) ** 2 for x in recent) / 20) * math.sqrt(244) * 100
    dd60 = (hh60 - c[i]) / hh60 * 100
    ma20_slope = (ma20[i] / ma20[i - 5] - 1) * 100
    up_vol = sum(v[k] for k in range(i - 19, i + 1) if c[k] > c[k - 1])
    dn_vol = sum(v[k] for k in range(i - 19, i + 1) if c[k] < c[k - 1]) or 1e-9
    updn = up_vol / dn_vol

    # ---------- 五因子 ----------
    trend = 26 * (c[i] > ma20[i]) + 24 * (c[i] > ma60[i]) + 20 * (ma20[i] > ma60[i]) \
        + 16 * (ma20_slope > 0) + (14 if ma5[i] > ma10[i] > ma20[i] else (7 if ma5[i] > ma20[i] else 0))
    trend = _clamp(trend)

    momentum = _clamp(50 + _clamp(ret(20) * 2.2, -32, 32)
                      + (12 if hist[i] > hist[i - 1] else -8) + (8 if dif[i] > 0 else -4))

    rsi_s = _clamp(100 - abs(r14[i] - 55) * 3.2)
    bias_s = _clamp(100 - max(0, abs(bias20) - 1.5) * 22)
    timing = _clamp(0.5 * rsi_s + 0.5 * bias_s)

    volume = _clamp(50 + 38 * _clamp(vr - 1, -0.9, 0.9) + 12 * _clamp(math.log(updn), -1, 1))

    risk = _clamp(100 - _clamp(atr_pct * 7, 0, 42) - _clamp(dd60 * 1.1, 0, 28)
                  - _clamp(ann_vol - 22, 0, 34) * 0.7)

    total = (FACTOR_WEIGHT["trend"] * trend + FACTOR_WEIGHT["momentum"] * momentum
             + FACTOR_WEIGHT["timing"] * timing + FACTOR_WEIGHT["volume"] * volume
             + FACTOR_WEIGHT["risk"] * risk)

    # ---------- 信号 ----------
    sig = []

    def cross(a, b, k):
        if i - k - 1 < 0:
            return False
        if None in (a[i - k], b[i - k], a[i - k - 1], b[i - k - 1]):
            return False
        return True

    for k in (1, 2):
        if cross(ma5, ma20, k) and ma5[i - k] > ma20[i - k] and ma5[i - k - 1] <= ma20[i - k - 1]:
            sig.append(("多", "MA5 上穿 MA20（短线金叉）"))
            break
        if cross(ma5, ma20, k) and ma5[i - k] < ma20[i - k] and ma5[i - k - 1] >= ma20[i - k - 1]:
            sig.append(("空", "MA5 下穿 MA20（短线死叉）"))
            break
    for k in (1, 2):
        if cross(dif, dea, k) and dif[i - k] > dea[i - k] and dif[i - k - 1] <= dea[i - k - 1]:
            sig.append(("多", "MACD 金叉" + ("（零轴上方）" if dif[i - k] > 0 else "（零轴下方，弱信号）")))
            break
        if cross(dif, dea, k) and dif[i - k] < dea[i - k] and dif[i - k - 1] >= dea[i - k - 1]:
            sig.append(("空", "MACD 死叉"))
            break
    if c[i] > ma60[i] and ma20[i] > ma60[i]:
        sig.append(("多", "多头排列：价格 / MA20 / MA60 依次向上"))
    if c[i] < ma60[i] and ma20[i] < ma60[i]:
        sig.append(("空", "空头排列：价格位于 MA60 下方且 MA20 下穿 MA60"))
    if c[i] >= hh20 * 0.998:
        sig.append(("多", "创 20 日新高，趋势加速"))
    if c[i] >= hh60 * 0.998:
        sig.append(("多", "创 60 日新高"))
    if c[i] <= ll20 * 1.002:
        sig.append(("空", "创 20 日新低"))
    if vr > 1.5:
        sig.append(("多", "成交量放大：5 日均量为 20 日均量的 %.2f 倍" % vr))
    elif vr < 0.7:
        sig.append(("中", "缩量整理：5 日均量仅为 20 日均量的 %.2f 倍" % vr))
    if r14[i] >= 75:
        sig.append(("空", "RSI14 = %.1f，进入超买区" % r14[i]))
    elif r14[i] <= 30:
        sig.append(("多", "RSI14 = %.1f，进入超卖区，存在反弹动能" % r14[i]))
    else:
        sig.append(("中", "RSI14 = %.1f，处于中性区间" % r14[i]))
    if J[i] > 100:
        sig.append(("空", "KDJ 的 J 值 %.1f > 100，短线过热" % J[i]))
    if K[i] < 20 and K[i] > D[i]:
        sig.append(("多", "KDJ 低位金叉"))
    if abs(bias20) <= 2:
        sig.append(("多", "价格贴近 MA20（乖离率 %+.2f%%），回踩位介入成本低" % bias20))
    elif bias20 > 8:
        sig.append(("空", "乖离率 %+.2f%%，明显偏离 MA20，追高风险大" % bias20))
    if math.log(updn) > 0.25:
        sig.append(("多", "近 20 日上涨日成交额显著大于下跌日，资金偏流入"))
    elif math.log(updn) < -0.25:
        sig.append(("空", "近 20 日下跌日成交额大于上涨日，抛压偏重"))

    # ---------- 交易计划 ----------
    stop = max(ma20[i] - 1.2 * a14[i], ll20)
    stop = min(stop, c[i] - 1.5 * a14[i])
    stop = max(min(stop, c[i] * 0.975), c[i] * 0.92)
    target = c[i] + 2 * (c[i] - stop)

    # ---------- 简易双均线回测（样本内） ----------
    cash, hold, eq, fee = 1.0, 0.0, [], 0.0003
    for k in range(20, n):
        if ma5[k] and ma20[k]:
            if ma5[k] > ma20[k] and hold == 0:
                hold, cash = cash / c[k] * (1 - fee), 0.0
            elif ma5[k] < ma20[k] and hold > 0:
                cash, hold = hold * c[k] * (1 - fee), 0.0
        eq.append(cash + hold * c[k])

    return {
        "code": code, "name": name, "sector": sector,
        "dates": dates,
        "ohlc": [[o[k], c[k], l[k], h[k]] for k in range(n)],
        "vol": [round(v[k] / 1e4, 2) for k in range(n)],
        "ma5": [_r2(x) for x in ma5], "ma10": [_r2(x) for x in ma10],
        "ma20": [_r2(x) for x in ma20], "ma60": [_r2(x) for x in ma60],
        "boll_up": [_r2(None if sd20[k] is None else ma20[k] + 2 * sd20[k]) for k in range(n)],
        "boll_dn": [_r2(None if sd20[k] is None else ma20[k] - 2 * sd20[k]) for k in range(n)],
        "dif": [_r2(x, 3) for x in dif], "dea": [_r2(x, 3) for x in dea], "hist": [_r2(x, 3) for x in hist],
        "last": {
            "date": dates[i], "close": _r2(c[i]),
            "chg": _r2((c[i] / c[i - 1] - 1) * 100), "amp": _r2((h[i] - l[i]) / c[i - 1] * 100),
            "open": _r2(o[i]), "high": _r2(h[i]), "low": _r2(l[i]),
            "ma5": _r2(ma5[i]), "ma10": _r2(ma10[i]), "ma20": _r2(ma20[i]), "ma60": _r2(ma60[i]),
            "dif": _r2(dif[i], 3), "dea": _r2(dea[i], 3), "hist": _r2(hist[i], 3),
            "rsi": _r2(r14[i], 1), "k": _r2(K[i], 1), "d": _r2(D[i], 1), "j": _r2(J[i], 1),
            "boll_up": _r2(None if sd20[i] is None else ma20[i] + 2 * sd20[i]),
            "boll_dn": _r2(None if sd20[i] is None else ma20[i] - 2 * sd20[i]),
            "atr": _r2(a14[i]), "atr_pct": _r2(atr_pct), "ann_vol": _r2(ann_vol),
            "dd60": _r2(dd60), "bias20": _r2(bias20), "vr": _r2(vr),
            "ret5": _r2(ret(5)), "ret20": _r2(ret(20)), "ret60": _r2(ret(60)),
            "hh20": _r2(hh20), "ll20": _r2(ll20), "hh60": _r2(hh60), "ll60": _r2(ll60),
            "updn_vol_ratio": _r2(updn),
        },
        "score": {
            "total": _r2(total, 1), "trend": _r2(trend, 1), "momentum": _r2(momentum, 1),
            "timing": _r2(timing, 1), "volume": _r2(volume, 1), "risk": _r2(risk, 1),
        },
        "signals": [{"dir": a, "text": b} for a, b in sig],
        "plan": {
            "candidate": total >= 55,
            "lot_cost": round(c[i] * 100, 0),
            "entry_low": round(c[i] - 0.6 * a14[i], 2),
            "entry_high": round(c[i] + 0.3 * a14[i], 2),
            "stop": round(stop, 2), "stop_pct": round((stop / c[i] - 1) * 100, 2),
            "target": round(target, 2), "target_pct": round((target / c[i] - 1) * 100, 2),
            "rr": round((target - c[i]) / (c[i] - stop), 2),
        },
        "grade": "买入" if total >= 72 else ("观察" if total >= 55 else "回避"),
        "backtest": {"strat": _r2((eq[-1] - 1) * 100 if eq else 0), "bh": _r2((c[i] / c[20] - 1) * 100), "days": n - 20},
    }

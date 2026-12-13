# -*- coding: utf-8 -*-
"""QMT 实盘环境配置向导（零依赖）

它做三件事：
  1. 体检：Python 版本、xtquant 是否可用、当前实盘相关环境变量；
  2. 探测：注册表 + 常见安装目录 + 盘符扫描，自动找券商 QMT 客户端与 userdata_mini；
  3. 生成：把路径与资金账号写入 qmt.config.json（已在 .gitignore，不会提交）。

用法：
    python tools\\setup_qmt.py                       # 交互向导（推荐）
    python tools\\setup_qmt.py --detect              # 只探测，不写文件
    python tools\\setup_qmt.py --path "C:\\国金QMT\\userdata_mini" --account 12345678

生成后双击 start_live.bat 即可启动实盘服务。
"""
import argparse
import json
import os
import re
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.path.join(BASE, "qmt.config.json")

# 目录/程序名里出现这些词，认为是量化终端
NAME_RE = re.compile(r"(qmt|迅投|ptrade|量化|国金|国盛|中泰|中信建投|华泰|招商|广发|国信|安信|银河|东方财富)", re.I)


# ---------------------------------------------------------------- 体检
def check_base():
    v = sys.version_info
    print("  [%s] Python %d.%d.%d" % ("OK" if v >= (3, 8) else "--", v[0], v[1], v[2]))
    try:
        import xtquant
        print("  [OK] xtquant %s" % getattr(xtquant, "__version__", "已安装"))
        sdk = True
    except ImportError:
        print("  [--] xtquant 未安装，请执行：python -m pip install xtquant -i https://mirrors.aliyun.com/pypi/simple/")
        sdk = False
    return v >= (3, 8), sdk


# ---------------------------------------------------------------- 探测
def _drives():
    return [d + ":\\" for d in "CDEFGH" if os.path.isdir(d + ":\\")]


def _registry_names():
    """从卸载注册表里找量化终端（DisplayName / InstallLocation）"""
    hits = []
    try:
        import winreg
    except ImportError:
        return hits
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, sub in roots:
        try:
            with winreg.OpenKey(hive, sub) as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                            def val(name):
                                try:
                                    return winreg.QueryValueEx(k, name)[0]
                                except OSError:
                                    return ""
                            disp, loc = val("DisplayName"), val("InstallLocation")
                            if disp and NAME_RE.search(disp) and loc and os.path.isdir(loc):
                                hits.append(("注册表：" + disp, loc))
                    except OSError:
                        continue
        except OSError:
            continue
    return hits


def _find_userdata(root, max_depth=3):
    """在 root 下有限深度找 userdata_mini"""
    root = root.rstrip("\\")
    base_depth = root.count("\\")
    for cur, dirs, _ in os.walk(root):
        if cur.count("\\") - base_depth >= max_depth:
            dirs[:] = []
        for d in list(dirs):
            if d.lower() == "userdata_mini":
                return os.path.join(cur, d)
    return None


def detect():
    found = []
    for drv in _drives():
        # 常见命名
        for name in ("国金QMT", "国盛QMT", "迅投QMT", "QMT", "华泰QMT", "中泰QMT",
                     "中信建投QMT", "国信QMT", "招商QMT", "广发QMT", "安信QMT",
                     "银河QMT", "Ptrade"):
            for p in (os.path.join(drv, name),
                      os.path.join(drv, "Program Files", name),
                      os.path.join(drv, "Program Files (x86)", name)):
                if os.path.isdir(p):
                    found.append(("常见目录", _find_userdata(p) or p))
        # 盘符一级目录模糊匹配（跳过系统目录）
        try:
            for name in os.listdir(drv):
                full = os.path.join(drv, name)
                if name.lower() in ("windows", "users", "program files", "program files (x86)",
                                    "programdata", "$recycle.bin", "system volume information"):
                    continue
                if os.path.isdir(full) and NAME_RE.search(name):
                    found.append(("盘符扫描", _find_userdata(full) or full))
        except OSError:
            continue
    found += [(_lbl, _find_userdata(_p) or _p) for _lbl, _p in _registry_names()]

    seen, out = set(), []
    for label, p in found:
        key = os.path.normcase(os.path.abspath(p))
        if key not in seen:
            seen.add(key)
            out.append((label, p))
    return out


def valid_path(p):
    """校验：存在、是目录，且是 userdata_mini 或包含它"""
    if not p or not os.path.isdir(p):
        return False, "目录不存在"
    if os.path.basename(p.rstrip("\\")).lower() == "userdata_mini":
        return True, "指向 userdata_mini"
    if _find_userdata(p, 2):
        return True, "包含 userdata_mini"
    return False, "该目录下没找到 userdata_mini（应指向 QMT 的 userdata_mini 目录）"


# ---------------------------------------------------------------- 写配置
def write_config(path, account, price_type):
    data = {
        "broker": "qmt",
        "live_trading": True,
        "qmt_path": path,
        "account_id": account,
        "price_type": price_type,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return data


def mask(acc):
    acc = str(acc)
    return acc if len(acc) <= 4 else acc[:2] + "*" * (len(acc) - 4) + acc[-2:]


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--detect", action="store_true", help="只探测本机 QMT，不写配置")
    ap.add_argument("--path", help="QMT 的 userdata_mini 目录")
    ap.add_argument("--account", help="券商资金账号")
    ap.add_argument("--price-type", default="fix", choices=["fix", "latest"], help="限价/最新价委托")
    a = ap.parse_args()

    print("=" * 66)
    print("  QMT 实盘环境配置向导")
    print("=" * 66)
    print("[1/4] 基础环境")
    py_ok, sdk_ok = check_base()

    print("\n[2/4] 探测本机券商 QMT 客户端")
    hits = detect()
    if hits:
        for i, (label, p) in enumerate(hits, 1):
            print("  %d) %s  %s" % (i, p, "(%s)" % label))
    else:
        print("  未检测到任何 QMT 客户端。")
        print("  说明：QMT 必须由券商提供安装包（官网下载不到通用版），")
        print("        需先联系客户经理开通「程序化交易/量化交易」权限并索取安装包。")
    if a.detect:
        return 0 if hits else 1

    print("\n[3/4] 填写配置")
    path = a.path
    if not path:
        if hits:
            default = hits[0][1]
            tip = input("  请输入 QMT 的 userdata_mini 目录 [回车用 %s]： " % default).strip().strip('"')
            path = tip or default
        else:
            path = input("  请输入 QMT 的 userdata_mini 目录（没有可直接回车跳过）： ").strip().strip('"')
    if not path:
        print("\n  已取消：没有可用的 QMT 路径。请先安装券商 QMT 客户端后再运行本向导。")
        return 1
    ok, why = valid_path(path)
    print("  路径校验：%s（%s）" % ("通过" if ok else "不通过", why))
    if not ok:
        again = input("  仍要使用该路径吗？输入 y 继续，其他键取消： ").strip().lower()
        if again != "y":
            return 1

    account = a.account
    if not account:
        account = input("  请输入券商资金账号（10 位左右，一般可在 QMT 登录界面看到）： ").strip()
    if not account:
        print("  已取消：资金账号不能为空。")
        return 1

    price_type = a.price_type

    print("\n[4/4] 写入配置")
    cfg = write_config(path, account, price_type)
    print("  已写入 %s" % CONFIG)
    print("    QMT_PATH      = %s" % cfg["qmt_path"])
    print("    QMT_ACCOUNT_ID= %s" % mask(cfg["account_id"]))
    print("    QMT_PRICE_TYPE= %s" % cfg["price_type"])
    print("    LIVE_TRADING  = 1（实盘开关已打开，仅对 start_live.bat 生效）")

    print("\n" + "-" * 66)
    print("  下一步：")
    print("    1) 确认券商 QMT mini 客户端已启动并登录（必须保持在线）")
    print("    2) 双击 start_live.bat —— 会先体检，再启动实盘服务")
    print("    3) 网页「交易通道」面板点「连接券商」")
    print("    4) 首次真实下单建议 100 股小额验单")
    if not sdk_ok:
        print("    注意：xtquant 仍未安装，实盘无法连接，先执行第 1 步体检里的 pip 命令")
    if not py_ok:
        print("    注意：Python 版本过低，请安装 3.9 以上")
    print("-" * 66)
    return 0


if __name__ == "__main__":
    sys.exit(main())

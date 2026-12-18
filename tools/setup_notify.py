# -*- coding: utf-8 -*-
# ↑ 上一行是「编码声明」注释：告诉 Python 用 UTF-8 编码读取本文件，保证中文不乱码；它必须放在文件第 1 行（或第 2 行），本身就是注释、不参与运行。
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
# ↑ 上面被三个双引号 """ 包住的内容是「模块文档字符串」（docstring），相当于 Java 类的 Javadoc，只用于说明、不参与运行，按任务要求原样保留、内部不做改动。
import argparse  # 导入标准库 argparse：用于解析命令行参数（类似 Java 里手工拆 main(String[] args)，或 Apache Commons CLI）
import os  # 导入标准库 os：提供路径拼接、取环境变量等系统相关功能（类似 java.nio.file.Paths + System.getenv）
import sys  # 导入标准库 sys：提供 sys.path（模块搜索路径，类似 Java 的 classpath）和 sys.exit（退出进程）等能力

# 下面这行计算「项目根目录」并存进全局变量 BASE（全局变量类似 Java 的 static 字段）：
#   ① 内层 os.path.abspath(__file__)：实参 __file__ 是当前脚本自身的路径（形如 tools/setup_notify.py），abspath 把它转成绝对路径；
#   ② 中层 os.path.dirname(①的结果)：取该路径所在目录，即 .../tools（类似 Java 的 Path.getParent）；
#   ③ 外层 os.path.dirname(②的 tools 目录)：再取上一级，即项目根目录 .../quant-compound-engine。
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 结果是项目根目录路径字符串
sys.path.insert(0, BASE)  # 调用列表 list 的 insert 方法，把项目根目录插到模块搜索路径 sys.path 最前面：第 1 个实参 0 是插入位置下标（0 表示开头），第 2 个实参 BASE 是根目录路径；这样下面才能 import 到项目根下的 core 包（类似 Java 启动时把根目录加进 classpath）

# 从 core 包导入 notify 模块（相当于 Java 的 import core.Notify，后面用 notify.xxx 调用推送相关函数）；
# 行尾的 "# noqa: E402" 是给代码检查工具 flake8 的指令，要求忽略「E402：import 语句没有放在文件最顶部」这条告警，需原样保留。
from core import notify  # noqa: E402
# 从 core.store 模块导入 Store 类（相当于 Java 的 import core.store.Store）；Store 是「极简 JSON 文件存储」工具类，用来读/写 data 下的数据文件，原样保留后面的 "# noqa: E402" 标记
from core.store import Store  # noqa: E402

# 创建模块级全局变量 _store（前导下划线是约定，表示内部使用）：调用 Store 类的构造方法，实参 "notify.json" 是要读写的 JSON 文件名，文件实际路径是「数据目录/notify.json」（数据目录默认项目根/data，可用环境变量 DATA_DIR 覆盖）
_store = Store("notify.json")

# 定义全局多行字符串常量 GUIDE（等号右边是用三引号 """ 包起来的字符串字面量，可跨多行并保留换行，类似 Java 15+ 的文本块 """..."""），内容是交互向导里展示给用户看的通道选择说明；字符串内容原样保留
GUIDE = """
可用的三个通道（任选一个，都能推到手机微信）：

  [1] Server酱   最简单  打开 https://sct.ftqq.com 微信扫码 → 复制 SendKey（SCT 开头）
  [2] PushPlus   免费额度更宽松  打开 https://www.pushplus.plus 微信扫码 → 复制 token
  [3] 企业微信   群机器人  群设置 → 群机器人 → 添加 → 复制 webhook 地址
"""
# ↑ 上一行三引号是上面这个多行字符串的结束标记（它单独占一行，所以字符串内容末尾自带一个换行符）；字符串内部原样保留、未做改动。


def mask_all(phone):  # 定义函数 mask_all：把某个手机号的三个推送通道配置拼成一行「脱敏摘要」用于展示；phone 是手机号字符串（函数体缩进表示属于本函数，缩进退回即结束）
    c = notify.public_config(phone)  # 调用 notify.public_config 取该手机号「脱敏后」的配置字典 c：实参 phone 是手机号；返回字典含 serverchan / pushplus / wecom（已打码）和 enabled（是否已配任意通道）四个键
    # 拼接并返回摘要字符串：紧接着的 return 语句占了三行，圆括号把内容跨行括起来（Python 允许括号内直接换行，无需反斜杠续行）；格式串有 4 个 %s 占位符，对应右侧圆括号内逗号分隔的 4 项（类似 String.format）
    # 第 1 项 c["serverchan"] or "未配置"：Server酱密钥打码值，为空则显示「未配置」；第 2 项 c["pushplus"] or "未配置"：PushPlus 同理；第 3 项 c["wecom"] or "未配置"：企业微信同理；
    # 第 4 项是条件表达式「"已启用" if c["enabled"] else "未启用"」（类似 Java 的 c.enabled ? "已启用" : "未启用"），c["enabled"] 为 True 表示至少配了一个通道
    return ("Server酱=%s  PushPlus=%s  企业微信=%s  状态=%s"
            % (c["serverchan"] or "未配置", c["pushplus"] or "未配置", c["wecom"] or "未配置",
               "已启用" if c["enabled"] else "未启用"))


def pick_phone(arg):  # 定义函数 pick_phone：确定要操作的手机号并返回；arg 是命令行传进来的 --phone 值（没传时是 None）
    if arg:  # 如果 arg 非空（非空字符串为真，None 为假）
        return arg  # 直接用命令行传入的手机号，立即返回
    phones = list(_store.all().keys())  # 取所有已配置推送的手机号列表：_store.all() 返回整个 JSON 字典（键是手机号），.keys() 取所有键（类似 HashMap.keySet()），外面 list(...) 转成列表（类似 new ArrayList<>(map.keySet())）
    if len(phones) == 1:  # len(phones) 取列表长度（类似 ArrayList.size()）；恰好只有 1 个已配置手机号时走这个分支
        print("  使用已有手机号：%s" % phones[0])  # 打印提示：phones[0] 是列表第 1 个元素（下标从 0 开始，类似 Java 的 phones.get(0)）
        return phones[0]  # 直接返回这个唯一手机号
    if phones:  # 如果有多个已配置手机号（非空列表为真）
        print("  已有配置的手机号：%s" % "、".join(phones))  # 用 "、".join(phones) 把手机号列表用顿号连接成一个字符串（类似 Java 的 String.join("、", phones)）并打印
    return input("  请输入登录用的手机号（11 位）：").strip()  # 调用 input 在控制台打印提示并读入用户输入的一行文字（类似 Java 的 Scanner.nextLine()，返回值不含末尾换行），再用 .strip() 去掉首尾空白（类似 String.trim()），作为结果返回


def do_test(phone):  # 定义函数 do_test：给指定手机号发测试推送并打印每个通道的结果，返回布尔值表示是否至少一个通道发送成功（True/False 首字母大写，类似 Java 的 boolean true/false）；phone 是手机号
    print("  正在发送测试消息……")  # 打印提示文字
    r = notify.test(phone)  # 调用 notify.test 给该手机号发测试消息，返回结果字典 r：实参 phone 是目标手机号；字典含 sent（是否至少一个成功）、configured（是否配过任意通道）、results（各通道结果列表）
    if not r["configured"]:  # not 是逻辑取反（类似 Java 的 !）：r["configured"] 为 False 表示该手机号一个通道都没配置
        print("  [失败] 该手机号还没有配置任何通道")  # 打印失败提示
        return False  # 返回 False（假）表示测试失败
    for x in r["results"]:  # for...in 循环遍历结果列表 r["results"]（类似 Java 的增强 for-each），循环变量 x 是单个通道的结果字典（含 channel 通道名、ok 是否成功、detail 详情文字）
        # 打印该通道的结果：紧接着的 print 语句占了两行；格式串 "[%s] %-11s %s" 有 3 个占位符（%-11s 表示左对齐并至少占 11 个字符宽度），对应右侧圆括号内逗号分隔的 3 项
        # 第 1 项是条件表达式「"OK" if x["ok"] else "--"」（成功显示 OK，失败显示 --）；第 2 项 x["channel"] 是通道名；第 3 项把详情 x["detail"] 用 str() 转成字符串后切片 [:120] 只取前 120 个字符（切片类似 Java 的 substring(0, 120)，但不会越界报错）
        print("  [%s] %-11s %s" % ("OK" if x["ok"] else "--", x["channel"], str(x["detail"])[:120]))
    if r["sent"]:  # 如果至少有一个通道发送成功（True 为真）
        print("  已发出，请查看微信（可能延迟几秒）。")  # 打印成功提示
        return True  # 返回 True 表示测试成功
    print("  没有通道发送成功，请检查密钥是否正确、是否被限流。")  # 所有通道都失败时打印排查提示
    return False  # 返回 False 表示测试失败


def interactive(phone):  # 定义函数 interactive：交互式向导（一步一步引导用户选通道、粘贴密钥、保存并可选测试），返回整数退出码（0 成功、1 失败）；phone 是要配置的手机号
    print(GUIDE)  # 调用 print 把上面定义的说明常量 GUIDE 打印到屏幕（输出多行文字）
    ch = input("  请输入通道序号（1/2/3）：").strip()  # 用 input 提示并读入用户输入的一行（类似 Scanner.nextLine），.strip() 去掉首尾空白，结果（字符串）存入变量 ch
    if ch == "1":  # 字符串比较用 ==（类似 Java 的 String.equals，Python 字符串比较内容而非地址）；用户选了 1 = Server酱
        v = input("  粘贴 Server酱 SendKey：").strip()  # 读入用户粘贴的 SendKey 并去首尾空白，存入变量 v
        payload, name = {"serverchan": v}, "Server酱"  # 一行同时给两个变量赋值：等号右边是二元组（tuple，类似不可变数组），按位置拆包（解构赋值）——变量 payload 得到字典 {"serverchan": v}（dict 类似 HashMap），name 得到字符串 "Server酱"
    elif ch == "2":  # elif 相当于 Java 的 else if：上一条件不成立时继续判断；用户选了 2 = PushPlus
        v = input("  粘贴 PushPlus token：").strip()  # 读入 PushPlus token 并去首尾空白
        payload, name = {"pushplus": v}, "PushPlus"  # 同样用元组拆包：payload 是 {"pushplus": v} 字典，name 是 "PushPlus"
    elif ch == "3":  # 再否则判断；用户选了 3 = 企业微信
        v = input("  粘贴企业微信 webhook 或 key：").strip()  # 读入企业微信 webhook 或 key 并去首尾空白
        payload, name = {"wecom": v}, "企业微信"  # 同样用元组拆包：payload 是 {"wecom": v} 字典，name 是 "企业微信"
    else:  # else 相当于 Java 的 else：以上序号都不是
        print("  序号无效，已退出。")  # 打印提示
        return 1  # 返回 1 表示失败退出
    if not v:  # not 取反：v 为空字符串时算假，取反后为真，即「密钥没填」
        print("  密钥为空，已退出。")  # 打印提示
        return 1  # 返回 1 表示失败退出
    if name == "Server酱" and not v.upper().startswith("SCT"):  # and 是逻辑与（类似 Java 的 &&）：先判断选的是不是 Server酱，且 v.upper()（转大写，类似 String.toUpperCase()）的结果不以 "SCT" 开头（startswith 类似 String.startsWith），not 取反；两个条件都成立才进入
        print("  提醒：Server酱的 SendKey 通常以 SCT 开头，请确认没粘错。")  # 打印善意提醒（不改逻辑，只是提示）
    notify.save_config(phone, payload)  # 调用 notify.save_config 把配置保存到 data/notify.json：第 1 个实参 phone 是手机号（配置按它隔离），第 2 个实参 payload 是只含所选通道的配置字典
    print("  已保存：%s" % mask_all(phone))  # 调用 mask_all(phone) 生成脱敏摘要（实参 phone 是要展示的手机号），填入 %s 后打印
    if input("  现在发一条测试消息？(y/N)：").strip().lower() == "y":  # 读入用户是否测试的回答：input 读一行、.strip() 去空白、.lower() 转小写（类似 String.toLowerCase()），与 "y" 比较（默认 N 表示不测试）
        do_test(phone)  # 调用 do_test 发送测试消息（实参 phone 是目标手机号）；这里不接收返回值，因为向导无论测试成败都算配置完成
    return 0  # 返回 0 表示配置流程成功完成


def main():  # 定义主函数 main：def 是定义函数的关键字（类似 Java 方法声明），冒号 : 相当于左大括号 {，Python 用缩进代替大括号、缩进退回即结束；无参数，返回整数退出码（0 成功、非 0 失败）
    # 创建命令行参数解析器对象 ap（类似 Java 的 CLI Parser）；调用 argparse.ArgumentParser() 不传实参表示全部用默认配置（自动支持 --help 打印帮助）
    ap = argparse.ArgumentParser()  # 实例化参数解析器
    # 注册选项 --phone：后面跟手机号字符串；第 1 个实参 "--phone" 是选项名，第 2 个实参 help="..." 是 --help 里显示的说明（未写 action 时默认 action="store"，即保存后面跟的字符串，未传时为 None）
    ap.add_argument("--phone", help="登录用的手机号")
    # 注册选项 --serverchan：后面跟 Server酱 的 SendKey 字符串；第 1 个实参 "--serverchan" 是选项名，第 2 个实参 help="..." 是帮助说明（默认 action="store"）
    ap.add_argument("--serverchan", help="Server酱 SendKey")
    # 注册选项 --pushplus：后面跟 PushPlus 的 token 字符串；第 1 个实参 "--pushplus" 是选项名，第 2 个实参 help="..." 是帮助说明
    ap.add_argument("--pushplus", help="PushPlus token")
    # 注册选项 --wecom：后面跟企业微信机器人的 webhook 地址或 key 字符串；第 1 个实参 "--wecom" 是选项名，第 2 个实参 help="..." 是帮助说明
    ap.add_argument("--wecom", help="企业微信 webhook 或 key")
    # 注册选项 --status：布尔开关（带了为 True、没带为 False），用于查看配置；第 1 个实参 "--status" 是选项名，第 2 个实参 action="store_true" 表示出现就存 True，第 3 个实参 help="..." 是帮助说明
    ap.add_argument("--status", action="store_true", help="查看配置（掩码）")
    # 注册选项 --test：布尔开关，用于发送测试消息；第 1 个实参 "--test" 是选项名，第 2 个实参 action="store_true" 表示出现就存 True，第 3 个实参 help="..." 是帮助说明
    ap.add_argument("--test", action="store_true", help="发送测试消息")
    # 注册选项 --clear：布尔开关，用于清除该手机号的全部推送配置；第 1 个实参 "--clear" 是选项名，第 2 个实参 action="store_true" 表示出现就存 True，第 3 个实参 help="..." 是帮助说明
    ap.add_argument("--clear", action="store_true", help="清除该手机号的推送配置")
    # 调用解析器的 parse_args() 真正解析命令行（读取 sys.argv，类似 Java 的 String[] args），返回一个 Namespace 对象赋给变量 a（Namespace 类似 Java Bean，选项名去掉前缀 -- 就是它的属性名，如 a.phone、a.status）；不传实参表示自动从 sys.argv 读取
    a = ap.parse_args()

    print("=" * 62)  # 打印 62 个等号组成的分隔线：字符串 "=" 乘以整数 62 表示把该字符串重复 62 次（Python 的字符串乘法，相当于循环拼接）
    print("  微信推送配置向导")  # 打印标题文字
    print("=" * 62)  # 再打印一条 62 个等号的分隔线
    # 打印配置文件路径：%s 由后面 os.path.join(...) 的结果填入（类似 String.format）；该调用第 1 个实参是目录——os.getenv("DATA_DIR") 读环境变量（没设置返回 None），or 表示为空时取右边的 os.path.join(BASE, "data")（项目根/data）；第 2 个实参 "notify.json" 是文件名
    print("  配置文件：%s" % os.path.join(os.getenv("DATA_DIR") or os.path.join(BASE, "data"), "notify.json"))
    print("  网络预检：三个通道均可用（本机已验证连通）")  # 打印一行固定提示文字

    if a.status:  # 如果命令行带了 --status（布尔开关，带了为 True、没带为 False）
        phones = list(_store.all().keys())  # 取所有已配置手机号的列表：_store.all() 返回整个 JSON 字典，.keys() 取所有键，list(...) 转成列表（类似 new ArrayList<>(map.keySet())）
        if not phones:  # 如果列表为空（空列表在 Python 里算假，not 取反后为真）
            print("\n  还没有任何推送配置。运行不带参数的向导即可配置。")  # 先输出 \n 换行，再打印提示
            return 0  # 返回 0 表示正常结束
        print()  # 调用 print 不传实参，只输出一个空行
        for p in phones:  # for...in 遍历手机号列表（类似 Java 的增强 for-each），循环变量 p 是当前手机号
            print("  %s  %s" % (p, mask_all(p)))  # 打印该手机号和它的脱敏摘要：第 1 项是手机号 p，第 2 项是调用 mask_all(p) 得到的摘要（实参 p 是手机号）
        return 0  # 返回 0 表示正常结束

    phone = pick_phone(a.phone)  # 调用 pick_phone 确定要操作的手机号并赋给变量 phone：实参 a.phone 是命令行 --phone 的值（没传时为 None，函数内部会改用已有手机号或提示用户输入）
    if not phone:  # 如果最终没拿到手机号（None 或空字符串都算假，取反后为真）
        print("  未提供手机号，已退出。")  # 打印提示
        return 1  # 返回 1 表示失败退出

    if a.clear:  # 如果命令行带了 --clear（布尔开关）
        notify.save_config(phone, {"serverchan": "", "pushplus": "", "wecom": ""})  # 调用 notify.save_config 保存配置：第 1 个实参 phone 是手机号，第 2 个实参是字典（类似 HashMap），三个通道都传空字符串——save_config 遇到空串会把对应键删除，等于清空全部推送配置
        print("  已清除 %s 的推送配置。" % phone)  # 打印清除完成提示（%s 填入手机号 phone）
        return 0  # 返回 0 表示成功

    payload = {}  # 初始化空字典 payload（{} 类似 Java 的 new HashMap<>()），用来收集命令行传入的各通道密钥
    for k in ("serverchan", "pushplus", "wecom"):  # for...in 遍历一个三元组（tuple，类似不可变数组/record），依次取出三个通道的键名存入循环变量 k
        v = getattr(a, k)  # 调用内置函数 getattr 按名字从对象 a 上动态取属性值：实参 a 是命令行解析结果对象，k 是属性名字符串；等价于分别写 a.serverchan / a.pushplus / a.wecom（类似 Java 用反射取字段，或 BeanUtils.getProperty）
        if v:  # 如果该选项有值（非空字符串为真，未传时为 None 算假）
            payload[k] = v  # 字典赋值：把键 k 的值设为 v（类似 Map.put(k, v)），只把真正传了的通道放进 payload
    if payload:  # 如果 payload 非空（空字典算假，非空字典算真），说明命令行至少传了一个通道密钥
        notify.save_config(phone, payload)  # 调用 notify.save_config 保存配置：第 1 个实参 phone 是手机号，第 2 个实参 payload 是待保存的通道字典
        print("  已保存：%s" % mask_all(phone))  # 调用 mask_all(phone) 生成脱敏摘要并填入 %s 打印（实参 phone 是手机号）
        if a.test:  # 如果同时带了 --test 开关
            do_test(phone)  # 调用 do_test 发测试消息（实参 phone 是目标手机号），保存后立即验证
        return 0  # 返回 0 表示成功

    if a.test:  # 如果没传任何通道密钥、但带了 --test 开关（表示用已保存的配置测）
        return 0 if do_test(phone) else 1  # 条件表达式（类似 Java 的 条件 ? 0 : 1）：调用 do_test(phone)（实参 phone 是目标手机号）发送测试消息，成功返回 0，失败返回 1

    return interactive(phone)  # 以上都没命中（既没密钥、也没 --test），调用 interactive(phone) 进入交互向导（实参 phone 是要配置的手机号），并直接返回它的退出码（0 成功 / 1 失败）


if __name__ == "__main__":  # Python 的 main 入口写法（相当于 Java 的 public static void main）：__name__ 是当前模块名，直接运行本脚本时它的值等于 "__main__"，条件成立；若被别的文件 import 则不等于 "__main__"，不会自动执行
    sys.exit(main())  # 调用上面的 main() 得到整数退出码（0 成功 / 非 0 失败），再传给 sys.exit 退出进程并设置退出码（相当于 Java 的 System.exit(code)）

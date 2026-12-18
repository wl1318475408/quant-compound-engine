# -*- coding: utf-8 -*-
# ↑ 上一行是「编码声明」注释：告诉 Python 用 UTF-8 编码读取本文件，保证中文不乱码；它必须放在文件第 1 行（或第 2 行），本身就是注释、不参与运行。
"""访问白名单管理（命令行，服务器上免登录直接用）

    python3 tools/manage_access.py --list
    python3 tools/manage_access.py --add 13800000000 --note 张三
    python3 tools/manage_access.py --remove 13800000000
    python3 tools/manage_access.py --init 13821142562      # 首次初始化（写入所有者）

数据文件：data/access.json（可用 DATA_DIR 指定其他目录）
"""
# ↑ 上面被三个双引号 """ 包住的内容是「模块文档字符串」（docstring），相当于 Java 类的 Javadoc，只用于说明、不参与运行，按任务要求原样保留、内部不做改动。
import argparse  # 导入标准库 argparse：用于解析命令行参数（类似 Java 里手工拆 main(String[] args)，或 Apache Commons CLI）
import os  # 导入标准库 os：提供路径拼接、取环境变量等系统相关功能（类似 java.nio.file.Paths + System.getenv）
import sys  # 导入标准库 sys：提供 sys.path（模块搜索路径，类似 Java 的 classpath）和 sys.exit（退出进程）等能力

# 下面这行计算「项目根目录」并存进全局变量 BASE（全局变量类似 Java 的 static 字段）：
#   ① 内层 os.path.abspath(__file__)：实参 __file__ 是当前脚本自身的路径（形如 tools/manage_access.py），abspath 把它转成绝对路径；
#   ② 中层 os.path.dirname(①的结果)：取该路径所在目录，即 .../tools（类似 Java 的 Path.getParent）；
#   ③ 外层 os.path.dirname(②的 tools 目录)：再取上一级，即项目根目录 .../quant-compound-engine。
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 结果是项目根目录路径字符串
sys.path.insert(0, BASE)  # 调用列表 list 的 insert 方法，把项目根目录插到模块搜索路径 sys.path 最前面：第 1 个实参 0 是插入位置下标（0 表示开头），第 2 个实参 BASE 是根目录路径；这样下面才能 import 到项目根下的 core 包（类似 Java 启动时把根目录加进 classpath）

# 从 core 包导入 access 模块（相当于 Java 的 import core.Access，后续用 access.xxx 调用它里面的函数）；
# 行尾的 "# noqa: E402" 是给代码检查工具 flake8 的指令，要求忽略「E402：import 语句没有放在文件最顶部」这条告警，需原样保留。
from core import access  # noqa: E402


def main():  # 定义主函数 main：def 是定义函数的关键字（类似 Java 的方法声明），冒号 : 相当于 Java 的左大括号 {，Python 用缩进代替大括号、缩进退回即函数结束；这里无参数，返回值约定为整数退出码（0 成功、非 0 失败）
    # 创建命令行参数解析器对象 ap（类似 Java 的 CLI Parser）；调用 argparse.ArgumentParser() 不传实参表示全部用默认配置（自动支持 --help 打印帮助）
    ap = argparse.ArgumentParser()  # 实例化参数解析器
    # 给解析器注册选项 --list：带 --list 时值为 True、不带时为 False（布尔开关，后面不需要跟值）；第 1 个实参 "--list" 是选项名，第 2 个实参 action="store_true" 表示「出现就存为 True」，第 3 个实参 help="..." 是 --help 中显示的说明；注意后续代码并未读取 a.list，因为不带任何管理选项时默认就是执行「列出白名单」
    ap.add_argument("--list", action="store_true", help="列出白名单（含专属验证码）")
    # 注册选项 --add：未写 action 时默认 action="store"，即「保存一个字符串值」，所以命令行后面必须跟手机号，例如 --add 13800000000；第 1 个实参 "--add" 是选项名，第 2 个实参 help="..." 是帮助说明
    ap.add_argument("--add", help="加入白名单（自动生成专属验证码）")
    # 注册选项 --remove：后面跟要移出白名单的手机号；第 1 个实参 "--remove" 是选项名，第 2 个实参 help="..." 是帮助说明
    ap.add_argument("--remove", help="移出白名单")
    # 注册选项 --reset：后面跟手机号，表示给该手机号换一个新验证码；第 1 个实参 "--reset" 是选项名，第 2 个实参 help="..." 是帮助说明
    ap.add_argument("--reset", help="给指定手机号换一个新验证码")
    # 注册选项 --ensure：布尔开关（带了为 True，没带为 False）；第 1 个实参 "--ensure" 是选项名，第 2 个实参 action="store_true" 表示存布尔真值，第 3 个实参 help="..." 是帮助说明
    ap.add_argument("--ensure", action="store_true", help="给还没有验证码的老成员补发")
    # 注册选项 --init：后面跟手机号，首次初始化时把该手机号设为白名单所有者；第 1 个实参 "--init" 是选项名，第 2 个实参 help="..." 是帮助说明
    ap.add_argument("--init", help="首次初始化，把该手机号设为所有者")
    # 注册选项 --note：可选的备注文字（配合 --add 使用）；第 1 个实参 "--note" 是选项名，第 2 个实参 default="" 指定「命令行没写 --note 时的默认值为空字符串」（None 即 null，这里给空串可少判一次空），第 3 个实参 help="..." 是帮助说明
    ap.add_argument("--note", default="", help="备注（配合 --add）")
    # 调用解析器的 parse_args() 真正解析命令行（读取 sys.argv，类似 Java 的 String[] args），返回一个 Namespace 对象赋给变量 a（Namespace 类似 Java Bean，选项名去掉前缀 -- 就是它的属性名，如 a.init、a.add）；不传实参表示自动从 sys.argv 读取
    a = ap.parse_args()

    # 打印数据文件路径：紧接着的 print 语句占了两行，外层圆括号把内容跨行括起来（Python 允许在括号内直接换行，不需要反斜杠续行）；%s 是占位符，后面 % 跟格式化参数（类似 Java 的 String.format("...%s", 值)）
    # 圆括号内 os.path.join 的第 1 个实参是目录：os.getenv("DATA_DIR") 读取环境变量 DATA_DIR（没设置返回 None，类似 System.getenv），or 表示「左边为 None/空串就取右边」，即优先用环境变量指定的目录，否则用 os.path.join(BASE, "data") 拼出的「项目根/data」；第 2 个实参 "access.json" 是文件名
    print("数据文件：%s"
          % os.path.join(os.getenv("DATA_DIR") or os.path.join(BASE, "data"), "access.json"))

    if a.init:  # 如果命令行带了 --init：a.init 是手机号字符串，非空字符串在 Python 里算「真」，没带时是 None 算「假」
        r = access.init(a.init, a.note or "所有者")  # 调用 access 模块的 init 函数初始化白名单，返回字典 r（dict 类似 HashMap<String,Object>）：第 1 个实参 a.init 是要设为所有者的手机号，第 2 个实参是备注，a.note or "所有者" 表示没写 --note 时用默认文字「所有者」
        print("初始化完成，当前共 %d 个手机号" % r.get("count", 0))  # 从返回字典 r 取值并打印：r.get("count", 0) 类似 Map.getOrDefault，取键 "count" 的值（白名单人数），取不到时用默认值 0；%d 是整数占位符
        if r.get("code"):  # 如果返回字典里有非空的 "code"（首次初始化会生成所有者验证码；若白名单原本就存在则没有该键，get 返回 None 即假）
            print("所有者验证码：%s" % r["code"])  # 用字典下标 r["code"] 取出验证码并打印（类似 Map.get，但键不存在会抛异常；这里前面已确认存在）
        return 0  # 返回整数 0 表示成功，最终会成为程序退出码（类似 Java 的 System.exit(0)）

    if a.add:  # 如果命令行带了 --add（a.add 是手机号字符串，非空为真）
        try:  # try 开始：下面代码若抛异常会跳到对应的 except 分支（类似 Java 的 try）
            r = access.add(a.add, a.note)  # 调用 access.add 把手机号加入白名单，返回结果字典 r：第 1 个实参 a.add 是要加入的手机号，第 2 个实参 a.note 是备注（没写 --note 时为空串）
        except ValueError as e:  # except 相当于 Java 的 catch：捕获 ValueError（手机号格式不合法时 access.add 会抛出），并绑定到变量 e
            print("失败：%s" % e)  # 打印失败原因（%s 会把异常对象转成文字）
            return 1  # 返回非 0 退出码 1 表示失败
        # 打印加入结果：紧接着的 print 语句占了两行，圆括号内跨行；格式化字符串里有 3 个占位符 %s、%d、%s，对应右侧圆括号中逗号分隔的 3 项（类似传给 String.format 的一组参数）
        # 第 1 项是条件表达式「"已存在" if r["existed"] else "已加入"」（类似 Java 的 r.existed ? "已存在" : "已加入"）：r["existed"] 为 True 说明该手机号原本就在白名单里；第 2 项 r["count"] 是当前总人数；第 3 项 r.get("code") or "（见列表）" 表示有验证码就显示验证码，没有则显示提示文字
        print("%s，当前共 %d 个手机号，验证码：%s"
              % ("已存在" if r["existed"] else "已加入", r["count"], r.get("code") or "（见列表）"))
        return 0  # 返回 0 表示成功

    if a.reset:  # 如果命令行带了 --reset（a.reset 是手机号字符串）
        try:  # try 开始
            r = access.reset_code(a.reset)  # 调用 access.reset_code 给该手机号重新生成验证码，返回结果字典 r：实参 a.reset 是要重置验证码的手机号
        except ValueError as e:  # 捕获 ValueError（白名单未初始化、手机号不在白名单时抛出）
            print("失败：%s" % e)  # 打印失败原因
            return 1  # 返回 1 表示失败
        print("新验证码：%s" % r["code"])  # 从结果字典取键 "code" 并打印新生成的验证码
        return 0  # 返回 0 表示成功

    if a.remove:  # 如果命令行带了 --remove（a.remove 是手机号字符串）
        try:  # try 开始
            r = access.remove(a.remove)  # 调用 access.remove 把手机号移出白名单，返回结果字典 r：实参 a.remove 是要移除的手机号
        except ValueError as e:  # 捕获 ValueError（未初始化、手机号不存在、只剩最后一人不能删时抛出）
            print("失败：%s" % e)  # 打印失败原因
            return 1  # 返回 1 表示失败
        print("已移除，当前共 %d 个手机号" % r["count"])  # 打印移除后剩余人数：r["count"] 是结果字典里的数量
        return 0  # 返回 0 表示成功

    if a.ensure:  # 如果命令行带了 --ensure（布尔开关，带了为 True、没带为 False）
        r = access.ensure_codes()  # 调用 access.ensure_codes 给所有还没有专属验证码的老成员补发验证码，返回结果字典 r（含 created 新补发数量、count 总人数等键）
        print("已补发 %d 个验证码，当前共 %d 个手机号" % (r.get("created", 0), r.get("count", 0)))  # 格式化打印：r.get("created", 0) 取补发数量（取不到默认 0），r.get("count", 0) 取总人数（取不到默认 0）；% 右侧是一个二元组（tuple，类似不可变数组），按顺序填入两个 %d
        return 0  # 返回 0 表示成功

    lst = access.public_list()  # 前面所有管理分支都没命中，默认走「列出白名单」：调用 access.public_list 取白名单列表赋给变量 lst（list 列表类似 Java 的 ArrayList；每个元素是一个字典，含 phone 手机号、mask 打码手机号、note 备注、at 加入时间、code 验证码）
    info = access.info()  # 调用 access.info 取白名单总体信息字典 info（含 managed 是否已初始化、count 数量、updated_at 最后更新时间）
    if not info["managed"]:  # not 是逻辑取反（类似 Java 的 !）：info["managed"] 为 False 表示白名单文件尚未初始化（此时系统回退用环境变量 ALLOWED_PHONES）
        print("白名单尚未初始化（正在使用环境变量 ALLOWED_PHONES 回退）")  # 打印提示信息
    print("共 %d 个：\n" % len(lst))  # 打印总人数：len(lst) 取列表长度（类似 ArrayList.size()），\n 是换行符（同 Java 的 \n）
    for x in lst:  # for...in 循环遍历列表 lst 的每个元素（类似 Java 的增强 for-each：for (Map<String,Object> x : lst)），循环变量 x 是当前这条成员字典
        # 打印一行成员信息：紧接着的 print 语句占了两行，字符串里 4 个占位符 %s、%-6s、%-8s、%s 依次对应右侧圆括号内的 4 项（%-6s / %-8s 表示左对齐且至少占 6 / 8 个字符宽度，用于列对齐）
        # 第 1 项 x["mask"] 是打码后的手机号；第 2 项 x.get("code") or "—" 是有验证码就显示、没有则显示破折号；第 3 项 x["note"] or "—" 是备注（空则显示破折号）；第 4 项 x["at"] or "" 是加入时间（空则显示空串）
        print("  %s  验证码 %-6s  %-8s %s"
              % (x["mask"], x.get("code") or "—", x["note"] or "—", x["at"] or ""))
    if info.get("updated_at"):  # 如果信息字典里有非空的最后更新时间（get 取不到时返回 None，算假）
        print("\n最后更新：%s" % info["updated_at"])  # 先用 \n 打印一个空行，再打印最后更新时间
    return 0  # 返回 0 表示成功


if __name__ == "__main__":  # Python 的 main 入口写法（相当于 Java 的 public static void main）：__name__ 是当前模块名，直接运行本脚本时它的值等于 "__main__"，条件成立；若被别的文件 import 则不等于 "__main__"，不会自动执行
    sys.exit(main())  # 调用上面的 main() 得到整数退出码（0 成功 / 1 失败），再传给 sys.exit 退出进程并设置退出码（相当于 Java 的 System.exit(code)）

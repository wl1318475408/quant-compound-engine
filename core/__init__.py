# -*- coding: utf-8 -*-
"""复利引擎核心包"""
# ↑ 上面三引号包起来的是「模块文档字符串」（docstring），相当于 Java 的 Javadoc，只用于说明、不参与运行，保留原样。
# ↑ 第一行 "# -*- coding: utf-8 -*-" 是编码声明，告诉 Python 用 UTF-8 读取本文件，保证中文不乱码，必须放第一行。
# 本文件是 Python 包（package）的标识文件：core 目录下只要有 __init__.py，Python 就把 core 当成一个包，
# 其他文件才能用 from core.store import Store、from .access import ... 这类写法导入其中的模块（类似 Java 的包声明 package core，但 Java 不需要专门的标识文件）。
# 文件内只有编码声明和包说明，没有任何可执行代码。

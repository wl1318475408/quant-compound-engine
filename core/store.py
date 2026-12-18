# -*- coding: utf-8 -*-
"""极简 JSON 文件存储（零依赖，进程内加锁 + 原子写）"""
# ↑ 第一行是编码声明（UTF-8）；第二行三引号是模块文档字符串（docstring，类似 Java 的 Javadoc），保留原样。
import json  # 导入标准库 json：读/写 JSON 文件（类似 Java 的 Jackson / Gson）
import os  # 导入标准库 os：处理文件路径、目录、环境变量、原子替换文件等操作系统能力
import tempfile  # 导入标准库 tempfile：创建临时文件，写完后替换目标文件，避免写到一半文件损坏
import threading  # 导入标准库 threading：提供线程锁

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 计算项目根目录：__file__ 是当前文件自身的路径，os.path.abspath 转绝对路径，连续两次 os.path.dirname 取上一级（core/store.py → core → 项目根），类似 Java 的 Path.getParent()；结果存为模块级常量 BASE
# 默认把运行数据放在项目下的 data/；可用 DATA_DIR 环境变量覆盖（便于把数据盘/备份目录分开）
DATA_DIR = os.getenv("DATA_DIR") or os.path.join(BASE, "data")  # 计算数据目录：os.getenv("DATA_DIR") 读环境变量（类似 System.getenv，没设置返回 None），or 表示为空就取右边；os.path.join(BASE, "data") 拼接「项目根/data」路径
_lock = threading.RLock()  # 模块级全局可重入锁：RLock 类似 Java 的 ReentrantLock（同一线程可重复加锁，不会自锁死），用来保护所有 Store 实例对文件的读写


class Store:  # class 定义类（类似 Java 的 class），Python 类默认继承自 object；缩进内的内容属于这个类
    def __init__(self, name):  # 构造/初始化方法：__init__ 等价于 Java 的构造器，创建对象时自动执行；self 相当于 Java 的 this（指向当前实例）；name 是数据文件名（如 "notify.json"）
        os.makedirs(DATA_DIR, exist_ok=True)  # 确保数据目录存在：os.makedirs 递归创建目录，exist_ok=True 表示目录已存在也不报错（类似 Java 的 Files.createDirectories）
        self.path = os.path.join(DATA_DIR, name)  # 把数据目录和文件名拼成完整路径，存到实例属性 self.path（类似 Java 的 this.path = ...）
        if not os.path.exists(self.path):  # 如果目标文件还不存在
            self._write({})  # 调用本类的 _write 方法写入空字典 {}（空 JSON 对象 "{}"），用来初始化文件

    def _read(self):  # 方法：读取整个 JSON 文件并返回 Python 对象（通常是 dict 字典，类似 HashMap<String, Object>）
        try:  # try 开始（同 Java 的 try）
            with open(self.path, encoding="utf-8") as f:  # 以 UTF-8 编码打开文件；with ... as f 类似 Java 的 try-with-resources，块结束自动关闭文件；f 是文件对象
                return json.load(f)  # 调用 json.load 从文件流解析 JSON 并返回（类似 Jackson 的 readValue）
        except (ValueError, OSError):  # except 相当于 catch：捕获 ValueError（JSON 格式错误）和 OSError（文件读不到/读写异常）两类异常，圆括号里用逗号列出多个类型
            return {}  # 出任何错都兜底返回空字典，保证调用方总能拿到 dict（类似返回 new HashMap<>()）

    def _write(self, obj):  # 方法：把 Python 对象 obj 写成 JSON 文件；采用「先写临时文件再原子替换」防止文件写坏
        fd, tmp = tempfile.mkstemp(dir=DATA_DIR)  # 调用 tempfile.mkstemp 在数据目录创建一个唯一临时文件，返回一个二元组 (文件描述符 fd, 临时文件路径 tmp)；左边多个变量用逗号「解包」接收，类似 Java 接住成对返回值
        os.close(fd)  # 关闭系统级文件描述符 fd（下面用普通的 open 按路径重新打开文件，所以要把它关掉，避免句柄泄漏）
        with open(tmp, "w", encoding="utf-8") as f:  # 以写模式 "w"、UTF-8 编码打开临时文件 tmp；with 结束自动关闭文件；f 是文件对象
            json.dump(obj, f, ensure_ascii=False, indent=1)  # 调用 json.dump 把 obj 序列化成 JSON 写入文件 f：ensure_ascii=False 让中文原样保存不转义，indent=1 用 1 个空格缩进便于人阅读
        os.replace(tmp, self.path)  # 调用 os.replace 用临时文件原子替换正式文件（同一磁盘上是原子操作，其他进程不会读到写一半的文件）

    def get(self, key, default=None):  # 方法：读取某个键 key 的值；default 是键不存在时的默认值（None 即 null）
        with _lock:  # with 加锁：进入代码块加锁，离开自动释放（类似 Java 的 synchronized 块）
            return self._read().get(key, default)  # 先调用 _read 读出整个字典，再用字典的 get(key, default) 取值（类似 Map.getOrDefault）

    def set(self, key, value):  # 方法：设置某个键 key 的值为 value（任意可序列化为 JSON 的对象，如字典/列表/字符串/数字）
        with _lock:  # 加锁
            obj = self._read()  # 调用 _read 先读出当前完整的 JSON 字典
            obj[key] = value  # 字典赋值：写入/覆盖键 key（类似 Map.put(key, value)）
            self._write(obj)  # 调用 _write 把修改后的整体写回文件

    def delete(self, key):  # 方法：删除某个键 key
        with _lock:  # 加锁
            obj = self._read()  # 读出当前完整字典
            obj.pop(key, None)  # 调用字典 pop 删除键 key；第二个实参 None 是默认值，表示键不存在也不报错（类似 Map.remove）
            self._write(obj)  # 写回文件

    def all(self):  # 方法：返回文件中的全部数据（整个字典）
        with _lock:  # 加锁
            return self._read()  # 在锁内读取并返回整个字典

    def update(self, key, fn, default=None):  # 方法：对某个键做「读-改-写」原子更新；key 是键名，fn 是接收旧值返回新值的函数（类似 Java 的 Function/UnaryOperator，也可传 lambda），default 是键不存在时传给 fn 的初始值
        """读-改-写原子更新"""  # docstring：方法说明，保留原样
        with _lock:  # 整个过程都在同一把锁内，保证「读-改-写」不会被其他线程插队（原子性）
            obj = self._read()  # 读出当前完整字典
            obj[key] = fn(obj.get(key, default))  # 取出旧值（没有则用 default），调用函数 fn 计算出新值，再写回键 key（相当于 obj.put(key, fn.apply(oldValue))）
            self._write(obj)  # 把修改后的字典写回文件
            return obj[key]  # 返回更新后的新值（在 with 块内返回前会先自动释放锁）

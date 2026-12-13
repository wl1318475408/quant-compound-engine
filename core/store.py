# -*- coding: utf-8 -*-
"""极简 JSON 文件存储（零依赖，进程内加锁 + 原子写）"""
import json
import os
import tempfile
import threading

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 默认把运行数据放在项目下的 data/；可用 DATA_DIR 环境变量覆盖（便于把数据盘/备份目录分开）
DATA_DIR = os.getenv("DATA_DIR") or os.path.join(BASE, "data")
_lock = threading.RLock()


class Store:
    def __init__(self, name):
        os.makedirs(DATA_DIR, exist_ok=True)
        self.path = os.path.join(DATA_DIR, name)
        if not os.path.exists(self.path):
            self._write({})

    def _read(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f)
        except (ValueError, OSError):
            return {}

    def _write(self, obj):
        fd, tmp = tempfile.mkstemp(dir=DATA_DIR)
        os.close(fd)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def get(self, key, default=None):
        with _lock:
            return self._read().get(key, default)

    def set(self, key, value):
        with _lock:
            obj = self._read()
            obj[key] = value
            self._write(obj)

    def delete(self, key):
        with _lock:
            obj = self._read()
            obj.pop(key, None)
            self._write(obj)

    def all(self):
        with _lock:
            return self._read()

    def update(self, key, fn, default=None):
        """读-改-写原子更新"""
        with _lock:
            obj = self._read()
            obj[key] = fn(obj.get(key, default))
            self._write(obj)
            return obj[key]

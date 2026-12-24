# -*- coding: utf-8 -*-
"""配置合并与持久化。

优先级：/config.json（用户改动） > config.py（出厂默认）
落盘只写"差异项"，不备份整份配置，避免默认值升级后被旧值锁死。
"""

try:
    import ujson as json
except ImportError:  # CPython
    import json

try:
    import os
except ImportError:
    os = None


def deep_merge(base, patch):
    """把 patch 合并进 base 的副本；dict 递归，其它类型直接覆盖。"""
    out = {}
    for k in base:
        out[k] = base[k]
    for k in patch:
        v = patch[k]
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class ConfigStore:
    """运行时配置容器。

    path 为 None 时纯内存模式（单元测试/PC 仿真用）。
    """

    def __init__(self, defaults, path=None, logger=None):
        self._defaults = defaults
        self.path = path
        self.log = logger
        self.data = dict(defaults)
        self._load()

    # ---------- 读写 ----------
    def _load(self):
        if not self.path:
            return
        try:
            with open(self.path, "r") as f:
                patch = json.loads(f.read())
            self.data = deep_merge(self._defaults, patch)
            if self.log:
                self.log.info("配置已加载: %s" % self.path)
        except OSError:
            if self.log:
                self.log.info("无用户配置，使用默认值")
        except Exception as exc:
            if self.log:
                self.log.warn("配置解析失败，回退默认值: %s" % exc)

    def save(self):
        if not self.path:
            return False
        patch = {}
        for k, v in self.data.items():
            if k not in self._defaults:
                patch[k] = v
            elif v != self._defaults[k]:
                patch[k] = v
        try:
            with open(self.path, "w") as f:
                f.write(json.dumps(patch))
            return True
        except Exception as exc:
            if self.log:
                self.log.error("配置保存失败: %s" % exc)
            return False

    # ---------- 访问 ----------
    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    def update(self, patch):
        self.data = deep_merge(self.data, patch)
        return self.data

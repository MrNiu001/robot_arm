# -*- coding: utf-8 -*-
"""极简分级日志。设备内存小，不做队列/文件落盘，只走串口。"""

LEVELS = {"DEBUG": 10, "INFO": 20, "WARN": 30, "ERROR": 40, "NONE": 100}


class Logger:
    def __init__(self, tag="app", level="INFO"):
        self.tag = tag
        self.level = LEVELS.get(level, 20)
        self._last = {}

    def set_level(self, level):
        self.level = LEVELS.get(level, 20)

    def _log(self, lvl, msg):
        if LEVELS[lvl] < self.level:
            return
        print("[%s][%s] %s" % (lvl, self.tag, msg))

    def debug(self, msg):
        self._log("DEBUG", msg)

    def info(self, msg):
        self._log("INFO", msg)

    def warn(self, msg):
        self._log("WARN", msg)

    def error(self, msg):
        self._log("ERROR", msg)

    def throttle(self, key, every_ms, msg):
        """限频打印：例如每 5 秒才提示一次某类异常，避免串口刷屏拖慢主循环。"""
        from core import clock
        now = clock.ticks_ms()
        last = self._last.get(key, -10 ** 9)
        if clock.ticks_diff(now, last) < every_ms:
            return
        self._last[key] = now
        self.warn(msg)

# -*- coding: utf-8 -*-
"""时间与延时抽象：MicroPython 与 CPython 共用。

所有业务代码只通过本模块取时间，单元测试就能在 PC 上直接跑。
"""

import time

try:  # MicroPython
    _ticks_ms = time.ticks_ms
    _ticks_diff = time.ticks_diff

    def _sleep_sync(ms):
        time.sleep_ms(ms)
except AttributeError:  # CPython（单元测试 / 本地仿真）
    def _ticks_ms():
        return int(time.monotonic() * 1000)

    def _ticks_diff(a, b):
        return a - b

    def _sleep_sync(ms):
        time.sleep(ms / 1000.0)


ticks_ms = _ticks_ms
ticks_diff = _ticks_diff
sleep_ms = _sleep_sync

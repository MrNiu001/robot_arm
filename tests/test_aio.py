# -*- coding: utf-8 -*-
"""aio.awrite 的回归测试。

真实现场（ESP32-C3 / MicroPython v1.28.0，已用 mpremote 在板上实测）：
    StreamWriter.write() 返回 None，数据进内部缓冲，drain() 才真正推上 TCP。
    所以 awrite 必须：分段写 + 每 4KB 排空一次 + **drain 失败要抛出**，
    否则对端不收时缓冲无限增长、连接吊死（现象：HTTP active 卡在 1、堆一路掉）。
"""

import asyncio
import unittest

import context  # noqa: F401  放在最前：设置 sys.path
from core import aio


class BufWriter:
    """模拟固件：write() 只是入缓冲并返回 None，drain() 才真正发出去。"""

    def __init__(self, fail_drain=False):
        self.buf = bytearray()
        self.fail_drain = fail_drain
        self.drains = 0

    def write(self, data):
        self.buf += bytes(data)     # 注意：传进来的是 memoryview
        return None

    async def drain(self):
        self.drains += 1
        if self.fail_drain:
            raise OSError("drain timeout")


class AwriteTests(unittest.TestCase):
    def test_full_payload_delivered_in_order(self):
        payload = bytes(range(256)) * 80        # 20480B
        w = BufWriter()
        asyncio.run(aio.awrite(w, payload, pace_ms=0))
        self.assertEqual(bytes(w.buf), payload)
        self.assertGreater(w.drains, 1)          # 必须分段排空，不能一口吞 20KB

    def test_drain_failure_propagates(self):
        """对端不收时必须抛错，让上层关连接，而不是无限缓冲。"""
        w = BufWriter(fail_drain=True)
        with self.assertRaises(OSError):
            asyncio.run(aio.awrite(w, b"z" * 8000, pace_ms=0))

    def test_write_oserror_propagates(self):
        class Broken(BufWriter):
            def write(self, data):
                raise OSError("closed")

        with self.assertRaises(OSError):
            asyncio.run(aio.awrite(Broken(), b"z" * 100, pace_ms=0))


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PC 端仿真服务器：不接硬件，直接在浏览器里调 UI / 验协议。

用法：
    python tools/preview.py --port 8080
然后浏览器打开 http://127.0.0.1:8080

它跑的是 firmware 里同一套代码，只把 PCA9685 换成内存假驱动，
因此这里的 UI、接口行为与真机一致（姿态和几何参数为默认近似值）。
"""

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "firmware"
LIB = FW / "lib"
for p in (str(FW), str(LIB)):
    if p not in sys.path:
        sys.path.insert(0, p)

from core import aio
from core.config_store import ConfigStore
from core.logger import Logger
import app as app_mod


class MemoryPCA:
    """内存版 PCA9685：记录每个通道脉宽，不碰 I2C。"""

    def __init__(self, verbose=False):
        self.pulses = {}
        self.off = set()
        self.verbose = verbose

    def pulse_us(self, ch, us):
        self.pulses[ch] = us
        self.off.discard(ch)

    def channel_off(self, ch):
        self.off.add(ch)

    def off_all(self, channels=16):
        for c in range(channels):
            self.off.add(c)

    def read_pulse_us(self, ch):
        if ch in self.off:
            return None
        return self.pulses.get(ch, 0.0)


async def amain(port):
    cfg = ConfigStore(app_mod._defaults(), path=None, logger=Logger("cfg"))
    cfg.set("WWW_DIR", str(FW / "www"))
    cfg.set("HTTP_PORT", port)
    cfg.set("POSE_FILE", None)

    log = Logger("preview", "INFO")
    comp = app_mod.build(
        cfg, MemoryPCA(),
        system=lambda: {"ip": "127.0.0.1:%d" % port, "clients": 0, "preview": True},
        logger=log,
    )
    comp["arm"].boot_home(duration_ms=1200)
    await comp["httpd"].start()
    log.info("打开 http://127.0.0.1:%d" % port)
    aio.create_task(app_mod.arm_loop(comp))

    while True:
        await aio.sleep_ms(1000)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8080)
    args = ap.parse_args()
    try:
        aio.run(amain(args.port))
    except KeyboardInterrupt:
        print("preview stopped")


if __name__ == "__main__":
    main()

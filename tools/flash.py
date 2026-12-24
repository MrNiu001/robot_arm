#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""烧录 MicroPython 固件到 ESP32-C3。

固件从哪里来：https://micropython.org/download/ESP32_GENERIC_C3/
（下载 ESP32_GENERIC_C3-xxxxx.bin，4MB flash 版本即可）

用法：
    python tools/flash.py --port COM8 --firmware path\\to\\ESP32_GENERIC_C3-*.bin
    python tools/flash.py --port COM8 --erase-only
"""

import argparse
import subprocess
import sys


def run(args, timeout=180):
    print("$ " + " ".join(args))
    res = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if res.stdout:
        print(res.stdout)
    if res.returncode != 0:
        print(res.stderr)
    return res.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", required=True)
    ap.add_argument("--firmware")
    ap.add_argument("--baud", default="460800")
    ap.add_argument("--erase-only", action="store_true")
    args = ap.parse_args()

    base = [sys.executable, "-m", "esptool", "--chip", "esp32c3",
            "--port", args.port, "--baud", args.baud]

    if run(base + ["erase_flash"]) != 0:
        print("擦除失败。检查：驱动是否装好、串口是否被其他程序占用、是否按住 BOOT 再上电。")
        return 1
    if args.erase_only:
        print("已擦除。")
        return 0
    if not args.firmware:
        print("未提供 --firmware，仅擦除完成。")
        return 0

    # ESP32-C3 的 MicroPython 从 0x0 开始
    code = run(base + ["write_flash", "-z", "0x0", args.firmware])
    if code != 0:
        print("烧录失败。")
        return 1
    print("烧录成功。拔插一次，然后 $ python tools/deploy.py --port %s" % args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())

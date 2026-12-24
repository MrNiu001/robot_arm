#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""串口 REPL / 日志监视（比 mpremote 的 REPL 更耐造）。

为什么不用 mpremote 的 REPL：
    mpremote 在 Windows 控制台里按"块"解码串口字节，一旦一块正好截断在
    一个中文字符的中间（本项目日志是中文），就以 UnicodeDecodeError 崩掉，
    表现出来就是"连上了，但卡住不动"。本脚本用增量解码器，半截字符会等
    下一块补齐，不会再炸。

用法：
    python tools/repl.py --port COM10
    python tools/repl.py --port COM10 --no-interrupt   # 不先发 Ctrl-C
    python tools/repl.py --port COM10 --quiet          # 只看日志，不回显输入

按键：
    Ctrl-C  中断主程序      Ctrl-D  软复位      Ctrl-]  退出本脚本
"""

import argparse
import codecs
import sys
import time

try:
    import serial
except ImportError:
    print("缺少 pyserial：pip install pyserial")
    sys.exit(2)

try:
    import msvcrt
except ImportError:   # 非 Windows：只做只读监视
    msvcrt = None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", required=True)
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--no-interrupt", action="store_true",
                    help="连上后不自动发 Ctrl-C（想直接看启动日志时用）")
    ap.add_argument("--quiet", action="store_true", help="不回显本地按键")
    args = ap.parse_args()

    try:
        ser = serial.Serial(args.port, args.baud, timeout=0.05, write_timeout=1)
    except serial.SerialException as exc:
        print("打不开 %s：%s" % (args.port, exc))
        print("常见原因：")
        print("  1) 已经有一个串口程序占着它（另一个 repl.py / mpremote / 串口助手 / Thonny）")
        print("     用这条查是谁：Get-CimInstance Win32_Process -Filter \"Name like '%python%'\" | Select ProcessId,CommandLine")
        print("  2) 板子没插好或刚复位，端口号变了：python -m serial.tools.list_ports")
        print("  3) 部署脚本还没跑完（它也会占用串口）")
        sys.exit(2)
    decoder = codecs.getincrementaldecoder("utf-8")("replace")

    print("已连接 %s @%d。Ctrl-C=中断, Ctrl-D=软复位, Ctrl-]=退出。"
          % (args.port, args.baud))
    print("-" * 60)

    try:
        if not args.no_interrupt:
            time.sleep(0.2)
            # 两次 Ctrl-C：确定性打断正在跑的主程序（asyncio 里可能要两次才响应）
            ser.write(b"\x03")
            time.sleep(0.35)
            ser.write(b"\x03")
            time.sleep(0.2)
            ser.write(b"\x04")         # 软复位，从头跑 boot.py/main.py
        while True:
            try:
                data = ser.read(256)
            except KeyboardInterrupt:
                # Windows 终端会把 Ctrl-C 先交给本脚本（而不是作为按键送进 kbhit）。
                # 原来这里直接退出，用户永远到不了板子的 ">>>"。
                # 现在把它转发给板子：中断 main.py，回到提示符；本脚本继续运行。
                ser.write(b"\x03")
                time.sleep(0.3)
                ser.write(b"\x03")
                sys.stdout.write("\n[已向板子发送 Ctrl-C：主程序已中断，出现 >>> 后可输入命令；"
                                 "Ctrl-D 重启程序，Ctrl-] 退出本脚本]\n")
                sys.stdout.flush()
                continue
            if data:
                text = decoder.decode(data)
                if text:
                    sys.stdout.write(text)
                    sys.stdout.flush()

            if msvcrt and msvcrt.kbhit():
                ch = msvcrt.getwch()
                if ch == "\x1d":        # Ctrl-]
                    break
                if ch == "\x03":
                    ser.write(b"\x03")
                elif ch == "\x04":
                    ser.write(b"\x04")
                elif ch in ("\r", "\n"):
                    ser.write(b"\r\n")
                elif ch == "\x08":
                    ser.write(b"\x08")
                elif ch == "\x00" or ch == "\xe0":   # 方向键等特殊键的第二个字节
                    continue
                else:
                    ser.write(ch.encode("utf-8", "replace"))
                if not args.quiet:
                    sys.stdout.write(ch if ch in ("\r", "\n") else "")
                    sys.stdout.flush()
            else:
                time.sleep(0.01)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            ser.close()
        except Exception:
            pass
        print("\n[已退出]")


if __name__ == "__main__":
    main()

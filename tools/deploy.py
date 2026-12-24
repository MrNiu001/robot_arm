#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 firmware/ 同步到 ESP32-C3（MicroPython）。

依赖：mpremote（电脑端执行 pip install -r requirements.txt 安装）
用法：
    python tools/deploy.py --port COM8
    python tools/deploy.py --port COM8 --dry-run
    python tools/deploy.py --port COM8 --no-reset
    python tools/deploy.py            # 自动找唯一串口

行为说明：
* 逐文件复制，失败立刻停下并打印是哪一条命令（比 "复制了一半然后报错" 好排查）
* 默认排除 __pycache__/.pyc/docs
* 复制完 hard reset，让 main.py 重新跑
"""

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FW = ROOT / "firmware"
EXCLUDE_DIRS = {"__pycache__", ".git"}
EXCLUDE_SUFFIX = {".pyc", ".pyo"}


def collect(base, only=None):
    """返回 [(local_path, remote_path)]，远端路径以 / 开头。"""
    items = []
    for p in sorted(base.rglob("*")):
        if p.is_dir():
            if p.name in EXCLUDE_DIRS:
                continue
            continue
        if p.suffix in EXCLUDE_SUFFIX:
            continue
        rel = p.relative_to(base).as_posix()
        if only and not any(rel == o or rel.startswith(o.rstrip("/") + "/") for o in only):
            continue
        items.append((p, "/" + rel))
    return items


def remote_sizes(port, dirs):
    """读远端目录列表，返回 {远端路径: 字节数}。

    mpremote fs ls 每行形如 "     1419 app.js"（大文件带 + 号）。
    用途：部署后核对每个文件是否真的完整落地——半截的 app.js 会让前端直接语法错误，
    表现为"有页面、没滑块、一直连接中"，很难靠日志看出来。
    """
    out = {}
    for d in dirs:
        res = mpremote(port, ["fs", "ls", ":" + d], quiet=True)
        for line in (res.stdout or "").splitlines():
            parts = line.split()
            if len(parts) < 2:
                continue
            size = parts[0].rstrip("+")
            if not size.isdigit():
                continue
            name = parts[-1]
            full = (d.rstrip("/") + "/" + name) if d != "/" else "/" + name
            out[full] = int(size)
    return out


def dirs_of(items):
    out = set()
    for _, rpath in items:
        parts = rpath.strip("/").split("/")
        for i in range(1, len(parts)):
            out.add("/" + "/".join(parts[:i]))
    return sorted(out)


def mpremote(port, args, timeout=60, quiet=False):
    cmd = [sys.executable, "-m", "mpremote"]
    if port:
        cmd += ["connect", port]
    cmd += args
    if not quiet:
        print("  $" + " ".join(str(a) for a in cmd[2:]))
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return res


def detect_port():
    res = mpremote(None, ["connect", "list"], quiet=True)
    lines = [l for l in (res.stdout or "").splitlines() if l.strip()]
    ports = []
    for line in lines:
        token = line.split()[0]
        if token.upper().startswith("COM") or token.startswith("/dev/tty"):
            ports.append(token)
    if len(ports) == 1:
        return ports[0]
    if not ports:
        return None
    return None


def port_busy_reason(port):
    """返回 None 表示能打开；否则返回"为什么打不开"的中文说明。

    串口被占（REPL 没退出、串口助手、另一个 mpremote）时，
    后面 31 个文件会挨个报同一句 "failed to access"，很容易被误读成代码问题。
    """
    try:
        import serial
    except ImportError:
        return None
    try:
        s = serial.Serial(port, 115200, timeout=0.1)
        s.close()
        return None
    except Exception as exc:
        msg = str(exc)
        if "in use" in msg or "拒绝访问" in msg or "Access is denied" in msg or "PermissionError" in msg:
            return "串口被占用（REPL/串口助手没关？）"
        if "could not open" in msg or "FileNotFoundError" in msg or "找不到" in msg:
            return "串口不存在（线没插好，或板子没上电）"
        return msg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", help="串口号，如 COM8")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-reset", action="store_true")
    ap.add_argument("--retries", type=int, default=3,
                    help="单个文件传输失败后的重试次数（默认 3）")
    ap.add_argument("--only", nargs="+", metavar="PATH",
                    help="只部署这些相对路径（文件或目录），如 --only www/lib")
    ap.add_argument("--no-verify", action="store_true",
                    help="跳过部署后的远端大小核对（默认开启）")
    args = ap.parse_args()

    port = args.port or detect_port()
    if not port and not args.dry_run:
        print("找不到唯一串口。请用 --port 指定（设备管理器里看 Silicon Labs/Espressif 那个）。")
        return 2

    if port and not args.dry_run:
        busy = port_busy_reason(port)
        if busy:
            print("%s 打不开：%s" % (port, busy))
            print("提示：先退出 REPL（在 repl.py 里按 Ctrl-]）或关掉串口助手，再重跑本命令。")
            return 2

    only = None
    if args.only:
        only = [o.strip("/").replace("\\", "/") for o in args.only]

    # 0) 部署前重新生成 www/*.gz：保证板子上的压缩文件与源文件一致
    #    （源文件改了而 .gz 没更新，浏览器拿到的就是旧脚本）。
    import build_web
    gz = build_web.build()
    print("网页预压缩：%d 个文件" % len(gz))

    items = collect(FW, only)
    if not items:
        print("没有匹配的文件（检查 --only 的写法，例如 --only www 或 --only lib/net）")
        return 2
    total = sum(p.stat().st_size for p, _ in items)
    print("待部署 %d 个文件，合计 %.1f KB，目标 %s" % (len(items), total / 1024.0, port or "(dry-run)"))

    if args.dry_run:
        for p, r in items:
            print("  %-42s -> %s" % (p.relative_to(ROOT).as_posix(), r))
        return 0

    # 1) 建目录（已存在会报错，忽略）
    for d in dirs_of(items):
        mpremote(port, ["fs", "mkdir", ":" + d], quiet=True)

    # 2) 复制文件：单次超时很常见（板子在跑主程序 / 看门狗到期 / USB 串口抖动），
    #    每个文件重试 retries 次，避免一次抖动就让整轮部署半途而废。
    ok, fail = 0, []
    for p, rpath in items:
        err = ""
        for attempt in range(1, args.retries + 1):
            res = mpremote(port, ["fs", "cp", str(p), ":" + rpath], quiet=True)
            if res.returncode == 0:
                ok += 1
                print("  [%d/%d] %s%s"
                      % (ok, len(items), rpath,
                         "" if attempt == 1 else "  (第 %d 次重试成功)" % attempt))
                err = ""
                break
            err = (res.stderr or res.stdout or "").strip().splitlines()
            err = err[-1] if err else "unknown error"
            if attempt < args.retries:
                print("  [重试 %d/%d] %s : %s" % (attempt, args.retries - 1, rpath, err))
                time.sleep(1.5)
        if err:
            fail.append((rpath, err))

    # 3) 核对远端大小：截断/漏写在这里暴露，而不是等到浏览器白屏才去猜
    if not args.no_verify and not fail:
        dirs = sorted(set(["/"] + dirs_of(items)))
        print("\n核对远端文件大小 …")
        sizes = remote_sizes(port, dirs)
        bad = []
        for p, rpath in items:
            want = p.stat().st_size
            got = sizes.get(rpath)
            if got is None:
                bad.append((rpath, "远端不存在", want))
            elif got != want:
                bad.append((rpath, "大小不符：远端 %d / 本地 %d" % (got, want), want))
        if bad:
            print("有 %d 个文件与本地不一致（重新部署这些文件即可）：" % len(bad))
            for rpath, why, _ in bad:
                print("  %s : %s" % (rpath, why))
            fail.extend([(r, w) for r, w, _ in bad if r not in [x[0] for x in fail]])
        else:
            print("全部 %d 个文件大小一致。" % len(items))

    # 4) 无论成败都尽量复位：失败时板子可能停在 raw REPL 里不跑 main.py
    if not args.no_reset:
        print("\n重启设备 …")
        mpremote(port, ["reset"], timeout=20, quiet=True)
        # reset 会断开串口，返回码非 0 属正常

    if fail:
        print("\n失败 %d 个（已重试 %d 次）：" % (len(fail), args.retries))
        for r, err in fail:
            print("  %s : %s" % (r, err))
        return 1

    print("\n全部 %d 个文件已写入。" % ok)
    print("完成。串口监视：python -m mpremote connect %s" % port)
    return 0


if __name__ == "__main__":
    sys.exit(main())

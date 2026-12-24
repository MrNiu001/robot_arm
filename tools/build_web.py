#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 firmware/www 下的 html/js/css 预压缩成同名 .gz（与原文件放在同一目录）。

为什么在电脑上压、而不是在板子上压：
* 板子（ESP32-C3）上压缩 23KB 的 app.js 要占用 CPU 约一秒，期间控制循环和网页全部停顿；
* gzip 之后 app.js 从约 23KB 降到约 7KB，板子需要"发送 -> 等对方确认"的次数减少三分之二，
  这正是 STA 模式下网页慢、脚本传一半就断的直接原因。

deploy.py 部署前会自动调用本文件，一般不需要手动运行：
    python tools/build_web.py
"""

import gzip
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WWW = ROOT / "firmware" / "www"
TYPES = (".html", ".js", ".css")


def build(www_dir=None):
    """返回 [(文件名, 原始字节, 压缩后字节)]。压缩后反而变大的不生成 .gz。"""
    www = Path(www_dir) if www_dir else WWW
    out = []
    for p in sorted(www.iterdir()):
        if not p.is_file() or p.suffix not in TYPES:
            continue
        raw = p.read_bytes()
        buf = io.BytesIO()
        # mtime=0：同样的内容每次生成完全一样的 .gz，便于核对与版本管理
        with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=9, mtime=0) as f:
            f.write(raw)
        blob = buf.getvalue()
        gz = p.with_name(p.name + ".gz")
        if len(blob) < len(raw):
            gz.write_bytes(blob)
            out.append((p.name, len(raw), len(blob)))
        elif gz.exists():
            gz.unlink()
    return out


def main():
    rows = build()
    for name, raw, blob in rows:
        print("  %-14s %6dB -> %5dB (%d%%)" % (name, raw, blob, blob * 100 // raw))
    print("已生成 %d 个 .gz 文件：%s" % (len(rows), WWW))
    return 0


if __name__ == "__main__":
    sys.exit(main())

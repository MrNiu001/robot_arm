# -*- coding: utf-8 -*-
"""测试引导：把 firmware 与 firmware/lib 放进 sys.path，模拟设备端的导入路径。"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FW = os.path.join(ROOT, "firmware")
LIB = os.path.join(FW, "lib")

for p in (FW, LIB):
    if p not in sys.path:
        sys.path.insert(0, p)

ROOT_DIR = ROOT
FW_DIR = FW

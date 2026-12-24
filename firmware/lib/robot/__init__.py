# -*- coding: utf-8 -*-
"""robot: 领域层（舵机、总线、运动、运动学、姿态库、Arm 门面）。

依赖方向严格单向：robot -> core / hal（注入），robot 不 import net / ui。
"""

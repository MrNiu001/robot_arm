# -*- coding: utf-8 -*-
"""hal: 硬件驱动层。除本目录外，上层不得 import machine / network。

约定：驱动只依赖"总线对象"接口，构造时可注入假总线，保证 PC 端可测。
"""

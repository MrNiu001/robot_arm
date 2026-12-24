# -*- coding: utf-8 -*-
"""SSD1306 128x64 OLED 驱动（I2C，内置 framebuf）。

只依赖传入的 i2c 对象，不使用 machine 模块，便于 PC 端用假总线测试。
字号 8x8 英文；中文需要 16x16 点阵表，见 ui/font_cn.py（可选按需加载）。
"""

import framebuf


class SSD1306:
    def __init__(self, i2c, addr=0x3C, width=128, height=64, external_vcc=False):
        self.i2c = i2c
        self.addr = addr
        self.width = width
        self.height = height
        self.external_vcc = external_vcc
        self.pages = height // 8
        self.buffer = bytearray(self.pages * width)
        self.fb = framebuf.FrameBuffer(self.buffer, width, height, framebuf.MONO_VLSB)
        self._cmd_buf = bytearray(1)
        self.init_display()

    # ---------- 底层 ----------
    def write_cmd(self, cmd):
        self._cmd_buf[0] = cmd & 0xFF
        self.i2c.writeto_mem(self.addr, 0x00, self._cmd_buf)

    def write_data(self, buf):
        self.i2c.writeto_mem(self.addr, 0x40, buf)

    def init_display(self):
        for cmd in (
            0xAE,        # display off
            0x20, 0x00,  # 水平寻址
            0x40,        # start line = 0
            0xA1,        # 段重映射（左右方向）
            0xC8,        # COM 反向扫描（上下方向）
            0x81, 0xCF,  # 对比度
            0xA6,        # 正常显示
            0xA8, 0x3F,  # 多路复用 1/64
            0xD3, 0x00,  # 显示偏移
            0xD5, 0x80,  # 时钟分频
            0xD9, 0xF1,  # 预充电
            0xDA, 0x12,  # COM 引脚配置
            0xDB, 0x40,  # VCOMH
            0x8D, 0x14 if not self.external_vcc else 0x10,  # 电荷泵
            0xAF,        # display on
        ):
            self.write_cmd(cmd)
        self.fill(0)
        self.show()

    def poweroff(self):
        self.write_cmd(0xAE)

    def poweron(self):
        self.write_cmd(0xAF)

    def contrast(self, c):
        self.write_cmd(0x81)
        self.write_cmd(c)

    def show(self):
        self.write_cmd(0x21)   # 列范围
        self.write_cmd(0)
        self.write_cmd(self.width - 1)
        self.write_cmd(0x22)   # 页范围
        self.write_cmd(0)
        self.write_cmd(self.pages - 1)
        self.write_data(self.buffer)

    def show_page(self, page):
        """只刷新一页（128*8 点阵 = 128 字节）。

        整屏 show() 一次要传 1KB，400kHz 下占用 CPU 约 23ms，期间控制循环停摆；
        分 8 页、每页之间让出 CPU，最长一次只占约 3ms。
        """
        self.write_cmd(0x21)
        self.write_cmd(0)
        self.write_cmd(self.width - 1)
        self.write_cmd(0x22)
        self.write_cmd(page)
        self.write_cmd(page)
        off = page * self.width
        self.write_data(memoryview(self.buffer)[off:off + self.width])

    # ---------- framebuf 快捷方法 ----------
    def fill(self, c):
        self.fb.fill(c)

    def text(self, s, x, y, c=1):
        self.fb.text(s, x, y, c)

    def hline(self, x, y, w, c=1):
        self.fb.hline(x, y, w, c)

    def vline(self, x, y, h, c=1):
        self.fb.vline(x, y, h, c)

    def rect(self, x, y, w, h, c=1):
        self.fb.rect(x, y, w, h, c)

    def fill_rect(self, x, y, w, h, c=1):
        self.fb.fill_rect(x, y, w, h, c)

    def blit(self, buf, x, y):
        self.fb.blit(buf, x, y)

    def scroll(self, dy):
        self.fb.scroll(0, dy)

    def invert(self, on):
        self.write_cmd(0xA7 if on else 0xA6)

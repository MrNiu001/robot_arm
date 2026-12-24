# -*- coding: utf-8 -*-
"""PCA9685 16 通道 12bit PWM 驱动（纯 I2C，不依赖 machine 模块）。

只要求传入一个具备下列方法的对象（便于用假总线做单元测试）：
    bus.writeto_mem(addr, reg, buf)
    bus.readfrom_mem(addr, reg, n)

时序：舵机标准 50Hz（周期 20ms，1 tick = 4.88us）。
"""

from core import clock


class PCA9685:
    MODE1 = 0x00
    MODE2 = 0x01
    PRESCALE = 0xFE
    LED0_ON_L = 0x06

    # MODE1 位
    RESTART = 0x80
    AI = 0x20          # 寄存器自增，允许一次写 4 字节
    SLEEP = 0x10

    # MODE2：推挽输出（舵机需要）
    OUTDRV = 0x04
    FULL_OFF = 0x10    # 写 LEDn_OFF_H 时置位 = 输出强制关闭

    def __init__(self, i2c, addr=0x40, freq=50):
        self.i2c = i2c
        self.addr = addr
        self.freq = freq
        self._pulse_max = 4096
        self._period_us = 1000000 / freq
        self.init()

    # ---------- 底层 ----------
    def _w8(self, reg, val):
        self.i2c.writeto_mem(self.addr, reg, bytes([val & 0xFF]))

    def init(self):
        # 1) 关断输出并复位
        self._w8(self.MODE1, 0x00)
        self._w8(self.MODE2, self.OUTDRV)
        # 2) 进入休眠后才能写 PRESCALE
        self._w8(self.MODE1, self.SLEEP)
        prescale = int(25000000.0 / (self._pulse_max * self.freq) - 1 + 0.5)
        if prescale < 3:
            prescale = 3
        if prescale > 255:
            prescale = 255
        self._w8(self.PRESCALE, prescale)
        # 3) 唤醒 + 开自增
        self._w8(self.MODE1, self.AI)
        clock.sleep_ms(1)
        # 4) 重启 PWM（RESTART 位写 1 后自动清零）
        self._w8(self.MODE1, self.AI | self.RESTART)
        self.off_all()

    # ---------- 通道 ----------
    def _reg(self, ch):
        return self.LED0_ON_L + 4 * ch

    def write_channel(self, ch, on_ticks, off_ticks):
        base = self._reg(ch)
        self.i2c.writeto_mem(
            self.addr, base,
            bytes([on_ticks & 0xFF, (on_ticks >> 8) & 0x0F,
                   off_ticks & 0xFF, (off_ticks >> 8) & 0x0F]))

    def pulse_us(self, ch, us):
        """以微秒为单位输出高电平脉宽。

        换算成 12bit 计数时四舍五入，而不是 int() 截断：
        截断会带来平均 -2.4us、最大 -4.9us（约 0.5°）的系统性偏差。
        """
        ticks = int(us * self._pulse_max / self._period_us + 0.5)
        if ticks < 0:
            ticks = 0
        if ticks > self._pulse_max - 1:
            ticks = self._pulse_max - 1
        self.write_channel(ch, 0, ticks)

    def channel_off(self, ch):
        """整通道强制关闭（无脉冲），舵机失去保持力矩，用于急停释放。"""
        base = self._reg(ch)
        self.i2c.writeto_mem(self.addr, base,
                             bytes([0x00, 0x00, 0x00, self.FULL_OFF]))

    def read_pulse_us(self, ch):
        """回读通道当前脉宽（us）。被 FULL_OFF 关断时返回 None。用于校验寄存器有没有被改写。"""
        base = self._reg(ch)
        buf = self.i2c.readfrom_mem(self.addr, base, 4)
        if buf[3] & self.FULL_OFF:
            return None
        off = buf[2] | ((buf[3] & 0x0F) << 8)
        return off * self._period_us / self._pulse_max

    def off_all(self, channels=16):
        for ch in range(channels):
            self.channel_off(ch)

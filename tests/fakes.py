# -*- coding: utf-8 -*-
"""测试替身：假 I2C 总线 / 假 PCA9685。"""


class FakeI2C:
    """记录写操作，readfrom_mem 返回固定值（PCA9685 探针用）。"""

    def __init__(self):
        self.writes = []

    def writeto_mem(self, addr, reg, buf):
        self.writes.append((addr, reg, bytes(buf)))

    def readfrom_mem(self, addr, reg, n):
        return bytearray([0x00] * n)

    def scan(self):
        return [0x40, 0x3C]


class FakePCA:
    """替代 PCA9685：只记录每个通道的脉宽与开关状态。"""

    def __init__(self):
        self.pulses = {}
        self.off = set()
        self.calls = 0

    def pulse_us(self, ch, us):
        self.pulses[ch] = us
        self.off.discard(ch)
        self.calls += 1

    def channel_off(self, ch):
        self.off.add(ch)

    def off_all(self, channels=16):
        for ch in range(channels):
            self.off.add(ch)

    def pulse_of(self, ch):
        return self.pulses.get(ch)

    def read_pulse_us(self, ch):
        if ch in self.off:
            return None
        return self.pulses.get(ch, 0.0)


def make_servos():
    from robot.servo import Servo
    return [
        Servo("A", "base", 0, min_us=600, max_us=2400, min_angle=15, max_angle=165, rate_dps=90),
        Servo("B", "upper", 1, min_us=600, max_us=2400, min_angle=20, max_angle=160, rate_dps=70),
        Servo("C", "fore", 2, min_us=600, max_us=2400, min_angle=20, max_angle=160, rate_dps=70),
        Servo("W", "wrist", 3, min_us=600, max_us=2400, min_angle=15, max_angle=165, rate_dps=90),
        Servo("G", "grip", 4, min_us=600, max_us=2300, min_angle=10, max_angle=80, rate_dps=50),
    ]


def make_bus(tick_ms=20, hold_refresh_ms=0, deadband_deg=0.8):
    from robot.servo_bus import ServoBus
    pca = FakePCA()
    bus = ServoBus(pca, make_servos(), tick_ms=tick_ms,
                  hold_refresh_ms=hold_refresh_ms, deadband_deg=deadband_deg)
    return pca, bus

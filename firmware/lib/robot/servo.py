# -*- coding: utf-8 -*-
"""单个舵机的领域模型：软限位、校准偏移、方向、脉宽映射、速率限制。

刻意把"机械安全"集中在 apply/clamp/to_pulse_us 三个方法里：
上层无论怎么算，都不可能把舵机推到限位外。
"""


def _clamp(v, lo, hi):
    if v < lo:
        return lo
    if v > hi:
        return hi
    return v


class Servo:
    __slots__ = ("id", "name", "channel", "min_us", "max_us", "min_angle",
                 "max_angle", "offset", "invert", "rate_dps")

    def __init__(self, sid, name, channel, min_us=500, max_us=2500,
                 min_angle=0.0, max_angle=180.0, offset=0.0, invert=False,
                 rate_dps=90.0):
        self.id = sid
        self.name = name
        self.channel = int(channel)
        self.min_us = float(min_us)
        self.max_us = float(max_us)
        self.min_angle = float(min_angle)
        self.max_angle = float(max_angle)
        self.offset = float(offset)
        self.invert = bool(invert)
        self.rate_dps = float(rate_dps)

    # ---------- 安全边界 ----------
    def clamp(self, angle):
        return _clamp(float(angle), self.min_angle, self.max_angle)

    def in_range(self, angle):
        return self.min_angle <= float(angle) <= self.max_angle

    # ---------- 映射 ----------
    def to_pulse_us(self, angle):
        """逻辑角度(0~180) -> 脉宽(us)。offset/invert 在此统一生效。"""
        a = float(angle) + self.offset
        if self.invert:
            a = 180.0 - a
        a = _clamp(a, 0.0, 180.0)
        return self.min_us + (a / 180.0) * (self.max_us - self.min_us)

    def from_pulse_us(self, us):
        """反向映射，用于把实测脉宽换算回角度（校准脚本/调试用）。"""
        span = self.max_us - self.min_us
        if span <= 0:
            return 0.0
        a = (float(us) - self.min_us) / span * 180.0
        if self.invert:
            a = 180.0 - a
        return _clamp(a - self.offset, 0.0, 180.0)

    # ---------- 配置热更新 ----------
    def apply(self, patch):
        """按 dict 局部更新，返回值被实际采纳的字段列表。"""
        changed = []
        for k in ("name", "min_us", "max_us", "min_angle", "max_angle",
                  "offset", "invert", "rate_dps"):
            if k in patch:
                v = patch[k]
                if k == "name":
                    self.name = str(v)
                elif k == "invert":
                    self.invert = bool(v)
                else:
                    setattr(self, k, float(v))
                changed.append(k)
        # 防止把限位改成非法区间
        if self.min_angle > self.max_angle:
            t = self.min_angle
            self.min_angle = self.max_angle
            self.max_angle = t
        if self.min_us > self.max_us:
            t = self.min_us
            self.min_us = self.max_us
            self.max_us = t
        return changed

    def to_dict(self):
        return dict(id=self.id, name=self.name, channel=self.channel,
                    min_us=self.min_us, max_us=self.max_us,
                    min_angle=self.min_angle, max_angle=self.max_angle,
                    offset=self.offset, invert=self.invert,
                    rate_dps=self.rate_dps)

    @classmethod
    def from_dict(cls, d):
        return cls(
            sid=d["id"], name=d.get("name", d["id"]), channel=d["channel"],
            min_us=d.get("min_us", 500), max_us=d.get("max_us", 2500),
            min_angle=d.get("min_angle", 0), max_angle=d.get("max_angle", 180),
            offset=d.get("offset", 0.0), invert=d.get("invert", False),
            rate_dps=d.get("rate_dps", 90))

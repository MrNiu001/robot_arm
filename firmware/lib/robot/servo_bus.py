# -*- coding: utf-8 -*-
"""舵机总线：全系统唯一写 PWM 的地方。

职责（只做这四件事）：
1. 目标角缓存          —— 上层只表达"我想要的角度"
2. 速率限制            —— 每 tick 按 rate_dps 逼近目标，避免堵转冲击
3. 死区 + 到位写入      —— 运动中间的小变化不写 I2C，到位那一下必写
4. 急停/释放           —— 整通道关断，舵机失去力矩

执行顺序固定：软限位(clamp) -> 速率限制 -> 死区 -> 写 I2C。
"""

from core import clock


class ServoBus:
    def __init__(self, driver, servos, tick_ms=20, hold_refresh_ms=0,
                 deadband_deg=0.8, logger=None):
        self.driver = driver
        self.log = logger
        self.tick_ms = int(tick_ms)
        self._tick_s = self.tick_ms / 1000.0
        self.hold_refresh_ms = int(hold_refresh_ms)
        self.deadband = float(deadband_deg)

        self.servos = {}
        self.order = []
        for s in servos:
            self.servos[s.id] = s
            self.order.append(s.id)

        self._target = {}
        self._current = {}
        self._last_sent = {}
        self._last_refresh = {}
        self._enabled = True

    # ---------- 生命周期 ----------
    def start(self):
        now = clock.ticks_ms()
        for sid in self.order:
            tgt = self.servos[sid].clamp(self._target.get(sid, 90.0))
            self._target[sid] = tgt
            self._current[sid] = tgt
            self._write(sid, tgt)
            self._last_sent[sid] = tgt
            self._last_refresh[sid] = now
        if self.log:
            self.log.info("ServoBus 启动，%d 轴已输出初始位置" % len(self.order))

    def stop(self):
        self.release_all()

    # ---------- 目标 ----------
    def set_target(self, sid, angle):
        s = self.servos.get(sid)
        if s is None:
            raise KeyError("未知关节: %s" % sid)
        v = s.clamp(angle)
        self._target[sid] = v
        return v

    def set_targets(self, mapping):
        applied = {}
        for sid, ang in mapping.items():
            applied[sid] = self.set_target(sid, ang)
        return applied

    def get_target(self, sid):
        return self._target.get(sid, 90.0)

    def get_angle(self, sid):
        return self._current.get(sid, 90.0)

    def targets(self):
        return dict(self._target)

    def angles(self):
        return dict(self._current)

    # ---------- 周期推进 ----------
    def tick(self, now=None):
        """推进一帧。返回本帧是否有通道被真正写入。

        注意：这里刻意把"已经到位"的轴走一条不做浮点运算的短路分支。
        MicroPython 里每个浮点中间结果都是一个堆对象（16 字节），
        50Hz × 5 轴 × 每轴 4~5 个浮点就是每秒几千个对象 —— 空闲时堆照样
        以 ~3KB/s 往下掉，全是这种垃圾。到位后只做整数比较即可。
        """
        if now is None:
            now = clock.ticks_ms()
        if not self._enabled:
            return False
        wrote = False
        for sid in self.order:
            s = self.servos[sid]
            cur = self._current.get(sid, self._target.get(sid, 90.0))
            tgt = self._target.get(sid, cur)
            if tgt == cur:
                new = cur            # 到位：不产生任何浮点中间对象
            else:
                step = s.rate_dps * self._tick_s
                diff = tgt - cur
                if step <= 0 or (diff if diff > 0 else -diff) <= step:
                    new = tgt
                else:
                    new = cur + (step if diff > 0 else -step)
                self._current[sid] = new

            last = self._last_sent.get(sid)
            # 保持刷新：<=0 表示关闭。PCA9685 把脉宽存在寄存器里自己持续输出，
            # 重发相同的值对舵机没有任何电学作用，只会制造 I2C 流量和浮点垃圾。
            # 寄存器被意外改写的情况由 verify_outputs()（回读比对）负责，不靠这里。
            refresh_due = self.hold_refresh_ms > 0 and \
                clock.ticks_diff(now, self._last_refresh.get(sid, -10 ** 9)) >= self.hold_refresh_ms
            if last is None:
                need = True
            elif new == tgt:
                # 已到位：只要与上次发出的值不同就写一次，哪怕差值小于死区。
                # 否则最后不足 deadband 的一步会被吞掉，直到保持刷新才补上，
                # 表现为动作末端"停一下再抽一下"，微调指令也会被延迟生效。
                need = new != last or refresh_due
            elif refresh_due:
                need = True
            else:
                d = new - last
                need = (d if d > 0 else -d) >= self.deadband
            if need:
                self._write(sid, new)
                self._last_sent[sid] = new
                self._last_refresh[sid] = now
                wrote = True
        return wrote


    def _write(self, sid, angle):
        if not self._enabled:
            return
        s = self.servos[sid]
        self.driver.pulse_us(s.channel, s.to_pulse_us(angle))

    # ---------- 安全 ----------
    def release_all(self):
        """急停：关闭全部通道输出，舵机卸力（不是保持刹车）。"""
        self._enabled = False
        for sid in self.order:
            self.driver.channel_off(self.servos[sid].channel)
        if self.log:
            self.log.warn("全部舵机已释放（输出关断）")

    def resume(self):
        """解除急停：按当前角度重新输出，不做跳变。"""
        self._enabled = True
        for sid in self.order:
            ang = self._current.get(sid, self._target.get(sid, 90.0))
            self._write(sid, ang)
            self._last_sent[sid] = ang
            self._last_refresh[sid] = clock.ticks_ms()
        if self.log:
            self.log.info("舵机输出已恢复")

    @property
    def enabled(self):
        return self._enabled

    # ---------- 观测 ----------
    def verify_outputs(self, tolerance_us=8.0):
        """回读 PCA9685 寄存器，与上次写入的脉宽比对，不一致的通道立即重写。

        返回 [(关节, 实测us, 目标us), ...]。急停/未输出过的通道跳过。
        这不是保持刷新：它只在"寄存器被意外改写"时才有动作，正常情况返回空列表。
        """
        reader = getattr(self.driver, "read_pulse_us", None)
        if reader is None or not self._enabled:
            return []
        bad = []
        for sid in self.order:
            ang = self._last_sent.get(sid)
            if ang is None:
                continue
            want = self.servos[sid].to_pulse_us(ang)
            try:
                got = reader(self.servos[sid].channel)
            except Exception:
                continue
            if got is None or abs(got - want) > tolerance_us:
                bad.append((sid, None if got is None else int(got), int(want)))
                self._write(sid, ang)
        return bad

    def snapshot(self):
        out = []
        for sid in self.order:
            s = self.servos[sid]
            out.append(dict(
                id=sid, name=s.name, channel=s.channel,
                angle=round(self._current.get(sid, 90.0) + 0.0, 1),
                target=round(self._target.get(sid, 90.0) + 0.0, 1),
                min_angle=s.min_angle, max_angle=s.max_angle,
                offset=s.offset, invert=s.invert, rate_dps=s.rate_dps,
            ))
        return out

    def error(self):
        """当前角与目标角的最大偏差（度），用于判断"到位"。"""
        m = 0.0
        for sid in self.order:
            d = abs(self._target.get(sid, 0) - self._current.get(sid, 0))
            if d > m:
                m = d
        return m

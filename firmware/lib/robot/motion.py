# -*- coding: utf-8 -*-
"""非阻塞轨迹层：MoveJ / 姿态序列。

设计要点
--------
* step(now) 是纯函数式推进，不 sleep，因此可被单元测试逐帧驱动；
* 一帧只做一次 set_target，真正的速率限制在 ServoBus，双保险；
* 轨迹时长不短于"按各轴 rate_dps 算出的最短时间"，防止多轴速度不同步产生扭曲；
* estop 时清空队列，恢复后不自动续跑（安全第一）。
"""

from core import clock


def ease_in_out(u):
    """三次 S 曲线：起步/停止速度 0，中段最快。"""
    if u <= 0.0:
        return 0.0
    if u >= 1.0:
        return 1.0
    if u < 0.5:
        return 4.0 * u * u * u
    k = -2.0 * u + 2.0
    return 1.0 - (k * k * k) / 2.0


class Move:
    __slots__ = ("start", "targets", "duration_ms", "t0", "label")

    def __init__(self, start, targets, duration_ms, label="move"):
        self.start = dict(start)
        self.targets = dict(targets)
        self.duration_ms = max(1, int(duration_ms))
        self.t0 = None
        self.label = label

    def at(self, t_ms):
        u = t_ms / float(self.duration_ms)
        e = ease_in_out(u)
        out = {}
        for sid, s in self.start.items():
            tgt = self.targets.get(sid, s)
            out[sid] = s + (tgt - s) * e
        return out


class MotionController:
    def __init__(self, bus, tick_ms=20, logger=None):
        self.bus = bus
        self.log = logger
        self.tick_ms = int(tick_ms)
        self._active = None
        self._queue = []
        self._estop = False

    # ---------- 状态 ----------
    @property
    def busy(self):
        return self._active is not None or bool(self._queue)

    @property
    def is_estop(self):
        return self._estop

    def status(self):
        return dict(
            busy=self.busy,
            estop=self._estop,
            queue=len(self._queue),
            label=self._active.label if self._active else None,
            progress=self._progress(),
        )

    def _progress(self):
        if not self._active or not self._active.t0:
            return 0.0
        t = clock.ticks_diff(clock.ticks_ms(), self._active.t0)
        p = t / float(self._active.duration_ms)
        return 1.0 if p > 1.0 else (0.0 if p < 0.0 else round(p, 3))

    # ---------- 指令 ----------
    def move_j(self, targets, duration_ms=None, queue=False, label="move"):
        """关节空间运动。targets 可只给部分关节，其余保持当前目标。"""
        if self._estop:
            return None
        # 从静止开始一段新动作前回收内存：此刻速度为 0，停一拍看不出来；
        # 留到动作中途再自动回收，舵机就会"停一下、跳一步"。
        if self._active is None and not self._queue \
                and self.bus.error() <= self.bus.deadband:
            try:
                import gc
                gc.collect()
            except Exception:
                pass
        start = {}
        final = {}
        for sid in self.bus.order:
            s = self.bus.servos[sid]
            start[sid] = self.bus.get_target(sid)
            final[sid] = s.clamp(targets.get(sid, start[sid]))
        need = 0
        for sid, ang in final.items():
            rate = self.bus.servos[sid].rate_dps
            if rate > 0:
                ms = abs(ang - start[sid]) / rate * 1000.0
                if ms > need:
                    need = ms
        dur = int(need if duration_ms is None else max(int(duration_ms), need))
        mv = Move(start, final, dur, label=label)
        if not queue:
            self._queue = []
        self._active = mv
        if self.log:
            self.log.debug("MoveJ %s %dms queue=%d" % (label, dur, len(self._queue)))
        return mv

    def enqueue(self, targets, duration_ms=None, label="move"):
        """串联动作：当前动作完成后依次执行（用于多段抓取流程）。"""
        if self._estop:
            return None
        if not self._active:
            return self.move_j(targets, duration_ms, label=label)
        start = dict(self._active.targets)
        final = {}
        for sid in self.bus.order:
            final[sid] = self.bus.servos[sid].clamp(targets.get(sid, start[sid]))
        need = 0
        for sid, ang in final.items():
            rate = self.bus.servos[sid].rate_dps
            if rate > 0:
                need = max(need, abs(ang - start[sid]) / rate * 1000.0)
        dur = int(need if duration_ms is None else max(int(duration_ms), need))
        if len(self._queue) >= 8:
            self._queue.pop(0)
        self._queue.append(Move(start, final, dur, label=label))
        return True

    def stop(self):
        self._active = None
        self._queue = []

    def estop(self):
        self._estop = True
        self.stop()
        self.bus.release_all()

    def resume(self, rehome=True):
        self._estop = False
        self.bus.resume()
        if rehome:
            self.move_j(self.bus.targets(), duration_ms=800, label="resume")

    # ---------- 推进 ----------
    def step(self, now=None):
        """推进一帧。返回 True 表示还有动作在跑。"""
        if now is None:
            now = clock.ticks_ms()
        if self._estop:
            return False
        mv = self._active
        if mv is None:
            return False
        if mv.t0 is None:
            mv.t0 = now
        t = clock.ticks_diff(now, mv.t0)
        if t >= mv.duration_ms:
            self.bus.set_targets(mv.targets)
            self._active = None
            if self._queue:
                nxt = self._queue.pop(0)
                nxt.t0 = None
                self._active = nxt
                return True
            return False
        self.bus.set_targets(mv.at(t))
        return True

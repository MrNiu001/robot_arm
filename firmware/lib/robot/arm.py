# -*- coding: utf-8 -*-
"""Arm 门面：把 舵机总线 + 运动 + 运动学 + 姿态库 组合成"一个机械臂"。

上层（HTTP API / OLED / 以后可能的 MQTT、ROS2 桥）只依赖本类的方法，
换硬件/换机构时只需替换注入的对象。
"""

from core import clock
from robot import motion as motion_mod


class Arm:
    def __init__(self, bus, motion, kinematics, poses=None, home_pose=None,
                 gripper_range=None, event_bus=None, logger=None):
        self.bus = bus
        self.motion = motion
        self.kin = kinematics
        self.poses = poses
        self.home_pose = dict(home_pose or {})
        self.gripper_range = dict(gripper_range or {"closed": 10, "open": 70})
        self.events = event_bus
        self.log = logger
        self._booted_at = clock.ticks_ms()
        self._last_cart = None
        # 先定目标再开输出：上电第一次写 PWM 就落在 HOME 上，避免"先弹到 90° 再回中"
        self.bus.set_targets(self.home_pose)
        self.bus.start()
        self._recalc()

    # ---------- 生命周期 ----------
    def boot_home(self, duration_ms=1600):
        """上电定位到 HOME。

        注意：舵机没有编码器反馈，上电时 ServoBus.start() 会直接把 HOME 的脉宽写下去，
        舵机会以自身最快速度转过去。因此 HOME 必须是机械安全的姿态，
        这里的 duration_ms 只保留给"以后接编码器后做软启动"用。
        """
        self.motion.move_j(self.home_pose, duration_ms=duration_ms, label="boot-home")
        if self.log:
            self.log.info("上电定位 HOME（无反馈，舵机直接转到安全姿态）")

    def step(self, now=None):
        """每 tick 调用：运动推进 + 总线输出 + 缓存姿态。"""
        moved = self.motion.step(now)
        self.bus.tick(now)
        if moved:
            self._recalc()
        return moved

    # ---------- 控制 ----------
    def _gc_if_idle(self):
        """机械臂从静止开始动作之前，先回收一次内存。

        回收会让控制循环停一拍（十几毫秒），但它发生在动作刚开始、速度还接近 0 的时候，
        肉眼看不出来。这样做的好处是动作过程中不容易再触发自动回收 ——
        回收若发生在动作中途，舵机会停一下再跳一步，看起来就是"一顿一顿"。
        """
        if self.motion.busy or self.bus.error() > self.bus.deadband:
            return
        try:
            import gc
            gc.collect()
        except Exception:
            pass

    def set_joints(self, angles, duration_ms=None):
        mv = self.motion.move_j(angles, duration_ms=duration_ms)
        return mv

    def stream_targets(self, angles):
        """拖动/跟随模式：直接改目标，不做轨迹插补。

        为什么不走 MoveJ：拖动时前端每 60~100ms 就发一个新值，MoveJ 每次都会
        "从当前目标重新起一条 S 曲线"，速度反复归零 → 走走停停；
        这里直接写目标，由 ServoBus 的 rate_dps 限速连续逼近，手感才跟手。
        """
        if self.motion.is_estop:
            return self.bus.targets()
        self._gc_if_idle()
        self.motion.stop()          # 丢掉未跑完的轨迹，否则下一 tick 会覆盖目标
        applied = self.bus.set_targets(angles)
        self._recalc()
        if self.events:
            self.events.publish("move", applied)
        return applied

    def jog(self, sid, delta, duration_ms=400):
        if sid not in self.bus.servos:
            raise KeyError("未知关节: %s" % sid)
        cur = self.bus.get_target(sid)
        return self.motion.move_j({sid: cur + float(delta)}, duration_ms=duration_ms, label="jog")

    def home(self, duration_ms=1500):
        return self.motion.move_j(self.home_pose, duration_ms=duration_ms, label="home")

    def gripper(self, value, duration_ms=500):
        """value: 0=闭合, 100=张开（中间连续可调）。"""
        return self.motion.move_j({"G": self._grip_angle(value)},
                                  duration_ms=duration_ms, label="gripper")

    def gripper_stream(self, value):
        """拖动夹爪滑块：直接改目标，由 rate_dps 限速，手感连续。"""
        return self.stream_targets({"G": self._grip_angle(value)})

    def _grip_angle(self, value):
        v = float(value)
        if v < 0:
            v = 0.0
        if v > 100:
            v = 100.0
        lo = self.gripper_range["closed"]
        hi = self.gripper_range["open"]
        return lo + (hi - lo) * (v / 100.0)

    def gripper_value(self):
        lo = self.gripper_range["closed"]
        hi = self.gripper_range["open"]
        span = hi - lo
        if abs(span) < 1e-6:
            return 0.0
        v = (self.bus.get_angle("G") - lo) / span * 100.0
        return round(max(0.0, min(100.0, v)), 1)

    def estop(self):
        self.motion.estop()
        self._publish("estop")

    def resume(self):
        self.motion.resume()
        self._publish("resume")

    # ---------- 姿态 ----------
    def save_pose(self, name):
        if not self.poses:
            raise RuntimeError("未启用姿态库")
        return self.poses.put(name, self.bus.targets())

    def apply_pose(self, name, duration_ms=1000):
        p = self.poses.get(name) if self.poses else None
        if not p:
            raise KeyError("姿态不存在: %s" % name)
        return self.motion.move_j(p, duration_ms=duration_ms, label="pose:%s" % name)

    def delete_pose(self, name):
        return self.poses.delete(name) if self.poses else False

    # ---------- 观测 ----------
    def _publish(self, topic, payload=None):
        if self.events:
            self.events.publish(topic, payload)

    def _recalc(self):
        try:
            self._last_cart = self.kin.fk(self.bus.angles())
        except Exception as exc:
            self._last_cart = None
            if self.log:
                self.log.throttle("fk", 5000, "运动学计算失败: %s" % exc)

    def snapshot(self, lite=False):
        usage = None
        try:
            import gc
            # 注意：这里不要 gc.collect()。它在 C3 上要 5~15ms，且 /api/state 被
            # 4~10Hz 轮询，每来一次请求就把 50Hz 控制循环打断一次，表现为拖动卡顿。
            # mem_free() 本身不做回收，代价可忽略；真要回收交给空闲时的 gc。
            usage = gc.mem_free()
        except Exception:
            usage = None
        # 流式跟随没有 Move 在跑，用"目标与当前角的最大偏差"补上"运动中"的判断
        busy = self.motion.busy or self.bus.error() > self.bus.deadband
        if lite:
            # 网页轮询专用精简格式。完整格式一次约 1.5KB，其中每轴的名称、限位、
            # 偏移等是不变的（/api/config 里已经有），每 300ms 重发一遍只会制造垃圾，
            # 触发内存回收，把 50Hz 控制循环拖出 40~80ms 的空档（动作一顿一顿）。
            # 精简后约 350B，关节数据用 [id, 当前角, 目标角] 表示。
            return dict(
                j=[[sid, round(self.bus.get_angle(sid), 1),
                    round(self.bus.get_target(sid), 1)] for sid in self.bus.order],
                cart=self._last_cart,
                busy=busy,
                estop=self.motion.is_estop,
                g=round(self.gripper_value(), 1),
                q=len(self.motion._queue),
                poses=len(self.poses.names()) if self.poses else 0,
                up=int(clock.ticks_diff(clock.ticks_ms(), self._booted_at) / 1000),
                mem=usage,
            )
        return dict(
            joints=self.bus.snapshot(),
            cart=self._last_cart,
            busy=busy,
            estop=self.motion.is_estop,
            motion=self.motion.status(),
            gripper=self.gripper_value(),
            home=self.home_pose,
            poses=self.poses.names() if self.poses else [],
            uptime_s=int(clock.ticks_diff(clock.ticks_ms(), self._booted_at) / 1000),
            mem_free=usage,
        )

    def config_view(self):
        g = self.kin.geo
        return dict(geometry=g.to_dict(),
                    gripper_range=self.gripper_range,
                    home=self.home_pose)

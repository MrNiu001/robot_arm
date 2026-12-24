# -*- coding: utf-8 -*-
"""OLED 状态页：128x64，8x8 英文字库，两行信息区 + 两条分隔线。

只读 Arm 的 snapshot()，不参与控制，因此渲染失败也不影响动作。
"""

from core import aio
from core import clock


def _fmt_uptime(s):
    """只到分钟：软件 I2C 下不必每秒重绘，秒级跳动反而制造无谓的总线负载。"""
    return "%02d:%02d" % (s // 3600, (s % 3600) // 60)


class Display:
    def __init__(self, oled, arm, system=None, version="1.0", logger=None,
                 refresh_ms=500, force_ms=5000, motion_refresh_ms=1200):
        self.oled = oled
        self.arm = arm
        self.system = system
        self.version = version
        self.log = logger
        self.refresh_ms = refresh_ms
        self.force_ms = force_ms
        self.motion_refresh_ms = motion_refresh_ms  # 运动中降刷新率（I2C 一帧要 20+ms）
        self._inverted = False
        self._sig = None            # 上次绘制的内容指纹
        self._shown_at = clock.ticks_ms()

    # ---------- 绘制 ----------
    def splash(self, line1, line2="", line3=""):
        try:
            self.oled.fill(0)
            self.oled.text(line1, 0, 12)
            if line2:
                self.oled.text(line2, 0, 30)
            if line3:
                self.oled.text(line3, 0, 44)
            self.oled.show()
        except Exception as exc:
            if self.log:
                self.log.warn("OLED splash 失败: %s" % exc)

    def _cheap_key(self):
        """极廉价的内容指纹：只取各轴整数角 + 夹爪整数百分比 + 忙碌/急停。

        为什么需要它：arm.snapshot() 一次要构造 5 个关节 dict、motion.status
        dict、poses 列表，约 2~3KB 垃圾。原来每 500ms 无条件调一次，等于每秒
        制造 ~5KB 垃圾 —— C3 空闲堆一路从 100KB 掉到 20KB 以下，就是这个原因，
        不是泄漏。先取这个只分配十几个 int 的指纹，内容没变就根本不建 snapshot。
        """
        b = self.arm.bus
        ang = []
        for sid in b.order:
            ang.append(int(b.get_angle(sid)))
        return (tuple(ang), int(self.arm.gripper_value()),
                bool(self.arm.motion.busy), bool(self.arm.motion.is_estop))

    def render(self, snap=None, force=False):
        try:
            now = clock.ticks_ms()
            elapsed = clock.ticks_diff(now, self._shown_at)
            key = None
            if snap is None:
                key = self._cheap_key()
                busy_now = key[2] or self.arm.bus.error() > self.arm.bus.deadband
                if not force:
                    # 运动/拖动时角度一直在变，按 motion_refresh_ms 降频（I2C 一帧 20+ms）
                    if busy_now and elapsed < self.motion_refresh_ms:
                        return
                    if key == self._sig and elapsed < self.force_ms:
                        return
                snap = self.arm.snapshot()
            sysinfo = {}
            if callable(self.system):
                try:
                    sysinfo = self.system() or {}
                except Exception:
                    sysinfo = {}

            # 关节角（MicroPython 的 %d 不接受 float，这里先取整）
            ang = dict((j["id"], int(j["angle"])) for j in snap.get("joints", []))
            grip = int(snap.get("gripper", 0))
            mem = snap.get("mem_free")
            mem_k = (mem // 1024) if mem is not None else None
            up = int(snap.get("uptime_s", 0))
            if snap.get("estop"):
                state = "E-STOP"
            elif snap.get("busy"):
                state = "MOVING"
            else:
                state = "READY"

            # 是否重画已经在上面用 _cheap_key() 判过了；这里只记录指纹与时间。
            # MEM/UP 这类"慢变量"靠 force_ms 兜底刷新，不参与高频比较，
            # 否则 MEM 每变 1KB 就重画一次，又把 snapshot 的分配加回来了。
            if key is not None:
                self._sig = key
            self._shown_at = now

            o = self.oled
            o.fill(0)
            # 第 0 行：标题
            o.text("DOLPHIN ARM", 0, 0)
            ver = self.version[:4]
            o.text(ver, 104, 0)

            # 第 1 行：IP
            ip = sysinfo.get("ip", "0.0.0.0")
            o.text("IP " + ip, 0, 8)
            o.hline(0, 16, 128, 1)

            o.text("A%3d B%3d C%3d" % (ang.get("A", 0), ang.get("B", 0),
                                      ang.get("C", 0)), 0, 18)
            o.text("W%3d G%3d R%3d" % (ang.get("W", 0), ang.get("G", 0),
                                      grip), 0, 26)
            o.hline(0, 35, 128, 1)

            # 状态区
            o.text("%s  C%d" % (state, sysinfo.get("clients", 0)), 0, 38)
            if mem_k is not None:
                o.text("MEM %dK" % mem_k, 0, 48)
            o.text("UP " + _fmt_uptime(up), 0, 56)

            if bool(snap.get("estop")) != self._inverted:
                self._inverted = bool(snap.get("estop"))
                o.invert(self._inverted)
            return True         # 画完了，由调用方分页刷到屏幕上
        except Exception as exc:
            if self.log:
                self.log.throttle("oled", 3000, "OLED 渲染失败: %s" % exc)

    async def show_chunked(self):
        """分页刷新：每传一页就让出一次 CPU，避免整屏 1KB 一次性占用 20 多毫秒。"""
        o = self.oled
        show_page = getattr(o, "show_page", None)
        if show_page is None:
            o.show()
            return
        for page in range(o.pages):
            show_page(page)
            await aio.sleep_ms(0)

    # ---------- 周期任务 ----------
    async def run(self):
        last = clock.ticks_ms()
        while True:
            try:
                if self.render():
                    await self.show_chunked()
            except Exception:
                pass
            await aio.sleep_ms(self.refresh_ms)
            # 保持相位，避免漂移
            now = clock.ticks_ms()
            if clock.ticks_diff(now, last) < self.refresh_ms:
                await aio.sleep_ms(self.refresh_ms - clock.ticks_diff(now, last))
            last = clock.ticks_ms()

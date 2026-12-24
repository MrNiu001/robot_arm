# -*- coding: utf-8 -*-
import unittest

import context  # noqa: F401  (设置 sys.path)
from fakes import make_bus
from robot.servo import Servo


class TestServoModel(unittest.TestCase):
    def test_clamp(self):
        s = Servo("A", "a", 0, min_angle=15, max_angle=165)
        self.assertEqual(s.clamp(0), 15)
        self.assertEqual(s.clamp(200), 165)
        self.assertEqual(s.clamp(90), 90)
        self.assertFalse(s.in_range(10))
        self.assertTrue(s.in_range(60))

    def test_pulse_mapping_edges(self):
        s = Servo("A", "a", 0, min_us=600, max_us=2400, min_angle=0, max_angle=180)
        self.assertAlmostEqual(s.to_pulse_us(0), 600)
        self.assertAlmostEqual(s.to_pulse_us(180), 2400)
        self.assertAlmostEqual(s.to_pulse_us(90), 1500)

    def test_offset_and_invert(self):
        s = Servo("A", "a", 0, min_us=600, max_us=2400, min_angle=0, max_angle=180, offset=5)
        self.assertAlmostEqual(s.to_pulse_us(90), 600 + 95 / 180.0 * 1800)
        s2 = Servo("A", "a", 0, min_us=600, max_us=2400, invert=True)
        self.assertAlmostEqual(s2.to_pulse_us(0), 2400)
        self.assertAlmostEqual(s2.to_pulse_us(180), 600)

    def test_roundtrip_pulse(self):
        s = Servo("A", "a", 0, min_us=600, max_us=2400, offset=-3.5, invert=True)
        for ang in (20, 45, 90, 120):
            us = s.to_pulse_us(ang)
            back = s.from_pulse_us(us)
            self.assertLess(abs(back - ang), 0.8, "angle=%s back=%s" % (ang, back))

    def test_apply_swaps_reversed_limits(self):
        s = Servo("A", "a", 0, min_angle=15, max_angle=165)
        s.apply({"min_angle": 170, "max_angle": 20})
        self.assertEqual(s.min_angle, 20)
        self.assertEqual(s.max_angle, 170)


class TestServoBus(unittest.TestCase):
    def test_start_writes_every_channel(self):
        pca, bus = make_bus()
        bus.set_targets({"A": 90, "B": 90, "C": 90, "W": 90, "G": 40})
        bus.start()
        for ch in range(5):
            self.assertIsNotNone(pca.pulse_of(ch))

    def test_rate_limit_per_tick(self):
        pca, bus = make_bus(tick_ms=20)
        bus.set_targets({"A": 0})          # clamp -> 15
        bus.start()
        bus.set_target("A", 165)
        start_us = pca.pulse_of(0)
        bus.tick(0)
        # 20ms × 90dps = 1.8°
        self.assertAlmostEqual(bus.get_angle("A"), 15 + 1.8, places=3)
        self.assertNotEqual(pca.pulse_of(0), start_us)

    def test_reaches_target_and_holds(self):
        pca, bus = make_bus(tick_ms=20)
        bus.set_target("A", 90)
        bus.start()
        bus.set_target("A", 140)
        t = 0
        for _ in range(60):     # 1.2s，足够走 50°（90dps 需 0.55s）
            bus.tick(t)
            t += 20
        self.assertAlmostEqual(bus.get_angle("A"), 140, places=2)
        self.assertAlmostEqual(bus.error(), 0.0, places=2)

    def test_small_final_target_written_once(self):
        pca, bus = make_bus(tick_ms=20)
        bus.set_target("A", 90)
        bus.start()
        calls = pca.calls
        bus.set_target("A", 90.3)
        bus.tick(20)
        self.assertEqual(pca.calls, calls + 1, "到位指令即使小于死区也应写一次")
        bus.tick(40)
        bus.tick(60)
        self.assertEqual(pca.calls, calls + 1, "到位后不应重复写")

    def test_intermediate_step_within_deadband_not_written(self):
        """运动中间若一帧的增量小于死区，不该写；到位时再补写一次。"""
        pca, bus = make_bus(tick_ms=20, hold_refresh_ms=0)
        bus.set_target("A", 90)
        bus.start()
        calls = pca.calls
        # 把速率改到 30dps：每拍 0.6°，小于 0.8° 死区
        bus.servos["A"].rate_dps = 30
        bus.set_target("A", 91.0)
        bus.tick(20)                       # 90 -> 90.6，增量 0.6 < 0.8
        self.assertEqual(pca.calls, calls, "中间步小于死区不应写")
        bus.tick(40)                       # 90.6 -> 91.0，到位，必写
        self.assertEqual(pca.calls, calls + 1)
        self.assertAlmostEqual(bus.get_angle("A"), 91.0, places=3)

    def test_estop_releases_outputs_and_blocks_writes(self):
        pca, bus = make_bus()
        bus.start()
        bus.release_all()
        self.assertEqual(len(pca.off), 5)
        calls = pca.calls
        bus.set_target("A", 120)
        bus.tick(20)
        self.assertEqual(pca.calls, calls, "急停期间不得写 PWM")
        bus.resume()
        self.assertTrue(bus.enabled)
        self.assertEqual(len(pca.off), 0, "恢复后应重新输出")

    def test_unknown_joint_raises(self):
        _, bus = make_bus()
        with self.assertRaises(KeyError):
            bus.set_target("Z", 90)


if __name__ == "__main__":
    unittest.main()

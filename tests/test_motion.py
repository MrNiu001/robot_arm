# -*- coding: utf-8 -*-
import unittest

import context  # noqa: F401
from fakes import make_bus
from robot.motion import MotionController, ease_in_out


class TestEase(unittest.TestCase):
    def test_endpoints_and_monotonic(self):
        self.assertEqual(ease_in_out(0.0), 0.0)
        self.assertEqual(ease_in_out(1.0), 1.0)
        last = -1
        for i in range(21):
            v = ease_in_out(i / 20.0)
            self.assertGreaterEqual(v, last)
            last = v

    def test_midpoint_half(self):
        self.assertAlmostEqual(ease_in_out(0.5), 0.5)


class TestMotionController(unittest.TestCase):
    def test_duration_respects_rate_limit(self):
        _, bus = make_bus(tick_ms=20)
        bus.set_target("A", 90)
        mc = MotionController(bus, 20)
        mv = mc.move_j({"A": 165})
        # 75° / 90dps = 833ms
        self.assertGreaterEqual(mv.duration_ms, 833)
        self.assertLessEqual(mv.duration_ms, 840)

    def test_duration_override_is_lower_bound(self):
        _, bus = make_bus(tick_ms=20)
        mc = MotionController(bus, 20)
        mv = mc.move_j({"A": 165}, duration_ms=100)
        self.assertGreaterEqual(mv.duration_ms, 833, "不允许比最快速度还短")

    def test_step_completes_and_holds_target(self):
        _, bus = make_bus(tick_ms=20)
        mc = MotionController(bus, 20)
        mc.move_j({"A": 120}, duration_ms=1000)
        t = 0
        for _ in range(80):
            mc.step(t)
            t += 20
        self.assertFalse(mc.busy)
        self.assertAlmostEqual(bus.get_target("A"), 120, places=1)

    def test_targets_are_clamped(self):
        _, bus = make_bus()
        mc = MotionController(bus, 20)
        mv = mc.move_j({"A": 200, "G": -5})
        self.assertEqual(mv.targets["A"], 165)
        self.assertEqual(mv.targets["G"], 10)

    def test_queue_runs_in_order(self):
        _, bus = make_bus()
        mc = MotionController(bus, 20)
        mc.move_j({"A": 100}, duration_ms=200, label="m1")
        mc.enqueue({"A": 140}, duration_ms=200, label="m2")
        mc.enqueue({"G": 70}, duration_ms=200, label="m3")
        labels = []
        t = 0
        for _ in range(200):
            st = mc.status()
            if st["label"] and (not labels or labels[-1] != st["label"]):
                labels.append(st["label"])
            mc.step(t)
            t += 20
        self.assertEqual(labels, ["m1", "m2", "m3"])
        self.assertFalse(mc.busy)

    def test_estop_clears_queue_and_blocks_moves(self):
        _, bus = make_bus()
        mc = MotionController(bus, 20)
        mc.move_j({"A": 100}, duration_ms=100)
        mc.estop()
        self.assertTrue(mc.is_estop)
        self.assertFalse(mc.busy)
        self.assertIsNone(mc.move_j({"A": 150}), "急停中应拒绝新动作")
        mc.resume()
        self.assertFalse(mc.is_estop)
        self.assertTrue(mc.busy, "恢复后应重新对齐当前位置")


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
import math
import unittest

import context  # noqa: F401
from robot.kinematics import Geometry, PlanarArm, KinematicsError


class TestFK(unittest.TestCase):
    def setUp(self):
        self.geo = Geometry(base_height=95, upper_len=135, fore_len=165, tool_len=75,
                            a_zero=90, b_zero=90, b_ref=0, b_sign=-1,
                            c_zero=90, c_ref=0, c_sign=1)
        self.kin = PlanarArm(self.geo)

    def test_horizontal_extension(self):
        fk = self.kin.fk({"A": 90, "B": 90, "C": 90})
        self.assertAlmostEqual(fk["r"], 375.0, places=3)
        self.assertAlmostEqual(fk["z"], 95.0, places=3)
        self.assertAlmostEqual(fk["x"], 375.0, places=3)
        self.assertAlmostEqual(fk["y"], 0.0, places=3)
        self.assertAlmostEqual(fk["yaw"], 0.0, places=3)

    def test_yaw_rotation(self):
        fk = self.kin.fk({"A": 180, "B": 90, "C": 90})
        self.assertAlmostEqual(fk["x"], 0.0, places=2)
        self.assertAlmostEqual(fk["y"], 375.0, places=2)
        self.assertAlmostEqual(fk["yaw"], 90.0, places=2)

    def test_points_count(self):
        fk = self.kin.fk({"A": 90, "B": 60, "C": 60})
        self.assertEqual(len(fk["points"]), 4)
        self.assertGreater(fk["z"], 95, "抬臂后末端应高于肩部")

    def test_tool_mode_level(self):
        self.geo.tool_mode = "level"
        fk = self.kin.fk({"A": 90, "B": 90, "C": 120})
        # 夹爪保持水平时，指尖的 z 与腕点相同
        self.assertAlmostEqual(fk["points"][3][1], fk["points"][2][1], places=3)
        self.assertGreater(fk["r"], self.geo.upper_len, "水平伸出应增加 r")


class TestIK(unittest.TestCase):
    def setUp(self):
        self.geo = Geometry(base_height=95, upper_len=135, fore_len=165, tool_len=0,
                            a_zero=90, b_zero=90, b_ref=0, b_sign=-1,
                            c_zero=90, c_ref=0, c_sign=1)
        self.kin = PlanarArm(self.geo)

    def test_roundtrip(self):
        for b, c in ((70, 100), (120, 70), (90, 130)):
            fk = self.kin.fk({"A": 90, "B": b, "C": c})
            sols = self.kin.ik_all(fk["x"], fk["y"], fk["z"])
            hit = [s for s in sols
                   if abs(s["B"] - b) < 0.5 and abs(s["C"] - c) < 0.5]
            self.assertTrue(hit, "b=%s c=%s 的解未被 ik_all 覆盖: %s" % (b, c, sols))

    def test_ik_prefers_elbow_up(self):
        fk = self.kin.fk({"A": 90, "B": 70, "C": 100})
        up = self.kin.ik(fk["x"], fk["y"], fk["z"], elbow_up=True)
        self.assertAlmostEqual(up["B"], 70, delta=0.5)

    def test_unreachable(self):
        with self.assertRaises(KinematicsError):
            self.kin.ik(1000, 0, 95)

    def test_too_close(self):
        with self.assertRaises(KinematicsError):
            self.kin.ik(0, 0, 95)


if __name__ == "__main__":
    unittest.main()

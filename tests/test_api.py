# -*- coding: utf-8 -*-
"""在 PC 上真实起一个 HTTP 服务（假驱动），用 urllib 打全套 API。

这条链路覆盖：httpd 解析 -> 路由 -> 领域对象 -> JSON 序列化。
另起一个 20ms 的控制线程模拟真机 arm_loop，让轨迹真的推进。
"""

import asyncio
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

import context  # noqa: F401
from fakes import FakePCA
from robot.servo_bus import ServoBus
from robot.servo import Servo
from robot.kinematics import Geometry, PlanarArm
from robot.motion import MotionController
from robot.poses import PoseStore
from robot.arm import Arm
from net.api import Api
from net.httpd import HttpServer
from core.config_store import ConfigStore

PORT = 18080


def _servos():
    return [
        Servo("A", "base", 0, 600, 2400, 15, 165, rate_dps=90),
        Servo("B", "upper", 1, 600, 2400, 20, 160, rate_dps=70),
        Servo("C", "fore", 2, 600, 2400, 20, 160, rate_dps=70),
        Servo("W", "wrist", 3, 600, 2400, 15, 165, rate_dps=90),
        Servo("G", "grip", 4, 600, 2300, 10, 80, rate_dps=50),
    ]


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="arm_test_")
        driver = FakePCA()
        cls.bus = ServoBus(driver, _servos(), tick_ms=20)
        geo = Geometry(95, 135, 165, 75, b_sign=-1)
        kin = PlanarArm(geo)
        motion = MotionController(cls.bus, 20)
        poses = PoseStore(os.path.join(cls.tmp, "poses.json"))
        home = {"A": 90, "B": 90, "C": 90, "W": 90, "G": 35}
        cls.arm = Arm(cls.bus, motion, kin, poses=poses, home_pose=home,
                      gripper_range={"closed": 10, "open": 70})
        cls.cfg = ConfigStore({"VERSION": "test", "DEVICE_NAME": "arm-test", "SERVOS": []},
                              path=os.path.join(cls.tmp, "config.json"))
        api = Api(cls.arm, cls.cfg, system=lambda: {"ip": "192.168.4.1", "clients": 1})
        cls.httpd = HttpServer(api.handle, www_dir=context.FW_DIR + "/www", port=PORT,
                               logger=None)
        api.httpd = cls.httpd          # 与 app.build() 一致，供 /api/diag 读连接统计
        cls.loop = asyncio.new_event_loop()

        def runner():
            asyncio.set_event_loop(cls.loop)
            cls.loop.run_until_complete(cls.httpd.start())
            cls.loop.run_forever()

        cls.thread = threading.Thread(target=runner, daemon=True)
        cls.thread.start()

        # 控制循环线程：与真机 arm_loop 一致（20ms 一帧）
        cls._stop_tick = False
        cls.ticker = threading.Thread(target=cls._tick_loop, daemon=True)
        cls.ticker.start()

        for _ in range(50):
            try:
                urllib.request.urlopen("http://127.0.0.1:%d/api/system" % PORT, timeout=1)
                break
            except Exception:
                time.sleep(0.1)

    @classmethod
    def _tick_loop(cls):
        while not cls._stop_tick:
            try:
                cls.arm.step()
            except Exception:
                pass
            time.sleep(0.02)

    @classmethod
    def tearDownClass(cls):
        cls._stop_tick = True
        try:
            asyncio.run_coroutine_threadsafe(cls.httpd.stop(), cls.loop).result(3)
        except Exception:
            pass
        cls.loop.call_soon_threadsafe(cls.loop.stop)

    # ---------- 工具 ----------
    def req(self, path, body=None, method=None):
        url = "http://127.0.0.1:%d%s" % (PORT, path)
        data = json.dumps(body).encode() if body is not None else None
        m = method or ("POST" if body is not None else "GET")
        r = urllib.request.Request(url, data=data, method=m,
                                   headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=3) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    def joints(self):
        _, s = self.req("/api/state")
        return dict((j["id"], j) for j in s["joints"])

    def wait_target(self, sid, value, timeout=4.0):
        """等控制循环把目标推到指定值（速率限制需要时间）。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            t = self.joints()[sid]["target"]
            if abs(t - value) < 0.6:
                return t
            time.sleep(0.05)
        return self.joints()[sid]["target"]

    # ---------- 用例 ----------
    def test_state(self):
        code, s = self.req("/api/state")
        self.assertEqual(code, 200)
        self.assertTrue(s["ok"])
        self.assertEqual(len(s["joints"]), 5)
        self.assertIn("cart", s)
        self.assertIn("system", s)
        self.assertEqual(s["system"]["ip"], "192.168.4.1")

    def test_config(self):
        code, c = self.req("/api/config")
        self.assertEqual(code, 200)
        self.assertEqual(len(c["servos"]), 5)
        self.assertEqual(c["order"], ["A", "B", "C", "W", "G"])
        self.assertIn("geometry", c["arm"])

    def test_move_joints(self):
        code, r = self.req("/api/joints", {"angles": {"A": 120}, "duration_ms": 400})
        self.assertEqual(code, 200, r)
        self.assertAlmostEqual(self.wait_target("A", 120), 120, delta=0.6)

    def test_stream_targets(self):
        """拖动模式：目标立即生效（不走插补），位置靠 rate_dps 连续逼近。"""
        code, r = self.req("/api/joints", {"angles": {"B": 120}, "stream": True})
        self.assertEqual(code, 200, r)
        self.assertTrue(r["stream"])
        self.assertAlmostEqual(self.joints()["B"]["target"], 120, delta=0.6)
        # duration_ms=0 等价于 stream
        code, r2 = self.req("/api/joints", {"angles": {"B": 100}, "duration_ms": 0})
        self.assertEqual(code, 200, r2)
        self.assertTrue(r2["stream"])

    def test_bad_joint(self):
        code, r = self.req("/api/joints", {"angles": {"Z": 10}})
        self.assertEqual(code, 400)
        self.assertFalse(r["ok"])

    def test_jog_clamped(self):
        self.req("/api/joints", {"angles": {"A": 160}})
        self.wait_target("A", 160)
        code, _ = self.req("/api/jog", {"joint": "A", "delta": 40, "duration_ms": 300})
        self.assertEqual(code, 200)
        self.assertAlmostEqual(self.wait_target("A", 165), 165, delta=0.6)

    def test_jog_limit_guard(self):
        code, r = self.req("/api/jog", {"joint": "A", "delta": 100})
        self.assertEqual(code, 400, r)

    def test_gripper(self):
        code, r = self.req("/api/gripper", {"value": 100})
        self.assertEqual(code, 200, r)
        self.assertAlmostEqual(self.wait_target("G", 70), 70, delta=0.6)
        code, _ = self.req("/api/gripper", {"value": 0})
        self.assertAlmostEqual(self.wait_target("G", 10), 10, delta=0.6)

    def test_home(self):
        self.req("/api/joints", {"angles": {"B": 140}})
        self.wait_target("B", 140)
        code, _ = self.req("/api/home", {"duration_ms": 500})
        self.assertEqual(code, 200)
        self.assertAlmostEqual(self.wait_target("B", 90), 90, delta=0.6)

    def test_poses_crud(self):
        code, r = self.req("/api/poses", {"action": "save", "name": "P1"})
        self.assertEqual(code, 200, r)
        _, lst = self.req("/api/poses")
        self.assertIn("P1", [p["name"] for p in lst["poses"]])

        code, _ = self.req("/api/poses", {"action": "apply", "name": "P1", "duration_ms": 300})
        self.assertEqual(code, 200)

        code, _ = self.req("/api/poses", {"action": "delete", "name": "P1"})
        self.assertEqual(code, 200)
        _, lst2 = self.req("/api/poses")
        self.assertNotIn("P1", [p["name"] for p in lst2["poses"]])

    def test_pose_missing(self):
        code, r = self.req("/api/poses", {"action": "apply", "name": "NOPE"})
        self.assertEqual(code, 404, r)

    def test_calib_and_config_save(self):
        code, r = self.req("/api/calib", {"joint": "B", "delta": 2.0})
        self.assertEqual(code, 200)
        self.assertAlmostEqual(r["offset"], 2.0, places=2)

        code, r = self.req("/api/config", {"joint": "B", "patch": {"min_angle": 30}})
        self.assertEqual(code, 200)
        self.assertEqual(self.arm.bus.servos["B"].min_angle, 30.0)

        code, r = self.req("/api/config/save", {})
        self.assertEqual(code, 200)
        self.assertTrue(os.path.exists(self.cfg.path))

    def test_estop_resume(self):
        code, r = self.req("/api/estop", {})
        self.assertEqual(code, 200, r)
        _, s = self.req("/api/state")
        self.assertTrue(s["estop"])
        code, r = self.req("/api/resume", {})
        self.assertEqual(code, 200, r)
        _, s2 = self.req("/api/state")
        self.assertFalse(s2["estop"])

    def test_ik_preview(self):
        code, r = self.req("/api/ik?x=200&y=0&z=250")
        self.assertEqual(code, 200)
        self.assertIn("reachable", r)
        if r["reachable"]:
            self.assertIn("B", r["angles"])

    def test_unknown_api(self):
        code, r = self.req("/api/nope")
        self.assertEqual(code, 404)

    def test_static_index(self):
        with urllib.request.urlopen("http://127.0.0.1:%d/" % PORT, timeout=3) as resp:
            body = resp.read().decode()
            self.assertIn("机械臂控制台", body)
            self.assertEqual(resp.headers.get("Content-Type"), "text/html; charset=utf-8")

    def test_large_static_not_truncated(self):
        """app.js 必须完整传完。

        真机上 MicroPython 的 writer.write() 在发送缓冲区（约 5.7KB）满时只写一部分，
        19KB 的 app.js 会被截断成语法错误——页面只有壳、没滑块、一只"连接中"。
        这里守住"响应长度 == 文件长度"。
        """
        import os
        path = context.FW_DIR + "/www/app.js"
        want = os.path.getsize(path)
        self.assertGreater(want, 15000)      # 确保这个回归用例真的有含金量
        with urllib.request.urlopen("http://127.0.0.1:%d/app.js" % PORT, timeout=5) as resp:
            body = resp.read()
        self.assertEqual(len(body), want)
        self.assertTrue(body.rstrip().endswith(b"})();"))

    def test_static_gzip(self):
        """浏览器声明支持 gzip 时发预压缩版本，内容解压后必须与源文件一致。

        真机上 app.js 每发 2KB 就要等对方确认一次；压缩后体积不到三分之一，
        等待次数随之减少，这是"脚本只传了一半"的主要修复手段。
        """
        import gzip
        import http.client
        import os
        import sys
        sys.path.insert(0, os.path.join(context.ROOT_DIR, "tools"))
        import build_web
        build_web.build()
        want = open(context.FW_DIR + "/www/app.js", "rb").read()
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=5)
        try:
            conn.request("GET", "/app.js", headers={"Accept-Encoding": "gzip"})
            resp = conn.getresponse()
            raw = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.getheader("Content-Encoding"), "gzip")
            self.assertLess(len(raw), len(want) * 0.6)
            self.assertEqual(gzip.decompress(raw), want)
            self.assertIn("max-age", resp.getheader("Cache-Control"))
        finally:
            conn.close()
        # 不支持 gzip 的客户端仍能拿到原始文件
        with urllib.request.urlopen("http://127.0.0.1:%d/app.js" % PORT, timeout=5) as resp:
            self.assertIsNone(resp.headers.get("Content-Encoding"))
            self.assertEqual(resp.read(), want)

    def test_state_lite(self):
        """网页轮询用的精简状态：体积必须远小于完整格式，且每轴的当前角/目标角一致。"""
        code, full = self.req("/api/state")
        self.assertEqual(code, 200)
        code, lite = self.req("/api/state?lite=1")
        self.assertEqual(code, 200)
        self.assertLess(len(json.dumps(lite)), len(json.dumps(full)) / 2.5)
        self.assertEqual(len(lite["j"]), len(full["joints"]))
        for row, joint in zip(lite["j"], full["joints"]):
            self.assertEqual(row[0], joint["id"])
            self.assertAlmostEqual(row[1], joint["angle"], places=1)
            self.assertAlmostEqual(row[2], joint["target"], places=1)
        self.assertEqual(lite["q"], full["motion"]["queue"])

    def test_diag(self):
        code, d = self.req("/api/diag")
        self.assertEqual(code, 200)
        self.assertEqual(d["version"], "test")     # CPython 没有 gc.mem_free，设备上才有
        self.assertIn("http", d)
        self.assertLessEqual(d["http"]["active"], 1)

    def test_no_slot_leak(self):
        """连续打几十个请求 + 几个半截连接后，并发计数必须回到 0。

        真机上这个计数漏掉就会一路涨到 max_conn，之后全是 503，
        看起来就是"点几下按钮之后整页卡死"。
        """
        import socket
        for _ in range(40):
            self.req("/api/state")
        half = []
        for _ in range(3):
            s = socket.create_connection(("127.0.0.1", PORT), timeout=2)
            s.sendall(b"GET /api/state HTTP/1.1\r\nHost: x\r\n")   # 故意不发完
            half.append(s)
        time.sleep(0.2)
        for s in half:
            s.close()
        time.sleep(0.5)
        code, d = self.req("/api/diag")
        self.assertEqual(code, 200)
        self.assertLessEqual(d["http"]["active"], 1, d["http"])   # 1 = 本次请求自身
        code, s = self.req("/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(len(s["joints"]), 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)


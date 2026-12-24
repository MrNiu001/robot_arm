# -*- coding: utf-8 -*-
"""REST API 层：HTTP 语义 <-> 领域对象。

路由表显式声明（method, path）-> handler，方便以后加 v2 或 WebSocket。
所有 handler 返回 (status, content_type, payload)。
"""

try:
    import ujson as json
except ImportError:
    import json

from core import errors as E


def _ok(payload, status=200):
    payload = dict(payload) if isinstance(payload, dict) else {"data": payload}
    payload["ok"] = True
    return status, "application/json", json.dumps(payload)


def _num(d, key, default=None):
    v = d.get(key, default)
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        raise E.BadRequest("参数 %s 必须是数字" % key)


class Api:
    def __init__(self, arm, config_store, system=None, logger=None):
        self.arm = arm
        self.cfg = config_store
        self.system = system or {}
        self.log = logger
        self.routes = {
            ("GET", "/api/state"): self.get_state,
            # 同一个状态接口也接受 POST：实测某些手机浏览器对"周期性 GET"
            # 会异常（请求根本发不出去），而同一时刻的 POST 完全正常。
            # 前端轮询改用 POST，就能绕开这一层。
            ("POST", "/api/state"): self.get_state,
            ("POST", "/api/_clientlog"): self.post_clientlog,
            ("GET", "/api/system"): self.get_system,
            ("GET", "/api/config"): self.get_config,
            ("POST", "/api/config"): self.update_config,
            ("POST", "/api/config/save"): self.save_config,
            ("POST", "/api/joints"): self.post_joints,
            ("POST", "/api/jog"): self.post_jog,
            ("POST", "/api/gripper"): self.post_gripper,
            ("POST", "/api/home"): self.post_home,
            ("POST", "/api/estop"): self.post_estop,
            ("POST", "/api/resume"): self.post_resume,
            ("GET", "/api/poses"): self.get_poses,
            ("POST", "/api/poses"): self.post_poses,
            ("POST", "/api/calib"): self.post_calib,
            ("GET", "/api/ik"): self.get_ik,
            ("GET", "/api/diag"): self.get_diag,
        }

    # ---------- 入口 ----------
    def post_clientlog(self, payload, query):
        """前端把自身的异常原因上报到串口，省得只能靠"页面显示什么"猜。"""
        if self.log:
            self.log.warn("前端上报: %s" % payload.get("msg"))
        return _ok(dict(received=True))

    def handle(self, method, path, query, body_raw):
        handler = self.routes.get((method, path))
        if handler is None:
            # 允许方法不匹配时给出明确提示
            for (m, p) in self.routes:
                if p == path:
                    raise E.BadRequest("该方法不被支持: %s" % method)
            raise E.NotFound("未知接口: %s" % path)
        payload = {}
        if body_raw:
            try:
                payload = json.loads(body_raw.decode())
            except Exception:
                raise E.BadRequest("请求体不是合法 JSON")
            if not isinstance(payload, dict):
                raise E.BadRequest("请求体必须是 JSON 对象")
        return handler(payload, query)

    # ---------- 状态 ----------
    def get_state(self, payload, query):
        # 网页轮询带 ?lite=1：只回每轴的"当前角/目标角"等会变化的数据，体积约为完整格式的 1/4
        lite = str(query.get("lite", "")).lower() in ("1", "true")
        snap = self.arm.snapshot(lite=lite)
        if lite:
            return _ok(snap)
        sysinfo = self._system_info()
        snap["system"] = sysinfo
        snap["version"] = self.cfg.get("VERSION", "?")
        snap["device"] = self.cfg.get("DEVICE_NAME", "arm")
        return _ok(snap)

    def get_system(self, payload, query):
        return _ok(self._system_info())

    def _system_info(self):
        base = {}
        if callable(self.system):
            try:
                base = self.system() or {}
            except Exception:
                base = {}
        elif isinstance(self.system, dict):
            base = dict(self.system)
        base.setdefault("version", self.cfg.get("VERSION", "?"))
        base.setdefault("device", self.cfg.get("DEVICE_NAME", "arm"))
        return base

    # ---------- 配置 ----------
    def get_config(self, payload, query):
        return _ok(dict(
            servos=[s.to_dict() for s in self.arm.bus.servos.values()],
            order=self.arm.bus.order,
            arm=self.arm.config_view(),
            tick_ms=self.arm.bus.tick_ms,
            wifi=dict(ssid=self.cfg.get("WIFI_SSID"),
                      password=self.cfg.get("WIFI_PASSWORD"),
                      ip=self.cfg.get("AP_IP"),
                      # 路由器密码不下发到网页；模式与路由器名只用于显示
                      mode=self.cfg.get("WIFI_MODE", "sta"),
                      sta_ssid=self.cfg.get("WIFI_STA_SSID")),
        ))

    def update_config(self, payload, query):
        """局部更新单轴参数（限位、偏移、方向、速率）。"""
        sid = payload.get("joint")
        patch = payload.get("patch") or {}
        if not sid or sid not in self.arm.bus.servos:
            raise E.BadRequest("joint 无效")
        if not isinstance(patch, dict):
            raise E.BadRequest("patch 必须是对象")
        changed = self.arm.bus.servos[sid].apply(patch)
        # 让总线把新参数立刻作用到目标上（新限位可能小于当前角）
        cur = self.arm.bus.get_target(sid)
        self.arm.bus.set_target(sid, cur)
        return _ok(dict(joint=sid, changed=changed, servo=self.arm.bus.servos[sid].to_dict()))

    def save_config(self, payload, query):
        servos = [s.to_dict() for s in self.arm.bus.servos.values()]
        self.cfg.set("SERVOS", servos)
        self.cfg.set("ARM_GEOMETRY", self.arm.kin.geo.to_dict())
        self.cfg.set("HOME_POSE", self.arm.home_pose)
        saved = self.cfg.save()
        return _ok(dict(saved=saved))

    def post_calib(self, payload, query):
        """校准：offset 为绝对值，delta 为增量（二选一）。"""
        sid = payload.get("joint")
        if not sid or sid not in self.arm.bus.servos:
            raise E.BadRequest("joint 无效")
        s = self.arm.bus.servos[sid]
        if "offset" in payload:
            s.offset = _num(payload, "offset", s.offset)
        elif "delta" in payload:
            s.offset = s.offset + _num(payload, "delta", 0.0)
        else:
            raise E.BadRequest("需要 offset 或 delta")
        return _ok(dict(joint=sid, offset=round(s.offset, 2)))

    # ---------- 运动 ----------
    def post_joints(self, payload, query):
        angles = payload.get("angles") or {}
        if not isinstance(angles, dict) or not angles:
            raise E.BadRequest("angles 必须是非空对象，例如 {\"A\":90}")
        clean = {}
        for sid, ang in angles.items():
            if sid not in self.arm.bus.servos:
                raise E.BadRequest("未知关节: %s" % sid)
            clean[sid] = _num(angles, sid)
        dur = _num(payload, "duration_ms", None)
        # 两种模式：
        #   duration_ms > 0  -> MoveJ 插补（回中、姿态、脚本用，平滑）
        #   stream=true 或 duration_ms<=0 -> 直接改目标（拖动滑块用，跟手）
        if payload.get("stream") or (dur is not None and dur <= 0):
            self.arm.stream_targets(clean)
            return _ok(dict(targets=self.arm.bus.targets(), stream=True))
        self.arm.set_joints(clean, duration_ms=int(dur) if dur else None)
        return _ok(dict(targets=self.arm.bus.targets()))

    def post_jog(self, payload, query):
        sid = payload.get("joint")
        if not sid:
            raise E.BadRequest("joint 必填")
        delta = _num(payload, "delta", 0.0)
        if abs(delta) > 45:
            raise E.BadRequest("单次 jog 幅度限制 ±45°")
        dur = _num(payload, "duration_ms", 400)
        self.arm.jog(sid, delta, duration_ms=int(dur))
        return _ok(dict(targets=self.arm.bus.targets()))

    def post_gripper(self, payload, query):
        val = _num(payload, "value", None)
        if val is None:
            raise E.BadRequest("value 必填 (0=闭合, 100=张开)")
        if payload.get("stream"):
            self.arm.gripper_stream(val)
        else:
            self.arm.gripper(val)
        return _ok(dict(gripper=self.arm.gripper_value(), stream=bool(payload.get("stream"))))

    def post_home(self, payload, query):
        dur = _num(payload, "duration_ms", 1500)
        self.arm.home(duration_ms=int(dur))
        return _ok(dict(home=self.arm.home_pose))

    def post_estop(self, payload, query):
        self.arm.estop()
        return _ok(dict(estop=True))

    def post_resume(self, payload, query):
        self.arm.resume()
        return _ok(dict(estop=False))

    # ---------- 姿态 ----------
    def get_poses(self, payload, query):
        poses = self.arm.poses.as_list() if self.arm.poses else []
        return _ok(dict(poses=poses, home=self.arm.home_pose))

    def post_poses(self, payload, query):
        action = payload.get("action", "apply")
        name = payload.get("name")
        if not name:
            raise E.BadRequest("name 必填")
        if action == "save":
            self.arm.save_pose(name)
        elif action == "apply":
            if not (self.arm.poses and self.arm.poses.get(name)):
                raise E.NotFound("姿态不存在: %s" % name)
            dur = _num(payload, "duration_ms", 1000)
            self.arm.apply_pose(name, duration_ms=int(dur))
        elif action == "delete":
            if not self.arm.delete_pose(name):
                raise E.NotFound("姿态不存在: %s" % name)
        else:
            raise E.BadRequest("action 需为 save/apply/delete")
        return _ok(dict(poses=self.arm.poses.as_list() if self.arm.poses else []))

    # ---------- 诊断 ----------
    def get_diag(self, payload, query):
        """给"用一会就卡"这类问题用的体检接口。

        浏览器直接开 http://192.168.4.1/api/diag 就能看堆、并发连接、错误计数。
        """
        out = dict(version=self.cfg.get("VERSION", "?"))
        try:
            import gc
            out["mem_free"] = gc.mem_free()
        except Exception:
            pass
        httpd = getattr(self, "httpd", None)
        if httpd is not None:
            out["http"] = dict(active=httpd._active,
                               max_conn=httpd.max_conn,
                               keepalive=httpd.keepalive_max,
                               stats=dict(httpd.stats))
            from core import aio
            out["net"] = dict(aio.stat)
        out.update(self._system_info())
        return _ok(out)

    # ---------- 逆解预览 ----------
    def get_ik(self, payload, query):
        x = float(query.get("x", 0))
        y = float(query.get("y", 0))
        z = float(query.get("z", 0))
        try:
            sols = self.arm.kin.ik_all(x, y, z)
        except Exception as exc:
            return _ok(dict(reachable=False, reason=str(exc), solutions=[]))
        # 只保留每轴都在软限位内的解
        good = []
        for s in sols:
            ok = True
            for sid in ("A", "B", "C"):
                servo = self.arm.bus.servos.get(sid)
                if servo and not servo.in_range(s[sid]):
                    ok = False
            if ok:
                good.append(s)
        if not good:
            return _ok(dict(reachable=False, reason="所有解都超出软限位", solutions=[]))
        best = good[0]
        return _ok(dict(reachable=True,
                        angles=dict((k, round(best[k], 1)) for k in ("A", "B", "C")),
                        solutions=[dict((k, round(s[k], 1)) for k in ("A", "B", "C", "elbow_up"))
                                   for s in good]))

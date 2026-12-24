# -*- coding: utf-8 -*-
"""运动学：海豚机械臂的 2D 平面模型 + 底座偏航。

本模块只用于"显示/规划建议"，控制闭环永远走关节角（限位在 Servo 内）。
原因：平行四连杆的等效连杆长度、符号与零点需要实测标定，
在没标定前用 IK 直接驱动有撞机风险。

坐标系（右手，单位 mm）：
    Z 向上，X 为 A=90° 时的正前方，Y = Z × X。
    B 轴回转中心在 (0, 0, base_height)。
"""

import math


class Geometry:
    __slots__ = ("base_height", "upper_len", "fore_len", "tool_len",
                 "a_zero", "a_sign", "b_zero", "b_ref", "b_sign",
                 "c_zero", "c_ref", "c_sign", "tool_mode")

    def __init__(self, base_height=95.0, upper_len=135.0, fore_len=165.0,
                 tool_len=75.0, a_zero=90.0, a_sign=1, b_zero=90.0, b_ref=0.0,
                 b_sign=-1, c_zero=90.0, c_ref=0.0, c_sign=1,
                 tool_mode="follow"):
        self.base_height = float(base_height)
        self.upper_len = float(upper_len)
        self.fore_len = float(fore_len)
        self.tool_len = float(tool_len)
        self.a_zero = float(a_zero)
        self.a_sign = float(a_sign)
        self.b_zero = float(b_zero)
        self.b_ref = float(b_ref)
        self.b_sign = float(b_sign)
        self.c_zero = float(c_zero)
        self.c_ref = float(c_ref)
        self.c_sign = float(c_sign)
        self.tool_mode = tool_mode

    @classmethod
    def from_dict(cls, d):
        keys = ("base_height", "upper_len", "fore_len", "tool_len",
                "a_zero", "a_sign", "b_zero", "b_ref", "b_sign",
                "c_zero", "c_ref", "c_sign", "tool_mode")
        kw = {}
        for k in keys:
            if k in d:
                kw[k] = d[k]
        return cls(**kw)

    def to_dict(self):
        return dict(base_height=self.base_height, upper_len=self.upper_len,
                    fore_len=self.fore_len, tool_len=self.tool_len,
                    a_zero=self.a_zero, a_sign=self.a_sign,
                    b_zero=self.b_zero, b_ref=self.b_ref, b_sign=self.b_sign,
                    c_zero=self.c_zero, c_ref=self.c_ref, c_sign=self.c_sign,
                    tool_mode=self.tool_mode)


class KinematicsError(ValueError):
    pass


class PlanarArm:
    def __init__(self, geo):
        self.geo = geo

    # ---------- 正解 ----------
    def fk(self, angles):
        """返回 dict：xyz、偏航、各关节角度、绘制用折线点。"""
        g = self.geo
        a_deg = (float(angles.get("A", g.a_zero)) - g.a_zero) * g.a_sign
        th1 = math.radians(g.b_ref + (float(angles.get("B", g.b_zero)) - g.b_zero) * g.b_sign)
        th2 = th1 + math.radians(g.c_ref + (float(angles.get("C", g.c_zero)) - g.c_zero) * g.c_sign)
        th3 = 0.0 if g.tool_mode == "level" else th2

        r0, z0 = 0.0, g.base_height
        r1 = g.upper_len * math.cos(th1)
        z1 = z0 + g.upper_len * math.sin(th1)
        r2 = r1 + g.fore_len * math.cos(th2)
        z2 = z1 + g.fore_len * math.sin(th2)
        r3 = r2 + g.tool_len * math.cos(th3)
        z3 = z2 + g.tool_len * math.sin(th3)

        yaw = math.radians(a_deg)
        x = r3 * math.cos(yaw)
        y = r3 * math.sin(yaw)
        return dict(
            x=x, y=y, z=z3, r=r3, yaw=a_deg,
            shoulder=math.degrees(th1), elbow=math.degrees(th2 - th1),
            points=[[0.0, z0], [r1, z1], [r2, z2], [r3, z3]],
        )

    # ---------- 逆解（实验功能，仅供"目标预览"） ----------
    def ik_planar(self, r, z, elbow_up=True):
        """平面 2R 逆解：输入夹爪安装轴位置(r, z)，输出 (th1, th2_abs)（弧度）。"""
        g = self.geo
        dz = float(z) - g.base_height
        d2 = r * r + dz * dz
        d = math.sqrt(d2)
        lo = abs(g.upper_len - g.fore_len)
        hi = g.upper_len + g.fore_len
        if d < lo + 0.5 or d > hi - 0.5:
            raise KinematicsError("目标超出生臂范围: d=%.1f, 允许 %.1f~%.1f" % (d, lo, hi))
        cos_q2 = (d2 - g.upper_len * g.upper_len - g.fore_len * g.fore_len) \
            / (2.0 * g.upper_len * g.fore_len)
        cos_q2 = min(1.0, max(-1.0, cos_q2))
        q2 = math.acos(cos_q2)
        if not elbow_up:
            q2 = -q2
        q1 = math.atan2(dz, r) - math.atan2(g.fore_len * math.sin(q2),
                                           g.upper_len + g.fore_len * math.cos(q2))
        return q1, q1 + q2

    def joint_from_planar(self, th1, th2):
        """平面角 -> 关节角（按几何参数反算，只在标定正确时可信）。"""
        g = self.geo
        b = g.b_zero + (math.degrees(th1) - g.b_ref) / g.b_sign if g.b_sign else g.b_zero
        c = g.c_zero + (math.degrees(th2 - th1) - g.c_ref) / g.c_sign if g.c_sign else g.c_zero
        return b, c

    def ik_all(self, x, y, z):
        """返回所有可达解（肘上/肘下），供上层按软限位筛选。"""
        g = self.geo
        r = math.sqrt(x * x + y * y)
        yaw = math.degrees(math.atan2(y, x))
        a = g.a_zero + yaw / g.a_sign if g.a_sign else g.a_zero
        out = []
        for up in (True, False):
            try:
                th1, th2 = self.ik_planar(r, z, up)
            except KinematicsError:
                continue
            b, c = self.joint_from_planar(th1, th2)
            out.append(dict(A=a, B=b, C=c, elbow_up=up))
        if not out:
            raise KinematicsError("目标不可达: r=%.1f z=%.1f" % (r, z))
        return out

    def ik(self, x, y, z, elbow_up=True):
        sols = self.ik_all(x, y, z)
        for s in sols:
            if s["elbow_up"] == elbow_up:
                return dict(A=s["A"], B=s["B"], C=s["C"])
        s = sols[0]
        return dict(A=s["A"], B=s["B"], C=s["C"])

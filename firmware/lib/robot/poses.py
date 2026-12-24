# -*- coding: utf-8 -*-
"""姿态库：把常用关节角组合存成命名姿态，落盘为 poses.json。

格式（版本化，便于以后迁移）：
{
  "version": 1,
  "poses": {
      "HOME": {"A": 90, "B": 90, "C": 90, "W": 90, "G": 35, "ts": 1730000000}
  }
}
"""

try:
    import ujson as json
except ImportError:
    import json

from core import clock


class PoseStore:
    def __init__(self, path=None, logger=None):
        self.path = path
        self.log = logger
        self._poses = {}
        self.load()

    def load(self):
        if not self.path:
            return
        try:
            with open(self.path, "r") as f:
                data = json.loads(f.read())
            self._poses = data.get("poses", {})
            if self.log:
                self.log.info("已加载 %d 个姿态" % len(self._poses))
        except OSError:
            self._poses = {}
        except Exception as exc:
            if self.log:
                self.log.warn("姿态文件损坏，忽略: %s" % exc)
            self._poses = {}

    def save(self):
        if not self.path:
            return False
        try:
            with open(self.path, "w") as f:
                f.write(json.dumps({"version": 1, "poses": self._poses}))
            return True
        except Exception as exc:
            if self.log:
                self.log.error("姿态保存失败: %s" % exc)
            return False

    # ---------- CRUD ----------
    def names(self):
        return sorted(self._poses.keys())

    def get(self, name):
        p = self._poses.get(name)
        if not p:
            return None
        return dict((k, v) for k, v in p.items() if k != "ts")

    def raw(self, name):
        return self._poses.get(name)

    def put(self, name, angles):
        if not name or len(name) > 16:
            raise ValueError("姿态名需 1~16 字符")
        angles = dict((str(k), float(v)) for k, v in angles.items())
        angles["ts"] = int(clock.ticks_ms()) // 1000
        self._poses[name] = angles
        self.save()
        return angles

    def delete(self, name):
        if name in self._poses:
            del self._poses[name]
            self.save()
            return True
        return False

    def as_list(self):
        out = []
        for n in self.names():
            p = self._poses[n]
            item = dict(name=n, ts=p.get("ts", 0))
            for k, v in p.items():
                if k != "ts":
                    item[k] = v
            out.append(item)
        return out

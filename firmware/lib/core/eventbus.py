# -*- coding: utf-8 -*-
"""同步发布/订阅总线，用于解耦"状态变化"与"界面/日志/网络推送"。

刻意保持同步、无队列：订阅者必须在毫秒级返回，重活自己 create_task。
"""


class EventBus:
    def __init__(self):
        self._subs = {}

    def subscribe(self, topic, cb):
        self._subs.setdefault(topic, []).append(cb)

    def unsubscribe(self, topic, cb):
        lst = self._subs.get(topic)
        if lst and cb in lst:
            lst.remove(cb)

    def publish(self, topic, payload=None):
        for cb in self._subs.get(topic, ()):
            try:
                cb(payload)
            except Exception as exc:  # 订阅者异常不能影响发布方
                print("[EventBus] subscriber error:", exc)

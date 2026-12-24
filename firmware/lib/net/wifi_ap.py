# -*- coding: utf-8 -*-
"""WiFi 热点（AP 模式）。设备端专用，本文件只在 ESP32 上 import。"""

try:
    import network
except ImportError:  # PC 单元测试 / 仿真
    network = None

from core import clock


class WifiAp:
    def __init__(self, ssid, password="", max_clients=4, ip="192.168.4.1",
                 netmask="255.255.255.0",
                 logger=None, channel=6):
        self.ssid = ssid
        self.password = password
        self.max_clients = max_clients
        self.ip = ip
        self.netmask = netmask
        self.channel = int(channel)
        self.log = logger
        self.ap = None
        self.mode = "ap"
        self._t0 = clock.ticks_ms()

    def start(self):
        if network is None:
            raise RuntimeError("当前平台没有 network 模块")
        # 1) 先把 STA 关掉。ESP32-C3 只有一路射频，STA 若处于 active 状态会在后台
        #    扫描/重连，和 AP 抢射频时间片，还会额外消耗 100mA+ 的峰值电流。
        try:
            sta = network.WLAN(network.STA_IF)
            if sta.active():
                sta.active(False)
        except Exception:
            pass

        ap = network.WLAN(network.AP_IF)
        try:
            ap.active(False)
        except Exception:
            pass
        auth = network.AUTH_WPA2_PSK if self.password else network.AUTH_OPEN
        # channel 必须在 active(True) 之前设；默认信道 1 常和家里路由器撞车。
        kw = dict(essid=self.ssid, authmode=auth, max_clients=self.max_clients,
                  channel=self.channel, hidden=False)
        if self.password:
            kw["password"] = self.password
        try:
            ap.config(**kw)
        except Exception as exc:
            # 老固件不支持 max_clients / channel，退一步只保留 SSID 与认证
            if self.log:
                self.log.warn("AP config 降级: %s" % exc)
            kw.pop("max_clients", None)
            kw.pop("channel", None)
            try:
                ap.config(**kw)
            except Exception:
                kw.pop("hidden", None)
                ap.config(**kw)
        ap.active(True)
        clock.sleep_ms(300)

        # 2) 确认真的起来了。软复位（部署/Ctrl-D）后偶发 active(True) 没生效，
        #    接口停在"半开"状态：串口照常打印"AP 已开启"，但手机搜不到或连不上。
        if not ap.active():
            if self.log:
                self.log.warn("AP 未激活，重试一次")
            try:
                ap.active(False)
                clock.sleep_ms(200)
                ap.active(True)
                clock.sleep_ms(300)
            except Exception:
                pass

        # 3) 网关/DNS 不动，用底层默认值（网关=192.168.4.1）。
        #    曾经想设成 0.0.0.0 来告诉手机"此热点不通外网"，但 ifconfig 在 active(True)
        #    之前写不生效，实际一直是默认值在跑，而串口日志证明默认值下手机能拿到 IP。
        #    排查 WiFi 期间不要动这一项，一次只改一个变量。
        self.ap = ap
        if self.log:
            info = self._describe(ap)
            self.log.info("AP 已开启: %s / ch%s / http://%s / active=%s / ifconfig=%s"
                          % (self.ssid, info.get("channel", "?"), self.ip,
                             info.get("active"), info.get("ifconfig")))
        return self.ip

    @staticmethod
    def _describe(ap):
        out = {}
        try:
            out["active"] = bool(ap.active())
        except Exception:
            pass
        try:
            out["channel"] = ap.config("channel")
        except Exception:
            pass
        try:
            out["ifconfig"] = str(ap.ifconfig())
        except Exception:
            pass
        return out

    def ensure_active(self):
        """AP 掉了就拉起来。返回当前是否 active。供健康检查任务低频调用。"""
        if not self.ap:
            return False
        try:
            if self.ap.active():
                return True
        except Exception:
            pass
        if self.log:
            self.log.warn("AP 已失效，尝试重新开启")
        self.start()
        try:
            return bool(self.ap.active())
        except Exception:
            return False

    def status(self):
        out = dict(ssid=self.ssid, ip=self.ip, active=False, clients=0, mode=self.mode)
        if not self.ap:
            return out
        try:
            out["active"] = bool(self.ap.active())
            out["ip"] = self.ap.ifconfig()[0]
        except Exception:
            pass
        try:
            st = self.ap.status("stations")
            if isinstance(st, list):
                out["clients"] = len(st)
                if st:
                    # 顺带把信号强度带出来：手机离得远/天线挡住时，
                    # 页面会表现为"打开超级慢、传一半断"，这条数字是唯一证据。
                    # 不同固件返回格式不同：新固件 (mac, rssi) 元组，老固件只有 6 字节 MAC。
                    first = st[0]
                    try:
                        if isinstance(first, (tuple, list)) and len(first) >= 2:
                            out["rssi"] = first[1]
                        elif isinstance(first, (tuple, list)) and len(first) == 1:
                            item = first[0]
                            if isinstance(item, (tuple, list)) and len(item) >= 2:
                                out["rssi"] = item[1]
                    except Exception:
                        pass
        except Exception:
            pass
        return out

    def stop(self):
        if self.ap:
            try:
                self.ap.active(False)
            except Exception:
                pass

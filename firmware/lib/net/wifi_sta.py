# -*- coding: utf-8 -*-
"""WiFi STA 模式：接入家里/实验室的路由器。设备端专用，只在 ESP32 上 import。

与 WifiAp 的对外接口保持一致（start / status / ensure_active / stop），
app.py 不关心当前是哪种模式。

为什么用 STA：AP 模式下热点没有互联网，手机（尤其开了"WLAN+ / 网络自动切换"的）
会把热点判定为"质量差"并主动断开，表现为串口里客户端数在 0/1 之间来回跳。
接入路由器后手机和板子在同一个局域网，有互联网，手机就不会再踢它。
"""

from core import clock

try:
    import network
except ImportError:  # PC 单元测试
    network = None


class WifiSta:
    def __init__(self, ssid, password="", timeout_s=15, logger=None,
                 static_ip="", netmask="255.255.255.0", gateway="",
                 hostname="dolphin-arm", power_save=False, fixed_ip=""):
        self.ssid = ssid
        self.password = password or ""
        self.timeout_s = int(timeout_s)
        self.log = logger
        self.static_ip = static_ip or ""
        self.fixed_ip = fixed_ip or ""
        self.netmask = netmask
        self.gateway = gateway or ""
        self.hostname = hostname
        self.power_save = bool(power_save)
        self.sta = None
        self.ip = "0.0.0.0"
        self.mode = "sta"
        self._last_retry = -10 ** 9
        self._retry_gap_ms = 30000
        self._udp = None
        self._peer = None
        self._peer_t = 0
        # 链路监测结果：ok/fail = 探测成功/失败次数，gaps = 中断次数，
        # gap_max_ms = 最长一次中断的毫秒数，down = 当前是否处于中断
        self.link = dict(ok=0, fail=0, gaps=0, gap_max_ms=0, down=False)

    # ---------- 启动 ----------
    def start(self, progress=None):
        """连接路由器，最多等 timeout_s 秒。成功返回 IP，失败抛 RuntimeError。

        progress(elapsed_s, state) 每 200ms 回调一次，供 OLED 显示"正在连接 n 秒"。
        """
        if network is None:
            raise RuntimeError("当前平台没有 network 模块")
        sta = network.WLAN(network.STA_IF)
        try:
            network.WLAN(network.AP_IF).active(False)
        except Exception:
            pass
        sta.active(True)
        if self.power_save is False:
            # 关闭 STA 的省电模式。默认开启时芯片大部分时间在休眠，只周期性醒来收发：
            #   * 每个请求有 100~300ms 延迟；
            #   * 更严重的是会成片丢包 —— 板子认为网页已经发出，电脑/手机却没收到，
            #     表现为"刷新两次就掉线""脚本未加载"。
            # 不同固件版本的参数名不同，逐个尝试（值 0 = 不省电）：
            #   MicroPython ESP32 v1.28 实测支持 pm=0；旧版本用 ps_mode / ps。
            done = False
            for key in ("pm", "ps_mode", "ps"):
                try:
                    sta.config(**{key: 0})
                    done = True
                    break
                except Exception:
                    continue
            if self.log:
                if done:
                    self.log.info("STA 省电模式已关闭")
                else:
                    self.log.warn("本固件不支持关闭 STA 省电模式，网页可能延迟大、偶尔丢包")
        if self.hostname:
            try:
                # 路由器后台的"已连接设备"里会显示这个名字；MicroPython 没有 mDNS，
                # 所以仍要靠 OLED/串口看 IP，或用下面的静态 IP 固定下来
                sta.config(dhcp_hostname=self.hostname)
            except Exception:
                pass
        static_ok = self._apply_static_ip(sta, "连接前")
        try:
            sta.connect(self.ssid, self.password)
        except Exception as exc:
            raise RuntimeError("connect 调用失败: %s" % exc)
        if self.static_ip and not static_ok:
            # 部分固件要求 connect 之后才能设静态 IP，这里再试一次
            self._apply_static_ip(sta, "连接后")

        t0 = clock.ticks_ms()
        while True:
            if sta.isconnected():
                break
            elapsed = clock.ticks_diff(clock.ticks_ms(), t0)
            if elapsed >= self.timeout_s * 1000:
                try:
                    sta.disconnect()
                except Exception:
                    pass
                raise RuntimeError("%d 秒内未连上路由器 %s" % (self.timeout_s, self.ssid))
            if progress:
                try:
                    progress(elapsed // 1000, self._state(sta))
                except Exception:
                    pass
            clock.sleep_ms(200)

        self.sta = sta
        try:
            self.ip = sta.ifconfig()[0]
        except Exception:
            self.ip = "0.0.0.0"
        if self.log:
            self.log.info("STA 已连接: %s / http://%s / rssi %s dBm"
                          % (self.ssid, self.ip, self._rssi(sta)))
            if self.fixed_ip and self.ip != self.fixed_ip:
                # 固定 IP 由路由器的"静态地址分配"来保证，板子只负责提醒
                self.log.info("当前 IP 由路由器分配，可能变化；建议在路由器里把 %s "
                              "绑定到 %s" % (self.hostname, self.fixed_ip))
        return self.ip

    def _apply_static_ip(self, sta, when):
        """设静态 IP（同时关闭 DHCP 客户端）。成功返回 True，失败只记日志、继续用 DHCP。"""
        if not self.static_ip:
            return False
        try:
            sta.ifconfig((self.static_ip, self.netmask, self.gateway, "0.0.0.0"))
            if self.log:
                self.log.info("静态 IP 已设置（%s）: %s" % (when, self.static_ip))
            return True
        except Exception as exc:
            # 设置过程可能只完成了一半：IP 已经被改成静态值，但 DHCP 客户端状态没变。
            # 这时板子会"自认为"占着这个 IP，而路由器还会把它分给别的设备，造成 IP 冲突
            # （现象：日志显示 STA 已连接 xxx，但局域网里其它设备访问不到板子）。
            # 所以失败后必须明确切回 DHCP，让路由器分配一个不会冲突的地址。
            try:
                sta.ifconfig("dhcp")
            except Exception:
                pass
            if self.log:
                self.log.warn("静态 IP 设置失败（%s），已切回 DHCP: %s" % (when, exc))
            return False

    @staticmethod
    def _state(sta):
        try:
            return sta.status()
        except Exception:
            return None

    @staticmethod
    def _rssi(sta):
        try:
            return sta.status("rssi")
        except Exception:
            return None

    # ---------- 运行期保活 ----------
    def ensure_active(self):
        """掉线后重连（路由器重启、信号波动）。返回当前是否已连接。

        只负责"发起"重连，不在这里等结果：状态查询走 status()。
        MicroPython 默认会自动无限重连，这里只是兜底把接口重新拉起来。
        """
        if not self.sta:
            return False
        try:
            if self.sta.isconnected():
                self.ip = self.sta.ifconfig()[0]
                return True
        except Exception:
            pass
        now = clock.ticks_ms()
        if clock.ticks_diff(now, self._last_retry) < self._retry_gap_ms:
            return False
        self._last_retry = now
        if self.log:
            self.log.warn("STA 掉线，尝试重连 %s" % self.ssid)
        try:
            if not self.sta.active():
                self.sta.active(True)
            # 已经在重连中（status 返回 STAT_CONNECTING=1000）就不再重复发 connect
            if self._state(self.sta) != 1000:
                self.sta.connect(self.ssid, self.password)
        except Exception as exc:
            if self.log:
                self.log.warn("STA 重连失败: %s" % exc)
        return False

    # ---------- 保活 ----------
    def touch_peer(self, ip):
        """HTTP 服务每接到一条连接就调用一次，记下来访设备的地址。"""
        if ip and ip != self._peer:
            self._peer = ip
            self.log and self.log.debug("STA 访客: %s" % ip)
        self._peer_t = clock.ticks_ms()

    def keepalive(self):
        """每秒发一个空 UDP 包：90 秒内有设备访问过就发给它，否则发给路由器。

        实测定位到的掉线机制（2026-12-06）：
          1. 板子只要一小段时间不发送数据，路由器就不再把发给板子的数据送过来
             （电脑/手机的请求石沉大海，ping 也不通），板子自己却认为连接正常；
          2. 电脑/手机 ping 不通板子后，会清掉"板子 IP ↔ MAC"的缓存，
             之后发出的地址查询也到不了板子，于是双方互相"看不见"，一直失联；
          3. 直到板子自己发出数据，链路才立刻恢复。
        实测：闲置一段时间后连续打开页面 10 次，30 个请求全部超时；让板子发包后
        马上恢复。所以保活必须无条件、持续地发，不能只在有访客时发。
        发送失败不报错，下次重建 socket。
        """
        if not self.sta:
            return
        peer = self._peer
        if peer is None or clock.ticks_diff(clock.ticks_ms(), self._peer_t) > 90000:
            peer = self.gateway or self.sta.ifconfig()[2]
        if not peer:
            return
        try:
            if self._udp is None:
                import socket
                self._udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._udp.sendto(b"\x00", (peer, 9))
        except Exception:
            self._udp = None

    async def watch(self):
        """后台任务：每 700ms 与路由器完成一次真实的双向通信，并记录链路中断。

        为什么用"建立 TCP 连接"而不是只发一个 UDP 包：UDP 发送只说明数据交给了
        协议栈，对方收没收到不知道；建立连接必须收到路由器的应答才算通，既能证明
        链路正常，中断时也能从串口日志看出"什么时候断、断了多久"。
        探测用异步方式，等待应答期间不会卡住机械臂的控制循环。
        """
        from core import aio
        down_t = 0
        while True:
            ok = False
            if self.sta:
                try:
                    gw = self.gateway or self.sta.ifconfig()[2]
                    r, w = await aio.loop.wait_for(aio.loop.open_connection(gw, 80), 0.8)
                    w.close()
                    ok = True
                except Exception:
                    ok = False
            self.link["ok" if ok else "fail"] += 1
            now = clock.ticks_ms()
            if ok:
                if self.link["down"]:
                    gap = clock.ticks_diff(now, down_t)
                    self.link["down"] = False
                    if gap > self.link["gap_max_ms"]:
                        self.link["gap_max_ms"] = gap
                    if self.log:
                        self.log.info("无线链路恢复（中断 %.1f 秒）" % (gap / 1000.0))
            elif not self.link["down"]:
                self.link["down"] = True
                self.link["gaps"] += 1
                down_t = now
                if self.log:
                    self.log.warn("无线链路中断（路由器不应答）")
            await aio.sleep_ms(700)

    # ---------- 观测 ----------
    def status(self):
        out = dict(ssid=self.ssid, ip=self.ip, active=False, clients=0, mode=self.mode)
        if not self.sta:
            return out
        try:
            connected = bool(self.sta.isconnected())
            out["active"] = connected
            out["clients"] = 1 if connected else 0
            if connected:
                out["ip"] = self.sta.ifconfig()[0]
                self.ip = out["ip"]
            rssi = self._rssi(self.sta)
            if rssi is not None:
                out["rssi"] = rssi
        except Exception:
            pass
        return out

    def stop(self):
        if self.sta:
            try:
                self.sta.active(False)
            except Exception:
                pass

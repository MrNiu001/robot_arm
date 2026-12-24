# -*- coding: utf-8 -*-
"""WiFi 统一入口：按配置选 STA（接路由器）或 AP（热点），STA 失败可回退热点。

用法（app.py）：
    wifi = connect(cfg, LOG, progress=cb)   # 返回 WifiSta 或 WifiAp，接口一致
    ip = wifi.ip
两种模式都提供 status() / ensure_active() / stop()。
"""

from net.wifi_ap import WifiAp
from net.wifi_sta import WifiSta


def connect(cfg, logger=None, progress=None):
    mode = str(cfg.get("WIFI_MODE", "sta")).lower()
    if mode == "ap":
        return _start_ap(cfg, logger)

    ssid = str(cfg.get("WIFI_STA_SSID", "") or "")
    if not ssid:
        # 没填路由器账号（见 firmware/secrets.example.py）：不等超时，直接开热点
        if logger:
            logger.warn("未配置 WIFI_STA_SSID，直接开热点 %s" % cfg.get("WIFI_SSID"))
        return _start_ap(cfg, logger)

    sta = WifiSta(ssid,
                  cfg.get("WIFI_STA_PASSWORD", ""),
                  timeout_s=cfg.get("WIFI_STA_TIMEOUT_S", 15),
                  logger=logger,
                  static_ip=cfg.get("WIFI_STA_STATIC_IP", ""),
                  gateway=cfg.get("WIFI_STA_GATEWAY", ""),
                  hostname=cfg.get("WIFI_STA_HOSTNAME", "dolphin-arm"),
                  power_save=cfg.get("WIFI_STA_POWER_SAVE", False),
                  fixed_ip=cfg.get("WIFI_STA_FIXED_IP", ""))
    try:
        sta.start(progress)
        return sta
    except Exception as exc:
        if logger:
            logger.error("STA 连接失败: %s" % exc)
        if not cfg.get("WIFI_FALLBACK_AP", True):
            raise
        if logger:
            logger.warn("回退到热点模式，请连 %s 后到 http://192.168.4.1 检查路由器配置"
                        % cfg.get("WIFI_SSID"))
        return _start_ap(cfg, logger)


def _start_ap(cfg, logger):
    ap = WifiAp(cfg.get("WIFI_SSID"), cfg.get("WIFI_PASSWORD"),
                cfg.get("WIFI_MAX_CLIENTS", 4),
                cfg.get("AP_IP", "192.168.4.1"),
                cfg.get("AP_NETMASK", "255.255.255.0"), logger,
                channel=cfg.get("WIFI_CHANNEL", 6))
    ap.start()
    return ap

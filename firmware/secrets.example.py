# -*- coding: utf-8 -*-
"""本地私密配置模板。

用法：把本文件复制为同目录下的 secrets.py，填入你自己的值。
secrets.py 已被 .gitignore 忽略，不会被提交；app.py 启动时用这里的同名常量覆盖 config.py 的默认值。
设备上没有 secrets.py 时也能正常运行（直接开热点）。
"""

# 接入家里的 2.4GHz 路由器（ESP32-C3 不支持 5GHz）。两项留空则直接开热点。
WIFI_STA_SSID = "YOUR_WIFI_SSID"
WIFI_STA_PASSWORD = "YOUR_WIFI_PASSWORD"

# 可选：希望板子固定使用的局域网地址。
# 正确做法是在路由器管理页做 DHCP 静态地址分配（把设备 dolphin-arm 绑定到该地址），
# 不要在板子上设置静态 IP。
WIFI_STA_FIXED_IP = "192.168.1.88"
WIFI_STA_GATEWAY = "192.168.1.1"

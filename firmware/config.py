# -*- coding: utf-8 -*-
"""设备出厂默认配置（唯一可信来源）。

设计原则
--------
1. 本文件只放"值"，不放逻辑；所有模块从构造函数接收参数，不直接 import 本文件
   （便于在 PC 上做单元测试，见 tests/）。
2. 运行期用户改动（舵机校准偏移、限位、WiFi 名称等）写入 /config.json，
   由 core/config_store.py 与本文件的默认值合并，写 flash 时不覆盖本文件。
"""

DEVICE_NAME = "DolphinArm-C3"
VERSION = "1.0.0"

# ==================== I2C 总线 ====================
# 引脚组合与 Kame 项目（同为 ESP32-C3，已实测跑通）保持一致，减少"新接线引入的新变量"：
#   PCA9685  硬件 I2C   SDA=GPIO6 / SCL=GPIO7
#   OLED     独立软件 I2C  SDA=GPIO19 / SCL=GPIO18（不占 PCA9685 总线）
# 禁用 GPIO2 / GPIO8 / GPIO9（strapping，GPIO9=BOOT），
# 禁用 GPIO20 / GPIO21（UART0，下载与日志），GPIO0 / GPIO1 留给电池分压 ADC。
I2C_ID = 0
I2C_SDA = 6
I2C_SCL = 7
I2C_FREQ = 400000  # 这条总线上只有 PCA9685，400kHz 很宽裕；异常可降到 100000

PCA9685_ADDR = 0x40
# 硬件输出使能（低有效）：初始化前先拉高关断，避免上电/写 PRESCALE 期间舵机抖动。
# 设为 None 表示 OE 硬接 GND（Kame 的做法，没有硬件门禁，只能靠软件卸力）。
PCA9685_OE = 3

# OLED 总线：默认与 PCA9685 **共用** GPIO6/7 硬件 I2C。
# 踩坑记录：ESP32-C3 的 MicroPython 固件里 GPIO18/19 被 USB-Serial/JTAG 占用，
# machine.Pin(18/19) 会直接抛 "invalid pin"，所以 Kame 那套"OLED 走 18/19 软件 I2C"
# 在 Arduino 下可行、在 MicroPython 下不可行。共用一条 400kHz 总线最省事：
# 一帧 128x64 全屏约 2.6ms，配合 ui/oled_display.py 的节流，占用可以忽略。
# 若确实要分开，把 OLED_SOFT_I2C 设为 True，并用 GPIO10 + GPIO0/1/2 之一（别用 18/19）。
OLED_SOFT_I2C = False
OLED_SDA = 10
OLED_SCL = 3
OLED_FREQ = 100000  # 仅 OLED_SOFT_I2C=True 时生效
OLED_ADDR = 0x3C
OLED_WIDTH = 128
OLED_HEIGHT = 64

# ==================== WiFi ====================
# WIFI_MODE = "sta"  -> 接入路由器（推荐）。手机和板子在同一局域网，有互联网，
#                       手机不会因为"热点无互联网"自动断开。
#             "ap"   -> 只开热点，手机直连板子（不依赖路由器）。
# STA 连不上（密码错、路由器没开、超时）且 WIFI_FALLBACK_AP=True 时自动回退到热点，
# 这时连热点打开 http://192.168.4.1 仍能操作，并可在串口日志里看到失败原因。
WIFI_MODE = "sta"
# 路由器 WiFi 名称与密码属于私密信息，不要写在这里。
# 复制 firmware/secrets.example.py 为 firmware/secrets.py 并填入你的值（secrets.py 不入库）。
# 这里留空即可：未配置时直接开热点，不会白等 15 秒。
WIFI_STA_SSID = ""  # 2.4GHz；ESP32-C3 不支持 5GHz
WIFI_STA_PASSWORD = ""
WIFI_STA_TIMEOUT_S = 15  # 上电等路由器的最长时间（秒）
WIFI_STA_HOSTNAME = "dolphin-arm"  # 路由器"已连接设备"里显示的名字
WIFI_STA_POWER_SAVE = False  # False = 关闭 WiFi 省电模式；开启会让网页传输慢几十倍
# 固定 IP：不要在板子上写死（本固件设置静态 IP 会失败，且可能造成 IP 冲突），
# 而是在路由器管理页把设备 dolphin-arm 绑定到一个固定地址（DHCP 静态地址分配）。
# 下面两个值只是示例，可在 secrets.py 里改成你自己的网段。
WIFI_STA_FIXED_IP = "192.168.1.88"
# 板子自行设置静态 IP（不建议使用）：留空用 DHCP。本固件上填写后会报 0x5001 并自动切回 DHCP。
WIFI_STA_STATIC_IP = ""
WIFI_STA_GATEWAY = "192.168.1.1"
WIFI_FALLBACK_AP = True

# ---- 热点（AP 模式 / 回退时使用）----
WIFI_SSID = "DolphinArm"
WIFI_PASSWORD = "12345678"  # 8 位以上；改成 "" 可开开放热点（不建议）
WIFI_MAX_CLIENTS = 4
WIFI_CHANNEL = 6  # 固定信道，避开家里路由器常占的信道 1；可在 1~11 之间换
AP_IP = "192.168.4.1"
AP_NETMASK = "255.255.255.0"

# ==================== 控制参数 ====================
TICK_MS = 20  # 控制周期 50Hz（与 PCA9685 PWM 频率一致）
HOLD_REFRESH_MS = 0  # 0 = 关闭。PCA9685 自己持续输出寄存器里的脉宽，重发同一个值对舵机没有作用；
                     # 寄存器被意外改写由 _health_loop 里的 verify_outputs() 回读校验兜底。
DEADBAND_DEG = 0.8  # 运动中间小于该变化量不写 I2C（到位那一下不受此限制）
# 硬件看门狗：0 = 关闭（默认）。开启后一旦主循环被中断（进 REPL、部署时进 raw REPL），
# 没人喂狗就会在超时后复位，表现为"REPL 一进去就卡死/板子自己重启"。调试稳定后再开。
WDT_TIMEOUT_MS = 0
HTTP_PORT = 80
WWW_DIR = "/www"
# 并发上限 / 空连接超时（秒）/ 每条 TCP 最多复用几个请求。
# 关键：lwIP 的 TCP 控制块（含 TIME_WAIT，要等 60 秒才释放）是有限资源。
# 如果每个请求都新建一条 TCP，"刷新几次页面"就会攒下十几条 TIME_WAIT，
# 新连接再也建不起来 —— 症状正是"刷新几次后没有样式/脚本未加载/一直打不开"。
# 所以这里开启小上限复用：浏览器拿 1~2 条 TCP 反复用，连接数下降一个数量级。
HTTP_MAX_CONN = 4
# 同时处理的请求数上限。每条在途请求都占堆（接收缓冲 + 响应体），
# 实测 6 条同时挂住时堆被挤到 3KB，其它请求直接报 500。
# 网页正常只需要 2~3 条（状态轮询 + 滑块），4 条足够；多出来的排队 2 秒再回 503。
# 空闲多久才关（秒）。原来 3 秒：浏览器 300ms 轮询一次，服务端却可能在
# 两次轮询之间把连接关掉，手机正好挑这条已关闭的 socket 发下一个 GET，
# 就变成 "net::ERR_EMPTY_RESPONSE / 设备无响应（超时）" —— 表现是
# "滑块能控、右上角一直离线"。放长到 10 秒，复用期间连接一直活着。
HTTP_IDLE_TIMEOUT = 10
# 一条 TCP 最多复用多少个请求。给足（60），避免用着用着被服务端主动关掉。
HTTP_KEEPALIVE = 60
POSE_FILE = "/poses.json"
USER_CONFIG_FILE = "/config.json"

# ==================== 舵机表 ====================
# 坐标约定：**逻辑角度 = 舵机物理角度**（180° 舵机的 90° 即 1500µs 中位）。
# HOME 统一写 90，上电回中时每个 MG996R 都转到物理中位，不会冲到两端极限。
# 历史：B/C 原来带 ±90 的 offset，用于把"参考文档的装配原点"折算成逻辑 90°；
# 实际装配与参考文档不一致时，这会让回中直接输出 600µs / 2400µs（物理极限），容易顶坏舵机。
# 现在以舵机自身物理角度为准：换装配方式只需重新核对 min_angle/max_angle。
# 网页滑块范围直接取自各轴的 min_angle/max_angle；B/C 设为 45~125（以 90 为中心对称），
# 回中位置 90 不再贴着限位边缘。
# 所有轴 offset 均为 0：逻辑角度 = 舵机物理角度，网页滑块范围就是舵机实际转动范围。
#
# id / channel        逻辑关节名 / PCA9685 通道
# min_us / max_us     机械可用脉宽（MG996R 常见 500~2500，收紧更安全）
# min_angle/max_angle 软限位（度，= 舵机物理角度），命中即钳位，绝不越界
# offset / invert     校准微调、方向取反（正常装配 offset 保持 0）
# rate_dps            速率限制（度/秒）
SERVOS = [
    dict(
        id="A",
        name="底座旋转",
        channel=0,
        min_us=600,
        max_us=2400,
        min_angle=15,
        max_angle=165,
        offset=0.0,
        invert=False,
        rate_dps=90,
    ),
    dict(
        id="B",
        name="大臂",
        channel=1,
        min_us=600,
        max_us=2400,
        min_angle=45,
        max_angle=125,
        offset=0.0,
        invert=False,
        rate_dps=70,
    ),
    dict(
        id="C",
        name="小臂",
        channel=2,
        min_us=600,
        max_us=2400,
        min_angle=45,
        max_angle=125,
        offset=0.0,
        invert=False,
        rate_dps=70,
    ),
    dict(
        id="W",
        name="腕部旋转",
        channel=3,
        min_us=600,
        max_us=2400,
        min_angle=15,
        max_angle=165,
        offset=0.0,
        invert=False,
        rate_dps=90,
    ),
    dict(
        id="G",
        name="夹爪开合",
        channel=4,
        min_us=600,
        max_us=2300,
        min_angle=0,
        max_angle=60,
        offset=0.0,
        invert=False,
        rate_dps=50,
    ),
]

# 上电/回中位置（度，= 舵机物理角度）。必须是各轴软限位内的安全姿态：竖直、夹爪半开。
HOME_POSE = {"A": 90, "B": 90, "C": 90, "W": 90, "G": 25}

# 夹爪 0~100% 对应的 G 轴角度（0=闭合，100=张开；方向不对就改 invert 或对调两值）
GRIPPER_RANGE = {"closed": 5, "open": 55}

LOG_LEVEL = "INFO"  # 日常用 INFO；排查问题时改 DEBUG（每个请求会多输出几行，增加板子负担）

# ==================== 机构几何（仅用于姿态显示，不影响控制安全） ====================
# 海豚机械臂为平行四边形连杆：B 轴驱动 BC 连杆，C 轴经四杆机构驱动 CD 连杆，
# 三角形连杆 + 上下水平连杆把夹爪姿态约束为与 BC 近似平行。
# 长度用卡尺实测后填入（docs/05_calibration.md 有测量方法）。
# b_ref/c_ref 是"逻辑角 90° 时"的平面角（度），用来把关节角换算成侧视图角度。
ARM_GEOMETRY = dict(
    base_height=95.0,  # 底座底面 -> B 轴回转中心
    upper_len=135.0,  # BC 连杆两孔距（B 轴心 -> C 轴心）
    fore_len=165.0,  # CD 连杆两孔距（C 轴心 -> 夹爪安装轴）
    tool_len=75.0,  # 夹爪安装轴 -> 指尖
    a_zero=90.0,  # A 轴角度在此值时朝向 +X
    a_sign=1,
    b_zero=90.0,  # 逻辑 90° = 装配基准
    b_ref=85.0,  # 基准位时大臂近似竖直（90° 为水平，85° 略前倾）
    b_sign=-1,  # 角度增大 -> 大臂向前倾倒（按实物方向调）
    c_zero=90.0,
    c_ref=0.0,  # 基准位时小臂与大臂共线（视觉近似，可调）
    c_sign=1,
    tool_mode="follow",  # follow=夹爪沿小臂方向；level=夹爪保持水平（平行四边形成立时）
)

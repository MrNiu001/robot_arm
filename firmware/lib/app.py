# -*- coding: utf-8 -*-
"""应用装配与启动（Composition Root）。

只有这里知道"怎么把零件拼起来"，各模块之间互不认识。
PC 端仿真/单元测试可通过 build() 注入假驱动，绕开所有硬件依赖。
"""

import sys

import config as default_config
from core import aio
from core import clock
from core.config_store import ConfigStore
from core.eventbus import EventBus
from core.logger import Logger
from hal.pca9685 import PCA9685
from net.api import Api
from net.httpd import HttpServer
from robot.arm import Arm
from robot.kinematics import Geometry, PlanarArm
from robot.motion import MotionController
from robot.poses import PoseStore
from robot.servo import Servo
from robot.servo_bus import ServoBus
from ui.oled_display import Display

LOG = Logger("app", "INFO")


def _defaults():
    """config.py 的默认值 + 本地 secrets.py 的私密配置（WiFi 账号等，不入库）。

    secrets.py 不存在时就是纯 config.py，PC 端单测/仿真不受影响。
    """
    out = {}
    for k in dir(default_config):
        if k.isupper() and not k.startswith("_"):
            out[k] = getattr(default_config, k)
    try:
        import secrets as local_secrets
    except ImportError:
        return out
    for k in dir(local_secrets):
        if k.isupper() and not k.startswith("_"):
            out[k] = getattr(local_secrets, k)
    return out


def build(cfg, driver, system=None, oled=None, logger=None):
    """组装全部组件。返回 dict，便于测试逐个取用。"""
    log = logger or LOG
    tick = cfg.get("TICK_MS", 20)

    servos = [Servo.from_dict(d) for d in cfg.get("SERVOS", [])]
    if not servos:
        raise RuntimeError("SERVOS 配置为空")

    bus = ServoBus(driver, servos,
                   tick_ms=tick,
                   hold_refresh_ms=cfg.get("HOLD_REFRESH_MS", 0),
                   deadband_deg=cfg.get("DEADBAND_DEG", 0.8),
                   logger=log)

    geo = Geometry.from_dict(cfg.get("ARM_GEOMETRY") or {})
    kin = PlanarArm(geo)
    motion = MotionController(bus, tick, log)
    poses = PoseStore(cfg.get("POSE_FILE"), log)

    arm = Arm(bus, motion, kin,
              poses=poses,
              home_pose=cfg.get("HOME_POSE") or {},
              gripper_range=cfg.get("GRIPPER_RANGE"),
              event_bus=EventBus(), logger=log)

    api = Api(arm, cfg, system=system, logger=log)
    httpd = HttpServer(api.handle,
                       www_dir=cfg.get("WWW_DIR"),
                       port=cfg.get("HTTP_PORT", 80),
                       max_conn=cfg.get("HTTP_MAX_CONN", 6),
                       idle_timeout=cfg.get("HTTP_IDLE_TIMEOUT", 3),
                       keepalive_max=cfg.get("HTTP_KEEPALIVE", 0),
                       logger=log)
    api.httpd = httpd          # 供 /api/diag 读连接统计

    ui = Display(oled, arm, system=system, version=cfg.get("VERSION", "1.0"),
                 logger=log) if oled else None
    return dict(arm=arm, api=api, httpd=httpd, ui=ui, bus=bus,
                motion=motion, poses=poses, cfg=cfg, log=log)


# ==================== 周期任务 ====================
async def arm_loop(comp, wdt=None):
    """50Hz 控制循环：推进轨迹 -> 速率限制 -> 写 PWM。

    用 ticks 计算实际耗时补偿，避免 sleep_ms 抖动累积成"越跑越慢"。

    同时记录控制节拍是否准时：正常每 20ms 一拍，舵机每拍走一步。
    某一拍被别的事情（刷屏、内存回收、处理网页请求）拖长了，舵机就停一步再跳一大步，
    看起来就是"一顿一顿"。这里统计开机以来最大的间隔，以及超过 40ms / 100ms 的拍数。
    """
    tick = comp["bus"].tick_ms
    log = comp["log"]
    stat = dict(max_ms=0, n40=0, n100=0, last_ms=0)
    comp["loop"] = stat
    last_t0 = None
    while True:
        t0 = clock.ticks_ms()
        if last_t0 is not None:
            gap = clock.ticks_diff(t0, last_t0)
            stat["last_ms"] = gap
            if gap > stat["max_ms"]:
                stat["max_ms"] = gap
            if gap > 40:
                stat["n40"] += 1
            if gap > 100:
                stat["n100"] += 1
        last_t0 = t0
        try:
            comp["arm"].step(t0)
        except Exception as exc:
            log.throttle("arm_loop", 1000, "控制循环异常: %s" % exc)
        if wdt is not None:
            try:
                wdt.feed()
            except Exception:
                pass
        spent = clock.ticks_diff(clock.ticks_ms(), t0)
        delay = tick - spent
        await aio.sleep_ms(delay if delay > 0 else 1)


async def _sysinfo_loop(comp, state):
    wifi = comp.get("wifi")
    while True:
        state["uptime_s"] = int(clock.ticks_diff(clock.ticks_ms(), state["t0"]) / 1000)
        # 每秒给最近访问过网页的设备发一个包，刷新双方的地址记录（见 WifiSta.keepalive）
        if wifi is not None and hasattr(wifi, "keepalive"):
            try:
                wifi.keepalive()
            except Exception:
                pass
        await aio.sleep_ms(1000)


async def _health_loop(comp, low_heap=45000, every_ms=15000):
    """低频健康检查：堆偏低时回收并打印"回收前 / 回收后"。

    为什么要单独开一条任务：把 gc.collect() 放在 /api/state 里会按轮询频率
    （2~4Hz）反复暂停控制循环，那是"越用越卡"的直接原因之一。

    为什么要看"回收前 -> 回收后"这两个数：
      * 回收后能回到 110KB 以上  → 只是产生垃圾太快（碎片化），不是泄漏；
      * 回收后仍然很低、且逐次走低 → 真泄漏，有对象一直被引用着没释放。
    """
    log = comp["log"]
    httpd = comp.get("httpd")
    last = None
    while True:
        await aio.sleep_ms(every_ms)
        try:
            # 这行的作用是"证明事件循环还活着"，同时给出连接层的真实现场：
            # 只要 conn 还在涨，说明 accept 循环正常，问题在前端；
            # 如果页面报没反应而 conn 不再变化，就是服务端收不进新连接了。
            if httpd is not None:
                cur = (httpd.stats["conn"], httpd.stats["done"],
                       httpd.stats["err"], httpd.stats["busy"], httpd._active,
                       httpd.stats.get("get", 0), httpd.stats.get("post", 0))
                if cur != last:
                    last = cur
                    log.info("HTTP conn=%d done=%d err=%d busy=%d active=%d get=%d post=%d"
                             % cur)
            import gc
            free = gc.mem_free()
            if free < low_heap:
                gc.collect()
                after = gc.mem_free()
                log.warn("堆偏低 %dKB，回收后 %dKB" % (free // 1024, after // 1024))
            # AP 掉线自愈：接口被底层关掉（供电跌落 / 软复位残留）时自动拉起
            wifi = comp.get("wifi")
            if wifi is not None:
                wifi.ensure_active()
            # PWM 回读校验：把 PCA9685 里实际存的脉宽与目标比对，不一致就重写。
            # 这是区分"某轴掉电是信号丢了还是电源/舵机问题"的证据：
            #   某轴掉电时这条日志没出现 -> I2C 信号没问题，查电源与舵机本身；
            #   日志出现 got=0 / FULL_OFF   -> 寄存器被改写（I2C 受扰或被误关断），查线。
            bad = comp["bus"].verify_outputs()
            if bad and log:
                log.warn("PWM 寄存器与目标不一致，已重写: %s" % bad)
        except Exception:
            pass


# ==================== 设备启动 ====================
async def amain():
    cfg = ConfigStore(_defaults(), path=default_config.USER_CONFIG_FILE, logger=LOG)
    LOG.set_level(cfg.get("LOG_LEVEL", "INFO"))

    from hal import board  # 仅设备端可导入

    i2c = board.create_i2c(cfg)
    oe = board.create_oe_pin(cfg)          # 先拉高 OE：整个初始化期间舵机不上电
    found = board.scan(i2c)
    LOG.info("PCA9685 总线(GPIO%d/%d)扫描: %s"
             % (cfg.get("I2C_SDA", 6), cfg.get("I2C_SCL", 7),
                [hex(a) for a in found]))
    if cfg.get("PCA9685_ADDR", 0x40) not in found:
        LOG.warn("未发现 PCA9685(0x40)，请检查 SDA/SCL/供电")

    driver = PCA9685(i2c, cfg.get("PCA9685_ADDR", 0x40), 50)

    oled = None
    try:
        if cfg.get("OLED_SOFT_I2C", False):
            oled_bus = board.create_oled_bus(cfg, i2c)
            oled_found = board.scan(oled_bus)
            LOG.info("OLED 总线扫描: %s" % [hex(a) for a in oled_found])
        else:
            # 共用总线时，上面那次 PCA 扫描已经把 OLED 地址一起扫出来了，不再重复扫描
            oled_bus = i2c
            oled_found = found
        if not oled_found:
            LOG.warn("I2C 总线上没有任何器件：查 SDA/SCL、VDD→3V3、共地")
        else:
            addr = cfg.get("OLED_ADDR", 0x3C)
            # 只接受常见的 OLED 地址，绝不能把 0x40（PCA9685）当成屏幕驱动
            candidates = [a for a in (0x3C, 0x3D) if a in oled_found]
            if addr not in oled_found and candidates:
                cfg.set("OLED_ADDR", candidates[0])
                LOG.warn("OLED 地址改用扫描到的 0x%02X" % candidates[0])
            elif not candidates:
                raise RuntimeError("未发现 OLED(0x3C/0x3D)，扫描结果 %s"
                                   % [hex(a) for a in oled_found])
        oled = board.create_oled(oled_bus, cfg)
    except Exception as exc:
        LOG.warn("OLED 初始化失败（继续运行）: %s" % exc)

    wifi = None
    ip = "0.0.0.0"

    def _wifi_progress(elapsed_s, state):
        """等路由器期间在 OLED 上显示进度，让用户知道板子没死。"""
        if not oled:
            return
        try:
            oled.fill(0)
            oled.text("WiFi connecting", 0, 0)
            oled.text(str(cfg.get("WIFI_STA_SSID", ""))[:21], 0, 10)
            oled.text("wait %ds  st %s" % (elapsed_s, state), 0, 20)
            oled.text("then fallback AP:", 0, 40)
            oled.text(str(cfg.get("WIFI_SSID", "")), 0, 50)
            oled.show()
        except Exception:
            pass

    try:
        from net import wifi as wifi_mod
        wifi = wifi_mod.connect(cfg, LOG, progress=_wifi_progress)
        ip = wifi.ip
    except Exception as exc:
        LOG.error("WiFi 启动失败: %s" % exc)

    state = dict(t0=clock.ticks_ms(), uptime_s=0, ip=ip)
    # comp 在 system_info 定义之后才创建，用这个间接引用让 /api/system 能读到控制节拍统计
    comp_ref = {}
    # AP 的 station 列表查询很贵（每次 allocate 一组 tuple）。/api/state 被 2~4Hz 轮询，
    # 每次都查就是持续制造垃圾对象 —— 放到 3 秒一查，够用且明显省内存。
    wifi_cache = dict(at=-1000000, val={})

    def system_info():
        info = dict(ip=state.get("ip", ip), uptime_s=state.get("uptime_s", 0))
        loop = comp_ref.get("comp", {}).get("loop") if comp_ref.get("comp") else None
        if loop:
            info["loop_max_ms"] = loop["max_ms"]
            info["loop_n40"] = loop["n40"]
            info["loop_n100"] = loop["n100"]
        if wifi:
            now = clock.ticks_ms()
            if clock.ticks_diff(now, wifi_cache["at"]) >= 3000:
                val = {}
                try:
                    st = wifi.status()
                    val = dict(clients=st.get("clients", 0),
                               ssid=st.get("ssid"),
                               rssi=st.get("rssi"),
                               wifi_active=st.get("active"),
                               wifi_mode=st.get("mode", "ap"))
                    # STA 重连后 DHCP 可能换 IP，以接口上的实际值为准
                    if val["wifi_active"] and st.get("ip"):
                        state["ip"] = st["ip"]
                except Exception:
                    val = {}
                wifi_cache["at"] = now
                wifi_cache["val"] = val
                # 客户端数变化时打一行：手机到底连上没有、信号多强，看这行最省事
                n = val.get("clients", 0)
                if n != wifi_cache.get("last_n", -1):
                    wifi_cache["last_n"] = n
                    LOG.info("WiFi(%s) 客户端数: %d (RSSI %s dBm)"
                             % (val.get("wifi_mode", "?"), n, val.get("rssi", "-")))
            info.update(wifi_cache["val"])
        return info

    comp = build(cfg, driver, system=system_info, oled=oled, logger=LOG)
    comp_ref["comp"] = comp
    comp["wifi"] = wifi          # 供健康检查任务做"AP 掉线自愈"
    if wifi is not None and comp.get("httpd") is not None:
        comp["httpd"].on_peer = getattr(wifi, "touch_peer", None)   # 记录来访设备，供 WiFi 保活

    # 先画启动页，再回中：让用户知道"板子活着"
    if comp["ui"]:
        comp["ui"].splash("DolphinArm C3", "%s:%s" % (wifi.mode if wifi else "no", ip),
                          "http://" + ip)
    LOG.info("机构几何: %s" % comp["arm"].kin.geo.to_dict())

    # 初始化完成后再接通舵机输出：此前所有 PWM 写入都被 OE 挡在门外
    if oe:
        oe.value(0)
        LOG.info("OE 使能，舵机输出已接通")

    comp["arm"].boot_home(duration_ms=1800)

    await comp["httpd"].start()
    LOG.info("浏览器打开 http://%s 开始操作" % ip)

    wdt = board.create_wdt(cfg.get("WDT_TIMEOUT_MS", 0))
    tasks = [aio.create_task(arm_loop(comp, wdt)),
             aio.create_task(_sysinfo_loop(comp, state)),
             aio.create_task(_health_loop(comp))]
    if comp["ui"]:
        tasks.append(aio.create_task(comp["ui"].run()))
    wifi = comp.get("wifi")
    if wifi is not None and hasattr(wifi, "watch"):
        tasks.append(aio.create_task(wifi.watch()))   # STA：每秒与路由器通信一次，防掉线
    LOG.info("系统就绪，共 %d 个后台任务" % len(tasks))
    try:
        import gc
        gc.collect()
        LOG.info("堆基线 %dKB（OLED 上的 MEM 会围绕这个数波动）" % (gc.mem_free() // 1024))
    except Exception:
        pass

    while True:
        await aio.sleep_ms(1000)


def _print_exc(exc):
    try:
        sys.print_exception(exc)
    except Exception:
        print("异常:", exc)


def _safe_off():
    """异常/中断时卸力：有 OE 就硬件关断（I2C 挂了也有效），没有才退回软件关断。"""
    try:
        from hal import board
        from core.config_store import ConfigStore as _CS
        cfg = _CS(_defaults(), path=default_config.USER_CONFIG_FILE, logger=LOG)
        oe = board.create_oe_pin(cfg)
        if oe:
            oe.value(1)
            LOG.warn("已拉高 OE，硬件关断舵机输出")
            return
        driver = PCA9685(board.create_i2c(cfg), cfg.get("PCA9685_ADDR", 0x40), 50)
        driver.off_all()
        LOG.warn("已关断全部 PWM 输出（异常保护）")
    except Exception:
        pass


def main():
    try:
        aio.run(amain())
    except KeyboardInterrupt:
        print("用户中断，退出。")
        _safe_off()
    except Exception as exc:
        _print_exc(exc)
        # 尽力让舵机卸力，避免带着上一个目标一直顶在机械限位上
        _safe_off()
        raise

# -*- coding: utf-8 -*-
"""板级初始化：I2C、OLED、OE、看门狗。只有这里 import machine。"""

from machine import I2C, Pin, WDT


def create_i2c(cfg):
    """PCA9685 用的硬件 I2C（默认 SDA=GPIO6 / SCL=GPIO7）。"""
    return I2C(cfg.get("I2C_ID", 0),
               scl=Pin(cfg.get("I2C_SCL", 7)),
               sda=Pin(cfg.get("I2C_SDA", 6)),
               freq=cfg.get("I2C_FREQ", 400000))


def create_oled_bus(cfg, i2c=None):
    """OLED 总线：默认独立软件 I2C；OLED_SOFT_I2C=False 时复用硬件 I2C。

    ESP32-C3 只有 1 个 I2C 控制器，第二条只能软件模拟，
    所以独立总线固定跑 100kHz（软件 I2C 再高会不稳，也更吃 CPU）。
    """
    if not cfg.get("OLED_SOFT_I2C", True):
        return i2c if i2c is not None else create_i2c(cfg)
    from machine import Pin as _Pin
    from machine import SoftI2C
    return SoftI2C(scl=_Pin(cfg.get("OLED_SCL", 18)),
                   sda=_Pin(cfg.get("OLED_SDA", 19)),
                   freq=cfg.get("OLED_FREQ", 100000))


def create_oe_pin(cfg):
    """PCA9685 的 OE（低有效）。返回 Pin 或 None。

    构造时即置 1（关断输出）：MCU 启动、写 PRESCALE 期间舵机不会收到半截 PWM。
    需要真正输出时再 value(0)；异常保护时 value(1) 可硬件卸力。
    """
    num = cfg.get("PCA9685_OE")
    if num is None:
        return None
    try:
        return Pin(num, Pin.OUT, value=1)
    except Exception:
        return None


def scan(i2c):
    try:
        return i2c.scan()
    except Exception:
        return []


def create_oled(i2c, cfg):
    from hal.ssd1306 import SSD1306
    return SSD1306(i2c, addr=cfg.get("OLED_ADDR", 0x3C),
                   width=cfg.get("OLED_WIDTH", 128),
                   height=cfg.get("OLED_HEIGHT", 64))


def create_wdt(timeout_ms=8000):
    """看门狗。timeout_ms <= 0 表示关闭。

    关闭是有意的默认：看门狗一旦开启，主循环被 Ctrl-C 打断（进 REPL、部署时进 raw REPL）
    就没人喂狗，超时即复位，表现出来就是"REPL 一进就卡死"。
    """
    if not timeout_ms or timeout_ms <= 0:
        return None
    try:
        return WDT(timeout=timeout_ms)
    except Exception:
        return None

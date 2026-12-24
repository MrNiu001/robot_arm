# MicroPython 启动脚本：只做"尽早释放内存 / 关掉无用的 esp 调试输出"。
# 真正的初始化在 main.py -> lib/app.py 里做（便于异常时统一保护舵机）。
import gc

gc.collect()
try:
    import esp
    esp.osdebug(None)
except ImportError:
    pass

try:
    import machine
    # ESP32-C3 默认 160MHz；固定下来避免某些固件跑 80MHz 导致 WiFi 延迟升高
    machine.freq(160000000)
except Exception:
    pass

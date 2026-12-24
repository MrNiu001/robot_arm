# -*- coding: utf-8 -*-
"""asyncio 兼容层：设备上用 uasyncio，PC 上用标准 asyncio。

对外统一暴露：
    loop               底层模块（需要冷门 API 时用）
    sleep_ms(ms)        协程
    create_task(coro)
    start_server(cb, host, port)
    run(coro)
"""

import sys

from core import clock

if sys.implementation.name == "micropython":
    import uasyncio as loop
    _HAS_SLEEP_MS = True
else:
    import asyncio as loop
    _HAS_SLEEP_MS = False

# 直接转发常用入口，避免上层写 "aio.loop.xxx" 这种绕法
create_task = loop.create_task
start_server = loop.start_server
run = loop.run

# 网络写入耗时统计：w_max = 开机以来最长一次同步写 socket 的毫秒数
stat = dict(w_max=0)


async def sleep_ms(ms):
    if _HAS_SLEEP_MS:
        await loop.sleep_ms(ms)
    else:
        await loop.sleep(ms / 1000.0)


async def wait_for(awaitable, timeout_s):
    """带超时的等待（秒）。用于给"读了请求行却不再说话的连接"设上限。"""
    return await loop.wait_for(awaitable, timeout_s)


async def awrite(writer, data, timeout_s=3, chunk=1024, pace_ms=2, flush_every=4):
    """把 data 完整写出去。

    实测（mpremote 在板上跑 probe）：这个固件的 StreamWriter.write() 返回 None，
    数据是进内部缓冲区、由 drain() 真正推上 TCP。所以：
      * 不能靠 write() 的返回值判断进度（它永远 None）；
      * 也不能一次性 write 20KB 再 drain —— 缓冲区在堆里长到 20KB，
        并发几条连接就把 90KB 的堆吃掉一大半，碎片化立刻恶化；
      * 更不能"drain 超时就吞掉继续写" —— 对端不收时缓冲无限长，
        连接吊死、堆一路往下掉，正是"卡死 + 堆偏低"的现场。
    对策：1KB 一段、每段让出 2ms，每 4KB 排空一次；**drain 超时直接抛出**，
    让上层关连接，宁可让浏览器重试一次，也不要把缓冲撑爆。
    排空超时从 8 秒降到 3 秒：对端已经放弃的连接（浏览器在服务端关连接的瞬间
    发了请求）会在这里挂满 8 秒，期间它占着并发名额和堆；几条这样的请求同时挂着，
    堆就被挤到几 KB，其它请求开始报 500。3 秒足够慢链路上的小响应发完。
    """
    mv = memoryview(data)
    n = len(mv)
    off = 0
    since_flush = 0
    drain = getattr(writer, "drain", None)
    while off < n:
        piece = mv[off:off + chunk]
        try:
            # 写 socket 是同步操作：它若卡住，整个事件循环（含 50Hz 控制循环）一起停。
            # 记录最长一次写用了多久，用来判断"动作一顿一顿"是不是网络发送造成的。
            tw = clock.ticks_ms()
            writer.write(piece)
            dw = clock.ticks_diff(clock.ticks_ms(), tw)
            if dw > stat["w_max"]:
                stat["w_max"] = dw
        except OSError:
            # 内部缓冲也可能抛：当作"对端不收"，直接认输
            raise OSError("send failed")
        off += len(piece)
        since_flush += len(piece)
        await sleep_ms(pace_ms)
        if drain is not None and since_flush >= chunk * flush_every:
            since_flush = 0
            await loop.wait_for(drain(), timeout_s)
    if drain is not None and since_flush:
        await loop.wait_for(drain(), timeout_s)

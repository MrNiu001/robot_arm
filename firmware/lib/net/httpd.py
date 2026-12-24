# -*- coding: utf-8 -*-
"""极简异步 HTTP 服务器（只实现本项目需要的能力）：

* GET/POST + Content-Length 请求体
* /api/* 交给注入的 handler（同步函数，返回 (status, content_type, payload)）
* 其它路径当作静态文件，从 www_dir 读，默认 index.html
* 每个连接一个协程；AP 最多 4 个客户端，这里再加一道并发上限
* /api/* 支持 keep-alive（一条 TCP 复用最多 8 个请求），静态资源一次取完即关

不引入第三方 Web 框架：ESP32-C3 只有单核 + 有限内存，可控性优先。
"""

from core import aio
from core import clock

try:
    import os
except ImportError:      # 极端精简固件
    os = None

_CTYPE = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}

_REASONS = {200: "OK", 204: "No Content", 400: "Bad Request", 404: "Not Found",
            405: "Method Not Allowed", 409: "Conflict", 413: "Payload Too Large",
            500: "Internal Server Error", 503: "Service Unavailable"}


def _ctype_for(name):
    idx = name.rfind(".")
    if idx < 0:
        return "application/octet-stream"
    return _CTYPE.get(name[idx:].lower(), "application/octet-stream")


def _exists(path):
    try:
        os.stat(path)
        return True
    except Exception:
        return False


def parse_query(qs):
    out = {}
    if not qs:
        return out
    for pair in qs.split("&"):
        if not pair:
            continue
        k, sep, v = pair.partition("=")
        if not sep:
            continue
        out[_unescape(k)] = _unescape(v)
    return out


def _unescape(s):
    s = s.replace("+", " ")
    if "%" not in s:
        return s
    out = []
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "%" and i + 2 < n:
            try:
                out.append(chr(int(s[i + 1:i + 3], 16)))
                i += 3
                continue
            except ValueError:
                pass
        out.append(ch)
        i += 1
    return "".join(out)


class HttpServer:
    def __init__(self, handler, www_dir="/www", port=80, logger=None,
                 max_conn=6, max_body=2048, idle_timeout=3, keepalive_max=0):
        self.handler = handler
        self.www_dir = www_dir.rstrip("/") if www_dir else None
        self.port = port
        self.log = logger
        self.max_conn = max_conn
        self.max_body = max_body
        self.idle_timeout = idle_timeout   # 秒：空连接必须在这一时限内说话
        # 0 = 每个请求一条 TCP（默认）。非 0 时允许复用，但**不要开大**：
        # ESP32 的 lwIP 默认只有 10 个 socket，浏览器一家会占 6 条；
        # 复用会把空闲连接一直攥在手里，把 socket 池耗尽后 accept 抛错、
        # 监听任务直接死掉（表现：页面突然永久"连接中"，板子还在跑）。
        self.keepalive_max = int(keepalive_max)
        self._active = 0
        self._server = None
        self.on_peer = None   # 可选回调：on_peer(ip)，每来一条连接调用一次
        # 不超过这个大小的静态文件一次性写出、只等对方确认一次。
        # 预压缩后 html/js/css 都在 8KB 以内，原来"每 2KB 确认一次"在 STA 省电模式下
        # 每次要等 100~300ms，23KB 的 app.js 要等 12 次，任何一次超时脚本就只剩一半。
        self.small_file = 8192
        self.stats = dict(conn=0, done=0, err=0, busy=0, get=0, post=0, h_max=0, h_last=0)

    async def start(self):
        self._server = await aio.start_server(self._client, "0.0.0.0", self.port)
        if self.log:
            self.log.info("HTTP 服务已启动 :%d" % self.port)

    async def stop(self):
        if self._server:
            try:
                self._server.close()
                await self._server.wait_closed()
            except Exception:
                pass
            self._server = None

    @staticmethod
    def _no_delay(writer):
        """关闭 Nagle 算法：小响应立即发出，不再等对端的延迟确认。"""
        try:
            sock = writer.get_extra_info("socket")
            if sock is not None:
                # 6 = IPPROTO_TCP，1 = TCP_NODELAY（用数字，MicroPython 不一定导出这两个常量）
                sock.setsockopt(6, 1, 1)
        except Exception:
            pass

    # ---------- 连接处理 ----------
    async def _client(self, reader, writer):
        self.stats["conn"] += 1
        self._no_delay(writer)
        # 记下来访设备的地址，供 WiFi 保活使用（见 WifiSta.touch_peer）
        if self.on_peer is not None:
            try:
                peer = reader.get_extra_info("peername") or writer.get_extra_info("peername")
                if peer:
                    self.on_peer(peer[0])
            except Exception:
                pass
        try:
            await self._handle(reader, writer)
            self.stats["done"] += 1
        except Exception as exc:
            self.stats["err"] += 1
            if self.log:
                self.log.throttle("http_err", 2000, "HTTP 处理异常: %s" % exc)
            try:
                await self._send(writer, 500, "text/plain", b"internal error")
            except Exception:
                pass
        finally:
            await self._close(writer)

    async def _handle(self, reader, writer):
        # 默认每个请求一条 TCP：延迟由"前端单飞 + 合并"解决，不靠抢连接复用。
        # 复用只在 keepalive_max>0 时启用（PC 仿真/调试可用），设备端保持关闭，
        # 避免把 lwIP 的 socket 池据为己有。
        if self.keepalive_max <= 0:
            await self._one(reader, writer, allow_keep=False)
            return
        for _ in range(self.keepalive_max):
            if not await self._one(reader, writer):
                return

    async def _one(self, reader, writer, allow_keep=True):
        """处理一个请求。返回 True 表示连接还可以继续复用。"""
        # 浏览器会预留"预连接"套接字且迟迟不发请求。先等请求行（带超时），
        # 空连接只占一个协程、很快被回收，不会挤占下面的并发名额。
        try:
            line = await aio.wait_for(reader.readline(), self.idle_timeout)
        except Exception:
            # 空闲超时被主动关闭。如果手机端正巧挑这条连接发下一个请求，
            # 它看到的就是"连接被重置/空响应"。所以这个超时值必须远大于轮询间隔。
            if self.log:
                self.log.debug("空闲 %ds 无请求，关闭连接" % self.idle_timeout)
            return False
        if not line:
            return False
        try:
            parts = line.decode().split()
            method, target = parts[0], parts[1]
        except Exception:
            await self._send(writer, 400, "text/plain", b"bad request line")
            return False
        # 按方法计数：判断"轮询的 GET 到底有没有到板子"，看这两个数最可靠
        if method == "GET":
            self.stats["get"] += 1
        elif method == "POST":
            self.stats["post"] += 1

        # 名额满了不要立刻回 503。浏览器打开一个页面会并行开 5~6 条连接
        # （html/css/js/favicon/预连接），原来第 7 条直接吃 503：
        # 命中 css 就是"没有样式"，命中 js 就是"脚本未加载"。
        # 这里先等最多 2 秒，等别人让出名额再正常处理。
        waited = 0
        while self._active >= self.max_conn and waited < 2000:
            await aio.sleep_ms(20)
            waited += 20
        if self._active >= self.max_conn:
            # 真挤不进去了才回忙，并用 JSON：浏览器端能翻译成人话
            self.stats["busy"] += 1
            await self._send(writer, 503, "application/json",
                             b'{"ok": false, "error": "busy"}')
            return False

        self._active += 1
        try:
            clen = 0
            conn_close = False
            gzip_ok = False
            while True:
                h = await aio.wait_for(reader.readline(), self.idle_timeout)
                if not h or h == b"\r\n" or h == b"\n":
                    break
                try:
                    key, _, val = h.decode().partition(":")
                    key = key.strip().lower()
                    val = val.strip()
                    if key == "content-length":
                        clen = int(val)
                    elif key == "connection" and "close" in val.lower():
                        conn_close = True
                    elif key == "accept-encoding" and "gzip" in val.lower():
                        gzip_ok = True
                except Exception:
                    continue

            body = b""
            if clen > 0:
                if clen > self.max_body:
                    await self._send(writer, 413, "text/plain", b"too large")
                    return False
                # 带超时：客户端声明了 Content-Length 却不再发数据（手机切后台、
                # WiFi 掉线）时，这里原来会永久阻塞并占住一个并发名额；
                # 攒够几个这样的"僵尸请求"，整个服务就再也接不进新连接了。
                try:
                    body = await aio.wait_for(reader.read(clen), self.idle_timeout) or b""
                except Exception:
                    return False
                if len(body) < clen:
                    return False

            path, _, qs = target.partition("?")
            query = parse_query(qs)
            if self.log:
                self.log.debug("%s %s" % (method, path))

            if path.startswith("/api"):
                try:
                    # 处理函数是同步执行的：它跑多久，50Hz 控制循环就被挡多久
                    th = clock.ticks_ms()
                    status, ctype, payload = self.handler(method, path, query, body)
                    dh = clock.ticks_diff(clock.ticks_ms(), th)
                    if dh > self.stats.get("h_max", 0):
                        self.stats["h_max"] = dh
                    self.stats["h_last"] = dh
                except Exception as exc:
                    status_code = getattr(exc, "status", 500)
                    status, ctype, payload = self._error_body(status_code, exc)
                if not isinstance(payload, (bytes, bytearray)):
                    payload = str(payload).encode()
                # 复用只在显式开启时生效
                keep = bool(allow_keep) and self.keepalive_max > 0 and not conn_close
                await self._send(writer, status, ctype, payload, keep=keep)
                return keep

            # 静态资源也允许复用：一次页面加载本来要开三四条 TCP，
            # 每条关闭后都会在 lwIP 里留几十秒的 TIME_WAIT，
            # 刷新几次就把连接块耗光（症状：没有样式 / 脚本未加载 / 打不开）。
            keep_static = bool(allow_keep) and self.keepalive_max > 0 and not conn_close
            ok = await self._serve_static(writer, path, keep=keep_static,
                                          gzip_ok=gzip_ok)
            return keep_static and ok
        finally:
            self._active -= 1

    def _error_body(self, code, exc):
        from core import errors as err_mod
        # 延迟 import 避免循环依赖
        try:
            import ujson as json
        except ImportError:
            import json
        status = code if code in _REASONS else 500
        return status, "application/json", json.dumps(
            {"ok": False, "error": str(exc) or "error"})

    # ---------- 静态资源 ----------
    async def _serve_static(self, writer, path, keep=False, gzip_ok=False):
        """返回 True 表示整份发完、且响应头声明 keep-alive 与调用方一致。

        注意返回值必须和响应头里的 Connection 对齐：头里写 close 却把连接留着
        是典型的"半条僵尸连接"——浏览器关掉它，服务端还以为能复用，
        要白等一个 idle_timeout 才释放。

        浏览器支持 gzip 且存在同名 .gz（由 tools/build_web.py 预先生成）时发压缩版，
        体积约为原来的三分之一。js/css 的地址带版本号（?v=N），可以让浏览器缓存一天；
        index.html 不缓存，保证每次都拿到最新的版本号。
        """
        if not self.www_dir:
            await self._send(writer, 404, "text/plain", b"not found")
            return False
        if path == "/" or path == "":
            path = "/index.html"
        if ".." in path:
            await self._send(writer, 400, "text/plain", b"bad path")
            return False
        full = self.www_dir + path
        is_text = path.endswith((".html", ".js", ".css"))
        gz = False
        if gzip_ok and is_text and _exists(full + ".gz"):
            full = full + ".gz"
            gz = True
        # 关键：静态文件不整块读进内存，而是"先发头、再按 2KB 流式发体"。
        # 20KB 的 app.js 整块读 20KB + 内部发送缓冲再 20KB，在 90KB 的堆上
        # 峰值就是几十 KB，GC 一停几百毫秒，弱信号下直接卡死。
        # 压缩后文件很小（< 8KB），改为一次写出、只排空一次，减少等待次数。
        try:
            size = os.stat(full)[6]
        except OSError:
            await self._send(writer, 404, "text/plain", b"not found")
            return False
        if self.log:
            self.log.debug("静态 %s %dB%s" % (path, size, " gz" if gz else ""))
        cache = "no-cache" if path.endswith(".html") else "public, max-age=86400"
        extra = "Content-Encoding: gzip\r\nVary: Accept-Encoding\r\n" if gz else ""
        t0 = clock.ticks_ms()
        sent = 0
        try:
            await self._send_head(writer, 200, _ctype_for(path), size,
                                  cache=cache, keep=keep, extra=extra)
            with open(full, "rb") as f:
                if size <= self.small_file:
                    piece = f.read()
                    # 每段 256 字节：无线链路上大帧容易丢，小帧明显更稳（实测见 docs）。
                    await aio.awrite(writer, piece, timeout_s=12, chunk=256, flush_every=16)
                    sent += len(piece)
                else:
                    while sent < size:
                        piece = f.read(2048)
                        if not piece:
                            break
                        # 每 8KB 才排空一次（原来每 2KB）：排空等待次数越多，越容易碰到超时而整份中断。
                        await aio.awrite(writer, piece, timeout_s=12, chunk=256, flush_every=32)
                        sent += len(piece)
            if hasattr(writer, "drain"):
                # 静态文件都不超过 8KB，可以多等一会：无线链路偶尔会中断几秒再恢复，
                # 等待 3 秒就放弃会让页面显示"脚本未加载"，等 12 秒则多半能重传成功。
                await aio.wait_for(writer.drain(), 12)
            return sent >= size
        except Exception as exc:
            if self.log:
                self.log.throttle("send", 1000,
                                  "静态发送中断(%s 已发%d/%dB): %s"
                                  % (path, sent, size, exc))
            return False
        finally:
            if self.log:
                self.log.debug("静态完成 %s %d/%dB 用时 %dms"
                               % (path, sent, size,
                                  clock.ticks_diff(clock.ticks_ms(), t0)))

    # ---------- 输出 ----------
    async def _send_head(self, writer, status, ctype, length,
                         cache="no-store", keep=False, extra=""):
        head = ("HTTP/1.1 %d %s\r\nContent-Type: %s\r\nContent-Length: %d\r\n"
                "Cache-Control: %s\r\n%sConnection: %s\r\n\r\n"
                % (status, _REASONS.get(status, "OK"), ctype, length, cache,
                   extra, "keep-alive" if keep else "close"))
        await aio.awrite(writer, head.encode())

    # ---------- 输出 ----------
    async def _send(self, writer, status, ctype, payload, cache="no-store", keep=False):
        t0 = clock.ticks_ms()
        failed = False
        try:
            # API 响应都很小（几百字节），走同一条头+体路径即可
            await self._send_head(writer, status, ctype, len(payload),
                                  cache=cache, keep=keep)
            if payload:
                await aio.awrite(writer, payload)
            # 发完再确认一次缓冲区排空，然后才允许上层 close()；
            # 手机端弱信号时 lwIP 可能还压着数据，提前 close 会被 RST 丢掉尾巴。
            if hasattr(writer, "drain"):
                try:
                    await aio.wait_for(writer.drain(), 3)
                except Exception:
                    pass
        except Exception as exc:
            failed = True
            # 原来这里静默吞掉，导致"文件传了一半"完全没线索；打出来才能定位
            if self.log:
                self.log.throttle("send", 1000, "发送失败(%d %s): %s" % (status, ctype, exc))
        finally:
            # 每个响应的耗时/字节数：慢在哪一段，全靠这行区分
            if self.log:
                self.log.debug("%s %d %dB 用时 %dms"
                               % ("响应失败" if failed else "响应", status, len(payload),
                                  clock.ticks_diff(clock.ticks_ms(), t0)))

    async def _close(self, writer):
        try:
            writer.close()
        except Exception:
            pass
        if hasattr(writer, "wait_closed"):
            try:
                await writer.wait_closed()
            except Exception:
                pass

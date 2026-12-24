# 04 烧录与部署

## 前置

- Python 3.8+ 环境，安装电脑端工具：
  ```powershell
  python -m pip install -r requirements.txt
  ```
  （含 `esptool`、`mpremote`、`pyserial`；下面命令里的 `python` 都指这个环境里的解释器）
- USB 数据线（不少 Type-C 线只供电不传数据，这是"找不到串口"的头号原因）

## 一、烧 MicroPython 固件（首次 / 换固件）

1. 到 <https://micropython.org/download/ESP32_GENERIC_C3/> 下载 `.bin`（选 4MB flash 的通用版，本文按 v1.28.0 验证）。固件不随仓库分发。
2. 烧录：

```powershell
python tools\flash.py --port COM8 --firmware ESP32_GENERIC_C3-v1.28.0.bin
```

烧录前会先 `erase_flash`。ESP32-C3 的固件起始地址是 `0x0`，脚本已处理。

3. 如果提示连不上：拔掉 USB，**按住 BOOT 键再插上**，松开 BOOT，再执行命令（进入下载模式）。

## 二、部署代码

首次部署前先填 WiFi 账号（之后不用重复）：

```powershell
copy firmware\secrets.example.py firmware\secrets.py
# 编辑 firmware\secrets.py：填入 2.4GHz 路由器的名称和密码；两项留空则板子直接开热点
```

`secrets.py` 被 `.gitignore` 忽略，不会进入仓库；它会随 `deploy.py` 一起传到板子上。

```powershell
python tools\deploy.py --dry-run        # 先看会传哪些文件
python tools\deploy.py --port COM8      # 真传，结束时自动 reset
```

脚本行为：
- 逐文件复制，失败自动重试（`--retries`，默认 3），并指出是哪个文件；
- 自动建目录；
- 默认排除 `__pycache__`、`.pyc`；
- 部署完**逐个核对远端字节数**，不一致会列出来（`--no-verify` 可跳过）；
- 结束时 hard reset，让 `main.py` 重新跑。

只更新前端（最快，三秒完事）：

```powershell
python tools\deploy.py --port COM10 --only www
```

只更新某一层 Python：

```powershell
python tools\deploy.py --port COM10 --only lib/net lib/ui
```

手动点名单个文件也可以：

```powershell
python -m mpremote connect COM10 fs cp firmware\www\app.js :/www/app.js
python -m mpremote connect COM10 reset
```

> **踩坑：`/www/app.js` 传一半会怎样**
> 浏览器拿到被截断的 `app.js` 会直接 `SyntaxError`，整个前端一行都不执行——表现是
> 「页面能打开、但没有关节滑块、右上角一直显示"连接中"」，而板子日志完全正常。
> 现在 `index.html` 内置了 3 秒自检：脚本没跑起来会把 `jointList` 换成一行红字提示，
> 并带上浏览器的真实报错；`deploy.py` 也会核对大小。仍要排查时，直接比 `app.js` 的字节数
> （以本地 `firmware\www\app.js` 为准，`Get-ChildItem firmware\www` 可查）。
>
> **更隐蔽的一层：文件在板子上是完整的，发出去却被截断。**
> MicroPython 的 `StreamWriter.write()` 直接写非阻塞 socket，内核发送缓冲区
> （ESP32 默认约 5.7KB）一满就只写一部分并返回，剩下静默丢弃。所以 4.6KB 的
> `index.html` 正常、19KB 的 `app.js` 到 5.7KB 就断——刷新多少次都没用。
> 已统一改用 `core/aio.py` 的 `awrite()`（内部循环写直到写完），
> `tests/test_api.py::test_large_static_not_truncated` 守住这条。

## 三、验证

```powershell
python tools\repl.py --port COM8
```

正常启动日志（顺序大致如下）：

```
[INFO][app] PCA9685 总线(GPIO6/7)扫描: ['0x3c', '0x40']
[INFO][app] 机构几何: {...}
[INFO][app] ServoBus 启动，5 轴已输出初始位置
[INFO][app] 上电定位 HOME（无反馈，舵机直接转到安全姿态）
[INFO][app] STA 已连接: <路由器名> / http://<IP> / rssi -52 dBm
[INFO][app] HTTP 服务已启动 :80
[INFO][app] 浏览器打开 http://<IP> 开始操作
[INFO][app] 系统就绪，共 5 个后台任务
```

OLED 启动页显示当前模式与 IP（`sta:192.168.x.x` 或 `ap:192.168.4.1`），随后切到状态页。

**STA 模式（默认）**：在 `firmware/secrets.py` 填好 `WIFI_STA_SSID` 与 `WIFI_STA_PASSWORD`
（路由器须为 2.4GHz），部署后串口日志出现 `STA 已连接: <路由器名> / http://<IP>`。
手机连到**同一个路由器**，浏览器打开日志/OLED 上的那个 IP。
**固定 IP 的正确做法**：在路由器管理页的"DHCP 静态地址分配"里，
把设备 `dolphin-arm` 绑定到一个固定地址（`secrets.py` 里的 `WIFI_STA_FIXED_IP` 只是给人看的备注，可填成同一个值），这样书签不会失效。
**不要**在板子上填 `WIFI_STA_STATIC_IP`：当前固件上会报 `0x5001`，而且可能只设置了一半，
导致板子与其它设备 IP 冲突（日志显示 `STA 已连接`，但局域网内访问不到板子）。
路由器连不上（密码错、路由器没开、超过 `WIFI_STA_TIMEOUT_S` 秒）会自动回退到热点，
日志为 `回退到热点模式`；未填写 WiFi 账号时不等超时，直接开热点。此时按下面的热点方式连接并检查路由器配置。

**热点模式（`WIFI_MODE = "ap"` 或回退时）**：手机连 `DolphinArm`（密码 `12345678`）→ 浏览器打开 `http://192.168.4.1`。
注意：**连接热点后手机可能提示"无互联网"，选择"保持连接"**，否则系统会自动切回流量。

## 四、故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| `deploy.py` 报找不到唯一串口 | 线只供电 / 驱动没装 / 被串口助手占用 | 换数据线；装 CH340 或 CP210x 驱动；关掉其他串口工具 |
| 连上就报 `could not enter raw repl` | 板子卡在死循环、看门狗复位或供电不足 | 按住 BOOT 重新插；或 `mpremote connect COM8 exec "import machine; machine.reset()"` |
| `tools\repl.py` 连上后没有 `>>>`、一直"卡住" | 看门狗 8 秒超时后复位（进 REPL 后没人喂狗）；或 mpremote 自带 REPL 被中文日志的半个字符打断解码 | 确认 `WDT_TIMEOUT_MS = 0`；用 `tools\repl.py`（增量 UTF-8 解码，不会崩），别用 `mpremote connect` 直接进 REPL |
| 日志有 `未发现 PCA9685(0x40)` | SDA/SCL 接反、VCC 没接、地址不对 | 对照接线表；扫描结果是空列表就是 PCA 没通 |
| OLED 报 `invalid pin` | 用了 GPIO18/19（MicroPython 下被 USB 占用） | 把 `OLED_SDA/OLED_SCL` 接回 6/7，并设 `OLED_SOFT_I2C = False` |
| OLED 不亮（无 `invalid pin`） | 地址不是 0x3C/0x3D、SDA/SCL 接反、VDD 没供电 | 看扫描结果里有没有 `0x3c`；量 VDD 是否 3.3V |
| 热点搜不到 | 上一次运行崩溃残留 / 供电不足 | 断电重启看日志；`WIFI_SSID` 不要用中文 |
| 页面能开但按钮没反应，提示"返回不是 JSON（HTTP 503）" | 浏览器预连接占满并发名额（旧版 httpd） | 重新部署已修好的 `net/httpd.py`；浏览器 Ctrl+F5 强刷 |
| 页面能开但按钮没反应，提示"返回不是 JSON（HTTP 404）" | 板上 `www/` 与 `lib/net/api.py` 版本不一致 | 完整重跑一次 `deploy.py`；浏览器 Ctrl+F5 |
| 舵机动一下就复位重启 | 舵机与 ESP 共用电源 / 电池 BMS 限流 | 按 `docs/01_hardware.md` 分开供电、加电容 |
| 某个轴抖动、嗡嗡响 | 顶到机械死点 / 限位设太宽 / 死区太小 | 收紧 `min_angle/max_angle`；把 `DEADBAND_DEG` 调到 1.0~1.5 |
| 角度读数和实物不符 | 装配原点与默认 offset 不一致 | 用网页「校准」页逐轴微调，再"写入 flash" |
| 某轴（常见是 B 大臂）用一会儿突然卸力、过一会儿又恢复 | 舵机过热保护，或电源在大电流时跌落（杜邦线/排针带不动 2.5A） | 摸舵机是否烫；万用表量 PCA9685 `V+` 在该轴受力时的电压，低于 5.5V 就换粗线/加大电容/换 5A 降压模块；串口若**没有** `PWM 寄存器与目标不一致` 日志，说明信号没丢，查电源与舵机 |
| 串口周期出现 `PWM 寄存器与目标不一致，已重写` | I2C 受舵机干扰 / 通道被误关断 | SDA/SCL 缩短并远离舵机线，VCC 接 3.3V，确认共地；看 `got=` 是否为 `None`（被关断）还是数值漂移 |
| 热点搜得到但连不上 / 连上拿不到 IP | 板子供电在 WiFi 发射瞬间跌落；软复位后 AP 接口停在半开状态；手机自动切回流量 | 看 `AP 已开启 ... active=True` 这行；量 ESP32-C3 的 5V 与 3V3 在手机连接瞬间是否跌落，板子 5V 入口并 220~470µF；手机上对热点选"保持连接"；断电重启（不是 Ctrl-D）再试 |
| 用一会儿之后整页永久"连接中"，串口没有报错 | socket 池被空闲连接耗尽，监听任务已静默退出 | 确认 `config.py` 里 `HTTP_MAX_CONN / HTTP_IDLE_TIMEOUT / HTTP_KEEPALIVE` 为默认值（4 / 10 / 60）；重新部署 `lib/net/httpd.py`；`Ctrl+D` 软复位 |
| 启动日志出现 `未配置 WIFI_STA_SSID，直接开热点` | 没有 `firmware/secrets.py`，或里面两项为空 | 按「二、部署代码」复制模板并填好，重新部署 |
| 想确认缺的是内存还是连接 | — | 浏览器开 `http://192.168.4.1/api/diag`，看 `mem_free` 与 `http.active / stats.err` |

## 五、恢复出厂

```powershell
# 只停掉自启，保留文件（进去手动调试）
python -m mpremote connect COM8 exec "import uos; uos.rename('main.py','main.bak')"
python -m mpremote connect COM8 reset

# 彻底重来
python tools\flash.py --port COM8 --erase-only
python tools\flash.py --port COM8 --firmware <固件.bin>
python tools\deploy.py --port COM8
```

另外两个"删文件"入口：

```powershell
python -m mpremote connect COM8 fs rm :/config.json   # 清用户校准/限位
python -m mpremote connect COM8 fs rm :/poses.json    # 清姿态库
```

## 六、改前端后如何生效

`httpd` 给静态文件加了 `Cache-Control: max-age=60`。改完 `www` 里的文件后：
1. 重新 `deploy`；
2. 手机浏览器下拉刷新，或在 URL 加 `?v=时间戳`（`index.html` 里的 `?v=1` 也可以顺手改大）。

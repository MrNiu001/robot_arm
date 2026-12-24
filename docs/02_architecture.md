# 02 架构设计

## 分层

```
┌──────────────────────────────────────────────────────────┐
│ 表现层   www/ (手机浏览器)     ui/oled_display.py (板载屏幕)│  只读状态、只发意图
├──────────────────────────────────────────────────────────┤
│ 接口层   net/httpd.py  net/api.py                          │  HTTP 解析 / REST 路由
├──────────────────────────────────────────────────────────┤
│ 应用层   robot/arm.py（门面）                              │  把领域对象组合成"一个机械臂"
├──────────────────────────────────────────────────────────┤
│ 领域层   servo → servo_bus → motion → kinematics → poses   │  纯逻辑，可在 PC 上测
├──────────────────────────────────────────────────────────┤
│ 驱动层   hal/pca9685.py  hal/ssd1306.py  hal/board.py      │  只碰 I2C，不碰业务
├──────────────────────────────────────────────────────────┤
│ 基础层   core/(clock / aio / logger / eventbus / config)   │  设备与 PC 通用
└──────────────────────────────────────────────────────────┘
```

依赖方向**永远向下**：`robot` 不认识 `net`，`net` 不认识 `hal` 的细节；`hal` 不认识任何业务。
这样做的好处是 PC 端仿真只需替换 `hal` 的一个对象（`tools/preview.py` 里就是 20 行 `MemoryPCA`）。

## 已部署模块与职责

| 文件 | 职责 | 关键约束 |
|---|---|---|
| `core/clock.py` | `ticks_ms/ticks_diff/sleep_ms`，兼容 CPython | 业务代码取时间只走这里 |
| `core/aio.py` | uasyncio / asyncio 兼容，导出 `sleep_ms/create_task/start_server/run` | 上层不写 `import uasyncio` |
| `core/config_store.py` | `config.py` 默认值 + 本地 `secrets.py` 私密配置 + `/config.json` 合并、只落盘差异项 | 默认值升级不会被旧值锁死；WiFi 账号不进仓库 |
| `core/eventbus.py` | 同步发布订阅 | 订阅者必须毫秒级返回 |
| `hal/pca9685.py` | 12bit PWM、50Hz、通道全关断、寄存器回读 | 只依赖 `i2c.writeto_mem` / `readfrom_mem` |
| `hal/ssd1306.py` | OLED 初始化、framebuf 绘制 | 只依赖 `i2c` |
| `robot/servo.py` | 单轴模型：软限位、offset/invert、脉宽映射 | 所有越界在此钳住 |
| `robot/servo_bus.py` | **全系统唯一写 PWM 的地方**：速率限制、死区、到位必写、急停、PWM 回读校验 | 顺序固定：钳位→限速→死区→写 |
| `robot/motion.py` | `MoveJ` 轨迹、S 曲线、动作队列、急停 | `step()` 不 sleep，可逐帧单测 |
| `robot/kinematics.py` | 平面 2R 正/逆解，返回侧视折线 | 只做显示与目标预览，不闭环控制 |
| `robot/poses.py` | 命名姿态持久化 | 版本化 JSON |
| `robot/arm.py` | 门面：控制/姿态/急停/快照 | 上层唯一入口 |
| `net/httpd.py` | 极简异步 HTTP（GET/POST、静态文件、keep-alive、连接数上限） | `/api/*` 一条 TCP 可复用 60 个请求；静态文件一次取完即关 |
| `net/api.py` | 路由表 + 参数校验 + 错误码 | 领域异常 → 4xx |
| `net/wifi.py` | 按 `WIFI_MODE` 选 STA 或 AP；STA 失败可回退热点 | 两种模式对外接口一致 |
| `net/wifi_sta.py` | STA 连接、链路保活、掉线自愈 | 设备专用 |
| `net/wifi_ap.py` | AP 模式、客户端计数 | 设备专用 |
| `ui/oled_display.py` | 状态页渲染（内容变化触发，5s 兜底） | 失败不影响控制 |
| `lib/app.py` | 装配、启动、50Hz 循环、异常保护 | 唯一知道"怎么拼"的地方 |

## 控制时序

```
手机 POST /api/joints  ──▶ httpd 协程 ──▶ api ──▶ Arm.set_joints ──▶ Motion.move_j
                                                                        │ 只写"目标"
     50Hz 控制协程（arm_loop）                                          ▼
     每 20ms:  Motion.step()  ──▶  ServoBus.set_targets()
               ServoBus.tick() ──▶ 速率限制/死区 ──▶ PCA9685.pulse_us()
```

- 控制协程与 HTTP 协程在**同一个 asyncio 循环**里，但优先级由"每帧只做固定量的活"保证：一帧 5 通道 I2C 写入约 1.5ms（400kHz，每通道 5 字节），远小于 20ms。
- HTTP 只在"改目标"时参与，不在控制路径上做任何等待，所以手机断网/页面卡住不会让机械臂停住。`/api/system` 里的 `loop_n40 / loop_n100 / loop_max_ms` 记录了控制节拍被拖慢的次数和最大间隔，可用来区分"控制环被请求拖慢（卡顿）"和"舵机自身抖动"。
- 静止时总线不写 PWM（PCA9685 自己持续输出寄存器里的脉宽）；运动中间小于 `DEADBAND_DEG` 的增量不写，到位那一下必写。寄存器被意外改写由 `_health_loop` 每 15 秒回读比对（`verify_outputs()`）兜底。
- OLED 与 PCA9685 共用 `GPIO6/7` 的硬件 I2C（400kHz），一帧全屏约 2.6ms；`ui/oled_display.py` 额外做了“内容指纹变化才重绘 + 5 秒兜底”的节流。C3 上 18/19 被 USB 占用（MicroPython 下 `Pin(18)` 直接报 `invalid pin`），所以不走 Kame 那套独立软件 I2C。
- 舵机输出另有硬件门禁：`hal/board.py` 在上电时先拉高 PCA9685 的 `OE`，整个初始化完成后才使能；异常/中断分支通过 `app._safe_off()` 重新拉高 OE，即使 I2C 卡死也能卸力。
- 看门狗默认关闭。它和“可调试性”天然冲突：一旦主循环被中断（进 REPL / 部署时进 raw REPL），没人喂狗就会复位；需要长稳跑时再把 `WDT_TIMEOUT_MS` 设为 8000。

## 关键设计决策

**1. 为什么用 HTTP 轮询而不是 WebSocket？**
MicroPython 没有内置 WebSocket 服务端，自己实现要维护握手、帧解析、ping/pong，收益却只是"少几十毫秒延迟"。本项目是本地热点、单用户、低带宽，300ms 轮询足够，代码量差了 10 倍。若以后要多机同步或做遥测曲线，再加 WebSocket 推流，接口层预留了位置（`httpd` 的路由是独立的）。

**2. 为什么速率限制放在总线而不是轨迹层？**
轨迹层可以被绕过（比如以后的示教回放、外部 MQTT 指令），但总线是所有 PWM 的必经之路。把"机械安全"放在最底层，任何上层的新功能都自动继承限速、限位、死区。

**3. 为什么 IK 只做显示/预览？**
平行四连杆的等效长度、方向符号、零点都要实测才能对应上；用未标定的 IK 直接驱动，等于让软件猜机械。当前 FK 用来画侧视图、给人直观感受，IK 只在 `/api/ik` 里做"这个点能不能到"的预判，最终执行仍然是关节角。

**4. 为什么配置用"默认 + 私密 + 差异"三层？**
`config.py` 是代码，跟着版本走，只放公开的出厂默认值；`secrets.py` 是本地文件（不入库），放 WiFi 账号这类私密配置，启动时覆盖同名默认值；`/config.json` 只存用户在网页上改过的项。这样升级固件/代码时默认值能生效、用户的校准偏移和限位不丢，公开仓库里也不会出现作者家的 WiFi 密码。

**5. 为什么逻辑角直接等于舵机物理角？**
早期版本用 `offset` 把"参考文档的装配原点"折算成逻辑 90°，但实际装配与文档不一致时，回中会直接输出 600µs / 2400µs 顶到物理极限。现在所有轴 `offset = 0`，逻辑角就是舵机自身物理角度（90° = 1500µs 中位），`HOME` 统一写 90，各轴限位围绕 90° 表达；装配差异只在网页「校准」页用 `offset` 微调。

## 内存与性能预算（ESP32-C3，4MB flash）

| 项 | 量级 |
|---|---|
| 固件代码（py 源文件） | ≈ 55KB（不含 www） |
| www 静态资源 | ≈ 22KB |
| 运行期常驻对象 | 舵机对象 ×5、轨迹对象若干、HTTP 缓冲 < 4KB |
| 空闲堆 | 上电后 `/api/state` 的 `mem_free` 一般在 100KB+ |
| 每请求临时内存 | 最大 2KB（`max_body`），静态文件一次性读入 |

若以后 www 变大（>100KB），再改成 `sendfile` 或分块读；当前规模一次性读入最省事。

## 可扩展点（按优先级）

1. **加轴/换轴**：只改 `config.py` 的 `SERVOS`（PCA9685 有 16 通道），API 与前端自动出现新滑杆。
2. **第二块 PCA9685**：`ServoBus` 现在持有单个 driver；把 `driver` 换成"按通道分发的多驱动代理"即可，`Servo` 不用动。
3. **示教/回放**：`Arm` 已有 `set_joints` + `poses`，加一个 `Recorder`（定时采样 `bus.targets()` 存成序列），回放时把序列塞进 `motion.enqueue` 即可。
4. **IK 闭环 / 抓取**：几何标定准确后，在 `Arm` 上开 `move_to_xyz()`，内部用 `ik_all` 选合法解，再做直线插补。
5. **远程/多端**：STA 模式已实现（`net/wifi_sta.py`）。对外暴露到局域网之外时必须先加认证（`httpd` 加 token 校验），当前没有任何鉴权。
6. **遥测**：`eventbus` 已经在 `Arm` 里接好（急停/恢复会 publish），接 MQTT/WebSocket 时订阅即可。
7. **OTA**：MicroPython 支持 `mip` 与写文件，可以把 `www` 做成可远程替换的部分；固件本体仍建议用 esptool。

## 代码约定

- 不用 f-string、不用 dataclass、不用 typing：MicroPython 上更省内存，也避免版本差异。
- 所有对外接口返回 `dict`，错误统一抛 `core/errors` 里的类型（带 `status`），由 `api` 映射为 HTTP 码。
- 新增功能先问"属于哪一层"：能放 `robot` 就别放 `net`，能放 `core` 就别放具体模块。

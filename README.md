# DolphinArm：ESP32-C3 + MicroPython 五轴桌面机械臂

参考「海豚机械臂」结构改造的 5 轴桌面机械臂：底座 A、大臂 B、小臂 C 沿用原结构（MG996R），
夹爪处新增一个 MG90S 做腕部旋转（W），夹爪开合由另一个 MG90S 驱动（G）。
ESP32-C3 负责控制与网页服务，PCA9685 输出 5 路 50Hz PWM，0.96" OLED 显示状态。
默认接入家里的路由器（STA 模式），手机连同一个 WiFi 后打开浏览器即可操作；连不上路由器时自动回退成热点 `DolphinArm`。

## 功能

- **网页控制**：关节滑块、点动、夹爪开合、回中、急停，手机/电脑浏览器直接用，无需 App
- **姿态库**：保存/应用/删除命名姿态
- **软限位 + 速率限制 + 死区**：任何指令都在底层被钳位和限速，界面与接口不可能把舵机推到限位外
- **校准页**：逐轴调 offset / invert，写入 flash 持久化
- **硬件输出使能（OE）**：上电初始化期间舵机不通电，异常时硬件卸力
- **PC 仿真**：不接硬件即可在浏览器里调界面、验协议

## 快速开始

### 0. 准备 Python 环境

需要 Python 3.8+，安装两个工具：`esptool`（烧固件）和 `mpremote`（部署代码、看串口）。

```powershell
python -m pip install -r requirements.txt
```

下面命令里的 `python` 都指这个环境里的解释器。

### 1. 不接硬件，先看效果

```powershell
python tools\preview.py --port 8080
# 浏览器打开 http://127.0.0.1:8080
```

`preview.py` 跑的是与真机完全同一套固件代码，只把 PCA9685 换成内存假驱动。
界面、接口、限位、速率限制的表现都与上板一致，适合先验证交互再动硬件。

### 2. 烧录 MicroPython 固件（仅首次或换固件时）

1. 到 <https://micropython.org/download/ESP32_GENERIC_C3/> 下载 `.bin`（选 4MB flash 的通用版）。固件不随仓库分发。
2. 烧录（会先擦除整片 flash）：

```powershell
python tools\flash.py --port COM8 --firmware ESP32_GENERIC_C3-v1.28.0.bin
```

### 3. 填写 WiFi 账号

```powershell
copy firmware\secrets.example.py firmware\secrets.py
# 编辑 firmware\secrets.py，填入 2.4GHz 路由器的名称和密码
```

`secrets.py` 已被 `.gitignore` 忽略，不会被提交。不填也可以运行，板子会直接开热点 `DolphinArm`（密码 `12345678`，在 `firmware/config.py` 里改）。

### 4. 部署代码

```powershell
python tools\deploy.py --port COM8     # 之后每次改代码都只跑这一条，结束自动重启
python tools\repl.py --port COM8        # 看串口日志（Ctrl+] 退出）
```

串口或 OLED 上会显示板子的 IP，手机连同一个路由器后浏览器打开该 IP 即可。

**首次上电前务必先读 `docs/05_calibration.md` 的「首次上电」一节。**

## 用 VSCode 上板（不用记命令）

仓库里带了 `.vscode/tasks.json`，按 `Ctrl+Shift+P` → `Tasks: Run Task` 选任务即可；`Ctrl+Shift+B` 直接跑默认任务（部署到板子）。

| 任务 | 用途 | 什么时候用 |
|---|---|---|
| 1 烧录 MicroPython 固件 | `tools\flash.py`，擦除整片 flash 后写入 .bin | 首次上板、换 MicroPython 版本 |
| **部署到板子（默认）** | `tools\deploy.py`，同步 `firmware/` 并重启 | **每次改完代码，最常用** |
| 2 打开 REPL | `tools\repl.py`，看启动日志和控制台 | 部署后验证、抓报错 |
| 3 查看板子上的文件 | `mpremote fs ls :` | 确认文件是否真的传上去了 |
| 4 跑单元测试 | `unittest discover -s tests` | 改完逻辑先在本机确认 |
| 5 PC 仿真预览 | `tools\preview.py`，浏览器开 `:8080` | 没接硬件时调 UI |

要点：

- 任务默认调用 PATH 里的 `python`，运行前先激活装好 `esptool` / `mpremote` 的环境；也可以把 `tasks.json` 里的 `command` 改成解释器的完整路径。
- 每次运行任务会提示输入串口号（默认 `COM8`），填设备管理器里那个 CH340/CH343/CP210x 的端口。
- 「烧录固件」会**先擦除整片 flash**：舵机校准、`config.json`、`poses.json` 都会没。日常只改代码时用「部署到板子」，别点烧录。
- 不要在 REPL 任务开着的时候跑部署/烧录：串口被占用会报 `could not open port`。先 `Ctrl+]` 退出 REPL。
- 装了 MicroPython 扩展的话，它的「同步/运行」按钮是按**工作区根目录**整体同步的，会把 `docs/`、`tools/`、`tests/` 也塞进 4MB 的板载 flash，所以不建议用它同步本项目，用上面的任务更干净。

## 目录

```
robot_arm/
├─ firmware/            部署到板子的全部内容（= 设备根目录）
│  ├─ boot.py main.py   启动入口
│  ├─ config.py         出厂默认配置（引脚/通道/限位/几何），不含私密信息
│  ├─ secrets.example.py  本地私密配置模板（复制为 secrets.py 填 WiFi 账号）
│  ├─ lib/
│  │  ├─ hal/           硬件驱动（PCA9685、SSD1306、板级 I2C/OE/看门狗）
│  │  ├─ core/          基础设施（时钟、asyncio 兼容、日志、事件、配置、异常）
│  │  ├─ robot/         领域层（舵机、总线、运动、运动学、姿态、Arm 门面）
│  │  ├─ net/           WiFi STA/AP、HTTP 服务、REST API
│  │  ├─ ui/            OLED 状态页
│  │  └─ app.py         装配 + 启动 + 50Hz 控制循环
│  └─ www/              手机端界面（原生 JS，无框架；.gz 由部署脚本自动生成）
├─ tools/               部署/烧录/串口/PC 仿真/网页预压缩
├─ tests/               单元 + 接口测试（PC 上跑，52 个用例）
├─ docs/                硬件、架构、协议、部署、校准
└─ requirements.txt     仅电脑端工具（esptool、mpremote）
```

## 常用命令

| 目的 | 命令 |
|---|---|
| 跑全部测试 | `python -m unittest discover -s tests` |
| 语法自检（含设备专用文件） | `python -c "import py_compile,pathlib; [py_compile.compile(str(p),doraise=True) for p in pathlib.Path('firmware').rglob('*.py')]"` |
| 部署前看会传哪些文件 | `python tools\deploy.py --dry-run` |
| 只部署前端 | `python tools\deploy.py --port COM8 --only www` |
| PC 仿真 | `python tools\preview.py --port 8080` |
| 板子体检（堆、连接数、控制节拍） | 浏览器打开 `http://<板子 IP>/api/diag` |

## 文档

- [01 硬件与接线](docs/01_hardware.md)：系统框图、接线表、电源、OE、I2C 注意事项
- [02 架构设计](docs/02_architecture.md)：分层、模块职责、控制时序、设计决策、可扩展点
- [03 HTTP API 协议](docs/03_protocol.md)：端点、参数、响应格式、curl 示例
- [04 烧录与部署](docs/04_deploy.md)：烧固件、部署、验证、故障排查、恢复出厂
- [05 舵机校准与首次上电](docs/05_calibration.md)：角度约定、首次上电步骤、限位收紧、几何测量

## 三条安全红线

1. **不要用 7.4V 电池直连舵机**：2S 锂电满电 8.4V，超过 MG996R 的 7.2V 上限。舵机电源必须单独降到 6.0~6.5V（见 `docs/01_hardware.md`）。
2. **PCA9685 的逻辑 VCC 接 3.3V，不要接 5V**：否则 SDA/SCL 空载被拉到 5V，ESP32-C3 不耐 5V。
3. **限位在软件里是硬钳位**：`min_angle/max_angle` 之外的角度永远不会被写进 PWM。首次装配后按 `docs/05_calibration.md` 收紧限位，比事后救机器便宜得多。

## 参与贡献

- 代码遵循 `docs/02_architecture.md` 里的分层约定：`robot` 不认识 `net`，`hal` 不碰业务。
- 不用 f-string、dataclass、typing：MicroPython 上更省内存。
- 改完逻辑先跑 `python -m unittest discover -s tests`，再部署到板子验证。
- 提交前确认没有把 `firmware/secrets.py`、`*.log`、`*.bin` 带进仓库（`.gitignore` 已覆盖）。

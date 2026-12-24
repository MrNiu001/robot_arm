# 03 HTTP API 协议

Base：`http://<板子 IP>`。STA 模式下是路由器分配给板子的地址（串口/OLED 启动日志里有），热点模式为 `http://192.168.4.1`。
所有 POST 请求体是 JSON 对象，`Content-Type: application/json`；返回一律 `application/json`。

## 响应信封

成功：

```json
{ "ok": true, "...": "具体字段" }
```

失败：

```json
{ "ok": false, "error": "姿态不存在: PICK1" }
```

| 状态码 | 含义 |
|---|---|
| 200 | 成功 |
| 400 | 参数缺失/类型错误/未知关节 |
| 404 | 接口或姿态不存在 |
| 413 | 请求体超过 2KB |
| 500 | 未捕获异常（看串口日志） |
| 503 | 并发连接数超过 `HTTP_MAX_CONN`（默认 4），排队 2 秒后仍拿不到名额 |

## 端点一览

| 方法 | 路径 | 作用 |
|---|---|---|
| GET / POST | `/api/state` | 状态快照（网页每 300ms 轮询这一个；带 `?lite=1` 返回精简格式） |
| GET | `/api/system` | 只取 IP/在线时长/WiFi 状态/内存/控制节拍统计 |
| GET | `/api/config` | 轴表、几何参数、WiFi 名称（不含路由器密码） |
| POST | `/api/config` | 改单轴参数（限位/偏移/方向/速率） |
| POST | `/api/config/save` | 把当前参数写入 `/config.json` |
| POST | `/api/joints` | 关节空间运动（可一次给多轴） |
| POST | `/api/jog` | 单轴相对微动（±45° 上限） |
| POST | `/api/gripper` | 夹爪 0~100% |
| POST | `/api/home` | 回中 |
| POST | `/api/estop` | 急停（关断全部 PWM，舵机卸力） |
| POST | `/api/resume` | 解除急停并按当前角度重新输出 |
| GET | `/api/poses` | 姿态列表 |
| POST | `/api/poses` | 保存/应用/删除姿态 |
| POST | `/api/calib` | 校准偏移（绝对值或增量） |
| GET | `/api/ik` | 逆解预览（只判断可达性，不执行） |
| GET | `/api/diag` | 体检：堆、HTTP 连接统计、网络任务状态（排"用一会儿卡住"用） |
| POST | `/api/_clientlog` | 网页把自身异常上报到串口日志（调试用） |

> `/api/state` 同时接受 GET 和 POST：实测部分手机浏览器对周期性 GET 会发不出去，前端轮询改用 POST 绕开。

## 主要端点细节

### GET /api/state

```json
{
  "ok": true,
  "version": "1.0.0",
  "device": "DolphinArm-C3",
  "joints": [
    {"id":"A","name":"底座旋转","channel":0,"angle":90.0,"target":90.0,
     "min_angle":15.0,"max_angle":165.0,"offset":0.0,"invert":false,"rate_dps":90.0}
  ],
  "cart": {"x":0.0,"y":0.0,"z":280.0,"r":280.0,"yaw":0.0,
           "shoulder":85.0,"elbow":0.0,"points":[[0,95],[12,229],[12,394],[12,469]]},
  "busy": false,
  "estop": false,
  "motion": {"busy":false,"estop":false,"queue":0,"label":null,"progress":0.0},
  "gripper": 50.0,
  "home": {"A":90,"B":90,"C":90,"W":90,"G":25},
  "poses": ["PICK-A"],
  "uptime_s": 124,
  "mem_free": 112640,
  "system": {"ip":"192.168.4.1","uptime_s":124,"clients":1,"ssid":"DolphinArm","wifi_active":true}
}
```

`angle` 是当前实际输出角（受速率限制逐步逼近 `target`），`cart` 是侧视图/坐标读数用的正解结果。

网页轮询用的是精简格式 `POST /api/state?lite=1`，只回会变化的字段，每轴用 `[id, 当前角, 目标角]` 表示：

```json
{"ok":true,"busy":false,"estop":false,"g":40.0,"q":0,"poses":1,"up":124,"mem":112640,
 "j":[["A",90.0,90.0],["B",90.0,90.0],["C",90.0,90.0],["W",90.0,90.0],["G",25.0,25.0]],
 "cart":{"x":32.7,"y":0.0,"z":468.6,"r":32.7,"yaw":0.0,"shoulder":85.0,"elbow":0.0}}
```

### POST /api/joints

```json
{"angles": {"A": 120, "B": 70}, "duration_ms": 800}
```

- `angles` 只需给要动的轴，其余保持；
- `duration_ms` 是**下限**：如果按各轴 `rate_dps` 算出的最短时间更长，服务器会用更长的时长（防多轴速度不一致导致的扭曲）；
- 带上 `"stream": true`（或 `duration_ms <= 0`）时走**跟随模式**：直接改目标，不做轨迹插补，由总线按 `rate_dps` 连续逼近。网页拖滑块用的就是这一种；
- 超出软限位的值会被钳位，不报错（界面滑杆本身就在限位内）。

### POST /api/jog

```json
{"joint": "B", "delta": 5, "duration_ms": 300}
```

`delta` 绝对值 > 45 直接 400。用于"点一下动一点"的手动摆位。

### POST /api/gripper

```json
{"value": 100}
```

0=闭合，100=张开，映射到 `GRIPPER_RANGE` 的两个角度；带 `"stream": true` 同样走跟随模式。

### POST /api/estop / resume

急停 = 停止轨迹 + 清空队列 + 关断 5 个通道输出。**恢复后不会自动续跑**，
只按当前角度重新上电，避免"急停后自己又动起来"。

### POST /api/poses

```json
{"action": "save",  "name": "PICK-A"}
{"action": "apply", "name": "PICK-A", "duration_ms": 1200}
{"action": "delete","name": "PICK-A"}
```

`save` 存的是**当前目标角**（不是带偏差的实际角），保证回放姿态稳定。

### POST /api/calib

```json
{"joint": "A", "offset": 1.5}
{"joint": "A", "delta": 0.2}
```

只改内存，点"写入 flash"（`/api/config/save`）才持久化。

### GET /api/ik

```
/api/ik?x=200&y=0&z=250
```

```json
{"ok":true,"reachable":true,
 "angles":{"A":90.0,"B":96.4,"C":77.2},
 "solutions":[{"A":90.0,"B":96.4,"C":77.2,"elbow_up":true}]}
```

只保留每轴都落在软限位内的解。几何参数未标定时，结果只能当"大概能不能到"的参考。

### GET /api/diag

```json
{"ok":true,"mem_free":112640,
 "http":{"active":1,"max_conn":4,"keepalive":60,
         "stats":{"conn":120,"done":119,"err":0,"busy":0,"get":3,"post":116}},
 "net":{...}}
```

"操作几下就没反应"时先看这里：`http.active` 长期等于 `max_conn`、`stats.busy` 持续增长，说明连接被占满。

## 直接用 curl 调试

把 `<IP>` 换成串口/OLED 上显示的板子地址：

```bash
curl http://<IP>/api/state

curl -X POST http://<IP>/api/joints \
     -H "Content-Type: application/json" \
     -d '{"angles":{"A":100},"duration_ms":600}'

curl -X POST http://<IP>/api/gripper \
     -H "Content-Type: application/json" -d '{"value":100}'

curl -X POST http://<IP>/api/estop -H "Content-Type: application/json" -d "{}"
```

（`\` 是 bash 的续行符；cmd 用 `^`，PowerShell 用反引号。）

## 安全说明

当前**没有任何认证**：谁能连上板子所在的网络谁就能控制机械臂。热点模式下热点密码是唯一门槛；STA 模式下连上路由器的设备都能访问。
如果要放到办公室/实验室多人环境，至少做两件事：改 `WIFI_PASSWORD`、在 `httpd` 里加一个 `X-Token` 校验。

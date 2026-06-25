# 使用方法

小米空气净化器批量监控的日常使用速查。环境已配好(uv + 50 台设备清单),直接按本文操作即可。

> 目录:`/Users/dongsheng/ZCodeProject/xiaomi-airpurifier/xiaomi-airpurifier-monitor/`

---

## 一、日常查询(最常用)

### 1. 查看全部设备状态

```bash
cd /Users/dongsheng/ZCodeProject/xiaomi-airpurifier/xiaomi-airpurifier-monitor
uv run poll.py
```

> 配置已写进 `config.toml`(`source_ip = "auto"` 自动探测本机 IP、并发/超时等),日常**零参数**即可启动。
> `auto` 会自动找与设备同网段的本机 LAN IP,换 WiFi 也自适应,不用改命令。

输出示例:
```
设备             IP               开 模式      PM2.5  温度 湿度  滤芯%  已用h   剩d
------------------------------------------------------------------------------------
客厅净化器       192.168.1.101   True auto          4    24   73     80    683     -
主卧净化器       192.168.1.102   True auto          1    25   71      7   7405     - !
合计 50 台: 在线 22 / 离线 28 / 滤芯告警 1
```
- 行尾 `!` = 滤芯告警(剩余低于阈值)
- `剩d` 显示 `-` = 正常(v6/sa2 老协议不返回此字段)

### 2. 只看告警(离线 + 滤芯低)

```bash
uv run poll.py --quiet
```
全部正常时输出"全部正常";有问题才列出。适合快速巡检。

### 3. 临时覆盖参数

配置文件的参数都能被 CLI 临时覆盖(优先级:CLI > config.toml > 默认值):

```bash
uv run poll.py --filter-warn 20      # 这次滤芯低于 20% 就告警
uv run poll.py --concurrency 10      # 这次只并发 10
uv run poll.py --source-ip 172.21.x.x # 手动指定 IP(覆盖 auto)
```

### 4. 保存报告到文件

```bash
# CSV(只给文件名 → 自动存入 reports/ 子目录)
uv run poll.py -o report_$(date +%Y%m%d_%H%M).csv

# JSON(接监控系统用)
uv run poll.py --json -o report.json

# 显式指定路径(不自动归档)
uv run poll.py -o /tmp/report.csv
```

报告自动归档到 `reports/`,历史报告都在那。两种格式都含全部 22 个字段(开关/模式/PM2.5/温湿度/滤芯寿命等)。

---

## 二、参数说明

```
uv run poll.py [选项]
```

| 选项 | 默认 | 说明 |
|------|------|------|
| `--source-ip IP` | config.toml | 绑定本机 LAN IP,绕过 Clash TUN 劫持。传 `auto` 自动探测;不传则读 config.toml |
| `-i, --input` | `devices.csv` | 设备清单路径 |
| `-o, --output` | 无 | 报告输出(.csv/.json 按扩展名识别);只给文件名自动进 `reports/` |
| `--json` | 关 | 结果以 JSON 打印到 stdout |
| `--concurrency N` | 15 | 并发查询数,50 台建议 15-20 |
| `--timeout N` | 5 | 单台超时秒数 |
| `--filter-warn N` | 10 | 滤芯剩余 % 低于此值告警 |
| `--quiet` | 关 | 只输出告警,抑制正常设备 |
| `-v` | 关 | 调试日志 |
| `-h` | — | 查看帮助 |

### 退出码(便于脚本/cron 判断)

| 码 | 含义 |
|----|------|
| 0 | 全部在线且滤芯正常 |
| 1 | 有设备离线 或 滤芯告警 |
| 2 | 配置错误(无 devices.csv 等) |

---

## 三、常见用法组合

```bash
# 50 台全量查询,并发 20 加速
uv run poll.py --concurrency 20

# 滤芯低于 20% 就告警(默认 10%)
uv run poll.py --filter-warn 20

# 巡检 + 存档一气呵成(quiet 只看告警,CSV 留底)
uv run poll.py --quiet -o report_$(date +%Y%m%d_%H%M).csv

# 导出 JSON 给监控系统
uv run poll.py --json -o report.json
```

---

## 四、查询结果字段

每台设备返回 22 个字段:

| 类别 | 字段 |
|------|------|
| 标识 | name, ip, model, protocol |
| 状态 | reachable(在线), filter_low(滤芯告警), error |
| 运行 | is_on, power, mode, motor_speed, favorite_rpm |
| 环境 | aqi(PM2.5), average_aqi, temperature, humidity |
| 滤芯 | filter_life_remaining(%), filter_hours_used(h), filter_left_time(天) |
| 其他 | buzzer, led, child_lock |

离线设备的数值字段为空,`error` 记录原因(如 `Unable to discover`)。

---

## 五、设备清单更新(token/IP 过期时)

设备 IP 被 DHCP 重新分配、或重新绑定过设备(token 会变),需要重新提取并生成清单。

### 1. 重新提取 token(交互式登录)

```bash
cd /Users/dongsheng/ZCodeProject/xiaomi-airpurifier/Xiaomi-cloud-tokens-extractor
# 首次需建环境(已建过则跳过)
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
# 登录小米账号,导出全部设备
.venv/bin/python token_extractor.py -o ../tokens.json
```

### 2. 重新生成 devices.csv

```bash
cd ../xiaomi-airpurifier-monitor
uv run gen_devices_csv.py ../tokens.json -o devices.csv
# 自动筛出空净、按型号判断协议
```

生成后直接查询即可。

---

## 六、排障

### 问题:全部报 "No route to host" / "OSError [Errno 65]"

**原因**:本机 Clash/VPN 的 TUN 模式劫持了 UDP 54321。
**解决**:正常情况下 `config.toml` 的 `source_ip = "auto"` 会自动探测本机 LAN IP 绕过 TUN。若仍报错:
1. 确认 `config.toml` 存在且 `source_ip = "auto"`
2. 手动指定:`uv run poll.py --source-ip $(ipconfig getifaddr en0)`
3. 检查自动探测日志:`uv run poll.py -v` 会打印"自动探测到源 IP: x.x.x.x"

**验证**:`ping <设备IP>` 通,但 miio 不通 → 就是 TUN 劫持。

### 问题:某台报 "checksum error / invalid token"

**原因**:该设备重新绑定过,token 已变。
**解决**:按「第五节」重新提取 token,重生成 devices.csv。

### 问题:多台报 "Unable to discover"

逐项排查:
1. 设备是否关机/断电/断网(真离线)
2. IP 是否被 DHCP 重新分配(路由器核对,建议 IP-MAC 绑定)→ 按第五节刷新清单
3. 运行脚本的机器和设备同网段(UDP 54321 不跨 VLAN)

### 问题:换台电脑/服务器部署

```bash
cd xiaomi-airpurifier-monitor
uv sync                  # 一键复现依赖环境(uv.lock 锁定版本)
uv run poll.py --source-ip <新机器的LAN_IP>
```

---

## 七、文件结构

```
xiaomi-airpurifier-monitor/
├── poll.py                  # 主脚本
├── gen_devices_csv.py       # tokens.json → devices.csv 转换器
├── devices.csv              # 50 台设备清单(含 token,勿外传)
├── devices.csv.example      # 清单模板
├── pyproject.toml           # 依赖声明(uv 管理)
├── uv.lock                  # 依赖锁定
├── reports/                 # 查询报告归档(自动存入)
├── README.md                # 项目说明
└── USAGE.md                 # 本文档
```

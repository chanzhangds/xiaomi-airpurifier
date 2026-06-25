# 小米空气净化器批量监控

局域网内批量查询 50+ 台小米空气净化器的**运行状态**和**滤芯使用情况**。

通信完全走局域网 miIO/MIoT 协议(UDP 54321),**不依赖小米云端**,查询不消耗外网流量、不会被风控。设备 token 需一次性从云端提取(见下文)。

## 能查到什么

| 类别 | 字段 |
|------|------|
| 运行状态 | 开关、模式、风速、PM2.5、平均 PM2.5、温度、湿度 |
| 滤芯情况 | 剩余百分比、已用小时、剩余天数 |
| 其他 | 童锁、蜂鸣、指示灯 |

## 工作原理

1. 小米空净出厂绑定到你的小米账号后,本地通信用设备 token 加密(UDP 54321)。
2. 这个 token 只在云端账号里有,必须先提取出来。**这是一次性操作**。
3. 拿到 token 后,本脚本纯局域网轮询,无需再连云端。

## 一、安装

需要 [uv](https://docs.astral.sh/uv/)(macOS:`brew install uv`)和 Python 3.11+。

```bash
cd xiaomi-airpurifier-monitor
uv sync                          # 自动建 .venv、装依赖、生成 uv.lock
cp config.toml.example config.toml  # 生成运行配置(按需编辑)
```

`config.toml` 默认 `source_ip = "auto"`(自动探测本机 LAN IP),并发 20、超时 5s、滤芯告警 10%。日常 `uv run poll.py` 零参数即可启动。

之后所有命令用 `uv run` 前缀执行,uv 会自动用项目 venv,无需手动 activate。依赖已锁定在 `uv.lock`,换机器 `uv sync` 一把即可复现一致环境。

## 二、获取设备 token(一次性)

token 必须从你的小米账号提取。推荐用 [Xiaomi-cloud-tokens-extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor),**登录一次拉取账号下全部设备**:

### 方法 1:从源码运行(最省事)

```bash
git clone https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor.git
cd Xiaomi-cloud-tokens-extractor
pip3 install -r requirements.txt
python3 token_extractor.py
```

交互式输入小米账号、密码、服务器区域(cn / de / us / sg 等),随后自动列出账号下**所有设备**的 name / model / IP / token:

```
Name: 客厅净化器
Model: zhimi.airpurifier.mb4a
IP: 192.168.1.101
Token: a1b2c3d4e5f60718293a4b5c6d7e8f90
```

50 台设备一次性全部列出,复制进 `devices.csv` 即可。

### 方法 2:网页版(免安装,但需自行评估账号信任度)

<https://xiaomi-token-web.asd.workers.dev/>

### 关于服务器区域

- 国内账号:`cn`
- 海外账号:`de`(德)/`us`/`sg`(新加坡)等

### 从 tokens.json 生成 devices.csv

提取器导出的 `tokens.json` 包含账号下所有设备。本项目附带转换器,自动筛出空净、按型号判断协议:

```bash
uv run gen_devices_csv.py ../tokens.json -o devices.csv
# 已生成 devices.csv: 50 台空净(协议分布: {'miio': 50}),跳过 0 台非空净/缺信息
```

## 三、配置设备清单

复制模板并填入提取到的设备信息:

```bash
cp devices.csv.example devices.csv
```

`devices.csv` 格式:

```csv
name,ip,token,protocol,model
客厅净化器,192.168.1.101,a1b2c3d4e5f60718293a4b5c6d7e8f90,auto,
主卧净化器,192.168.1.102,0123456789abcdef0123456789abcdef,miot,
书房净化器,192.168.1.103,fedcba9876543210fedcba9876543210,miio,zhimi.airpurifier.m1
```

| 列 | 说明 |
|----|------|
| `name` | 设备名(自取,用于显示) |
| `ip` | 设备局域网 IP(建议在路由器里固定分配) |
| `token` | 上一步提取的 32 位 token |
| `protocol` | `auto`(默认,先试 MIoT 再回退老 miio)/ `miot`(4 系及更新)/ `miio`(2/3/Pro 系) |
| `model` | 可选,型号字符串。不填脚本会自动探测 |

## 四、运行

```bash
# 基础:打印表格到终端
uv run poll.py

# 输出 CSV 报告(只给文件名,自动存入 reports/ 子目录)
uv run poll.py -o report_$(date +%Y%m%d_%H%M).csv

# 输出 JSON(便于接 Prometheus / Grafana / 自建监控)
uv run poll.py --json -o report.json

# 也可显式指定完整路径(不自动归档)
uv run poll.py -o /tmp/report.csv

# 调参:50 台建议并发 15-20,超时 5s
uv run poll.py --concurrency 20 --timeout 5

# 滤芯剩余 <15% 告警
uv run poll.py --filter-warn 15

# quiet 模式:只打印告警,正常设备静默(适合 cron)
uv run poll.py --quiet
```

### 本机有 Clash/VPN(TUN 模式)时

Clash Verge、Surge、Mihomo 等的 **TUN 模式会劫持 UDP 流量**,导致 miio 握手报 `No route to host` / `OSError [Errno 65]`,即便 ping 设备是通的。解法是让 miio 的 UDP socket 绑定本机 LAN 源 IP,直接走物理网卡绕过 TUN。

本项目已通过 `config.toml` 的 `source_ip = "auto"` **自动处理**:启动时自动探测与设备同网段的本机 IP 并绑定,换 WiFi 也自适应,日常无需手动指定。

若自动探测失效(多网卡/特殊网络),手动覆盖:

```bash
uv run poll.py --source-ip $(ipconfig getifaddr en0)   # 临时
# 或改 config.toml: source_ip = "192.168.1.100"        # 永久
```

> 替代方案:在 Clash 规则里给你的局域网段(如 `192.168.0.0/16`)加 `DIRECT`,或关闭 TUN 模式。但 `--source-ip` 更省事,且只影响本脚本。

### 输出示例

```
设备             IP               开 模式      PM2.5  温度 湿度  滤芯%  已用h   剩d
------------------------------------------------------------------------------------
客厅净化器       192.168.1.101    1 auto        12   24   45     87    320    45
主卧净化器       192.168.1.102    1 favorite     8   23   52      8   2100     2 !
合计 3 台: 在线 2 / 离线 1 / 滤芯告警 1

[离线设备]
  书房净化器     192.168.1.103   miot: Unable to discover the device 192.168.1.103

[滤芯低寿命]
  主卧净化器     剩余 8%
```

行尾 `!` 标记滤芯告警设备。

### 退出码

| 退出码 | 含义 |
|--------|------|
| 0 | 全部在线且滤芯正常 |
| 1 | 有设备离线 或 滤芯告警 |
| 2 | 配置错误(无 devices.csv 等) |

便于 cron / 监控系统判断:`0` 正常,非 `0` 触发告警。

## 五、接入定时监控

### crontab 每 10 分钟巡检

```bash
*/10 * * * * cd /path/to/xiaomi-airpurifier-monitor && \
  uv run poll.py --quiet -o /var/log/airpurifier/$(date +\%Y\%m\%d).csv >> /var/log/airpurifier/alert.log 2>&1
```

`--quiet` 只在有问题时输出,配合退出码可接监控告警(如 Zabbix、飞书/钉钉 webhook)。

> cron 环境的 PATH 可能不含 uv,建议用绝对路径(如 `/opt/homebrew/bin/uv run poll.py`)。

### 接入 Prometheus / Grafana

JSON 输出可直接被 [json_exporter](https://github.com/prometheus-community/json_exporter) 抓取,或写个薄封装转成 metrics。关键指标:

- `airpurifier_reachable{name}` — 1 在线 / 0 离线
- `airpurifier_filter_life_remaining{name}` — 滤芯剩余 %
- `airpurifier_filter_hours_used{name}` — 已用小时
- `airpurifier_aqi{name}` — 当前 PM2.5

## 六、常见问题

**Q: 50 台轮询要多久?**
默认并发 15、超时 5s。全部在线时约 5-10 秒。有离线设备时,每台离线最多额外 ~5s(miio 协议内部有重试)。

**Q: 提示 "Unable to discover the device"?**
逐项排查:
1. 设备和运行脚本的机器在同一网段(UDP 54321 不跨 VLAN)
2. IP 正确(路由器后台核对,建议 IP 绑定 MAC)。**DHCP 重新分配过 IP 时,云端记录的 IP 会过期** —— 重新跑一次 token_extractor.py 拿最新 IP
3. token 正确(重新提取确认,token 可能因重新绑定而变化)
4. 防火墙没拦 UDP 54321
5. 本机有 Clash/VPN 的 TUN 模式 → 加 `--source-ip`(见上节)

**Q: ping 得通但 miio 报 "No route to host"?**
这是 TUN 模式劫持了 UDP(见上节「本机有 Clash/VPN 时」)。

**Q: 新机型(4 系、Elite)字段不全?**
`auto` 协议先试 MIoT。若某些属性返回 `-`(None),可能是该机型 miot-spec 未暴露此属性。可去 [miot-spec 库](https://home.miot-spec.com/) 搜型号确认支持的属性。

**Q: token 会失效吗?**
正常不会。但**重新绑定设备**(解绑后再绑定)会换 token,需重新提取。

**Q: 能远程(外网)查询吗?**
本脚本纯局域网。如需外网查询,走 VPN/打洞回内网,或改用 Home Assistant + Xiaomi Miot Auto 方案。

## 文件说明

```
xiaomi-airpurifier-monitor/
├── poll.py                  # 主脚本:批量轮询
├── gen_devices_csv.py       # tokens.json → devices.csv 转换器(自动识别空净型号/协议)
├── devices.csv.example      # 设备清单模板
├── pyproject.toml           # 项目元信息与依赖(uv 管理)
├── uv.lock                  # 依赖锁定(可复现环境)
├── reports/                 # 查询报告归档(-o 只给文件名时自动存入;已 gitignore)
└── README.md                # 本文档
```

## 参考与致谢

- [python-miio](https://github.com/rytilahti/python-miio) — miIO/MIoT 协议 Python 实现
- [Xiaomi-cloud-tokens-extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor) — 批量 token 提取
- [miot-spec](https://home.miot-spec.com/) — 小米设备 spec 查询

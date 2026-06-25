# 开发者文档

面向后续维护与优化的内部技术文档。记录架构、关键决策、API 细节、踩坑与优化方向。
使用者文档见 [USAGE.md](USAGE.md),项目说明见 [README.md](README.md)。

---

## 一、项目概览

**目标**:局域网批量查询 50 台小米空净的运行状态与滤芯寿命,纯局域网 miIO 协议,不依赖云端。

**技术栈**:Python 3.11+ / [python-miio](https://github.com/rytilahti/python-miio) 0.5.12 / uv 包管理

**运行环境实况**(开发时确认):
- 设备:50 台,型号 `zhimi.airpurifier.v6` ×31 + `zhimi.airpurifier.sa2` ×19
- 网络:设备在 192.168.1.0/24(示例),运行机器与之同网段
- 干扰:本机有 Clash Verge TUN 模式,劫持 UDP(见第四节踩坑)

**数据流**:
```
devices.csv(50台: name/ip/token/protocol/model)
        ↓ poll.py 并发查询(UDP 54321, miio 协议)
   ┌─ 表格(终端)─┐
   ├─ CSV ─ reports/ ──┐
   └─ JSON ────────────┴─ 接监控系统
```

---

## 二、代码结构(poll.py)

### 核心函数

| 函数 | 职责 |
|------|------|
| `load_config` | 读 config.toml,返回支持的配置键子集(文件不存在返回空 dict) |
| `detect_source_ip` | `auto` 时探测本机与设备同网段的 LAN IP(用 netifaces + ipaddress) |
| `_SourceIpSocketProxy` | 代理 socket 模块,让 miio 的 UDP socket 绑定源 IP(绕 TUN) |
| `apply_source_ip` | 把代理注入 `miio.miioprotocol.socket` |
| `read_devices` | 读 devices.csv → list[dict] |
| `_protocol_order` | 按 protocol 字段返回候选类列表(auto 先 miot 后 miio) |
| `poll_one` | 查单台:试协议→status()→标准化 dict;失败标离线 |
| `_safe_getattr` | getattr 包装,缺字段/异常返回 None |
| `_normalize` | 枚举等转 JSON 可序列化值 |
| `poll_all` | ThreadPoolExecutor 并发,按原清单顺序排序结果 |
| `print_table` | 终端表格,CJK 对齐 |
| `write_csv` / `write_json` | 报告输出 |
| `resolve_output` | `-o` 只给文件名时自动进 reports/ |
| `main` | 334 | 入口:解析参数→查询→输出→退出码 |

### 关键设计

**1. 双协议兼容**(`_protocol_order` + `poll_one`)
python-miio 有两个类:`AirPurifier`(老 miio 协议,v1-v7/m1/m2/sa2/mc2 等)和 `AirPurifierMiot`(MIoT 协议,ma4/mb3/mb4/va1/rma1 等)。`protocol=auto` 时先试 MIoT 失败再回退 miio。本项目的 v6/sa2 都是老协议,已在 devices.csv 里填 `miio`,无需回退。

**2. 滤芯告警**(`poll_one` 末尾)
`filter_life_remaining < filter_warn`(默认 10)则 `filter_low=True`。退出码据此判定。

**3. 源 IP 绕 TUN**(`_SourceIpSocketProxy`)
不污染全局 socket,只替换 `miio.miioprotocol` 模块内的 socket 引用。见第四节。

**4. 报告自动归档**(`resolve_output`)
`path.parent == Path(".")` 即只给文件名时,放进 `脚本目录/reports/`。

**5. 配置文件 + 三级优先级**(`load_config` + `main`)
`config.toml` 存固定参数(source_ip/concurrency/timeout/filter_warn)。优先级:**CLI > config.toml > 代码默认值**。实现要点:argparse 的 `default=None` 让我们能区分"用户显式传了"和"没传",`main` 里 `args.x or cfg.get("x") or DEFAULT_X` 串起三级回退。config.toml 已 gitignore(含本机 IP)。

**6. 源 IP 自动探测**(`detect_source_ip`)
`source_ip = "auto"` 时:把设备 IP 当 /22 网段(覆盖 172.21.16-19 这类跨 /24 的同一物理网络),用 netifaces 遍历本机所有非环回 IPv4,选第一个落入某设备网段的。这样换 WiFi 只要还在同网段就自适应,utun1(198.18.0.1)等 TUN 接口会被自动排除。

### STATUS_FIELDS(15 个,标准化字段)

```python
["is_on", "power", "mode", "aqi", "average_aqi",
 "temperature", "humidity", "motor_speed", "favorite_rpm",
 "filter_life_remaining", "filter_hours_used", "filter_left_time",
 "buzzer", "led", "child_lock"]
```

两种协议字段集不同,缺失的返回 None(由 `_safe_getattr` + 老协议 defaultdict 保证)。

---

## 三、python-miio API 细节(源码确认)

### 导入

```python
from miio import AirPurifier, AirPurifierMiot
from miio.exceptions import DeviceException
```

### 构造与查询

```python
dev = AirPurifier(ip, token, timeout=5, model="zhimi.airpurifier.v6")
status = dev.status()  # 返回 AirPurifierStatus
status.is_on                  # bool
status.filter_life_remaining  # Optional[int],百分比
status.filter_hours_used      # Optional[int],小时
status.aqi / temperature / humidity / mode / motor_speed
```

### 型号→协议映射(源码位置)

- 老协议 `AirPurifier.SUPPORTED_MODELS`:`miio/integrations/airpurifier/zhimi/airpurifier.py:16`
  含 v1/v2/v3/v5/**v6**/v7/m1/m2/ma1/ma2/sa1/**sa2**/mc1/mc2
- MIoT `AirPurifierMiot._MAPPINGS`:`miio/integrations/airpurifier/zhimi/airpurifier_miot.py:237`
  含 ma4/mb3/mb3a/va1/vb2/mb4/mb5/va2/vb4/rma1/rmb1/za1(3 系/4 系)

### 老协议 status() 实现要点(`airpurifier.py:355`)

- 一次 `get_properties` 拉约 27 个原始字段(`filter1_life`/`f1_hour_used` 等)
- 返回 `AirPurifierStatus(defaultdict(lambda: None, ...))`——**缺键返回 None 不报错**,所以 `_safe_getattr` 是双保险
- 属性映射:`filter_life_remaining ← filter1_life`、`filter_hours_used ← f1_hour_used`
- **无 `filter_left_time`**(MIoT 专属),v6/sa2 此字段恒为 None,表格显示 `-`

### 异常类型

- `DeviceException`(基类):协议层错误(token 错、设备不响应、checksum error)
- `OSError`/`TimeoutError`:网络层错误(No route to host 等)
- poll_one 内对每种异常都 catch 并记录,不让单台拖垮整批

### token 提取

python-miio 自带的 `miio-extract-tokens` 是**老工具**(读手机备份),不适合批量。本项目用 [Xiaomi-cloud-tokens-extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor) 从云端批量提取,输出 JSON 结构:
```json
[{"server": "cn", "homes": [{"home_id": ..., "devices": [{"name","did","localip","token","model", ...}]}]}]
```
`gen_devices_csv.py` 解析此结构,按 model 含 `airpurifier` 过滤,按 `OLD_MIIO_MODELS`/`MIOT_MODELS` 集合判断 protocol。

---

## 四、踩坑记录

### 坑 1:Clash TUN 劫持 UDP(核心坑)

**现象**:50 台全报 `No route to host` / `OSError [Errno 65]`,但 `ping` 设备通。
**根因**:Clash Verge 的 TUN 模式劫持 UDP 54321,miio 握手包被收进 TUN 转发失败。
**验证**:绑定源 IP(本机 LAN IP)后,UDP 包绕过 TUN 直走物理网卡,握手成功。
**解法**:`_SourceIpSocketProxy` monkeypatch `miio.miioprotocol.socket`,让创建的 UDP socket 绑定 `--source-ip`。
**代码**:`poll.py:52` 的 `_SourceIpSocketProxy` + `apply_source_ip`。
**替代方案**:Clash 规则给局域网段加 DIRECT,或关 TUN。但 `--source-ip` 更省事,只影响本脚本。

### 坑 2:token 失效(checksum error)

**现象**:某台报 `Got checksum error which indicates use of an invalid token`。
**根因**:设备重新绑定过(解绑再绑定),token 已变,devices.csv 里的过期了。
**解法**:重跑 token_extractor.py 提取新 token,重生成 devices.csv。

### 坑 3:IP 漂移(Unable to discover)

**现象**:多台报 `Unable to discover`,但部分 ping 得通。
**根因**:路由器 DHCP 重新分配 IP,云端记录的 IP 过期;或设备真离线。
**解法**:重提 token 刷新 IP;根治建议路由器做 IP-MAC 绑定。
**注意**:可能两台设备共用一个 IP(devices.csv 里重复),说明至少一台 IP 已失效。

### 坑 4:CJK 表格对齐

**现象**:设备名含中文,`f"{name:<16}"` 按字符数补空格,中文占 2 列导致错位。
**解法**:`disp_width`(按 east_asian_width 算显示宽度)+ `pad`(按显示宽度补齐)。`poll.py:218`。

---

## 五、环境与依赖

### uv 管理

- `pyproject.toml`:声明 `python-miio>=0.5.12`,`requires-python = ">=3.11"`
- `uv.lock`:锁定 27 个包精确版本(含 python-miio 全部传递依赖)
- `.venv/`:uv 自动管理,`uv run` 自动用此环境,删掉会自动重建
- 无 build-system:uv 按"虚拟项目"处理,只装依赖不打包(纯脚本项目正合适)

### 依赖清单(python-miio 0.5.12 的关键传递依赖)

```
python-miio 0.5.12
├── click        # CLI 框架
├── croniter     # 定时任务
├── cryptography # 加密
├── micloud      # 小米云端(本脚本未直接用)
├── netifaces    # 网络接口
├── pyyaml
├── zeroconf     # mDNS 发现
└── ...
```

### 提取器依赖(Xiaomi-cloud-tokens-extractor,独立 venv)

```
requests / pycryptodome / charset-normalizer / Pillow / colorama
```
不纳入 uv,用 `python3 -m venv` 手动管理(一次性工具)。

---

## 六、优化方向(后续开发参考)

### 高优先级

1. **IP 漂移根治**:poll.py 增加可选的 mDNS/arp 扫描,自动发现设备当前 IP 并更新 devices.csv(替代手动重提 token)。
2. **历史趋势**:reports/ 里的 CSV 累积后,加个 `trend.py` 生成滤芯寿命下降曲线,预测换芯时间。
3. **自动告警推送**:加 `--webhook` 选项,离线/滤芯低时 POST 到飞书/钉钉/企业微信。

### 中优先级

4. **Prometheus exporter**:写个常驻薄服务,定期轮询并暴露 `/metrics`(airpurifier_reachable/filter_life_remaining 等),接 Grafana。注意这是常驻进程,与 poll.py 的批处理模式不同。
5. **并行优化**:当前 ThreadPoolExecutor,IO 密集型够用。若设备数到几百台,可考虑 asyncio + python-miio 的异步支持(需确认 miio 是否提供 async API)。
6. **新机型适配**:若接入 4 系/Elite(MIoT 协议),gen_devices_csv.py 的 `MIOT_MODELS` 集合已支持主流型号;遇未覆盖型号默认 `auto`,poll.py 会自动探测。

### 低优先级

7. **配置化**:把 `--source-ip`、`--filter-warn` 等放配置文件(.yaml),免得每次敲长命令。
8. **测试**:目前只有手动验证。可对 `poll_one`/`_normalize`/`resolve_output` 等纯函数加单测(mock miio 设备响应)。
9. **Web 面板**:Flask 单页面展示 50 台状态 + 滤芯预警,适合给非技术人员看。

---

## 七、关键文件索引

| 文件 | 作用 |
|------|------|
| `poll.py` | 主脚本:并发查询+输出+配置/探测 |
| `gen_devices_csv.py` | tokens.json → devices.csv 转换器 |
| `devices.csv` | 50 台设备清单(含 token) |
| `config.toml` | 运行配置(source_ip/concurrency 等,gitignore) |
| `config.toml.example` | 配置模板 |
| `pyproject.toml` | uv 依赖声明 |
| `uv.lock` | 依赖锁定 | 622 |
| `reports/` | 查询报告归档(gitignore) | — |

### 外部参考

- python-miio 源码:`.venv/lib/python3.11/site-packages/miio/`(uv 装的;关键文件 `integrations/airpurifier/zhimi/airpurifier.py`)
- miot-spec 库:<https://home.miot-spec.com/> 查型号支持的属性
- AirPurifier API 文档:<https://python-miio.readthedocs.io/en/latest/api/miio.integrations.airpurifier.zhimi.airpurifier.html>

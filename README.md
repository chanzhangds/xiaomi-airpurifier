# 小米空气净化器批量监控

局域网内批量查询小米空气净化器的**运行状态**和**滤芯使用情况**,纯局域网 miIO/MIoT 协议通信,不依赖小米云端。

## 文档索引

| 文档 | 面向 | 内容 |
|------|------|------|
| [README.md](README.md) | 所有人 | 项目总览、目录结构、快速开始 |
| [xiaomi-airpurifier-monitor/README.md](xiaomi-airpurifier-monitor/README.md) | 使用者 | 安装、配置、运行详解 |
| [xiaomi-airpurifier-monitor/USAGE.md](xiaomi-airpurifier-monitor/USAGE.md) | 使用者 | 日常使用速查(命令/参数/排障) |
| [xiaomi-airpurifier-monitor/DEV.md](xiaomi-airpurifier-monitor/DEV.md) | 开发者 | 架构、API 细节、踩坑、优化方向 |

## 目录结构

```
xiaomi-airpurifier/
├── xiaomi-airpurifier-monitor/   # 主项目:批量轮询 + 报告
│   ├── poll.py                   # 主脚本:并发查询运行状态与滤芯寿命
│   ├── gen_devices_csv.py        # tokens.json → devices.csv 转换器
│   ├── devices.csv               # 你的 50 台设备清单(含 token,勿外传)
│   ├── devices.csv.example       # 清单模板
│   ├── config.toml               # 运行配置(source_ip/concurrency 等,勿外传)
│   ├── config.toml.example       # 配置模板
│   ├── pyproject.toml            # 依赖声明(uv 管理)
│   ├── uv.lock                   # 依赖锁定(可复现环境)
│   ├── reports/                  # 查询报告归档(-o 只给文件名时自动存入)
│   ├── README.md                 # 项目说明(安装/原理/配置)
│   ├── USAGE.md                  # 使用速查(命令/参数/排障)
│   └── DEV.md                    # 开发者文档(架构/API/踩坑/优化方向)
│
├── Xiaomi-cloud-tokens-extractor/  # 第三方工具:从云端批量提取 token
│   ├── token_extractor.py          # 入口脚本(交互式登录)
│   ├── requirements.txt
│   ├── LICENSE
│   └── README.md
│
├── tokens.json                   # 提取器导出的全部设备信息(含 token,勿外传)
└── README.md                     # 本文档
```

## 快速开始

### 1. 安装依赖

```bash
# 监控脚本(uv 管理)
cd xiaomi-airpurifier-monitor
uv sync        # 自动建 .venv、装依赖、生成 uv.lock

# token 提取器(一次性,提完 token 可不再用)
cd ../Xiaomi-cloud-tokens-extractor
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

### 2. 提取 token(仅首次)

```bash
cd Xiaomi-cloud-tokens-extractor
.venv/bin/python token_extractor.py -o ../tokens.json
# 交互式登录小米账号,选服务器区域(cn),自动导出全部设备
```

### 3. 生成设备清单

```bash
cd ../xiaomi-airpurifier-monitor
uv run gen_devices_csv.py ../tokens.json -o devices.csv
# 自动筛出空净、按型号判断协议
```

### 4. 查询

```bash
# 本机有 Clash/VPN 的 TUN 模式时需加 --source-ip(绑定本机 LAN IP)
uv run poll.py --source-ip 192.168.1.100

# 无 TUN 干扰则直接:
python3 poll.py
```

详细用法见 [xiaomi-airpurifier-monitor/README.md](xiaomi-airpurifier-monitor/README.md)。

## 安全提示

⚠️ `devices.csv` 和 `tokens.json` 含设备 token(等同设备控制凭证),**切勿提交到公开仓库或外发**。本目录已配 `.gitignore` 自动忽略这两个文件。

## 参考致谢

- [python-miio](https://github.com/rytilahti/python-miio) — miIO/MIoT 协议实现
- [Xiaomi-cloud-tokens-extractor](https://github.com/PiotrMachowski/Xiaomi-cloud-tokens-extractor) — token 批量提取

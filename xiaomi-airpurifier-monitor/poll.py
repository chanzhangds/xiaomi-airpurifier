#!/usr/bin/env python3
"""批量查询小米空气净化器的运行状态与滤芯使用情况。

读取 devices.csv,并发轮询局域网内的小米空净,输出每台设备的:
  - 运行状态: 开关、模式、风速、PM2.5、温湿度
  - 滤芯情况: 剩余百分比、已用小时、剩余天数
并标记离线设备与滤芯低寿命告警。

通信完全走局域网 miIO/MIoT 协议(UDP 54321),不依赖小米云端。
设备 token 需事先用云端提取器获取,见 README。

用法示例:
  python3 poll.py                              # 默认读 devices.csv,打印表格
  python3 poll.py -i devices.csv -o report.csv # 同时输出 CSV 报告
  python3 poll.py --json -o report.json        # 输出 JSON(便于接监控)
  python3 poll.py --concurrency 20 --timeout 5
  python3 poll.py --filter-warn 15             # 滤芯剩余 <15% 告警
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import socket
import sys
import types
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Optional

from miio import AirPurifier, AirPurifierMiot
from miio.exceptions import DeviceException

logger = logging.getLogger("xiaomi-poll")

# 统一抽取的状态字段。两种协议字段集不同,缺失的返回 None。
STATUS_FIELDS = [
    "is_on", "power", "mode", "aqi", "average_aqi",
    "temperature", "humidity", "motor_speed", "favorite_rpm",
    "filter_life_remaining", "filter_hours_used", "filter_left_time",
    "buzzer", "led", "child_lock",
]

DEFAULT_TIMEOUT = 5
DEFAULT_CONCURRENCY = 15
DEFAULT_FILTER_WARN = 10  # 滤芯剩余百分比低于此值视为告警

# 配置文件路径:项目目录下的 config.toml(可选)
CONFIG_PATH = Path(__file__).resolve().parent / "config.toml"

# 支持 config.toml 覆盖的参数键(与 CLI 参数名对应,去掉 -- 前缀和连字符)
_CONFIG_KEYS = {
    "source_ip", "concurrency", "timeout", "filter_warn",
}


def load_config() -> dict:
    """读 config.toml,返回支持的配置键子集。文件不存在则返回空 dict。

    配置优先级:CLI 参数 > config.toml > 代码默认值。
    argparse 的 default=None 让我们得以区分"用户显式传了"和"没传",从而
    只在用户没传 CLI 参数时才回退到配置文件。
    """
    if not CONFIG_PATH.exists():
        return {}
    try:
        import tomllib
        with CONFIG_PATH.open("rb") as f:
            data = tomllib.load(f)
    except Exception as e:
        logger.warning("读取 %s 失败: %s", CONFIG_PATH, e)
        return {}
    return {k: v for k, v in data.items() if k in _CONFIG_KEYS}


def detect_source_ip(devices: list[dict]) -> Optional[str]:
    """自动探测本机一个能与设备通信的 LAN IP。

    策略:把设备 IP 当作 /22 网段(覆盖 172.21.16-19 这类常见布局),
    遍历本机所有非环回 IPv4,选第一个落入某设备网段的。落选返回 None。
    用于绕过 Clash TUN:绑定物理网卡 IP 让 UDP 不走 TUN。
    """
    import ipaddress
    import netifaces
    # 设备网段集合(/22,容忍跨 /24 的同一物理网络)
    dev_nets = set()
    for d in devices:
        try:
            dev_nets.add(ipaddress.ip_network(f"{d['ip']}/22", strict=False))
        except ValueError:
            continue
    if not dev_nets:
        return None
    for iface in netifaces.interfaces():
        for a in netifaces.ifaddresses(iface).get(netifaces.AF_INET, []):
            ip = a.get("addr")
            if not ip or ip.startswith("127."):
                continue
            try:
                addr = ipaddress.ip_address(ip)
            except ValueError:
                continue
            if any(addr in net for net in dev_nets):
                return ip
    return None


class _SourceIpSocketProxy:
    """代理 socket 模块,让 miio 创建的 UDP socket 绑定到指定源 IP。

    用于绕过 Clash/VPN 等 TUN 模式对局域网 UDP 流量的劫持:这类工具会把
    UDP 54321 收进 TUN 转发,导致 miio 握手报 "No route to host"。绑定本机
    LAN 源 IP 后,内核直接走物理网卡,绕过 TUN。

    仅替换 miio.miioprotocol 模块内的 socket 引用,不污染全局 socket 模块。
    """

    def __init__(self, real_module: types.ModuleType, source_ip: str):
        self._real = real_module
        self._source_ip = source_ip

    def socket(self, *args, **kwargs):
        s = self._real.socket(*args, **kwargs)
        if len(args) >= 2 and args[0] == self._real.AF_INET \
                and args[1] == self._real.SOCK_DGRAM:
            try:
                s.bind((self._source_ip, 0))
            except OSError as e:
                logger.warning("源 IP %s 绑定失败: %s", self._source_ip, e)
        return s

    def __getattr__(self, name):
        return getattr(self._real, name)


def apply_source_ip(source_ip: str) -> None:
    """让 python-miio 的 UDP 通信绑定到 source_ip(绕过 TUN 劫持)。"""
    import miio.miioprotocol as proto
    proto.socket = _SourceIpSocketProxy(proto.socket, source_ip)  # type: ignore[assignment]
    logger.info("已绑定源 IP: %s(用于绕过 TUN/VPN 劫持)", source_ip)


def read_devices(path: Path) -> list[dict]:
    """读取设备清单 CSV,要求列: name, ip, token [, protocol] [, model]。"""
    devices = []
    with path.open(newline="", encoding="utf-8") as f:
        for lineno, row in enumerate(csv.DictReader(f), start=2):
            name = (row.get("name") or "").strip()
            ip = (row.get("ip") or "").strip()
            token = (row.get("token") or "").strip()
            if not (name and ip and token):
                logger.warning("第 %d 行缺少 name/ip/token,已跳过", lineno)
                continue
            devices.append({
                "name": name,
                "ip": ip,
                "token": token,
                "protocol": (row.get("protocol") or "auto").strip().lower(),
                "model": (row.get("model") or "").strip() or None,
            })
    return devices


def _protocol_order(protocol: str):
    """按指定协议返回候选类列表,auto 时先试 MIoT 再回退老 miio。"""
    if protocol == "miot":
        return [(AirPurifierMiot, "miot")]
    if protocol == "miio":
        return [(AirPurifier, "miio")]
    return [(AirPurifierMiot, "miot"), (AirPurifier, "miio")]


def poll_one(dev: dict, timeout: int, filter_warn: int) -> dict:
    """查询单台设备,返回标准化结果 dict。两种协议都失败则标记离线。"""
    result = {
        "name": dev["name"],
        "ip": dev["ip"],
        "model": dev.get("model"),
        "protocol": None,
        "reachable": False,
        "filter_low": False,
        "error": None,
    }
    for field in STATUS_FIELDS:
        result[field] = None

    errors = []
    for cls, label in _protocol_order(dev["protocol"]):
        try:
            device = cls(ip=dev["ip"], token=dev["token"], timeout=timeout,
                         model=dev.get("model"))
            status = device.status()
        except DeviceException as e:
            # 协议层错误(如设备不响应、token 错)——换协议再试
            errors.append(f"{label}: {e}")
            continue
        except (OSError, TimeoutError) as e:
            # 网络层错误——大概率离线,换协议意义不大但仍尝试一次
            errors.append(f"{label}: {type(e).__name__}: {e}")
            continue
        except Exception as e:  # 兜底:不让单台异常拖垮整批
            errors.append(f"{label}: {type(e).__name__}: {e}")
            continue

        result["protocol"] = label
        result["reachable"] = True
        result["model"] = result["model"] or getattr(device, "model", None)
        for field in STATUS_FIELDS:
            val = _safe_getattr(status, field)
            result[field] = _normalize(val)
        break

    if not result["reachable"]:
        result["error"] = " | ".join(errors) or "未知错误"
        return result

    # 滤芯低寿命判定
    life = result["filter_life_remaining"]
    if isinstance(life, (int, float)) and life < filter_warn:
        result["filter_low"] = True
    return result


def _safe_getattr(obj, name):
    """取状态属性,缺失或异常一律返回 None。"""
    try:
        return getattr(obj, name)
    except Exception:
        return None


def _normalize(val):
    """把枚举等非 JSON 原生类型转成可序列化值。"""
    if val is None:
        return None
    # OperationMode 等枚举:取 .value,失败则退回 str
    if hasattr(val, "value"):
        try:
            return val.value
        except Exception:
            return str(val)
    if isinstance(val, (int, float, bool, str)):
        return val
    return str(val)


def poll_all(devices: list[dict], concurrency: int, timeout: int,
             filter_warn: int) -> list[dict]:
    """并发轮询全部设备。"""
    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = {pool.submit(poll_one, dev, timeout, filter_warn): dev
                   for dev in devices}
        for fut in as_completed(futures):
            dev = futures[fut]
            try:
                results.append(fut.result())
            except Exception as e:
                # poll_one 内部已兜底,这里再兜一层防御
                results.append({
                    "name": dev["name"], "ip": dev["ip"], "model": dev.get("model"),
                    "protocol": None, "reachable": False, "filter_low": False,
                    "error": f"worker 异常: {type(e).__name__}: {e}",
                    **{f: None for f in STATUS_FIELDS},
                })
    # 按原清单顺序排序,方便对照
    order = {d["name"]: i for i, d in enumerate(devices)}
    results.sort(key=lambda r: order.get(r["name"], 1 << 30))
    return results


# ---- 输出格式化 ----------------------------------------------------------

def disp_width(s: str) -> int:
    """CJK 等宽字符按 2 列计算,用于终端表格对齐。"""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def pad(s: str, width: int, align: str = "<") -> str:
    """按显示宽度补齐,保证 CJK 设备名对齐。"""
    s = str(s)
    gap = width - disp_width(s)
    if gap <= 0:
        return s
    return s + " " * gap if align == "<" else " " * gap + s


def _fmt(val) -> str:
    if val is None:
        return "-"
    if isinstance(val, float):
        return f"{val:.0f}"
    return str(val)


def print_table(results: list[dict]) -> None:
    """终端打印简表,重点展示运行/滤芯状态。离线和告警设备单独列出。"""
    online = [r for r in results if r["reachable"]]
    offline = [r for r in results if not r["reachable"]]

    cols = [
        ("设备", 16, "<"), ("IP", 15, "<"), ("开", 3, "^"),
        ("模式", 8, "<"), ("PM2.5", 6, ">"), ("温度", 5, ">"),
        ("湿度", 4, ">"), ("滤芯%", 6, ">"), ("已用h", 6, ">"), ("剩d", 5, ">"),
    ]
    print(" ".join(pad(h, w, a) for h, w, a in cols))
    print("-" * sum(w + 1 for _, w, _ in cols))
    for r in online:
        flag = "!" if r["filter_low"] else " "
        cells = [
            r["name"], r["ip"], _fmt(r["is_on"]), _fmt(r["mode"]),
            _fmt(r["aqi"]), _fmt(r["temperature"]), _fmt(r["humidity"]),
            _fmt(r["filter_life_remaining"]), _fmt(r["filter_hours_used"]),
            _fmt(r["filter_left_time"]),
        ]
        print(" ".join(pad(c, w, a) for c, (_, w, a) in zip(cells, cols)) + flag)

    total, olife = len(results), sum(1 for r in results if r["filter_low"])
    print(f"\n合计 {total} 台: 在线 {len(online)} / 离线 {len(offline)}"
          f" / 滤芯告警 {olife}")

    if offline:
        print("\n[离线设备]")
        for r in offline:
            print(f"  {pad(r['name'], 14)} {pad(r['ip'], 15)} {r['error']}")

    if olife:
        print("\n[滤芯低寿命]")
        for r in results:
            if r["filter_low"]:
                print(f"  {pad(r['name'], 14)} 剩余 {r['filter_life_remaining']}%")


def write_csv(results: list[dict], path: Path) -> None:
    fields = ["name", "ip", "model", "protocol", "reachable", "filter_low",
              "error"] + STATUS_FIELDS
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in results:
            w.writerow({k: r.get(k) for k in fields})


def resolve_output(path: Path) -> Path:
    """-o 只给文件名(无目录部分)时,自动放进 reports/ 子目录归档。

    给完整路径(含目录,如 reports/x.csv、/tmp/y.json、./z.csv)则原样使用。
    这样随手 -o r.csv 就进 reports/,而显式指定路径也不受影响。
    """
    if path.parent == Path("."):
        reports = Path(__file__).resolve().parent / "reports"
        reports.mkdir(exist_ok=True)
        return reports / path.name
    return path


def write_json(results: list[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)


# ---- 入口 ---------------------------------------------------------------

def build_argparser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="批量查询小米空气净化器运行状态与滤芯使用情况",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("-i", "--input", type=Path, default=Path("devices.csv"),
                   help="设备清单 CSV 路径")
    p.add_argument("-o", "--output", type=Path, default=None,
                   help="结果输出路径(.csv 或 .json,按扩展名识别)。"
                        "只给文件名时自动存入 reports/ 子目录")
    p.add_argument("--json", action="store_true",
                   help="结果以 JSON 打印到 stdout(不输出表格)")
    p.add_argument("--concurrency", type=int, default=None,
                   help="并发查询数")
    p.add_argument("--timeout", type=int, default=None,
                   help="单台设备查询超时(秒)")
    p.add_argument("--filter-warn", type=int, default=None,
                   help="滤芯剩余百分比低于此值告警")
    p.add_argument("--source-ip", default=None,
                   help="绑定本机 LAN 源 IP(绕过 Clash/VPN 的 TUN 模式劫持)。"
                        "传 'auto' 自动探测;不传则读 config.toml")
    p.add_argument("--quiet", action="store_true", help="只输出告警,抑制正常设备")
    p.add_argument("-v", "--verbose", action="store_true", help="输出调试日志")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = build_argparser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(message)s",
    )

    if not args.input.exists():
        print(f"错误: 设备清单不存在: {args.input}", file=sys.stderr)
        print("请复制 devices.csv.example 为 devices.csv 并填入设备信息,"
              "token 获取方式见 README。", file=sys.stderr)
        return 2

    # 读设备清单(自动探测源 IP 需要先知道设备网段)
    devices = read_devices(args.input)
    if not devices:
        print(f"错误: {args.input} 中没有有效设备", file=sys.stderr)
        return 2

    # 参数优先级:CLI > config.toml > 默认值
    cfg = load_config()
    concurrency = args.concurrency or cfg.get("concurrency") or DEFAULT_CONCURRENCY
    timeout = args.timeout or cfg.get("timeout") or DEFAULT_TIMEOUT
    filter_warn = args.filter_warn or cfg.get("filter_warn") or DEFAULT_FILTER_WARN
    source_ip = args.source_ip or cfg.get("source_ip")

    # source_ip = "auto" 时自动探测本机同网段 IP
    if source_ip == "auto":
        source_ip = detect_source_ip(devices)
        if source_ip:
            logger.info("自动探测到源 IP: %s", source_ip)
        else:
            print("警告: 未能自动探测到与设备同网段的本机 IP,"
                  "UDP 可能被 TUN 劫持。可手动用 --source-ip 指定。", file=sys.stderr)

    if source_ip:
        apply_source_ip(source_ip)

    logger.info("开始查询 %d 台设备(并发 %d,超时 %ds)", len(devices),
                concurrency, timeout)

    results = poll_all(devices, concurrency, timeout, filter_warn)

    # 输出
    if args.output:
        out = resolve_output(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.suffix.lower() == ".json":
            write_json(results, out)
        else:
            write_csv(results, out)
        print(f"结果已写入 {out}", file=sys.stderr)

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    elif not args.quiet:
        print_table(results)
    elif args.quiet:
        # quiet 模式只打印告警摘要
        offline = [r for r in results if not r["reachable"]]
        low = [r for r in results if r["filter_low"]]
        if offline:
            print(f"[离线 {len(offline)}]")
            for r in offline:
                print(f"  {r['name']} {r['ip']}")
        if low:
            print(f"[滤芯告警 {len(low)}]")
            for r in low:
                print(f"  {r['name']} 剩余 {r['filter_life_remaining']}%")
        if not offline and not low:
            print("全部正常")

    # 退出码:有离线或告警则非零,便于 cron / 监控系统捕获
    if any(not r["reachable"] for r in results):
        return 1
    if any(r["filter_low"] for r in results):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

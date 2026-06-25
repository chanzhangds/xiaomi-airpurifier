#!/usr/bin/env python3
"""把 Xiaomi-cloud-tokens-extractor 导出的 tokens.json 转成 devices.csv。

只挑出空气净化器(model 含 airpurifier),自动判断协议:
  - 老款(v1-v7 / m1 / m2 / ma1 / ma2 / sa1 / sa2 / mc1 / mc2)→ miio
  - 3 系 / 4 系(ma4 / mb3 / mb4 / va1 / vb2 / rma1 / za1 等)→ miot
  - 其余 → auto(脚本运行时自动探测)

用法:
  python3 gen_devices_csv.py tokens.json -o devices.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

# 老协议(python-miio 的 AirPurifier 类)支持的型号
OLD_MIIO_MODELS = {
    "zhimi.airpurifier.v1", "zhimi.airpurifier.v2", "zhimi.airpurifier.v3",
    "zhimi.airpurifier.v5", "zhimi.airpurifier.v6", "zhimi.airpurifier.v7",
    "zhimi.airpurifier.m1", "zhimi.airpurifier.m2",
    "zhimi.airpurifier.ma1", "zhimi.airpurifier.ma2",
    "zhimi.airpurifier.sa1", "zhimi.airpurifier.sa2",
    "zhimi.airpurifier.mc1", "zhimi.airpurifier.mc2",
}

# MIoT 协议(AirPurifierMiot 类)支持的型号
MIOT_MODELS = {
    "zhimi.airpurifier.ma4", "zhimi.airpurifier.mb3", "zhimi.airpurifier.mb3a",
    "zhimi.airpurifier.va1", "zhimi.airpurifier.vb2",
    "zhimi.airpurifier.mb4", "zhimi.airp.mb4a", "zhimi.airp.mb5",
    "zhimi.airp.va2", "zhimi.airp.vb4",
    "zhimi.airpurifier.rma1", "zhimi.airp.rmb1",
    "zhimi.airpurifier.za1",
}


def protocol_for(model: str) -> str:
    if model in OLD_MIIO_MODELS:
        return "miio"
    if model in MIOT_MODELS:
        return "miot"
    return "auto"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="tokens.json → devices.csv(仅空气净化器)")
    ap.add_argument("tokens", type=Path, help="token_extractor.py -o 导出的 JSON")
    ap.add_argument("-o", "--output", type=Path, default=Path("devices.csv"),
                    help="输出 CSV 路径")
    args = ap.parse_args(argv)

    if not args.tokens.exists():
        print(f"错误: 找不到 {args.tokens}", file=sys.stderr)
        return 2

    data = json.loads(args.tokens.read_text(encoding="utf-8"))
    rows, skipped = [], 0
    for srv in data:
        for home in srv.get("homes", []):
            for d in home.get("devices", []):
                model = d.get("model", "") or ""
                if "airpurifier" not in model.lower():
                    skipped += 1
                    continue
                ip = (d.get("localip") or "").strip()
                token = (d.get("token") or "").strip()
                name = d.get("name") or ip or model
                if not ip or not token:
                    print(f"  跳过(缺 IP/token): {name} ({model})", file=sys.stderr)
                    skipped += 1
                    continue
                rows.append({
                    "name": name,
                    "ip": ip,
                    "token": token,
                    "protocol": protocol_for(model),
                    "model": model,
                })

    with args.output.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["name", "ip", "token", "protocol", "model"])
        w.writeheader()
        w.writerows(rows)

    by_proto = {}
    for r in rows:
        by_proto[r["protocol"]] = by_proto.get(r["protocol"], 0) + 1
    print(f"已生成 {args.output}: {len(rows)} 台空净"
          f"(协议分布: {by_proto}),跳过 {skipped} 台非空净/缺信息",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

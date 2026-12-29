"""隔离文件夹中的评测交付检查。真实存储权限另在 AC-03 验证。"""

import csv
import hashlib
import json
import struct
import zlib

from compass_agent.tools.artifacts import validate_png


def waterfall(values):
    # 四条柱子依次为基期、纯率增量、结构增量和当期。增量以浮动基线绘制。
    def chunk(name, data):
        return (
            struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
        )

    base, end = values["before"], values["after"]
    mid = base + values["rate"]
    bands = ((0, base), (base, mid), (mid, mid + values["mix"]), (0, end))
    canvas = []
    for y in range(240, 0, -1):
        row = bytearray([0])
        for a, b in bands:
            color = b"\xd4\x61\x42" if b < a else b"\x1b\x7e\x8a"
            row.extend(
                (color if min(a, b) * 5 < y <= max(a, b) * 5 else b"\xff" * 3) * 32 + b"\xff" * 24
            )
        canvas.append(row)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 160, 240, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"".join(canvas)))
        + chunk(b"IEND", b"")
    )


def export(folder, facts):
    folder.mkdir(parents=True, exist_ok=True)
    files = {
        "snapshot.json": json.dumps(facts, ensure_ascii=False).encode(),
        "attribution-report.md": (
            "# 毛利归因\n\n"
            f"毛利率由 {facts['before']}% 变为 {facts['after']}%。"
            f"纯率变化 {facts['rate']} pp，结构变化 {facts['mix']} pp。\n"
        ).encode(),
        "contribution-breakdown.csv": (
            f"effect,pp\nrate,{facts['rate']}\nmix,{facts['mix']}\n"
        ).encode(),
        "waterfall.png": waterfall(facts),
    }
    for name, body in files.items():
        (folder / name).write_bytes(body)
    return {name: hashlib.sha256(body).hexdigest() for name, body in files.items()}


def validate(folder, digests, answer):
    for name, digest in digests.items():
        data = (folder / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            return False
    snapshot = json.loads((folder / "snapshot.json").read_bytes())
    report = (folder / "attribution-report.md").read_text(encoding="utf8")
    with (folder / "contribution-breakdown.csv").open(encoding="utf8") as file:
        effects = {r["effect"]: float(r["pp"]) for r in csv.DictReader(file)}
    chart = (folder / "waterfall.png").read_bytes()
    validate_png(chart)
    return (
        len(digests) == 4
        and snapshot == answer
        and set(effects) == {"rate", "mix"}
        and all(snapshot[k] == v and f"{v} pp" in report for k, v in effects.items())
        and abs(sum(effects.values()) + snapshot["before"] - snapshot["after"]) <= 0.02
        and chart == waterfall(snapshot)
    )

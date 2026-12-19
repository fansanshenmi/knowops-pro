"""Build versioned synthetic Markdown fixtures. No network or private inputs."""

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1] / "backend/app/knowledge/synthetic"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, obj):
    path.write_bytes((json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode())


def cases():
    rows = {}
    for line in (HERE / "cases.txt").read_text(encoding="utf8").splitlines():
        if line.startswith("# "):
            domain = line[2:]
            continue
        rows[f"R{len(rows) + 1:03d}"] = (domain, *line.split("|"))
    assert len(rows) == 186
    return rows


def manual(row):
    tech, fault, signal, metric, remedy, _, _ = row
    sections = {
        "现象": f"演练中观察到{signal}。先确定首次出现时间，记录受影响实例和没有复现的同组实例。"
        f"如果只在发布批次内出现，优先比较版本差异，再判断是否涉及{fault}。",
        "取证": f"从只读监控或脱敏日志中查找 {metric}。对齐异常前后各五分钟，"
        f"并按实例区分采样缺失与真实变化。保留能把该信号关联到“{signal}”的时间线。",
        "辨析": f"单凭“{signal}”无法确定根因。将 {metric} 与同负载健康样本比较。"
        "如果两组表现相同，先检查共用依赖、采集偏差和上游变更，不把相关性当作因果。",
        "处理": f"证据支持{fault}时，建议{remedy}。先在隔离环境复现，保留原配置和回退步骤。"
        "涉及权限、写入或停机的变更需单独审批，一次只验证一个假设。",
        "验证": f"复核“{remedy}”的效果。使用相同输入和并发重放合成负载，"
        f"检查是否仍有“{signal}”，同时比较错误率和响应时间，避免把流量下降当作修复。",
        "交接": f"在合成工单中标明 {metric} 的取证窗口、影响范围与反例。"
        f"若{fault}仍未排除，交由{tech}值班人员复核，附上尚未验证的建议“{remedy}”。"
        "记录仅供演练，不能据此推断线上状态。",
    }
    return (
        "\n\n---\n\n".join(
            f"## {tech} {fault} · {name}\n\n{content}" for name, content in sections.items()
        )
        + "\n"
    )


def build():
    directory = ROOT / "phase1"
    directory.mkdir(exist_ok=True)
    corpus = json.loads((ROOT / "corpus.json").read_bytes())
    for key, row in cases().items():
        filename = f"phase1/{key}.md"
        (ROOT / filename).write_bytes(manual(row).encode())
        corpus.append(dict(source=key, filename=filename, title=f"{row[0]} {row[1]}"))
    save(HERE / "corpus.json", corpus)
    policy = json.loads((ROOT / "policy.json").read_bytes())
    policy["version"] = "synthetic-phase1-500"
    policy["source_sha256"] = sorted(
        set(policy["source_sha256"]) | {digest(manual(row).encode()) for row in cases().values()}
    )
    save(ROOT / "policy.json", policy)


if __name__ == "__main__":
    build()

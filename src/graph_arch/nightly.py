"""入口 3: 夜间维护（design-v1.1 §8）

优先级: 先补缺失边（阻断级）→ 再删多余边 → 然后修失效指针 → 最后修过期摘要。
指针有效性校验优先于内容正确性（图是路由层，内容归源头管）。

运行: python -m graph_arch.nightly [--dry-run]
定时: Windows 任务计划每日 02:00
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from .graph.client import execute_read
from .graph.queries import list_all_nodes
from .settings import REPO_ROOT, load_settings
from .tasks.queue import scan_timeouts
from .tasks.dead_letter import add_dead_letter


def check_pointers(dry_run: bool = True) -> dict:
    """指针有效性校验：节点 path 是否仍指向有效目标（相对仓库根）。"""
    report = {"invalid": [], "checked": 0}
    for n in list_all_nodes():
        path = n.get("path")
        if not path:
            continue
        report["checked"] += 1
        # 跳过非文件系统指针（url、连接串、runs 记录）
        if "://" in str(path) or str(path).startswith("runs/"):
            continue
        target = REPO_ROOT / str(path)
        if not target.exists():
            report["invalid"].append({"id": n["id"], "path": path})
            if not dry_run:
                add_dead_letter({
                    "reason": "pointer_invalid",
                    "node": n["id"], "path": path,
                    "message": "指针目标不存在，需确认是移动还是删除",
                })
    return report


def check_stale_nodes() -> dict:
    """stale 节点清单（供维护 agent 与桌面端关注）。"""
    stale = list_all_nodes(status="stale")
    return {"count": len(stale), "nodes": [n["id"] for n in stale]}


def check_task_timeouts() -> dict:
    """认领超时任务 → 死信。"""
    expired = scan_timeouts()
    for t in expired:
        add_dead_letter({
            "reason": "claim_timeout",
            "task": t,
            "message": "任务认领超时未处理，转死信人工审计",
        })
    return {"expired": len(expired), "tasks": [t["task_id"] for t in expired]}


def run(dry_run: bool = False) -> dict:
    report = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "dry_run": dry_run,
        "pointers": check_pointers(dry_run=dry_run),
        "stale": check_stale_nodes(),
        "task_timeouts": check_task_timeouts(),
    }
    out = load_settings().changelog_dir / f"nightly-{datetime.now():%Y%m%d}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只报告不修正")
    args = ap.parse_args()
    report = run(dry_run=args.dry_run)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

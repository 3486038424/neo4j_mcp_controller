"""Hook actions（design-v1.1 §6.5 内置 action 类型）"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from ..graph.client import execute_read, execute_write
from ..graph.queries import impact, subscribers_of
from ..settings import load_settings


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def mark_stale(node_id: str, chain_id: str) -> dict[str, Any]:
    """将节点的全部下游标记为 stale（幂等：已 stale 则跳过 → 链收敛）。"""
    affected = impact(node_id, direction="downstream")
    changed, skipped = [], []
    for n in affected:
        if n["status"] == "stale":
            skipped.append(n["id"])
            continue
        execute_write(
            "MATCH (n) WHERE n.id = $id SET n.status = 'stale', n.updated_at = $now",
            id=n["id"], now=_now(),
        )
        changed.append(n["id"])
    return {"action": "mark_stale", "changed": changed, "skipped_idempotent": skipped,
            "converged": len(changed) == 0}


def dispatch_task(node_id: str, message: str, chain_id: str,
                  use_subscribers: bool = True) -> dict[str, Any]:
    """向订阅该节点邻域的 Agent 角色分发任务（写任务队列文件）。

    幂等：同一链中相同节点已分发过同消息则跳过。
    """
    tasks_dir = load_settings().changelog_dir / "tasks"
    tasks_dir.mkdir(parents=True, exist_ok=True)

    # 幂等检查：同链同节点不重复分发
    for p in tasks_dir.glob("*.json"):
        try:
            t = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if (t.get("trigger_chain_id") == chain_id
                and t.get("source_node") == node_id
                and t.get("status") in ("pending", "claimed")):
            return {"action": "dispatch_task", "dispatched": [],
                    "skipped_idempotent": True, "converged": True}

    subscribers = subscribers_of(node_id) if use_subscribers else []
    task_id = f"task-{uuid.uuid4().hex[:8]}"
    task = {
        "task_id": task_id, "status": "pending",
        "source_node": node_id, "message": message,
        "subscribers": subscribers, "claimed_by": None,
        "trigger_chain_id": chain_id, "created_at": _now(),
    }
    (tasks_dir / f"{task_id}.json").write_text(
        json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"action": "dispatch_task", "task_id": task_id,
            "dispatched": subscribers, "converged": False}


def open_issue(target: str, message: str, chain_id: str) -> dict[str, Any]:
    """记录 issue（v1 简化为 JSONL；后续可接 git issue 系统）。"""
    f = load_settings().changelog_dir / "issues.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    rec = {"ts": _now(), "target": target, "message": message,
           "trigger_chain_id": chain_id, "status": "open"}
    with f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return {"action": "open_issue", "target": target, "converged": True}


def rerun_pipeline(process_id: str, chain_id: str) -> dict[str, Any]:
    """标记管线需要重跑（v1 记录意图，实际重跑由管线 owner 执行）。"""
    f = load_settings().changelog_dir / "rerun-requests.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": _now(), "process": process_id,
                             "trigger_chain_id": chain_id},
                            ensure_ascii=False) + "\n")
    return {"action": "rerun_pipeline", "process": process_id, "converged": True}


def log_only(message: str, chain_id: str) -> dict[str, Any]:
    """仅记录，不执行（观察期规则）。"""
    f = load_settings().changelog_dir / "hook-observations.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": _now(), "message": message,
                             "trigger_chain_id": chain_id},
                            ensure_ascii=False) + "\n")
    return {"action": "log_only", "converged": True}

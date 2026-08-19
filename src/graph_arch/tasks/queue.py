"""任务队列：Hook 分发任务的存取、认领、超时（design-v1.1 §6.6）

文件存储（changelog/tasks/*.json）。认领同时写 CLAIMS 边（防撞车的排他标记）。
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..settings import load_settings


def _tasks_dir() -> Path:
    d = load_settings().changelog_dir / "tasks"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load(task_id: str) -> dict[str, Any] | None:
    p = _tasks_dir() / f"{task_id}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _save(task: dict[str, Any]) -> None:
    (_tasks_dir() / f"{task['task_id']}.json").write_text(
        json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")


def list_tasks(status: str | None = None) -> list[dict[str, Any]]:
    out = []
    for p in sorted(_tasks_dir().glob("*.json")):
        try:
            t = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if status is None or t.get("status") == status:
            out.append(t)
    return out


def claim_task(task_id: str, agent_id: str) -> dict[str, Any]:
    """认领任务。已被认领则拒绝（防撞车）。同时写 CLAIMS 边作为排他标记。"""
    task = _load(task_id)
    if task is None:
        raise KeyError(f"任务不存在: {task_id}")
    if task["status"] == "claimed" and task.get("claimed_by") != agent_id:
        return {"status": "rejected", "reason": f"已被 {task['claimed_by']} 认领",
                "task_id": task_id}
    if task["status"] in ("completed", "dead"):
        return {"status": "rejected", "reason": f"任务已 {task['status']}",
                "task_id": task_id}

    task["status"] = "claimed"
    task["claimed_by"] = agent_id
    task["claimed_at"] = datetime.now(timezone.utc).isoformat()
    _save(task)

    from ..graph.client import execute_write
    try:
        execute_write(
            """
            MERGE (ag:Agent {id: $ag})
            WITH ag
            MATCH (n) WHERE n.id = $node
            MERGE (ag)-[:CLAIMS]->(n)
            """,
            ag=agent_id, node=task.get("source_node", ""),
        )
    except Exception:
        pass  # CLAIMS 边是辅助标记，失败不阻断认领

    return {"status": "claimed", "task_id": task_id, "claimed_by": agent_id}


def complete_task(task_id: str, agent_id: str) -> dict[str, Any]:
    task = _load(task_id)
    if task is None:
        raise KeyError(f"任务不存在: {task_id}")
    task["status"] = "completed"
    task["completed_at"] = datetime.now(timezone.utc).isoformat()
    _save(task)
    return {"status": "completed", "task_id": task_id}


def scan_timeouts() -> list[dict[str, Any]]:
    """认领超时扫描（nightly 调用）：超时任务转回 pending 或进死信。"""
    timeout = load_settings().task_claim_timeout_sec
    now = time.time()
    expired = []
    for t in list_tasks(status="claimed"):
        claimed_at = t.get("claimed_at")
        if not claimed_at:
            continue
        try:
            ts = datetime.fromisoformat(claimed_at).timestamp()
        except ValueError:
            continue
        if now - ts > timeout:
            expired.append(t)
    return expired

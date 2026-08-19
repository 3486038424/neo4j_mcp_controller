"""意图请求模型与图写入（design-v1.1 §4）

写路径唯一入口。所有图写入必经本模块，Hook 触发内嵌于 apply_intent 中——
这是「应用层拦截器」方案的物理保证：MCP server / git hook / nightly / merger
全部调用 apply_intent，无法绕过 Hook。
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ..settings import load_settings
from .client import execute_read, execute_write


class NodeCreate(BaseModel):
    id: str
    label: str  # Requirement | Module | DataEntity | Process | Agent
    props: dict[str, Any] = Field(default_factory=dict)


class NodeUpdate(BaseModel):
    id: str
    props: dict[str, Any] = Field(default_factory=dict)


class EdgeCreate(BaseModel):
    from_id: str = Field(alias="from")
    type: str
    to: str
    props: dict[str, Any] = Field(default_factory=dict)

    model_config = {"populate_by_name": True}


class EdgeRemove(BaseModel):
    from_id: str = Field(alias="from")
    type: str
    to: str

    model_config = {"populate_by_name": True}


class IntentRequest(BaseModel):
    """Agent 声明的图变更（待核验）。

    work_notes 承载工作过程状态（决策理由、备选方案指针）——
    状态落图纪律的一部分：下一个随生随灭的实例需要知道「为什么这么改」。
    """
    task_id: str
    base_revision: str = ""
    nodes_to_create: list[NodeCreate] = Field(default_factory=list)
    nodes_to_update: list[NodeUpdate] = Field(default_factory=list)
    edges_to_create: list[EdgeCreate] = Field(default_factory=list)
    edges_to_remove: list[EdgeRemove] = Field(default_factory=list)
    work_notes: str = ""
    summary: str = ""
    actor: str = "unknown-agent"
    ts: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def _intents_dir() -> Path:
    d = load_settings().changelog_dir / "intents"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _changelog_file() -> Path:
    d = load_settings().changelog_dir
    d.mkdir(parents=True, exist_ok=True)
    return d / "graph-changes.jsonl"


def submit_intent(intent: IntentRequest) -> dict[str, Any]:
    """缓存意图请求（pending 状态），不立即写图。返回 pending 记录。"""
    path = _intents_dir() / f"{intent.task_id}.json"
    path.write_text(intent.model_dump_json(indent=2), encoding="utf-8")
    return {"status": "pending", "task_id": intent.task_id, "path": str(path)}


def list_pending() -> list[dict[str, Any]]:
    out = []
    for p in sorted(_intents_dir().glob("*.json")):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            continue
    return out


def get_pending(task_id: str) -> IntentRequest | None:
    path = _intents_dir() / f"{task_id}.json"
    if not path.exists():
        return None
    return IntentRequest.model_validate_json(path.read_text(encoding="utf-8"))


def remove_pending(task_id: str) -> None:
    path = _intents_dir() / f"{task_id}.json"
    path.unlink(missing_ok=True)


def _append_changelog(record: dict[str, Any]) -> None:
    with _changelog_file().open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _graph_revision() -> str:
    """图 revision：changelog 行数作为单调递增版本号。"""
    f = _changelog_file()
    if not f.exists():
        return "graph-rev-0"
    with f.open(encoding="utf-8") as fh:
        return f"graph-rev-{sum(1 for _ in fh)}"


def _node_exists(node_id: str) -> bool:
    rows = execute_read("MATCH (n) WHERE n.id = $id RETURN count(n) AS c", id=node_id)
    return rows[0]["c"] > 0


def validate_intent_structure(intent: IntentRequest) -> list[str]:
    """review 协议第 1/4 步：存在性 + 格式校验（不依赖 LLM 的部分）。

    返回问题列表，空列表 = 通过。
    """
    problems: list[str] = []
    valid_labels = {"Requirement", "Module", "DataEntity", "Process", "Agent"}
    valid_edges = {
        "PRODUCES", "CONSUMES", "OUTPUTS", "IMPORTS",
        "DEPENDS_ON", "IMPLEMENTS", "TRACES_TO", "REFERENCES",
        "SUBSCRIBES_TO", "CLAIMS",
    }
    for nc in intent.nodes_to_create:
        if nc.label not in valid_labels:
            problems.append(f"非法节点类型: {nc.label} ({nc.id})")
        if _node_exists(nc.id):
            problems.append(f"节点已存在，应使用 nodes_to_update: {nc.id}")
    for nu in intent.nodes_to_update:
        if not _node_exists(nu.id):
            problems.append(f"待更新节点不存在: {nu.id}")
    for e in intent.edges_to_create:
        if e.type not in valid_edges:
            problems.append(f"非法边类型: {e.type}")
        if not _node_exists(e.from_id) and not any(nc.id == e.from_id for nc in intent.nodes_to_create):
            problems.append(f"边起点不存在: {e.from_id}")
        if not _node_exists(e.to) and not any(nc.id == e.to for nc in intent.nodes_to_create):
            problems.append(f"边终点不存在: {e.to}")
    for e in intent.edges_to_remove:
        rows = execute_read(
            "MATCH (a)-[r]->(b) WHERE a.id=$f AND b.id=$t AND type(r)=$ty RETURN count(r) AS c",
            f=e.from_id, t=e.to, ty=e.type,
        )
        if rows[0]["c"] == 0:
            problems.append(f"待删除边不存在: {e.from_id}-[{e.type}]->{e.to}")
    return problems


def apply_intent(task_id: str, commit: str = "") -> dict[str, Any]:
    """正式写图（review 通过后调用）。

    流程：执行节点/边变更 → 收集事件 → 写 change log → 触发 Hook。
    返回应用结果与触发的事件列表。
    """
    intent = get_pending(task_id)
    if intent is None:
        raise KeyError(f"pending 意图不存在: {task_id}")

    events: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc).isoformat()

    for nc in intent.nodes_to_create:
        props = {**nc.props, "id": nc.id, "created_at": now, "updated_at": now}
        execute_write(
            f"MERGE (n:{nc.label} {{id: $id}}) SET n += $props",
            id=nc.id, props=props,
        )
        events.append({"event_type": "node_created", "node_id": nc.id,
                       "after": props, "actor": intent.actor})

    for nu in intent.nodes_to_update:
        before_rows = execute_read(
            "MATCH (n) WHERE n.id = $id RETURN properties(n) AS p", id=nu.id)
        before = before_rows[0]["p"] if before_rows else {}
        execute_write(
            "MATCH (n) WHERE n.id = $id SET n += $props, n.updated_at = $now",
            id=nu.id, props=nu.props, now=now,
        )
        events.append({"event_type": "node_updated", "node_id": nu.id,
                       "before": before, "after": nu.props, "actor": intent.actor})

    for e in intent.edges_to_create:
        props = {**e.props, "since": now, "commit": commit, "verified_at": now}
        execute_write(
            f"""
            MATCH (a) WHERE a.id = $f
            MATCH (b) WHERE b.id = $t
            MERGE (a)-[r:{e.type}]->(b) SET r += $props
            """,
            f=e.from_id, t=e.to, props=props,
        )
        events.append({"event_type": "edge_created",
                       "edge": {"from": e.from_id, "type": e.type, "to": e.to},
                       "actor": intent.actor})

    for e in intent.edges_to_remove:
        execute_write(
            f"""
            MATCH (a)-[r:{e.type}]->(b) WHERE a.id = $f AND b.id = $t
            DELETE r
            """,
            f=e.from_id, t=e.to,
        )
        events.append({"event_type": "edge_deleted",
                       "edge": {"from": e.from_id, "type": e.type, "to": e.to},
                       "actor": intent.actor})

    chain_id = f"tc-{uuid.uuid4().hex[:8]}"
    for ev in events:
        ev["trigger_chain_id"] = chain_id
        ev["ts"] = now
        ev["commit"] = commit

    _append_changelog({
        "ts": now, "actor": intent.actor, "action": "apply_intent",
        "task_id": task_id, "commit": commit, "trigger_chain_id": chain_id,
        "events": events, "work_notes": intent.work_notes,
        "summary": intent.summary, "revision": _graph_revision(),
    })

    remove_pending(task_id)

    # Hook 触发内嵌于写入路径 —— 所有写图入口必经此处
    from ..hooks.engine import dispatch
    hook_results = dispatch(events)

    return {
        "status": "applied", "task_id": task_id,
        "events": len(events), "trigger_chain_id": chain_id,
        "hook_results": hook_results,
    }


def current_revision() -> str:
    return _graph_revision()


def read_changelog(limit: int = 50) -> list[dict[str, Any]]:
    f = _changelog_file()
    if not f.exists():
        return []
    lines = f.read_text(encoding="utf-8").strip().splitlines()
    out = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out

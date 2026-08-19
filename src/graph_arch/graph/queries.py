"""影响分析与上下文导航查询（design-v1.1 §5）

影响传播方向规则（「谁依赖我」沿依赖边反向 + 「我产出的」沿产出边正向）：
- 反向遍历（downstream）: CONSUMES / IMPORTS / DEPENDS_ON / IMPLEMENTS / TRACES_TO / REFERENCES
- 正向遍历（downstream）: OUTPUTS / PRODUCES
upstream 查询则方向取反。

采用应用层 BFS 而非单条 Cypher 变长路径：
Cypher 的 * 变长路径要求同一边模式同方向，无法表达「反向+正向」混合传播链
（如 b -(反)-> c -(正)-> d）。BFS 逐层扩展，逻辑透明且便于 hops 限制与状态过滤。
"""
from __future__ import annotations

from collections import deque
from typing import Any

from .client import execute_read

# downstream 传播：从这些边的「被指向端」向「发出端」传播（谁依赖我）
DEPENDENCY_EDGES = ["CONSUMES", "IMPORTS", "DEPENDS_ON", "IMPLEMENTS", "TRACES_TO", "REFERENCES"]
# downstream 传播：沿这些边的正向传播（我产出的）
PRODUCTION_EDGES = ["OUTPUTS", "PRODUCES"]

ALL_EDGES = DEPENDENCY_EDGES + PRODUCTION_EDGES


def _neighbors_downstream(node_id: str) -> list[str]:
    """downstream 方向的一步邻居：依赖我的人 + 我的产物。"""
    rows = execute_read(
        f"""
        MATCH (n)-[r]->(m) WHERE m.id = $id AND type(r) IN $dep
        RETURN n.id AS nid
        UNION
        MATCH (n)-[r]->(m) WHERE n.id = $id AND type(r) IN $prod
        RETURN m.id AS nid
        """,
        id=node_id, dep=DEPENDENCY_EDGES, prod=PRODUCTION_EDGES,
    )
    return [r["nid"] for r in rows]


def _neighbors_upstream(node_id: str) -> list[str]:
    """upstream 方向的一步邻居：我依赖的 + 产出我的。"""
    rows = execute_read(
        f"""
        MATCH (n)-[r]->(m) WHERE n.id = $id AND type(r) IN $dep
        RETURN m.id AS nid
        UNION
        MATCH (n)-[r]->(m) WHERE m.id = $id AND type(r) IN $prod
        RETURN n.id AS nid
        """,
        id=node_id, dep=DEPENDENCY_EDGES, prod=PRODUCTION_EDGES,
    )
    return [r["nid"] for r in rows]


def impact(node_id: str, direction: str = "downstream", max_hops: int = 25) -> list[dict[str, Any]]:
    """影响分析：从 node_id 出发做 BFS，返回受影响节点及传播距离。

    - direction="downstream": 谁会被 node_id 的变更波及（谁依赖我 + 我的产物）
    - direction="upstream": node_id 依赖谁（变更来源追溯）
    返回按 hops 升序，含 layer/type/status/hops。
    """
    step = _neighbors_downstream if direction == "downstream" else _neighbors_upstream
    visited: dict[str, int] = {}
    queue: deque[tuple[str, int]] = deque([(nid, 1) for nid in step(node_id)])

    while queue:
        nid, hops = queue.popleft()
        if nid in visited or hops > max_hops:
            continue
        visited[nid] = hops
        for nxt in step(nid):
            if nxt not in visited:
                queue.append((nxt, hops + 1))

    if not visited:
        return []

    rows = execute_read(
        """
        MATCH (n) WHERE n.id IN $ids
        RETURN n.id AS id, n.layer AS layer, labels(n) AS labels,
               n.status AS status, n.summary AS summary, n.path AS path
        """,
        ids=list(visited.keys()),
    )
    out = []
    for r in rows:
        node_type = r["labels"][0] if r["labels"] else "Unknown"
        out.append({
            "id": r["id"], "layer": r["layer"], "type": node_type,
            "status": r["status"], "summary": r.get("summary"),
            "path": r.get("path"), "hops": visited[r["id"]],
        })
    out.sort(key=lambda x: (x["hops"], x["id"]))
    return out


def context(node_id: str) -> dict[str, Any]:
    """邻域导航：返回节点的导航信息（摘要+指针+状态+skill_hint）与一步邻居。

    Agent 诞生后的图导航入口。返回的是导航信息而非内容本身——
    细节由 skill 按 path 指针从源头加载（design-v1.1 §3.6）。
    """
    rows = execute_read(
        """
        MATCH (n) WHERE n.id = $id
        OPTIONAL MATCH (n)-[r]-(neighbor)
        RETURN n.id AS id, labels(n) AS labels, n.layer AS layer,
               n.name AS name, n.summary AS summary, n.path AS path,
               n.status AS status, n.skill_hint AS skill_hint,
               collect(DISTINCT {id: neighbor.id, rel: type(r)}) AS neighborhood
        """,
        id=node_id,
    )
    if not rows:
        raise KeyError(f"节点不存在: {node_id}")
    r = rows[0]
    return {
        "id": r["id"], "type": r["labels"][0] if r["labels"] else "Unknown",
        "layer": r["layer"], "name": r["name"], "summary": r["summary"],
        "path": r["path"], "status": r["status"], "skill_hint": r["skill_hint"],
        "neighborhood": [x for x in r["neighborhood"] if x["id"]],
    }


def get_node(node_id: str) -> dict[str, Any] | None:
    rows = execute_read(
        "MATCH (n) WHERE n.id = $id RETURN properties(n) AS props, labels(n) AS labels",
        id=node_id,
    )
    if not rows:
        return None
    return {"props": rows[0]["props"], "labels": rows[0]["labels"]}


def list_all_nodes(layer: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
    where, params = [], {}
    if layer:
        where.append("n.layer = $layer")
        params["layer"] = layer
    if status:
        where.append("n.status = $status")
        params["status"] = status
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    return execute_read(
        f"""
        MATCH (n) {clause}
        RETURN n.id AS id, labels(n) AS labels, n.layer AS layer, n.name AS name,
               n.summary AS summary, n.path AS path, n.status AS status
        ORDER BY n.layer, n.id
        """,
        **params,
    )


def list_all_edges() -> list[dict[str, Any]]:
    return execute_read(
        """
        MATCH (a)-[r]->(b)
        RETURN a.id AS from_id, type(r) AS type, b.id AS to_id,
               properties(r) AS props
        """
    )


def subscribers_of(node_id: str) -> list[str]:
    """订阅了 node_id 邻域的 Agent 角色 id 列表（SUBSCRIBES_TO 边，含一步邻域）。"""
    rows = execute_read(
        """
        MATCH (ag:Agent)-[:SUBSCRIBES_TO]->(anchor)
        WHERE anchor.id = $id
           OR EXISTS { MATCH (anchor)-[]-(x) WHERE x.id = $id }
        RETURN DISTINCT ag.id AS agent_id
        """,
        id=node_id,
    )
    return [r["agent_id"] for r in rows]

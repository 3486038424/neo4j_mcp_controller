"""impact 查询的传播方向逻辑测试（mock Neo4j 层，验证 BFS 规则）

验证 §3.7 管线: data:dataset_b 的 downstream 应覆盖 8 个节点
（tool_c, tool_e, excel_d, excel_f, tool_g, excel_h, client, server），
且 hop 数正确（b→c/e=1, →d/f=2, →g=3, →h=4, →client/server=5）。
"""
from __future__ import annotations

from unittest.mock import patch

from graph_arch.graph import queries

EDGES = [
    ("proc:ai_run_001", "PRODUCES", "data:dataset_b"),
    ("module:tool_c", "CONSUMES", "data:dataset_b"),
    ("module:tool_c", "OUTPUTS", "data:excel_d"),
    ("module:tool_e", "CONSUMES", "data:dataset_b"),
    ("module:tool_e", "OUTPUTS", "data:excel_f"),
    ("module:tool_g", "CONSUMES", "data:excel_d"),
    ("module:tool_g", "CONSUMES", "data:excel_f"),
    ("module:tool_g", "OUTPUTS", "data:excel_h"),
    ("module:client", "IMPORTS", "data:excel_h"),
    ("module:server", "IMPORTS", "data:excel_h"),
]

NODE_META = {
    nid: {"layer": "data" if nid.startswith("data:") else "module",
          "labels": ["DataEntity" if nid.startswith("data:") else "Module"],
          "status": "active", "summary": None, "path": None}
    for e in EDGES for nid in e[::2]
}


def fake_execute_read(cypher: str, **params):
    if "RETURN n.id AS nid" in cypher and "MATCH (n)-[r]->(m) WHERE m.id" in cypher:
        # downstream step: 依赖我的人（m.id = $id 时取 n）+ 我的产物（n.id = $id 时取 m）
        nid = params["id"]
        dep_hits = [a for a, t, b in EDGES if b == nid and t in params["dep"]]
        prod_hits = [b for a, t, b in EDGES if a == nid and t in params["prod"]]
        return [{"nid": x} for x in dep_hits + prod_hits]
    if "MATCH (n) WHERE n.id IN $ids" in cypher:
        return [{"id": i, **NODE_META[i]} for i in params["ids"]]
    raise AssertionError(f"未预期的查询: {cypher[:80]}")


@patch.object(queries, "execute_read", side_effect=fake_execute_read)
def test_impact_pipeline_downstream(mock):
    result = queries.impact("data:dataset_b")
    ids = {n["id"] for n in result}
    assert ids == {
        "module:tool_c", "module:tool_e", "data:excel_d", "data:excel_f",
        "module:tool_g", "data:excel_h", "module:client", "module:server",
    }
    assert len(result) == 8
    hops = {n["id"]: n["hops"] for n in result}
    assert hops["module:tool_c"] == 1
    assert hops["data:excel_d"] == 2
    assert hops["module:tool_g"] == 3
    assert hops["data:excel_h"] == 4
    assert hops["module:client"] == 5
    # 上游（AI 运行）不在下游影响范围内
    assert "proc:ai_run_001" not in ids

"""图合并器（design-v1.1 §4.5）：多分支意图序列的语义冲突检测与合并"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .writer import IntentRequest, apply_intent, submit_intent


def load_intents_from_dir(directory: str | Path) -> list[IntentRequest]:
    d = Path(directory)
    if not d.exists():
        return []
    out = []
    for p in sorted(d.glob("*.json")):
        try:
            out.append(IntentRequest.model_validate_json(p.read_text(encoding="utf-8")))
        except Exception:
            continue
    out.sort(key=lambda i: i.ts)
    return out


def detect_conflicts(a: list[IntentRequest], b: list[IntentRequest]) -> list[dict[str, Any]]:
    """检测两个意图序列间的语义冲突（design-v1.1 §4.5 冲突类型表）。

    - 两边加不同节点/边 → 无冲突
    - 两边加同一节点 → 幂等合并（属性一致则无冲突，不一致则冲突）
    - 一边加边一边删同一条边 → 冲突
    - 两边改同一节点属性（同属性不同值）→ 冲突
    """
    conflicts: list[dict[str, Any]] = []

    def collect(intents: list[IntentRequest]):
        creates, updates, edge_adds, edge_dels = {}, {}, {}, {}
        for it in intents:
            for nc in it.nodes_to_create:
                creates[nc.id] = nc.props
            for nu in it.nodes_to_update:
                updates.setdefault(nu.id, {}).update(nu.props)
            for e in it.edges_to_create:
                edge_adds[(e.from_id, e.type, e.to)] = e.props
            for e in it.edges_to_remove:
                edge_dels[(e.from_id, e.type, e.to)] = True
        return creates, updates, edge_adds, edge_dels

    ca, ua, ea, da = collect(a)
    cb, ub, eb, db = collect(b)

    for nid in set(ca) & set(cb):
        if ca[nid] != cb[nid]:
            conflicts.append({"type": "node_create_diverged", "node": nid,
                              "detail": "两分支创建同一节点但属性不一致"})

    for nid in set(ua) & set(ub):
        for prop in set(ua[nid]) & set(ub[nid]):
            if ua[nid][prop] != ub[nid][prop]:
                conflicts.append({"type": "node_prop_conflict", "node": nid,
                                  "prop": prop,
                                  "detail": f"两分支修改同一属性: {prop}"})

    for key in set(ea) & set(db):
        conflicts.append({"type": "edge_add_vs_delete", "edge": key,
                          "detail": "A 分支加边，B 分支删同一条边"})
    for key in set(eb) & set(da):
        conflicts.append({"type": "edge_add_vs_delete", "edge": key,
                          "detail": "B 分支加边，A 分支删同一条边"})

    return conflicts


def merge_intents(a: list[IntentRequest], b: list[IntentRequest]) -> list[IntentRequest]:
    """无冲突时按时间序合并两个意图序列。"""
    merged = sorted(a + b, key=lambda i: i.ts)
    return merged


def run_merge(branch_intents_dir: str | Path,
              main_intents_dir: str | Path | None = None,
              commit: str = "") -> dict[str, Any]:
    """post-merge 入口：合并分支意图到主图。

    返回 {status: merged|conflict, applied: N, conflicts: [...]}。
    冲突时不写图，由 Agent 仲裁后重试。
    """
    branch = load_intents_from_dir(branch_intents_dir)
    main = load_intents_from_dir(main_intents_dir) if main_intents_dir else []

    conflicts = detect_conflicts(main, branch)
    if conflicts:
        return {"status": "conflict", "applied": 0, "conflicts": conflicts}

    applied = 0
    for intent in merge_intents(main, branch):
        submit_intent(intent)
        apply_intent(intent.task_id, commit=commit)
        applied += 1
    return {"status": "merged", "applied": applied, "conflicts": []}

"""Hook Engine：事件捕获、规则匹配、订阅分发（design-v1.1 §6）

全量捕获（所有写图必经 writer.apply_intent → dispatch），订阅消费（hooks.yaml 注册规则）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from ..settings import CONFIG_DIR, load_settings
from ..tasks.dead_letter import add_dead_letter
from . import actions, cycle_guard


def _load_rules() -> list[dict[str, Any]]:
    path = CONFIG_DIR / "hooks.yaml"
    if not path.exists():
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [r for r in raw.get("hooks", []) if r.get("enabled", True)]


def _matches(rule: dict[str, Any], event: dict[str, Any]) -> bool:
    if event["event_type"] not in rule.get("events", []):
        return False
    match = rule.get("match", {}) or {}

    if match.get("node_label"):
        from ..graph.queries import get_node
        node = get_node(event.get("node_id", ""))
        if not node or match["node_label"] not in node["labels"]:
            return False

    if match.get("edge_type"):
        edge = event.get("edge", {})
        if edge.get("type") != match["edge_type"]:
            return False

    if match.get("prop_changed"):
        after = event.get("after", {}) or {}
        if match["prop_changed"] not in after:
            return False

    return True


def _format_msg(template: str, event: dict[str, Any]) -> str:
    edge = event.get("edge", {}) or {}
    return template.format(
        node_id=event.get("node_id", ""),
        event_type=event.get("event_type", ""),
        edge_from=edge.get("from", ""),
        edge_to=edge.get("to", ""),
        edge_type=edge.get("type", ""),
    )


def _subject_node(event: dict[str, Any]) -> str:
    """事件的主体节点（用于防环计数与订阅匹配）。"""
    if event.get("node_id"):
        return event["node_id"]
    edge = event.get("edge", {}) or {}
    return edge.get("to") or edge.get("from") or "unknown"


def dispatch(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """对一批图变更事件执行 Hook 规则匹配与 action 分发。"""
    rules = _load_rules()
    results: list[dict[str, Any]] = []

    for event in events:
        chain_id = event.get("trigger_chain_id", "tc-unknown")
        subject = _subject_node(event)

        for rule in rules:
            if not _matches(rule, event):
                continue

            if not cycle_guard.should_fire(chain_id, subject):
                cycle_guard.record_hit(chain_id, subject)
                add_dead_letter({
                    "reason": "hook_chain_limit_exceeded",
                    "chain_id": chain_id, "node": subject,
                    "rule": rule["id"], "event": event,
                })
                results.append({"rule": rule["id"], "status": "terminated",
                                "reason": "chain_limit", "node": subject})
                continue

            cycle_guard.record_hit(chain_id, subject)

            for act in rule.get("action", []):
                atype = act.get("type")
                msg = _format_msg(act.get("message", ""), event)
                if atype == "mark_stale":
                    r = actions.mark_stale(subject, chain_id)
                elif atype == "dispatch_task":
                    r = actions.dispatch_task(
                        subject, msg, chain_id,
                        use_subscribers=bool(act.get("subscribers", True)))
                elif atype == "open_issue":
                    edge = event.get("edge", {}) or {}
                    r = actions.open_issue(edge.get("from", subject), msg, chain_id)
                elif atype == "rerun_pipeline":
                    r = actions.rerun_pipeline(subject, chain_id)
                elif atype == "log_only":
                    r = actions.log_only(msg, chain_id)
                else:
                    r = {"action": atype, "status": "unknown_action"}
                r["rule"] = rule["id"]
                results.append(r)

    return results

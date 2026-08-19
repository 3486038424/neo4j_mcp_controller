"""Hook 防环：变更检测收敛（design-v1.1 §6.5）

原则：传播允许，无实际变更则终止。
- 每条触发链有全局唯一 trigger_chain_id（跨 Agent 传递）
- 同一节点在同一链中最多触发 N 次（默认 2，settings.hook_max_chain_hits）
- action 执行前做幂等预检，未产生实际变更则链路自然终止

链状态持久化到 changelog/chains.jsonl，跨进程（MCP server / git hook / nightly）一致。
"""
from __future__ import annotations

import json
import threading
from collections import defaultdict
from pathlib import Path

from ..settings import load_settings

_lock = threading.Lock()
_hits: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
_loaded = False


def _chains_file() -> Path:
    d = load_settings().changelog_dir
    d.mkdir(parents=True, exist_ok=True)
    return d / "chains.jsonl"


def _load() -> None:
    global _loaded
    if _loaded:
        return
    f = _chains_file()
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
                _hits[rec["chain"]][rec["node"]] = rec["hits"]
            except (json.JSONDecodeError, KeyError):
                continue
    _loaded = True


def record_hit(chain_id: str, node_id: str) -> int:
    """记录一次触发，返回该节点在本链中的累计触发次数。"""
    _load()
    with _lock:
        _hits[chain_id][node_id] += 1
        hits = _hits[chain_id][node_id]
        with _chains_file().open("a", encoding="utf-8") as f:
            f.write(json.dumps(
                {"chain": chain_id, "node": node_id, "hits": hits},
                ensure_ascii=False) + "\n")
        return hits


def should_fire(chain_id: str, node_id: str) -> bool:
    """是否允许本次触发（未超上限）。超限返回 False（应进死信并告警）。"""
    _load()
    max_hits = load_settings().hook_max_chain_hits
    with _lock:
        return _hits[chain_id][node_id] < max_hits


def hits_of(chain_id: str, node_id: str) -> int:
    _load()
    with _lock:
        return _hits[chain_id].get(node_id, 0)

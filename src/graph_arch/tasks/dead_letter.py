"""死信队列：所有「不知道怎么办」的东西的统一去处（design-v1.1 §6.6）

收纳：Hook 链强制终止、超时未认领、反复失败的任务。人工审计入口。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..settings import load_settings


def _dir() -> Path:
    d = load_settings().changelog_dir / "dead-letter"
    d.mkdir(parents=True, exist_ok=True)
    return d


def add_dead_letter(record: dict[str, Any]) -> str:
    dl_id = f"dl-{uuid.uuid4().hex[:8]}"
    rec = {
        "id": dl_id,
        "ts": datetime.now(timezone.utc).isoformat(),
        **record,
    }
    (_dir() / f"{dl_id}.json").write_text(
        json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return dl_id


def list_dead_letters() -> list[dict[str, Any]]:
    out = []
    for p in sorted(_dir().glob("*.json")):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            continue
    return out


def resolve(dl_id: str, resolution: str) -> bool:
    p = _dir() / f"{dl_id}.json"
    if not p.exists():
        return False
    rec = json.loads(p.read_text(encoding="utf-8"))
    rec["resolved"] = True
    rec["resolution"] = resolution
    rec["resolved_at"] = datetime.now(timezone.utc).isoformat()
    p.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return True

"""全局配置加载（config/settings.yaml，缺失时从 example 模板复制）"""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"
SETTINGS_PATH = CONFIG_DIR / "settings.yaml"
EXAMPLE_PATH = CONFIG_DIR / "settings.example.yaml"


@dataclass
class Settings:
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "CHANGE_ME"
    neo4j_database: str = "neo4j"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = "default"
    llm_timeout_sec: int = 120
    hook_max_chain_hits: int = 2
    task_claim_timeout_sec: int = 3600
    changelog_dir: Path = field(default_factory=lambda: REPO_ROOT / "changelog")
    desktop_refresh_sec: int = 5

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_base_url)


_CACHE: Settings | None = None


def load_settings(force_reload: bool = False) -> Settings:
    """加载配置；settings.yaml 不存在时从 example 复制。"""
    global _CACHE
    if _CACHE is not None and not force_reload:
        return _CACHE

    if not SETTINGS_PATH.exists():
        if EXAMPLE_PATH.exists():
            shutil.copy(EXAMPLE_PATH, SETTINGS_PATH)
        else:
            _CACHE = Settings()
            return _CACHE

    raw = yaml.safe_load(SETTINGS_PATH.read_text(encoding="utf-8")) or {}
    neo4j = raw.get("neo4j", {})
    llm = raw.get("llm", {})
    hook = raw.get("hook", {})
    task = raw.get("task", {})
    changelog = raw.get("changelog", {})
    desktop = raw.get("desktop", {})

    s = Settings(
        neo4j_uri=neo4j.get("uri", "bolt://localhost:7687"),
        neo4j_user=neo4j.get("user", "neo4j"),
        neo4j_password=neo4j.get("password", "CHANGE_ME"),
        neo4j_database=neo4j.get("database", "neo4j"),
        llm_base_url=llm.get("base_url", "") or "",
        llm_api_key=llm.get("api_key", "") or "",
        llm_model=llm.get("model", "default"),
        llm_timeout_sec=int(llm.get("timeout_sec", 120)),
        hook_max_chain_hits=int(hook.get("max_chain_hits", 2)),
        task_claim_timeout_sec=int(task.get("claim_timeout_sec", 3600)),
        changelog_dir=REPO_ROOT / changelog.get("dir", "changelog"),
        desktop_refresh_sec=int(desktop.get("refresh_interval_sec", 5)),
    )
    _CACHE = s
    return s


def save_settings(updates: dict) -> None:
    """更新 settings.yaml（setup.py 用，如写入真实密码）。"""
    raw = yaml.safe_load(SETTINGS_PATH.read_text(encoding="utf-8")) or {}
    for section, kv in updates.items():
        raw.setdefault(section, {}).update(kv)
    SETTINGS_PATH.write_text(
        yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    load_settings(force_reload=True)

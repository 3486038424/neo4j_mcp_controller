"""Neo4j 连接封装（单例 driver，读/写事务助手）"""
from __future__ import annotations

from typing import Any

from neo4j import GraphDatabase

from ..settings import load_settings

_driver = None


def get_driver():
    global _driver
    if _driver is None:
        s = load_settings()
        _driver = GraphDatabase.driver(
            s.neo4j_uri, auth=(s.neo4j_user, s.neo4j_password)
        )
    return _driver


def close_driver() -> None:
    global _driver
    if _driver is not None:
        _driver.close()
        _driver = None


def execute_read(cypher: str, **params) -> list[dict[str, Any]]:
    s = load_settings()
    with get_driver().session(database=s.neo4j_database) as session:
        result = session.run(cypher, **params)
        return [dict(r) for r in result]


def execute_write(cypher: str, **params) -> list[dict[str, Any]]:
    s = load_settings()
    with get_driver().session(database=s.neo4j_database) as session:
        result = session.run(cypher, **params)
        return [dict(r) for r in result]


def execute_script(cypher_script: str) -> None:
    """执行多条语句的脚本（setup_db 用）。按分号切分，忽略注释与空行。"""
    for raw in cypher_script.split(";"):
        stmt = "\n".join(
            line for line in raw.splitlines() if not line.strip().startswith("//")
        ).strip()
        if stmt:
            execute_write(stmt)


def ping() -> bool:
    try:
        execute_read("RETURN 1 AS ok")
        return True
    except Exception:
        return False

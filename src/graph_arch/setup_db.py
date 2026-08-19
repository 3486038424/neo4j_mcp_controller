"""schema 初始化（setup_db）：应用约束 + 种子数据。幂等，可重复运行。"""
from __future__ import annotations

from .graph.client import execute_script, ping
from .settings import REPO_ROOT


def main() -> None:
    if not ping():
        raise SystemExit(
            "无法连接 Neo4j。请先启动服务: runtime/neo4j/bin/neo4j.bat start"
        )
    schema_dir = REPO_ROOT / "schema"
    for name in ("constraints.cypher", "seed_pipeline.cypher"):
        path = schema_dir / name
        print(f"[setup_db] 应用 {name} ...")
        execute_script(path.read_text(encoding="utf-8"))
    print("[setup_db] 完成")


if __name__ == "__main__":
    main()

"""Hook 防环（变更检测收敛）测试"""
from __future__ import annotations

from graph_arch.hooks import cycle_guard


def test_chain_hit_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(
        cycle_guard, "_chains_file", lambda: tmp_path / "chains.jsonl")
    cycle_guard._hits.clear()
    cycle_guard._loaded = False

    chain, node = "tc-test01", "data:x"
    assert cycle_guard.should_fire(chain, node)          # 0 < 2
    cycle_guard.record_hit(chain, node)                  # hits = 1
    assert cycle_guard.should_fire(chain, node)          # 1 < 2
    cycle_guard.record_hit(chain, node)                  # hits = 2
    assert not cycle_guard.should_fire(chain, node)      # 2 已达上限
    # 不同节点不受影响
    assert cycle_guard.should_fire(chain, "data:y")
    # 不同链互不影响
    assert cycle_guard.should_fire("tc-test02", node)

"""Review 核验协议（design-v1.1 §4.2）

四步校验：
1. 存在性 —— 引用的节点在图中存在（writer.validate_intent_structure，无需 LLM）
2. 一致性 —— 声明的节点/边与 git diff 实际变更对应（LLM 语义判断）
3. 完整性 —— diff 中的实质性变更在声明中都有对应（LLM 语义判断）
4. 格式 —— id 规范、属性类型（pydantic + 结构校验，无需 LLM）
"""
from __future__ import annotations

from typing import Any

from ..graph.writer import IntentRequest, validate_intent_structure
from ..settings import load_settings
from .runner import llm_verify


def review_intent(intent: IntentRequest, git_diff: str,
                  changed_files: list[str] | None = None) -> dict[str, Any]:
    """执行完整核验。返回 {pass: bool, reasons: [...], mode: str}。

    LLM 未配置（llm.base_url 为空）时降级为「结构校验 + 人工确认」模式：
    结构问题直接失败；语义步骤标记为需人工确认（pass=False, mode=manual）。
    """
    reasons: list[str] = []

    # 步骤 1+4：存在性与格式（确定性校验，始终执行）
    structural = validate_intent_structure(intent)
    reasons.extend(structural)
    if structural:
        return {"pass": False, "reasons": reasons, "mode": "structural"}

    # 步骤 2+3：一致性与完整性（LLM 语义校验）
    if load_settings().llm_enabled:
        verdict = llm_verify(intent, git_diff, changed_files or [])
        reasons.extend(verdict.get("reasons", []))
        return {
            "pass": bool(verdict.get("pass", False)) and not reasons,
            "reasons": reasons or ["通过"],
            "mode": "llm",
        }

    return {
        "pass": False,
        "reasons": ["LLM 未配置：语义核验（一致性/完整性）需人工确认后再合并"],
        "mode": "manual",
    }

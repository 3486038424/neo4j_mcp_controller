"""Review Agent 的 LLM 调用（OpenAI 兼容端点，design-v1.1 §4.2 步骤 2/3）"""
from __future__ import annotations

import json
from typing import Any

from ..graph.writer import IntentRequest
from ..settings import load_settings

PROMPT_TEMPLATE = """你是图数据库依赖管理系统的 Review Agent。核验开发 Agent 的图变更声明是否与代码实际变更一致。

## 开发 Agent 的意图声明（声称的图变更）
{intent_json}

## 实际 git diff
```diff
{git_diff}
```

## 变更文件列表
{changed_files}

## 核验项（必须全部通过）
1. **一致性**: 声明的节点/边在 diff 中有实际对应。
   - 声明新模块（path 属性）→ diff 中该路径下确有新增/修改文件
   - 声明 TRACES_TO/IMPLEMENTS 等边 → diff 中代码语义上确实建立该关系
2. **完整性**: diff 中的实质性变更（新文件、import 变化、数据结构变更）在声明中都有对应，无遗漏。

## 输出格式（严格 JSON，不要输出其他内容）
{{"pass": true/false, "reasons": ["不通过的具体原因，通过则为空数组"]}}
"""


def llm_verify(intent: IntentRequest, git_diff: str,
               changed_files: list[str]) -> dict[str, Any]:
    """调 LLM 执行语义核验。返回 {pass, reasons}。"""
    from openai import OpenAI

    s = load_settings()
    client = OpenAI(base_url=s.llm_base_url, api_key=s.llm_api_key or "local",
                    timeout=s.llm_timeout_sec)

    prompt = PROMPT_TEMPLATE.format(
        intent_json=intent.model_dump_json(indent=2),
        git_diff=git_diff[:30000],  # 防超长 diff 爆上下文
        changed_files="\n".join(changed_files[:200]),
    )

    resp = client.chat.completions.create(
        model=s.llm_model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        response_format={"type": "json_object"},
    )
    text = resp.choices[0].message.content or "{}"

    try:
        verdict = json.loads(text)
    except json.JSONDecodeError:
        return {"pass": False, "reasons": [f"LLM 返回无法解析: {text[:200]}"]}

    return {
        "pass": bool(verdict.get("pass", False)),
        "reasons": verdict.get("reasons", []) or [],
    }

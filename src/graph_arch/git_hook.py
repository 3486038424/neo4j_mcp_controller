"""入口 2: git hooks 处理（design-v1.1 §4.1/§4.5）

用法（由 git-hooks/ 下的 bash 脚本调用）:
  python -m graph_arch.git_hook pre-receive <repo_root> <commit_sha>
  python -m graph_arch.git_hook post-merge <repo_root> <merge_commit_sha>

pre-receive: 读取提交中的 graph/intents/*.json → review 核验 → 通过则写图；失败退出码 1（提交被拒）
post-merge: 图合并器回放两分支意图序列，冲突则拒绝
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args],
                       capture_output=True, text=True, encoding="utf-8")
    return r.stdout


def _changed_files(repo: Path, sha: str) -> list[str]:
    out = _git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", sha)
    return [l for l in out.splitlines() if l.strip()]


def _diff(repo: Path, sha: str) -> str:
    return _git(repo, "show", "--format=", sha)


def pre_receive(repo_root: str, sha: str) -> int:
    """review 门禁：核验提交中的意图声明。返回退出码（0 通过，1 打回）。"""
    from .graph.writer import IntentRequest, apply_intent
    from .review.protocol import review_intent

    repo = Path(repo_root)
    files = _changed_files(repo, sha)
    intent_files = [f for f in files if f.startswith("graph/intents/") and f.endswith(".json")]

    if not intent_files:
        print("[graph-arch] 提交中无 graph/intents/ 声明文件")
        print("[graph-arch] 若本次提交涉及结构变更（新模块/数据结构/依赖关系），")
        print("[graph-arch] 必须先 submit_graph_intent 并将声明文件加入提交。打回。")
        return 1

    diff = _diff(repo, sha)
    all_pass = True
    for rel in intent_files:
        content = _git(repo, "show", f"{sha}:{rel}")
        try:
            intent = IntentRequest.model_validate_json(content)
        except Exception as e:
            print(f"[graph-arch] 意图声明格式非法 {rel}: {e}")
            all_pass = False
            continue

        verdict = review_intent(intent, diff, files)
        if verdict["pass"]:
            apply_intent(intent.task_id, commit=sha)
            print(f"[graph-arch] ✓ {rel} 核验通过（{verdict['mode']}），已写入图")
        else:
            print(f"[graph-arch] ✗ {rel} 核验失败（{verdict['mode']}）:")
            for reason in verdict["reasons"]:
                print(f"    - {reason}")
            all_pass = False

    if not all_pass:
        print("[graph-arch] review 未通过，提交打回。修正代码与意图声明后重新提交。")
        return 1
    return 0


def post_merge(repo_root: str, sha: str) -> int:
    """merge 后的图合并：回放分支意图序列。"""
    from .graph.merger import run_merge

    repo = Path(repo_root)
    intents_dir = repo / "graph" / "intents"
    result = run_merge(intents_dir, commit=sha)
    if result["status"] == "conflict":
        print("[graph-arch] 图合并冲突，需 Agent 仲裁:")
        for c in result["conflicts"]:
            print(f"    - {c['type']}: {c['detail']}")
        return 1
    print(f"[graph-arch] 图合并完成，应用 {result['applied']} 条意图")
    return 0


def main() -> None:
    if len(sys.argv) < 3:
        print("usage: python -m graph_arch.git_hook <pre-receive|post-merge> <repo_root> [sha]")
        sys.exit(2)
    mode, repo_root = sys.argv[1], sys.argv[2]
    sha = sys.argv[3] if len(sys.argv) > 3 else "HEAD"
    if mode == "pre-receive":
        sys.exit(pre_receive(repo_root, sha))
    elif mode == "post-merge":
        sys.exit(post_merge(repo_root, sha))
    else:
        print(f"unknown mode: {mode}")
        sys.exit(2)


if __name__ == "__main__":
    main()

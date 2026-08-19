#!/usr/bin/env bash
# 安装 graph-arch hooks 到目标代码仓库
# 用法: bash git-hooks/install.sh /path/to/your/code-repo

set -e
TARGET="${1:?用法: bash install.sh /path/to/repo}"
HOOKS_DIR="$(cd "$(dirname "$0")" && pwd)"

mkdir -p "$TARGET/.git/hooks"
cp "$HOOKS_DIR/pre-receive" "$TARGET/.git/hooks/pre-receive"
cp "$HOOKS_DIR/post-merge" "$TARGET/.git/hooks/post-merge"
chmod +x "$TARGET/.git/hooks/pre-receive" "$TARGET/.git/hooks/post-merge"
mkdir -p "$TARGET/graph/intents"

echo "[graph-arch] hooks 已安装到 $TARGET"
echo "[graph-arch] 提示: 确认 python 环境可 import graph_arch（设置 GRAPH_ARCH_PYTHON 或 pip install -e 到全局）"

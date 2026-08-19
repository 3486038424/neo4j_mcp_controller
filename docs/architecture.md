# 程序结构文档（Architecture）

> 配套 [design-v1.1.md](design-v1.1.md)（设计决策）。本文档描述**实现形态**：模块划分、部署结构、接入机制。

## 1. 部署形态：单体 Python 包 + 三入口

```
                    Hermes / WorkBuddy（MCP 客户端）
                              │ MCP 协议
                    ┌─────────▼──────────┐
        入口 1 ────▶│  MCP server（常驻） │
                    │  6 个 tool          │
                    └─────────┬──────────┘
                              │ import
        入口 2 ────▶│ git_hook.py（pre-receive / post-merge，短命进程）
                    │
        入口 3 ────▶│ nightly.py（定时任务）
                              │
              ┌───────────────▼────────────────┐
              │      graph_arch 核心库          │
              │  graph/  hooks/  review/  tasks/ │
              └───────┬───────────────┬────────┘
                      │               │
                Neo4j (bolt:7687)   changelog/（JSONL 文件）
                      │
                LLM API（OpenAI 兼容，review/nightly 用）
```

关键设计：**Hook 触发内嵌于 `graph/writer.py` 的写入路径**，不是独立进程。三个入口全部 import 同一套库，任何写入必经同一中间件——这是「应用层拦截器」方案的物理保证。

## 2. 模块职责

| 模块 | 文件 | 职责 |
|------|------|------|
| settings | `settings.py` | 加载 `config/settings.yaml`，全局配置单例 |
| graph.client | `graph/client.py` | Neo4j driver 封装（连接池、事务、重试） |
| graph.queries | `graph/queries.py` | `impact()` 影响分析、`context()` 邻域导航 |
| graph.writer | `graph/writer.py` | 意图请求模型、pending 存取、`apply_intent()` 写图 + 写 change log + 触发 Hook |
| graph.merger | `graph/merger.py` | 多分支意图序列合并、语义冲突检测 |
| hooks.engine | `hooks/engine.py` | 事件捕获、规则匹配（hooks.yaml）、订阅分发 |
| hooks.cycle_guard | `hooks/cycle_guard.py` | trigger_chain_id 管理、变更预检（幂等）、次数上限 |
| hooks.actions | `hooks/actions.py` | mark_stale / dispatch_task / open_issue / log_only |
| review.protocol | `review/protocol.py` | 核验协议四步（存在性/一致性/完整性/格式） |
| review.runner | `review/runner.py` | 调 LLM 执行语义核验（OpenAI 兼容） |
| tasks.queue | `tasks/queue.py` | 任务入队、认领（CLAIMS）、超时扫描 |
| tasks.dead_letter | `tasks/dead_letter.py` | 死信队列存取 |
| mcp_server | `mcp_server.py` | FastMCP 入口，6 个 tool，四段式 docstring |
| git_hook | `git_hook.py` | pre-receive（review 门禁）/ post-merge（图合并） |
| nightly | `nightly.py` | 指针校验 → 边存在性 → 结构漂移，修正 + 报告 |
| setup_db | `setup_db.py` | 应用 constraints.cypher + seed_pipeline.cypher |

## 3. 数据存储

| 存储 | 位置 | 内容 |
|------|------|------|
| Neo4j | 本地服务 | 三层图（节点 + 边 + SUBSCRIBES_TO/CLAIMS） |
| 意图 pending | `changelog/intents/*.json` | 待核验意图请求（也随 git 分支提交到 `graph/intents/`） |
| change log | `changelog/graph-changes.jsonl` | 每次图写入的 append-only 记录 |
| 任务队列 | `changelog/tasks/*.json` | Hook 分发的任务（含认领状态） |
| 死信队列 | `changelog/dead-letter/*.json` | 强制终止链 / 超时未认领 / 反复失败 |
| 配置 | `config/*.yaml` | settings / hooks 规则 / skill 路由 |

## 4. Agent 接入三层机制

| 层 | 解决什么 | 实现 |
|----|---------|------|
| 协议层 | 能调 | `~/.workbuddy/mcp.json` 注册 server；握手时 tools/list 自动注册 |
| 语义层 | 知道何时调 | 每个 tool 的 docstring 四段式（何时必须调 / 何时不调 / 参数 / 返回怎么用） |
| 流程层 | 保证调 | system prompt 工作流指令（中档）→ harness hook 硬注入（强档，可选） |
| 被动触达 | 被推醒 | Hook `dispatch_task` → 任务队列 → harness 循环 pull `get_pending_tasks` |

## 5. 桌面端

`desktop/main.py`：PySide6 应用。

- 左面板：`QWebEngineView` 加载 `assets/graph_view.html`（内嵌 vis-network，vendor 本地打包，离线可用），图数据由 Python 查询 Neo4j 后注入
- 右面板：`QTabWidget`（节点详情 / 活动任务 / changelog 流 / 设置）
- 每 5 秒自动刷新
- `desktop/build_exe.py` 调 PyInstaller 打包独立 exe（`--onefile --windowed`）

## 6. 外部依赖

| 依赖 | 版本 | 用途 | 获取 |
|------|------|------|------|
| JDK | 21 (Temurin) | Neo4j 运行时 | setup 自动下载（microsoft/adoptium 镜像） |
| Neo4j Community | 5.26.x | 图数据库 | setup 自动下载（dist.neo4j.org，失败则手动放置） |
| Python | ≥3.11 | 全部代码 | 用户自备 |
| LLM API | OpenAI 兼容 | review / 夜间维护 | 默认 localhost:8642，可留空降级 |

## 7. 分阶段实现路线图

| 阶段 | 内容 | 验证标准 |
|------|------|---------|
| P1 查询验证 | Neo4j + schema + 种子 + queries | `impact('data:dataset_b')` 返回 8 个下游 |
| P2 门禁闭环 | MCP server + writer + review + git hooks | 意图 → 提交 → review → 写图全链路；失败打回 |
| P3 反应式 | hook engine + cycle_guard + actions | B 变更 → 下游 stale → 通知 → 环收敛 |
| P4 多 Agent | merger + tasks + 订阅 | 双分支 merge 图合并；撞车防护 |

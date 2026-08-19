# 图数据库驱动的代码架构管理系统 — v1.1 设计文档

> 版本: v1.1
> 日期: 2026-08-19
> 状态: 设计定稿，待 prototype 验证
> v1.0 → v1.1 变更:
> - 新增 §2.2 架构定位（Blackboard + Serverless 执行模型）
> - 新增 §3.6 节点 payload 原则（图 = 路由层，指针代替副本）
> - 新增 §4.5 分支模式与图合并（多 Agent worktree 协作）
> - 新增 §6.3 订阅机制、§6.6 任务认领
> - 新增 §7 Agent 执行模型（随生随灭、Context 启动序列、Skill 两类切分）
> - 夜间维护职责收窄为指针校验优先
> - 风险清单更新（监督者缺位、通知风暴等）

---

## 1. 概述

### 1.1 背景与问题

现有工具无法覆盖「代码 + 数据 + 工具链」三者交叉的依赖分析：

| 工具类型 | 能解析的依赖 | 盲区 |
|---------|------------|------|
| IDE 依赖分析 | code import | 数据产物、工具链 |
| 构建系统 (Bazel/Buck) | 编译依赖 | 数据流转、跨域传播 |
| 数据血缘 (OpenLineage/Marquez) | 数据管线 | 代码消费端 |
| 需求管理 (Jira 等) | 需求状态 | 与实现完全脱节 |

典型失效场景：AI 运行 A 产出数据集 B → B 经工具 C 产出 Excel D、经工具 E 产出 Excel F → D/F 经工具 G 合并产出 Excel H → H 导入客户端与服务端代码。当数据结构 B 变更时，没有任何现有工具能回答「所有需要更新的地方是哪些」。

### 1.2 目标

1. **统一依赖图（Unified Dependency Graph）**：用图数据库（Neo4j）维护代码、数据、工具、需求四类实体及其依赖关系，作为整个开发管线的 Digital Twin。
2. **自动填充（Auto-population）**：Agent 完成开发后自动往图中追加节点和边，无需人工维护。
3. **影响分析（Impact Analysis）**：任一节点变更时，通过图遍历直接查出全部需要更新的下游节点，支持跨层传播（ER 层变更 → 代码模块层 → 需求层）。
4. **反应式 Hook**：图变更事件按订阅分发给相关 Agent，触发后续变更（标记 stale、认领任务、重跑管线等），使整个管线像 spreadsheet 一样反应式联动。
5. **多 Agent 反应式协作**：各 Agent 在独立 worktree 开发，merge 时图合并，变更通过 Hook 链式传播——Agent A 的修改可以唤醒 Agent B 处理自己的负责区域。
6. **夜间维护（Reconciliation）**：每日自动校验图与实际代码的一致性，修正漂移。

### 1.3 非目标（v1.1 范围外）

- 节点级版本化（不搞 B_v1/B_v2/superseded_by，见 §9.3）
- 实时图校验（靠 review 门禁 + 夜间兜底）
- 函数级代码粒度（代码层粒度到模块/包/组件级）
- 图承载内容细节（图是路由层，内容细节留在 git/文档/schema 源头，见 §3.6）
- 常驻 Agent 实例（Agent 随生随灭，无跨任务持久状态，见 §7.1）

实现优先级：v1.1 仍以**单 Agent + 强门禁**为第一实现阶段（写路径天然串行）；多 Agent worktree 模式为第二阶段，其设计已在本文档定稿。

---

## 2. 系统架构

### 2.1 架构总览

```
┌─────────────────────────────────────────────────────────────┐
│                      Agent Harness                            │
│                                                              │
│   开发 Agent ──完成开发──→ 提交意图请求（Graph Writer）        │
│        │                        │                            │
│        └── git commit ──→ git hook 触发 Review Agent         │
│                                  │                           │
│                     核验通过？──否──→ 打回（提交被拒）         │
│                        │是                                   │
│                        ▼                                     │
│                    正式写入图数据库                            │
│                                                              │
│   开发 Agent ←──加载上下文── 图导航 + Skill 路由 + 指针加载   │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
                  ┌───────────────────────┐
                  │   Graph Database      │
                  │   (Blackboard)        │
                  │  三层图: 需求/模块/ER  │
                  └───────────┬───────────┘
                              │ 变更事件（全量捕获）
                              ▼
                  ┌───────────────────────┐     ┌──────────────┐
                  │    Hook Engine        │────→│   Actions    │
                  │  订阅匹配 / 分发 / 防环 │     │ stale/通知/  │
                  └───────────────────────┘     │ 认领/重跑     │
                                                └──────────────┘
                              ▲
                              │ 每日定时
                  ┌───────────────────────┐
                  │  夜间维护 Agent        │
                  │  读图状态 → 指针校验    │
                  │  → 发现偏差 → 修正     │
                  └───────────────────────┘
```

### 2.2 架构定位：Blackboard + Serverless 执行模型

本系统是经典的 **Blackboard 架构**（Hearsay-II，1970s）与 **Serverless 执行模型**的结合：

| Blackboard 概念 | Hearsay-II | 本系统 |
|----------------|-----------|--------|
| 黑板（分层全局数据结构） | 信号→音素→音节→词→短语 | 三层图（需求→模块→ER） |
| 知识源（无状态，条件激活） | 语音分析模块 | 随生随灭的 Agent + 订阅区域 |
| 调度器 | 激活知识源选择 | Hook Engine + review 门禁 + 任务队列 |

执行侧对应 Serverless/FaaS：Agent 实例由图变更事件触发「冷启动」，无状态，任务完成即销毁，状态全部外置到 blackboard（图数据库）。

**这不是 Actor 模型**：Agent 实例没有跨消息的持久私有状态、没有绑定身份的邮箱。订阅表是持久的规则，不属于任何实例。这一区别决定了设计直觉：实例越轻越好，图越丰富越好。

三个由此产生的设计要求：

1. **状态落图纪律**：实例工作过程中的中间状态（分析结论、决策理由）必须写回图，否则实例销毁即蒸发。意图请求是状态落图的主通道（§4.2）。
2. **节点 payload 支撑 context 重建**：节点存重建所需的**导航信息**，不是内容本身（§3.6）。
3. **任务级读快照**：实例开工时绑定一个图 revision，整个任务周期基于该快照推理；写回时基线过期（merge 语义冲突）则重核。与 git 分支的最终一致性语义相同。

### 2.3 核心组件

| 组件 | 职责 | 实现形态 |
|------|------|---------|
| Graph Writer | 接收 Agent 意图请求，缓存待核验 | MCP tool |
| Review Agent | 核验意图请求 vs git diff，决定是否写入图 | git hook 触发的独立 agent 调用 |
| Graph Database | 存储三层图（blackboard），提供遍历查询 | Neo4j |
| Impact Query | 影响分析查询（图遍历） | Cypher 查询接口，暴露为 MCP tool |
| Hook Engine | 捕获图变更事件，按订阅分发，触发 actions，防环 | 应用层中间件（Python/Node） |
| Skill 路由表 | 任务类型/节点类型 → skill 的映射 | harness 层配置文件（不入图） |
| 夜间维护 Agent | 定时校验图 vs 代码一致性，修正漂移 | 定时任务（cron）驱动的 agent |

### 2.4 关键数据流

**写路径（单 Agent 模式：天然串行；多 Agent 模式：merge 点串行，见 §4.5）**：

```
开发 Agent 完成任务
  → 发起意图请求（声明本次新增/修改的节点与边，文件化随 git 提交）
  → 创建 git 提交
  → git hook 触发 Review Agent
  → Review 核验: 意图声明 vs git diff 是否一致
  → 通过: 正式写入图数据库（同时写 change log）→ 触发 Hook 事件
  → 失败: 提交打回，Agent 重写（图不写入，代码不进库）
```

**读路径（Context 启动序列，详见 §7.2）**：

```
Agent 接到任务（新任务或被 Hook 唤醒）
  → 图导航: 拿到影响范围 + 关联节点（摘要+指针+状态）+ skill_hint
  → Skill 路由: harness 查配置表选定处理 skill
  → 指针加载: skill 按指针从源头（git/文档/schema）加载真实细节
  → 完整 context 在内存中，Agent 开工
```

**反应路径**：

```
图发生变更（写入/删边/改属性）
  → Hook Engine 捕获变更事件（merge 级批量触发）
  → 匹配订阅规则 → 分发给订阅该区域的 Agent（作为任务入队）
  → Agent 评估: 需要变更则认领并开发（进入新一轮写路径）
                无需变更则不响应（传播链自然收敛）
```

---

## 3. 图数据库 Schema

### 3.1 三层图模型

图分为三层，各层有独立的天然粒度，通过跨层边关联：

| 层 | 节点示例 | 层内边 | 粒度 |
|----|---------|--------|------|
| 需求层 (Requirement) | 功能需求、用例 | DEPENDS_ON（需求间依赖） | 功能 / 用例 |
| 模块层 (Module) | 服务、包、组件、ORM 实体、管线工具 | DEPENDS_ON（代码依赖）、PRODUCES/CONSUMES（工具管线） | 包 / 组件 / 服务 |
| 数据层 (ER) | 数据库表、字段、外部数据产物 | REFERENCES（外键）、DERIVES_FROM（数据血缘） | 表 / 实体 / 字段 |

**跨层边**（影响传播的关键路径）：

- `TRACES_TO`: 模块层 → 需求层（「这个需求由这些模块实现」）
- `IMPLEMENTS`: 模块层 → 数据层（「这个模块操作这些表/数据产物」）

### 3.2 节点类型定义

**通用属性**（所有节点必填）：

```cypher
{
  id: STRING,          // 唯一标识，稳定命名（如 module:auth_svc, er:user_table）
  layer: STRING,       // requirement | module | data
  name: STRING,        // 人类可读名称
  summary: STRING,     // 一句话摘要（不存全文，见 §3.6）
  status: STRING,      // active | stale | deprecated
  created_at: DATETIME,
  updated_at: DATETIME
}
```

**需求层节点 — (:Requirement)**：

```cypher
{ req_type: STRING, source: STRING, summary: STRING }
// req_type: feature | bugfix | refactor | data_change
// source: 需求来源指针（issue id / 文档路径）
```

**模块层节点 — (:Module)**：

```cypher
{ module_type: STRING, path: STRING, skill_hint: STRING }
// module_type: service | package | component | orm_entity | tool
// path: 代码路径锚点（指针）
// skill_hint: 处理建议（harness 路由参考，非执行绑定）
```

其中 `tool` 类型节点代表管线中的工具（生成 Excel 的脚本、转换器等）——**管线工具型 skill 必须入图**，因为它们出现在依赖链上（§7.3）。

**数据层节点 — (:DataEntity)**：

```cypher
{ data_type: STRING, path: STRING, format: STRING }
// data_type: db_table | dataset | file | excel | schema
// path: 物理路径或连接串标识（指针）
```

**过程节点 — (:Process)**：

```cypher
{ proc_type: STRING, agent: STRING, commit: STRING }
// proc_type: ai_run | tool_exec | pipeline
// commit: 关联 git commit hash（指针）
```

**Agent 节点 — (:Agent)**（多 Agent 模式）：

```cypher
{ agent_id: STRING, responsibility: STRING, status: STRING }
// 随生随灭的实例不建节点；Agent 的持久「角色」建节点（承载订阅关系）
```

### 3.3 边类型定义

| 边 | 方向 | 语义 | 示例 |
|----|------|------|------|
| `PRODUCES` | Process → DataEntity | 过程产出数据 | (A:AI运行)-[:PRODUCES]->(B:数据集) |
| `CONSUMES` | Process → DataEntity | 过程消费数据 | (C:工具)-[:CONSUMES]->(B:数据集) |
| `OUTPUTS` | Process → DataEntity | 过程输出最终产物 | (G:工具)-[:OUTPUTS]->(H:Excel) |
| `IMPORTS` | Module → DataEntity | 代码导入/依赖数据 | (客户端)-[:IMPORTS]->(H:Excel) |
| `DEPENDS_ON` | Module → Module | 代码模块间依赖 | (服务端)-[:DEPENDS_ON]->(AuthSvc) |
| `IMPLEMENTS` | Module → DataEntity | 模块操作数据结构 | (UserAPI)-[:IMPLEMENTS]->(User表) |
| `TRACES_TO` | Module → Requirement | 模块实现需求 | (AuthSvc)-[:TRACES_TO]->(R1:登录) |
| `REFERENCES` | DataEntity → DataEntity | 数据间引用/血缘 | (Session表)-[:REFERENCES]->(User表) |
| `SUBSCRIBES_TO` | Agent → 任意节点 | 订阅触发区域 | (AgentB)-[:SUBSCRIBES_TO]->(User表) |
| `CLAIMS` | Agent → 任意节点 | 任务认领锁 | (AgentB)-[:CLAIMS]->(M1:AuthSvc) |

边通用属性：

```cypher
{ since: DATETIME, commit: STRING, verified_at: DATETIME }
```

### 3.4 约束与索引

```cypher
CREATE CONSTRAINT node_id IF NOT EXISTS
FOR (n) REQUIRE n.id IS UNIQUE;

CREATE INDEX node_layer IF NOT EXISTS FOR (n:Module) ON (n.path);
CREATE INDEX node_status IF NOT EXISTS FOR (n) ON (n.status);
CREATE INDEX edge_verified IF NOT EXISTS
FOR ()-[r:IMPORTS|IMPLEMENTS|TRACES_TO]-() ON (r.verified_at);
```

### 3.5 ORM 实体处理原则

ORM 实体**不在两层重复建节点**：

- ER 图只画数据库层面的表结构（`:DataEntity {data_type: 'db_table'}`）
- ORM 实体类作为模块层节点（`:Module {module_type: 'orm_entity'}`）
- 两者之间用 `IMPLEMENTS` 边关联

理由：同一实体在两层各建节点会产生同步负担，且影响分析会重复计数。

### 3.6 节点 payload 原则：图是路由层，指针代替副本

**图不做数据副本，只做路由。** 每个节点的 payload 收敛为三件套：

| 要素 | 内容 | 用途 |
|------|------|------|
| **摘要** | 一句话说明这是什么 | Agent 快速判断相关性，决定是否深入加载 |
| **指针** | 细节在哪里（path / commit hash / url） | skill 按指针从源头加载真实内容 |
| **状态** | active / stale / deprecated | 影响分析结果过滤、维护优先级 |

不存全文、不存过程、不做数据副本。内容正确性归源头自己管（git 管代码一致性，文档系统管文档一致性），图的职责只剩「指针是否仍指向有效的东西」。

**Context 重建 = 图导航 + 指针加载**：新实例诞生时，从图拿到宏观结构（影响范围、关联节点、各节点指针），再按指针从源头加载细节。图存的是重建所需的导航信息，不是内容本身。

由此夜间维护职责收窄：**校验指针有效性优先于校验内容正确性**（§8）。

### 3.7 完整示例（§1.1 管线）

```cypher
CREATE (a:Process {id: 'proc:ai_run_001', proc_type: 'ai_run'})
CREATE (b:DataEntity {id: 'data:dataset_b', data_type: 'dataset'})
CREATE (c:Module {id: 'module:tool_c', module_type: 'tool'})
CREATE (d:DataEntity {id: 'data:excel_d', data_type: 'excel'})
CREATE (e:Module {id: 'module:tool_e', module_type: 'tool'})
CREATE (f:DataEntity {id: 'data:excel_f', data_type: 'excel'})
CREATE (g:Module {id: 'module:tool_g', module_type: 'tool'})
CREATE (h:DataEntity {id: 'data:excel_h', data_type: 'excel'})
CREATE (client:Module {id: 'module:client', module_type: 'service'})
CREATE (server:Module {id: 'module:server', module_type: 'service'})
CREATE (a)-[:PRODUCES]->(b)
CREATE (c)-[:CONSUMES]->(b)
CREATE (c)-[:OUTPUTS]->(d)
CREATE (e)-[:CONSUMES]->(b)
CREATE (e)-[:OUTPUTS]->(f)
CREATE (g)-[:CONSUMES]->(d)
CREATE (g)-[:CONSUMES]->(f)
CREATE (g)-[:OUTPUTS]->(h)
CREATE (client)-[:IMPORTS]->(h)
CREATE (server)-[:IMPORTS]->(h)
```

---

## 4. Auto-population（图自动填充）

### 4.1 两阶段流程

图写入必须经过两阶段，由 review 门禁串联：

**阶段一：意图请求（开发 Agent 发起）**

Agent 完成任务时，调用 Graph Writer（MCP tool）提交意图请求，**同时将意图声明写入分支的 `graph/intents/` 目录**（文件化，随 git 提交走，见 §4.5）：

```json
{
  "task_id": "task-2026-08-19-001",
  "base_revision": "graph-rev-42",
  "nodes_to_create": [
    {"id": "module:auth_svc", "label": "Module", "props": {"module_type": "service", "path": "src/services/auth/"}}
  ],
  "nodes_to_update": [
    {"id": "data:user_table", "props": {"status": "stale"}}
  ],
  "edges_to_create": [
    {"from": "module:auth_svc", "type": "TRACES_TO", "to": "req:login_feature"},
    {"from": "module:auth_svc", "type": "IMPLEMENTS", "to": "data:user_table"}
  ],
  "edges_to_remove": [],
  "work_notes": "新增认证服务。选择 JWT 而非 session（原因：客户端无状态要求）。备选方案 session 见 docs/adr-007",
  "summary": "新增认证服务，实现登录需求，操作 User 表"
}
```

`base_revision` 记录撰写意图时的图版本，用于写回时的过期检测（§2.2 要求 3）。`work_notes` 承载工作过程状态（决策理由、备选方案指针）——这是状态落图纪律的一部分：下一个实例需要知道「为什么这么改」，否则只能重推一遍。

**阶段二：Review 核验（git hook 触发）**

Agent 创建 git 提交 → hook 触发 Review Agent → 核验通过后意图请求正式写入图。

### 4.2 Review 核验协议

Review Agent 执行以下校验（必须全部通过）：

1. **存在性校验**：意图请求中引用的所有上游节点在图中确实存在。
2. **一致性校验**：声明的节点与 git diff 中的实际文件变更对应。
   - 声明新模块 + path → diff 中该路径下确有新增文件
   - 声明新边 `TRACES_TO req:login_feature` → diff 中的代码语义上确实实现了该需求（Agent 判断）
3. **完整性校验**：diff 中出现的实质性变更（新文件、import 变化、表结构变更）在意图请求中都有对应声明。防止「改了东西但没声明」。
4. **格式校验**：节点 id 符合命名规范，属性类型正确。

### 4.3 失败处理（强门禁）

**Review 失败 = git 提交被拒 = 打回重写。**

- 意图请求不写入图
- git 提交不进入主分支（hook 拒绝）
- Agent 收到失败原因，修正代码与意图声明后重新提交
- 缓存的失败意图请求在超时后清理

这保证了图与代码库的**强一致**：主分支上的每个 commit 都对应一次经过核验的图写入。不存在「代码进了库但图没更新」的中间态。

### 4.4 Graph Writer 集成方式

**MCP tool**，理由：

1. Hermes 与 WorkBuddy 均已支持 MCP，无适配成本
2. MCP tool 有参数 schema 定义，可约束 Agent 的声明格式（JSON Schema 校验在入口完成）
3. 跨 harness 复用——未来换 Agent 运行时无需重写集成

MCP server 暴露的 tool 集：

| tool | 读写 | 用途 |
|------|------|------|
| `submit_graph_intent` | 写（pending） | 提交意图请求 |
| `query_impact` | 读 | 影响分析：查变更节点的全部下游 |
| `query_context` | 读 | 图导航：查节点邻域（摘要+指针+状态+skill_hint） |
| `claim_task` | 写 | 任务认领（多 Agent 模式，§6.6） |
| `get_pending_intents` | 读 | 查看待核验的意图请求（review agent 用） |

### 4.5 分支模式与图合并（多 Agent 协作）

多 Agent 模式下，每个 Agent 在独立 worktree/分支开发，**视作独立的工具开发流**，merge 是图的汇合点：

**意图请求文件化**：每个分支带 `graph/intents/` 目录，Agent 的每次意图声明写成 JSON 文件随 commit 一起提交。图的变更成为分支上的一等公民，与代码同生同灭。review 照常在分支 push 时执行。

**Merge 时图合并**：merge/rebase hook 触发图合并器，按序回放各分支累积的意图序列，检测语义冲突：

| 冲突类型 | 处理 |
|---------|------|
| 两边加不同节点/边 | 直接合并，无冲突 |
| 两边加同一节点 | 幂等合并 |
| 一边加边一边删同一条边 | 冲突，merge 拒绝，Agent 仲裁 |
| 两边改同一节点属性 | 冲突，merge 拒绝 |

图冲突类型比文本冲突结构化，绝大多数情况自动合并（图变更大部分是「加新东西」，天然正交）。

**语义要点——最终一致性**：分支开发期间 Agent 读主图（main 状态），不知道其他分支正在改什么（过期认知）。这与 git 本身语义一致，merge 时兜底。merge 点就是收敛点。

**Hook 触发时机**：merge 级批量触发（而非每提交触发）——天然 debounce，避免开发过程中的高频无效通知。

**写路径串行化**：多分支下 git 提交不再全局有序，但 merge 本身排队。review 挂在 merge 点，写入天然串行，无需额外写队列（单 Agent 模式下 git 提交有序，同样天然串行）。

---

## 5. Impact Analysis（影响分析）

### 5.1 核心查询

从变更节点出发，沿全部依赖边做下游可达性遍历：

```cypher
MATCH (changed)-[:PRODUCES|CONSUMES|OUTPUTS|IMPORTS|DEPENDS_ON|IMPLEMENTS|TRACES_TO|REFERENCES*1..]->(downstream)
WHERE changed.id = $changed_id
RETURN DISTINCT downstream.id, downstream.layer,
       labels(downstream) AS node_type,
       downstream.status,
       length(p) AS hops
ORDER BY hops
```

对 §3.7 示例，`data:dataset_b` 变更时返回：tool_c, excel_d, tool_e, excel_f, tool_g, excel_h, client, server 共 8 个下游节点，按传播跳数排序。

### 5.2 跨层传播

同一查询天然覆盖跨层传播（`IMPLEMENTS`/`TRACES_TO` 在遍历边列表中）。示例：

- `data:user_table`（ER 层）变更 → `IMPLEMENTS` 反向传播到 `module:auth_svc`、`module:user_api`（模块层）→ `TRACES_TO` 反向传播到 `req:login`（需求层）
- 结果：跨 2 层，3 个受影响节点，零误报

注意：影响传播是**逆边方向**的（查「谁依赖我」）：

```cypher
// 「我变更后谁受影响」= 反向遍历（查依赖我的人）
MATCH (downstream)-[:IMPORTS|IMPLEMENTS|TRACES_TO*1..]->(changed)
WHERE changed.id = $changed_id
RETURN DISTINCT downstream
```

正反两个方向的查询都暴露在 `query_impact` tool 中（`direction: 'upstream' | 'downstream'`）。

### 5.3 上下文导航

`query_context` 返回节点邻域（导航信息，非内容），供 Agent 诞生后构建 context：

```cypher
MATCH (n)-[r]-(neighbor)
WHERE n.id = $node_id
RETURN n.summary, n.path, n.status, n.skill_hint,
       collect(DISTINCT {neighbor_id: neighbor.id, rel: type(r)}) AS neighborhood
```

细节由 skill 按指针加载（§7.2）。

---

## 6. Hook 系统

### 6.1 事件模型

**全量捕获，订阅消费，merge 级触发。**

Hook Engine 在图写入层（应用层中间件，所有写操作必经）捕获全部变更事件：

| 事件类型 | 触发时机 |
|---------|---------|
| `node_created` | 新节点写入 |
| `node_updated` | 节点属性变更 |
| `node_deleted` | 节点删除 |
| `edge_created` | 新边写入 |
| `edge_deleted` | 边删除 |
| `edge_updated` | 边属性变更 |

每个事件携带：`{event_type, node_id/edge_id, before, after, actor, trigger_chain_id, timestamp}`。`trigger_chain_id` 全局唯一且跨 Agent 传递（§6.5）。

多 Agent 模式下事件在 merge 时批量触发（§4.5），天然 debounce。

### 6.2 拦截方案选型

**v1.1 选定：应用层拦截器。**

| 方案 | 原理 | 评估 |
|------|------|------|
| **应用层拦截器** ✅ | 所有图写入走中间件 | 选定：所有写入必经 review 门禁路径，天然全覆盖；实现最简单 |
| Neo4j 事务事件监听 | Java 插件 `TransactionEventListener` | 绑定 Neo4j Java API，v2 考虑 |
| Neo4j CDC | 消费变更日志 | 解耦最好但有延迟，v2 考虑 |

### 6.3 订阅机制

多 Agent 下通知不广播（防通知风暴），**按订阅区域分发**：

- Agent 的持久「角色」建 `(:Agent)` 节点，`SUBSCRIBES_TO` 边指向订阅锚点
- 订阅区域 = 锚点的邻域（如 `data:user_table` 的反向邻接模块）
- Hook 事件只在触及订阅区域时分发给对应 Agent 角色
- 订阅关系本身在图里 → 夜间维护可校验「订阅区域是否仍是该 Agent 的实际职责」

### 6.4 规则格式

```yaml
hooks:
  - id: mark-downstream-stale
    events: [node_updated]
    match:
      node_label: DataEntity
      prop_changed: schema
    action:
      - type: mark_stale
        targets: impact_downstream($node.id)
      - type: dispatch_task
        subscribers: subscribers_of($node.id)
        message: "数据结构 {node.id} 变更，评估影响"

  - id: orphaned-output
    events: [edge_deleted]
    match:
      edge_type: CONSUMES
    action:
      - type: open_issue
        target: $edge.from
        message: "消费链路断开，产出可能成为孤儿产物"
```

### 6.5 防环机制：变更检测收敛

**核心原则：传播允许，无变更则终止。**

环（a→b→c→a）上的传播本身有语义价值——c 变更后 a 的状态确实需要重新评估。因此不做硬性环检测切断，而用**变更检测收敛**：

1. 每条 Hook 触发链有唯一 `trigger_chain_id`（全局，跨 Agent 传递）
2. Hook action 执行前先做**变更预检**（幂等检查）：
   - `mark_stale` 前检查目标是否已为 stale——已是则跳过
   - 通知类检查相同通知是否已在当前链中发过
3. Action 未产生实际变更 → 链路自然终止
4. 同一节点在同一链中最多被触发 N 次（默认 2，可配），超过则强制终止并告警（进死信队列）

收敛保证：每轮传播只有产生实际变更才会继续，而实际变更是有限的，链条必然收敛。

```
A 改 E1 → 通知 B、C
B 评估：需要改 → 改 M1 → M1 变更 → 又触发 E1 邻域订阅者
C 评估：M1 变更不涉及我 → 终止 ✓
B 再收到 E1 事件 → 评估：已处理（M1 已最新）→ 无需变更 → 终止 ✓
```

### 6.6 任务认领（多 Agent 模式）

**防撞车**：多个 Agent 订阅同一区域时，变更通知变为任务卡进队列，附带影响范围。Agent 决定响应时先认领（`claim_task`，写 `CLAIMS` 边），其他 Agent 看到已认领即跳过。认领走写路径，被门禁串行化，不会重复认领。

**认领超时（Ask 模式超时）**：通知分发后等待认领必须带超时。超时未认领 → 转派其他 Agent 或升级人工。不设超时的等待 = 死锁温床。

**死信队列**：没人认领的任务、反复失败的任务、防环强制终止的传播链，统一进死信队列，人工审计。系统里所有「不知道怎么办」的东西必须有明确去处。

**通知队列溢出**：Agent 角色的待处理任务积压满时，丢弃最旧的状态性通知——通知基于订阅区域的图状态，旧通知过期作废，下次变更会重新通知。不需要背压。

---

## 7. Agent 执行模型

### 7.1 随生随灭生命周期

Agent 实例是**一次性执行体**：trigger 诞生 → 从图读上下文 → 工作 → 状态写回图 → 销毁。

- 实例不持有持久状态；全部持久状态在图（blackboard）上
- 实例失败重试 = 冷启动新实例（干净上下文），不保半吊子状态（let it crash 语义）
- 持久的是「角色」（`(:Agent)` 节点 + 订阅关系 + 认领记录），不是实例

### 7.2 Context 启动序列

```
1. Trigger（图变更事件 / 新任务）
2. 图导航: query_context 返回
   影响范围 + 关联节点（摘要+指针+状态）+ skill_hint
3. Skill 路由: harness 查配置表（节点类型/任务类型 → skill）
4. 指针加载: skill 按指针从源头读细节
   （代码 → git path；需求 → 文档源；数据结构 → schema/migration 文件）
5. Agent 开工（完整 context 在内存）
6. 结束后仅结构变更 + 结论写回图（意图请求）
```

分工：**图给地图，skill 给方法，指针给细节的入口。**

### 7.3 Skill 两类切分

判断标准：**是否出现在依赖链上**。

| 类型 | 例子 | 归属 | 管理 |
|------|------|------|------|
| **管线工具型** | 生成 Excel 的转换脚本、数据集处理脚本 | **入图**（`Module {module_type: 'tool'}`） | 变更走意图请求 + review 门禁（其变更真实影响下游，影响分析必须能追踪） |
| **执行能力型** | code-review skill、schema-diff skill、读代码方法 | **harness 配置**（自己的 git 仓库） | 不走图门禁（不在依赖链上，分析它无业务意义） |

辅助判断维度——变更频率与来源：管线工具随业务变化（高频，须门禁），执行能力随工程实践变化（低频，开发者自管）。

**Skill 路由表**（任务类型/节点类型 → skill 的映射）是 harness 层小配置文件，变化频率极低，不入图。图最多通过 `skill_hint` 节点属性提供提示。

### 7.4 状态落图纪律

实例工作过程的中间状态必须写回图，否则实例销毁即蒸发：

- **结构变更**（节点/边增删改）→ 意图请求的标准字段
- **工作过程状态**（决策理由、备选方案指针、分析结论）→ 意图请求的 `work_notes` 字段
- 判断标准：凡是下一个实例可能需要的，必须落图

---

## 8. 夜间维护（Reconciliation）

### 8.1 流程

每日定时（如 02:00）执行：

```
1. 读图状态: 导出全图当前节点与边（含 verified_at）
2. 校验（优先级从高到低）:
   a. 指针有效性: path/commit/url 是否仍指向有效目标（轻量，源头自查）
   b. 关键依赖边存在性: IMPORTS/IMPLEMENTS/TRACES_TO 应存在而不存在（阻断级）
   c. 结构漂移: 目录结构、import 关系、ORM 实体 vs 图结构（重量，抽样）
3. 偏差分类 → 修正操作
4. 修正写图 → 触发相应 Hook → 记录 change log
```

### 8.2 容差分级

v1.1 定义两级，具体阈值运行后按实际出错率校准：

| 级别 | 定义 | 处理 |
|------|------|------|
| 阻断级（不可容忍） | 关键依赖边缺失、关键数据节点属性错误、订阅区域与实际职责脱节 | 立即修正 + 通知 |
| 观察级 | 节点摘要过期、非关键边偏差、指针目标内容变化 | 修正 + 记录，不告警 |

### 8.3 修正操作优先级

1. **先补缺失的边**（缺边是硬伤，影响分析漏报）
2. **再删多余的边**（多边导致误报，但好过漏报）
3. **然后修失效指针**
4. **最后修过期摘要**（皮外伤）

---

## 9. 版本管理

### 9.1 Schema 版本化（git 管理）

- 图 schema 定义（节点/边/约束的 Cypher 脚本 + 本文档）导出为文件，纳入 git 版本控制
- schema 变更走 PR review，与代码变更同等门禁

### 9.2 Change Log

不做节点版本化，但保留 append-only 变更日志（存在图数据库外的单独存储）：

```json
{
  "ts": "2026-08-19T16:28:00+08:00",
  "actor": "review_agent",
  "action": "edge_created",
  "detail": {"from": "module:auth_svc", "type": "TRACES_TO", "to": "req:login"},
  "commit": "abc1234",
  "intent_id": "task-2026-08-19-001",
  "trigger_chain_id": "tc-0042"
}
```

用途：夜间维护发现「这条边不该存在」时可追溯；误删可回滚；Hook 传播链可审计。

### 9.3 不做节点版本化的理由

- 版本节点使每次 impact query 都要先解析「当前生效版本」，查询复杂度大幅上升
- 回溯场景（谁改的、何时改的、改了什么）由 change log + git 历史完全覆盖
- 「对比两个时点图差异」的需求可在图快照层面解决（定期导出全图），无需节点级版本化

---

## 10. 技术选型

| 组件 | 选型 | 理由 |
|------|------|------|
| 图数据库 | Neo4j (Community) | Cypher 变长路径遍历 + 内置防环；生态成熟 |
| Hook Engine / MCP server | Python (FastMCP) 或 Node | 与 Agent harness 集成成本低；MCP SDK 成熟 |
| Agent 集成 | MCP tool | 跨 harness 复用；参数 schema 约束 |
| Review 触发 | git hook（分支 push + merge） | 强门禁：失败提交进不了库；merge 点天然串行 |
| Skill 路由 | harness 配置文件 | 低频变化，无需入图 |
| 夜间维护 | cron + agent 调用 | 简单可靠 |
| Change Log | 本地 JSONL（append-only） | 零依赖，可后续迁移 |

---

## 11. 已知风险与 v2 展望

### 11.1 风险清单

| 风险 | 影响 | 缓解 |
|------|------|------|
| Review Agent 能力不足，核验形同虚设 | 错误声明进图，图不可信 | 核验协议具体化（§4.2）；观察期 `log_only` hook 抽检 |
| 跨层边维护成本高 | 影响分析断在层间 | 夜间维护优先校验跨层边；缺失列为阻断级 |
| 图合并的语义冲突检测不完善 | merge 时漏检冲突 | 冲突类型表先跑起来（§4.5）；观察期人工复核 merge 结果 |
| 监督者缺位 | Agent 任务挂起/反复失败无人管 | v2 引入 orchestrator：存活监控、任务超时、重启熔断（同任务重启频率上限，超限升级人工） |
| 通知风暴（多 Agent 高频变更） | Agent 被无效通知淹没 | 订阅制分发 + merge 级批量触发 + 队列溢出丢旧 |
| 指针失效（源头移动/删除） | Agent 加载不到细节 | 夜间指针校验列为高优先；加载失败即报错给 Agent |
| 夜间维护 agent 误修正 | 好边被删 | 修正操作走 change log，可回滚 |

### 11.2 v2 候选特性

- Orchestrator / 监督者（Agent 生命周期管理、重启风暴熔断）
- Neo4j CDC / 事务事件监听替代应用层拦截
- 实时图校验（写入时增量校验替代夜间全量）
- 函数级代码粒度下沉
- 需求层与外部需求管理系统双向同步
- 图可视化面板（交互式影响分析探索）
- 图快照与差异对比（时点回溯）

---

## 附录 A: 术语表

| 术语 | 定义 |
|------|------|
| 三层图 | 需求层 / 模块层 / 数据层（ER）的分层图模型 |
| Blackboard | 分层全局共享数据结构；本系统中即三层图 |
| 知识源 | Blackboard 架构中无状态、条件激活的处理模块；本系统中即随生随灭的 Agent |
| 意图请求 | Agent 声明的图变更（节点/边增删改 + 工作过程状态），待核验 |
| 强门禁 | review 失败 = git 提交被拒 = 图不写入，三者原子绑定 |
| 变更检测收敛 | Hook 防环原则：传播允许，无实际变更则链终止 |
| 图合并 | merge 时对各分支累积意图序列的语义冲突检测与合并 |
| 订阅区域 | Agent 角色注册的关注邻域，Hook 事件按此分发 |
| 任务认领 | Agent 响应通知时对受影响节点的排他锁定（CLAIMS 边） |
| 指针 | 节点 payload 中指向内容源头的位置信息（path/commit/url） |
| 管线工具型 skill | 出现在依赖链上的 skill，入图为 Module:tool 节点 |
| 执行能力型 skill | Agent 内部执行机制，留在 harness 配置 |
| 阻断级偏差 | 关键依赖边缺失或关键数据错误，夜间维护必须立即修正 |

## 附录 B: 开放问题（prototype 阶段需验证）

1. Review Agent 的核验准确率能否达到可用水平（需真实任务集测试）
2. 容差分级的实际阈值（阻断级/观察级的边界在哪）
3. Hook 变更预检的幂等判定在真实管线中的收敛速度
4. 夜间全量校验的耗时（图规模增长后的性能）
5. 意图声明的 JSON schema 是否覆盖所有真实开发场景
6. 图合并器的语义冲突检测覆盖率（多 Agent 模式）
7. `work_notes` 的信息量边界：存多少决策细节才能支撑 context 重建而不让图变重

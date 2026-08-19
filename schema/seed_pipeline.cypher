// 示例管线种子数据（design-v1.1 §3.7）
// AI 运行 A → 数据集 B → 工具 C/E → Excel D/F → 工具 G → Excel H → 客户端/服务端
// 用于 P1 验证: impact('data:dataset_b') 应返回 8 个下游节点
// 幂等: 使用 MERGE

MERGE (a:Process {id: 'proc:ai_run_001'})
  SET a.proc_type='ai_run', a.layer='module', a.name='AI 运行 A',
      a.summary='AI 生成数据集的实验运行', a.status='active',
      a.path='runs/ai_run_001.json', a.skill_hint='pipeline-operator',
      a.created_at=datetime(), a.updated_at=datetime()
MERGE (b:DataEntity {id: 'data:dataset_b'})
  SET b.data_type='dataset', b.layer='data', b.name='数据集 B',
      b.summary='AI 产出的基础数据集', b.status='active',
      b.path='data/dataset_b/', b.format='parquet', b.skill_hint='data-engineer',
      b.created_at=datetime(), b.updated_at=datetime()
MERGE (c:Module {id: 'module:tool_c'})
  SET c.module_type='tool', c.layer='module', c.name='工具 C',
      c.summary='数据集 B 到 Excel D 的转换脚本', c.status='active',
      c.path='tools/tool_c.py', c.skill_hint='pipeline-operator',
      c.created_at=datetime(), c.updated_at=datetime()
MERGE (d:DataEntity {id: 'data:excel_d'})
  SET d.data_type='excel', d.layer='data', d.name='Excel D',
      d.summary='工具 C 产出的配置表 D', d.status='active',
      d.path='output/excel_d.xlsx', d.format='xlsx', d.skill_hint='data-engineer',
      d.created_at=datetime(), d.updated_at=datetime()
MERGE (e:Module {id: 'module:tool_e'})
  SET e.module_type='tool', e.layer='module', e.name='工具 E',
      e.summary='数据集 B 到 Excel F 的转换脚本', e.status='active',
      e.path='tools/tool_e.py', e.skill_hint='pipeline-operator',
      e.created_at=datetime(), e.updated_at=datetime()
MERGE (f:DataEntity {id: 'data:excel_f'})
  SET f.data_type='excel', f.layer='data', f.name='Excel F',
      f.summary='工具 E 产出的配置表 F', f.status='active',
      f.path='output/excel_f.xlsx', f.format='xlsx', f.skill_hint='data-engineer',
      f.created_at=datetime(), f.updated_at=datetime()
MERGE (g:Module {id: 'module:tool_g'})
  SET g.module_type='tool', g.layer='module', g.name='工具 G',
      g.summary='合并 D 和 F 产出 H 的脚本', g.status='active',
      g.path='tools/tool_g.py', g.skill_hint='pipeline-operator',
      g.created_at=datetime(), g.updated_at=datetime()
MERGE (h:DataEntity {id: 'data:excel_h'})
  SET h.data_type='excel', h.layer='data', h.name='Excel H',
      h.summary='最终合并配置表，导入客户端与服务端', h.status='active',
      h.path='output/excel_h.xlsx', h.format='xlsx', h.skill_hint='data-engineer',
      h.created_at=datetime(), h.updated_at=datetime()
MERGE (client:Module {id: 'module:client'})
  SET client.module_type='service', client.layer='module', client.name='客户端',
      client.summary='消费 Excel H 的客户端代码', client.status='active',
      client.path='src/client/', client.skill_hint='code-developer',
      client.created_at=datetime(), client.updated_at=datetime()
MERGE (server:Module {id: 'module:server'})
  SET server.module_type='service', server.layer='module', server.name='服务端',
      server.summary='消费 Excel H 的服务端代码', server.status='active',
      server.path='src/server/', server.skill_hint='code-developer',
      server.created_at=datetime(), server.updated_at=datetime()

MERGE (a)-[:PRODUCES]->(b)
MERGE (c)-[:CONSUMES]->(b)
MERGE (c)-[:OUTPUTS]->(d)
MERGE (e)-[:CONSUMES]->(b)
MERGE (e)-[:OUTPUTS]->(f)
MERGE (g)-[:CONSUMES]->(d)
MERGE (g)-[:CONSUMES]->(f)
MERGE (g)-[:OUTPUTS]->(h)
MERGE (client)-[:IMPORTS]->(h)
MERGE (server)-[:IMPORTS]->(h)

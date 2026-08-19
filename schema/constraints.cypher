// graph-arch 约束与索引（design-v1.1 §3.4）
// 执行方式: python -m graph_arch.setup_db（幂等，可重复运行）

CREATE CONSTRAINT node_id IF NOT EXISTS
FOR (n) REQUIRE n.id IS UNIQUE;

CREATE INDEX node_layer_module IF NOT EXISTS FOR (n:Module) ON (n.path);
CREATE INDEX node_status_requirement IF NOT EXISTS FOR (n:Requirement) ON (n.status);
CREATE INDEX node_status_module IF NOT EXISTS FOR (n:Module) ON (n.status);
CREATE INDEX node_status_data IF NOT EXISTS FOR (n:DataEntity) ON (n.status);
CREATE INDEX node_status_process IF NOT EXISTS FOR (n:Process) ON (n.status);

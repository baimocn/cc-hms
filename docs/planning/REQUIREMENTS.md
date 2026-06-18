# Requirements — Hermes Memory System

## v1 Requirements

### DATA — Data Layer (Phase 1)
- [ ] **DATA-01**: 统一所有记忆到单个 vmem.db（合并 evolution_memory.db）
- [ ] **DATA-02**: 添加 user_profiles 表（id, parent_id, name, level, created_at）
- [ ] **DATA-03**: 添加 profile_attributes 表（profile_id, attr_key, attr_value, category, confidence, source, updated_at）
- [ ] **DATA-04**: 添加 causal_links 表（from_id, to_id, relation, strength, created_at）
- [ ] **DATA-05**: 添加 closure_table 表（ancestor, descendant, depth）用于快速祖先查询
- [ ] **DATA-06**: 添加 memory_links 表（from_id, to_id, link_type, strength, created_at）
- [ ] **DATA-07**: 添加 topics 表（id, name, centroid BLOB, session_count, created_at）
- [ ] **DATA-08**: 添加 session_topics 表（session_id, topic_id, similarity, created_at）
- [ ] **DATA-09**: 添加 decay_state 表（memory_key, difficulty, stability, retrievability, last_review）
- [ ] **DATA-10**: 向后兼容迁移——现有 25+ 条记忆无损迁移

### PROFILE — User Profile (Phase 2)
- [ ] **PROF-01**: hermes-preference-hook 写入 user_profiles + profile_attributes
- [ ] **PROF-02**: 支持 6 个画像维度：identity/skills/preferences/tools/efficiency/projects
- [ ] **PROF-03**: 画像属性带置信度（0.0-1.0）和来源标记
- [ ] **PROF-04**: MCP 工具 vmem_profile_get(key) 查询画像
- [ ] **PROF-05**: MCP 工具 vmem_profile_set(key, value, category) 更新画像
- [ ] **PROF-06**: SessionStart hook 注入用户画像摘要到上下文

### CAUSAL — Causal Chain (Phase 3)
- [ ] **CAUS-01**: 因果链存储：问题→原因→解法→预防→关联
- [ ] **CAUS-02**: hermes-error-hook 自动创建因果链
- [ ] **CAUS-03**: 因果关系类型：caused_by / led_to / resolved / contradicts / supersedes
- [ ] **CAUS-04**: closure_table 自动维护（INSERT/DELETE 时同步）
- [ ] **CAUS-05**: MCP 工具 vmem_causal_chain(key) 返回完整因果链
- [ ] **CAUS-06**: 递归 CTE 查询支持多跳因果推理

### GRAPH — Memory Relations (Phase 4)
- [ ] **GRAF-01**: memory_links 替代现有 related JSON 字段
- [ ] **GRAF-02**: 关系类型：related_to / contradicts / refines / supersedes / caused_by
- [ ] **GRAF-03**: MCP 工具 vmem_related(key) 返回关联记忆
- [ ] **GRAF-04**: 矛盾检测：新记忆入库时自动检查是否与已有记忆矛盾
- [ ] **GRAF-05**: supersedes 链：旧记忆被新记忆取代时自动建立关系

### CONFIDENCE — Confidence Scoring (Phase 5)
- [ ] **CONF-01**: 写入时计算初始置信度（来源可靠性 × 提取置信度）
- [ ] **CONF-02**: 贝叶斯更新：佐证+0.15, 矛盾-0.20, 访问+0.05
- [ ] **CONF-03**: 置信度阈值：≥0.8 主动注入, ≥0.5 按需召回, <0.2 标记GC
- [ ] **CONF-04**: vmem_search 结果按置信度加权排序
- [ ] **CONF-05**: confidence_log 记录每次置信度变化及原因

### DECAY — Memory Decay (Phase 6)
- [ ] **DECA-01**: FSRS-4.5 替代当前固定 7 天半衰期
- [ ] **DECA-02**: 按记忆类型分基础半衰期：error=90天, preference=180天, session=7天
- [ ] **DECA-03**: 访问强化：每次成功召回 stability += 10%
- [ ] **DECA-04**: 衰减只影响排名，不物理删除
- [ ] **DECA-05**: maintenance_log 记录衰减状态变化

### CLUSTER — Cross-Session Clustering (Phase 7)
- [ ] **CLUS-01**: 新记忆入库时匹配已有 topic centroid（阈值 0.75）
- [ ] **CLUS-02**: 超过阈值则归入已有 topic，否则创建新 topic
- [ ] **CLUS-03**: topic centroid 定期重算（每 50 条新记忆）
- [ ] **CLUS-04**: vmem_search 支持 topic_filter 参数
- [ ] **CLUS-05**: SessionEnd hook 生成会话摘要并归入 topic

### INTROSPECT — Self-Reflection (Phase 8)
- [ ] **INTR-01**: 自动 GC：置信度 < 0.2 且 30 天未访问的记忆标记归档
- [ ] **INTR-02**: 矛盾检测扫描：定期检查新旧记忆是否矛盾
- [ ] **INTR-03**: 画像综合：从 episodic memories 中提取新的画像属性
- [ ] **INTR-04**: MCP 工具 vmem_introspect() 返回系统健康报告
- [ ] **INTR-05**: SessionEnd hook 触发轻量级自省（仅检查最近 24h）

## Out of Scope
- 多用户支持 — 单用户桌面系统
- 可视化 UI — CLI 够用
- 实时边聊边学 — hook 事后处理更可靠
- 向量数据库外部化（Milvus/Chroma）— SQLite 够用到 50K 条
- 跨机器同步 — 单机系统

## Traceability
(Populated by roadmap)

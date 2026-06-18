# Phase 1: Data Layer Unification - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-06-17
**Phase:** 1-Data Layer Unification
**Areas discussed:** Merge strategy, Column cleanup, Migration strategy, Indexing approach

---

## Merge Strategy

### Q1: 如何处理两个数据库？

| Option | Description | Selected |
|--------|-------------|----------|
| 直接在 vmem.db 上扩展 | 保留现有 25 条记忆，直接 ADD TABLE / ADD COLUMN。evolution_memory.db 的 2 条测试数据丢弃。最简单、零风险。 | ✓ |
| 新建统一数据库，数据全量迁移 | 导出全部数据 → 写入全新数据库。旧数据库备份。最干净，但需要重建 FTS 索引。 | |
| 双库并存，vmem.db 为主 | 保留 evolution_memory.db 只读引用，代码层做两库查询合并。增加复杂度。 | |

**User's choice:** 直接在 vmem.db 上扩展
**Notes:** evolution_memory.db 只有 2 条测试数据，不值得做复杂迁移。

### Q2: evolution_memory.db 迁移后怎么处理？

| Option | Description | Selected |
|--------|-------------|----------|
| 重命名为 .bak | mv evolution_memory.db evolution_memory.db.bak。保留备份以防万一。 | |
| 直接删除 | rm evolution_memory.db。干干净净，但不可逆。 | ✓ |
| 保持原样不动 | 不动它。代码层忽略它。 | |

**User's choice:** 直接删除
**Notes:** 2 条测试数据无保留价值。

### Q3: 迁移后是否验证现有 25 条记忆完整性？

| Option | Description | Selected |
|--------|-------------|----------|
| 自动验证 | 迁移后跑 vmem_stats 确认 25 条仍在，抽样 3 条 vmem_search 验证搜索正常。 | ✓ |
| 跳过验证 | 不做验证。25 条数据量小，出问题概率极低。 | |

**User's choice:** 自动验证

---

## Column Cleanup

### Q4: memory_vectors 的 `related` 字段怎么处理？

| Option | Description | Selected |
|--------|-------------|----------|
| 保留，Phase 4 后再清理 | 保留 related JSON 字段，Phase 4 新增 memory_links 表后逐步迁移，最后删旧字段。安全但有冗余期。 | ✓ |
| 现在删除，Phase 4 直接用新表 | 干净但需要现在就写迁移代码把 related JSON 导入 memory_links。 | |
| 只读保留，新代码不写入 | 保留但新代码不再写入，Phase 4 时一次性迁移 + 删除。 | |

**User's choice:** 保留，Phase 4 后再清理

### Q5: memory_vectors 的 `access_count` 怎么处理？

| Option | Description | Selected |
|--------|-------------|----------|
| 保留，Phase 6 双写 | access_count 留着，Phase 6 时 FSRS decay_state 表会引用它。两个系统并存。 | |
| 迁移到 decay_state，Phase 6 直接用 | 现在把 access_count 迁移到 decay_state 表（Phase 6 的表在 Phase 1 建）。 | |
| 删除，Phase 6 重新计数 | 删除 access_count，Phase 6 从零开始。现有 25 条记忆的访问次数丢失。 | ✓ |

**User's choice:** 删除，Phase 6 重新计数
**Notes:** 25 条记忆的访问次数数据价值不高，从零开始更干净。

### Q6: `level` 字段和 Phase 5 confidence 的关系？

| Option | Description | Selected |
|--------|-------------|----------|
| 保留 level 字段不动 | level 存 normal/important/critical，和 confidence 系统无关。两个维度并存。 | |
| 删除 level，用 confidence 替代 | 但 level 是"用户标注的重要性"，confidence 是"系统评估的可靠度"，语义不同。 | |
| 重命名为 importance | 与 confidence 区分更清晰。 | ✓ |

**User's choice:** 重命名为 importance
**Notes:** 用户意识到 level 和 confidence 语义不同，主动选择重命名区分。

### Q7: `tags` 字段格式？

| Option | Description | Selected |
|--------|-------------|----------|
| 保持现状（逗号分隔） | 简单，现有代码无需改动。 | |
| 规范化为 tags 表 | 新建 tags + memory_tags 表。支持标签统计和聚合查询，但增加复杂度。 | |
| 改为 JSON 数组 | 更结构化，SQLite 原生支持 JSON 函数。 | ✓ |

**User's choice:** 改为 JSON 数组
**Notes:** 用户偏好结构化数据存储方式。

---

## Migration Strategy

### Q8: 用什么方式追踪和执行迁移？

| Option | Description | Selected |
|--------|-------------|----------|
| 幂等 CREATE IF NOT EXISTS | CREATE TABLE IF NOT EXISTS + ADD COLUMN IF NOT EXISTS。最简单，没有版本号。 | |
| PRAGMA user_version 版本号 | SQLite 内置版本号，启动时检查并执行对应迁移。 | |
| schema_migrations 表 | 记录每个迁移的名称和时间。支持顺序执行、幂等检查、审计追踪。最规范。 | ✓ |

**User's choice:** schema_migrations 表
**Notes:** 用户选择最规范的方案，为 8 个 phase 的持续演进做准备。

### Q9: 迁移代码什么时候执行？

| Option | Description | Selected |
|--------|-------------|----------|
| MCP server 启动时自动迁移 | vmem-store.py 启动时自动检查并执行。无需手动操作。 | ✓ |
| 独立迁移脚本，手动执行 | 单独的 migrate.py 脚本。控制更精确，但需要额外步骤。 | |
| 首次调用时延迟迁移 | 首次 store/search 调用时检查并迁移。 | |

**User's choice:** MCP server 启动时自动迁移

### Q10: 迁移代码放在哪里？

| Option | Description | Selected |
|--------|-------------|----------|
| vmem/migrations.py | 集中管理，与 store 紧耦合。 | ✓ |
| vmem/migrations/ 目录 | 每个迁移一个文件。文件多但清晰。 | |
| 内联在 store.py 的 _init_db() | 最简单，但会越来越臃肿。 | |

**User's choice:** vmem/migrations.py

### Q11: 迁移失败时的回滚策略？

| Option | Description | Selected |
|--------|-------------|----------|
| 不支持回滚，备份恢复 | 只支持向前迁移。出错时从备份恢复 vmem.db。简单。 | ✓ |
| 支持 down 迁移 | 每个迁移写 up() 和 down()。实现复杂，SQLite DDL 回退有限制。 | |

**User's choice:** 不支持回滚，备份恢复

---

## Indexing Approach

### Q12: 新表的索引策略？

| Option | Description | Selected |
|--------|-------------|----------|
| 外键列全部建索引 | 所有外键列建单列索引。覆盖 90% 查询场景。 | ✓ |
| 只给高频查询建索引 | 只给高频查询路径建索引。需要预判查询模式。 | |
| 暂不建索引 | 数据量小，全表扫描也够快。 | |

**User's choice:** 外键列全部建索引

### Q13: 是否需要复合索引？

| Option | Description | Selected |
|--------|-------------|----------|
| 关键路径建复合索引 | causal_links(from_id, relation) 和 memory_links(from_id, link_type)。 | ✓ |
| 不建复合索引 | 只用单列索引，SQLite 查询优化器够用。 | |

**User's choice:** 关键路径建复合索引

### Q14: FTS5 全文索引是否扩展到新表？

| Option | Description | Selected |
|--------|-------------|----------|
| FTS 保持现状，不扩展 | 只在 memory_vectors 上有 FTS5。语义搜索靠向量。 | |
| 扩展 FTS 到新表 | profile_attributes.attr_value 和 causal_links 也加 FTS5 索引。 | ✓ |

**User's choice:** 扩展 FTS 到 profile_attributes 和 causal_links
**Notes:** 用户希望画像属性和因果链也支持全文搜索。

### Q15: topics.centroid 向量如何查询？

| Option | Description | Selected |
|--------|-------------|----------|
| 全表扫描比较 | 数据量小时够用，Phase 7 话题数预计 < 100。 | ✓ |
| topics.name 加 FTS 索引 | 支持按话题名搜索，但 centroid 比较仍需全表扫描。 | |

**User's choice:** 全表扫描比较

---

## Claude's Discretion

无 — 用户对所有问题都做了明确选择。

## Deferred Ideas

None — discussion stayed within phase scope

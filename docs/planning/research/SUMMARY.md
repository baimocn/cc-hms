# Research Summary — Hermes Memory System Upgrade

## Stack Decision
- **Embedding**: 保持 bge-small-zh-v1.5 (512d)，小文本场景够用
- **存储**: 统一到单个 SQLite 文件，WAL 模式
- **衰减**: FSRS-4.5 遗忘曲线（Anki 23.10+ 同款）
- **置信度**: 贝叶斯更新 = 40%提取置信度 + 25%佐证次数 + 20%访问强化 - 15%矛盾惩罚
- **图谱**: 邻接表 + 递归 CTE，类型化边（caused_by/contradicts/refines/supersedes）

## Table Stakes (已有)
✓ 语义搜索（向量 + FTS5 融合）
✓ 自动捕获（3 个 Hermes hook）
✓ CRUD + 来源标记 + 时间戳

## Must Build (v1)
- [ ] 用户画像表（3层：identity→attributes→episodic）
- [ ] 因果链表（邻接表 + 递归 CTE）
- [ ] 记忆关系表（类型化边）
- [ ] 置信度评分（贝叶斯）
- [ ] FSRS 衰减（替代当前 7 天半衰期）
- [ ] 跨会话主题聚类（centroid 匹配）

## Architecture: 12 Tables in 1 DB
```
vmem.db (统一)
├── memory_vectors      — 核心记忆 + 向量（已有）
├── memory_fts          — FTS5 全文索引（已有）
├── user_profiles       — 用户画像层级
├── profile_attributes  — 画像属性 KV
├── causal_links        — 因果链边
├── closure_table       — 传递闭包（快速祖先查询）
├── memory_links        — 记忆关系边
├── topics              — 主题聚类 centroid
├── session_topics      — 会话-主题桥接
├── confidence_log      — 置信度变化历史
├── decay_state         — FSRS 参数 (D, S, R)
└── maintenance_log     — GC 和自省日志
```

## Top Pitfalls
1. 🔴 自动捕获噪声过高 → 需要去重+质量过滤
2. 🔴 hash(key) % 10000 冲突 → 改用 UUID 或完整 hash
3. 🟡 7天半衰期太激进 → FSRS 替代，按类型分速率
4. 🟡 两个 DB 应统一 → Phase 1 迁移
5. 🟡 related JSON 字段阻碍图谱查询 → 独立关系表

## Build Order
Phase 1: 数据层统一 + 基础 schema → 向后兼容迁移
Phase 2: 用户画像系统
Phase 3: 因果链 + 记忆关系图谱
Phase 4: 置信度 + FSRS 衰减
Phase 5: 跨会话聚类 + 自省

# Features Research — AI Memory Systems

## Table Stakes (必须有)
- **语义搜索** — 向量相似度召回，不依赖精确关键词
- **全文搜索** — 关键词回退，处理精确匹配场景
- **自动捕获** — 工具失败/用户偏好/会话教训自动存储
- **CRUD** — 增删改查基本操作
- **来源标记** — 每条记忆标注来源（手动/自动/哪个hook）
- **时间戳** — 创建时间、更新时间、访问时间

## Differentiators (竞争优势)
- **结构化用户画像** — 分层建模（身份/偏好/技能/风格/工具/效率）
- **因果链记忆** — 问题→原因→解法→预防→关联，不只是"是什么"
- **置信度评估** — 基于贝叶斯更新的可信度，而非LLM自评
- **FSRS 衰减曲线** — Anki 23.10+ 的遗忘模型，比固定半衰期更智能
- **跨会话主题聚类** — embedding centroid 匹配，自动关联相关会话
- **自省机制** — 定期GC、矛盾检测、画像综合
- **记忆关系图谱** — caused_by/contradicts/refines/supersedes 类型化边

## Anti-features (不应做)
- **实时边聊边学** — 延迟太高，hook事后处理更可靠
- **过度收集** — 每句话都存会导致信噪比极低
- **LLM自评置信度** — LLM倾向于给自己高分，用贝叶斯更客观
- **物理删除** — 衰减只影响排名，不物理删除，保留历史
- **跨进程共享** — 单用户系统不需要，SQLite单文件足够
- **可视化UI** — CLI够用，增加复杂度不增加价值

## 用户画像维度 (参考 MemGPT/Letta)
| 维度 | 示例 | 更新频率 |
|------|------|---------|
| 身份 | 用户名、角色、OS | 低 |
| 技能 | python:expert, bash:intermediate | 中 |
| 偏好 | 暗色主题、极简风格、中文 | 中 |
| 工具 | Windows Terminal, VSCode | 低 |
| 效率 | 快节奏、不要废话、直接做 | 中 |
| 项目 | 当前项目、历史项目 | 高 |

## 因果链模型 (参考 Cognee)
```
问题: settings.json bash 路径报错
  └─ caused_by: PowerShell ConvertTo-Json 转义反斜杠
       └─ caused_by: bash 在 Windows 只认正斜杠
            └─ resolved_by: .Replace('\', '/')
                 └─ prevents: 所有 bash 命令的路径格式问题
                      └─ related_to: [install.ps1, vmem-server.py]
```

## Reference Systems
- **MemGPT/Letta**: Core memory + archival memory + recall memory 三层
- **Mem0**: 自动提取 → 去重 → 图谱关联 → 个性化
- **Cognee**: 知识图谱 + 因果推理
- **Zep**: 事实提取 + 时间线 + 置信度
- **LangMem**: 语义/情景/程序性三种记忆类型

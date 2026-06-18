# AI Memory System Pitfalls Research

> Generated 2026-06-17 for the Hermes Memory System Upgrade project.
> Sources: analysis of existing codebase (vmem/store.py, hermes hooks, memory_manager.py, learning_engine.py),
> MemGPT/Letta and Mem0 architecture studies, ML calibration literature, SQLite performance data.

---

## 1. Auto-Captured Memory Pitfalls (Noise, False Positives, Over-Collection)

### Problem Description

Auto-capture hooks run on every tool call and user prompt. The core tension: capture too little and
the system learns nothing useful; capture too much and you drown in noise that degrades retrieval quality.

### What Goes Wrong

**1a. Pattern-based false positives (CURRENT RISK IN YOUR CODE)**

Your `hermes-preference-hook.py` uses regex to detect preferences:

```python
_PATTERNS = [
    ("explicit", re.compile(
        r"(?:我(?:喜欢|想要|偏好|希望|习惯|觉得应该)|(?:请|帮忙)?(?:用|使用|换成|改用|选择)[\w一-鿿]+)",
    )),
```

This will match on sentences like "我喜欢这个方案" (I like this approach) spoken in a technical
discussion about code architecture, not as a user preference. Similarly, "用 Python" in "这个模块用
Python 写的" (this module is written in Python) is a factual statement, not a preference.

Warning signs:
- High ratio of auto-captured memories that are never retrieved or are irrelevant when retrieved
- Same pattern generating slightly different keys (hash collisions on `hash(pref_text) % 10000` create
  overwrites at only 10K possible values)
- User says "that's not what I meant" when the system applies a "learned" preference

**1b. Error hook over-collection**

Your `hermes-error-hook.py` captures on pattern match, but many errors are transient:
- "file not found" during a rename-then-read sequence is expected, not a "lesson"
- Permission errors may be one-time Windows issues, not repeatable patterns
- Each capture with a different `command` parameter generates a new key (`auto-err:{tool}:{hash}`),
  creating near-duplicates like "Bash 操作的文件 X 不存在" and "Read 操作的文件 X 不存在"

**1c. Review hook "success pattern" over-attribution**

Your `hermes-review-hook.py` flags every git commit message as a "success pattern". But a commit
might precede a revert. It also attributes corrections as lessons even when the correction was
the assistant exploring approaches (normal problem-solving, not a mistake to remember).

**1d. Temporal context is lost**

A captured memory like "用户喜欢用 npm" (user prefers npm) was true in session A but the user
switched to pnpm in session B. The old memory persists and may be retrieved before the new one.

### Prevention Strategies

| Strategy | Implementation |
|----------|---------------|
| **Two-pass capture** | First pass: flag candidate. Second pass: LLM confirms "is this a real preference or incidental?" before storing. Adds latency but dramatically reduces noise. |
| **Negative feedback loop** | When a retrieved memory is wrong and the user corrects it, mark the original as `superseded` with a link to the correction. Your current code has no mechanism for this. |
| **Capture budget** | Max N auto-memories per session. Forces prioritization. Start with 3-5 per session. |
| **Hash collision fix** | Replace `hash(pref_text) % 10000` with a proper stable hash (MD5/SHA truncated, like you already do in the error hook with `_stable_hash`). |
| **Separate fact/preference/temporary** | Add a `memory_type` field: `fact`, `preference`, `temporary`, `lesson`. Only `preference` and `lesson` should influence behavior. `temporary` auto-expires after session. |

### Phase Address

**Phase 1 (User Profiling)** should fix the preference hook hash collision and add memory_type.
**Phase 2 (Confidence Scoring)** should add the two-pass capture with LLM confirmation.
**Phase 3 (Decay)** should handle temporary memories.

---

## 2. Confidence Scoring Pitfalls

### Problem Description

You plan to add confidence scores to memories. The goal is "low = unverified, high = auto-apply."
But confidence scoring has well-documented failure modes.

### What Goes Wrong

**2a. Anchoring to first observation**

If the system sees "user uses dark mode" once and assigns it 0.7 confidence, then sees it confirmed
three more times, it climbs to 0.95. But if the very first observation was wrong (user was on someone
else's machine), the high confidence is anchored to a falsehood. This is the base-rate neglect problem.

**2b. LLM self-assessment is poorly calibrated**

Your PROJECT.md says "置信度用 LLM 评估" (use LLM to assess confidence). Research consistently shows
that LLMs are overconfident. A study by Kadavath et al. (2022, "Language Models (Mostly) Know What They
Know") showed that while LLMs have some calibration, they systematically overestimate confidence for
unfamiliar topics and underestimate it for common ones.

For your system, this means: an LLM evaluating "how confident am I that this is a user preference?"
will likely say 0.8+ for most things, defeating the purpose of the score.

**2c. Confusing frequency with confidence**

A memory accessed 50 times is not necessarily more correct than one accessed once. It might be
frequently retrieved because it is semantically generic (high recall for many queries), not because
it is particularly useful. Your current `access_count` increment in `search_fusion()` increments for
every search hit, regardless of whether the memory was actually useful for the task.

**2d. No confidence decay when contradicted**

If memory A says "user prefers Python" (confidence 0.9) and a new memory B says "user switched to
Rust" (confidence 0.6), the system has no mechanism to reduce A's confidence. Both persist independently,
and the higher-confidence older memory wins in retrieval.

**2e. Calibrated confidence requires ground truth**

True calibration means: of all memories scored 0.8, roughly 80% should be correct. Achieving this
requires a feedback loop where you know which memories were correct. You have no such loop currently.

### Prevention Strategies

| Strategy | Implementation |
|----------|---------------|
| **Bayesian update, not additive** | Start each memory at a prior (e.g., 0.5). Each confirmation adds evidence: `new_conf = (old_conf * likelihood) / normalization`. Each contradiction reduces it. Avoid simple `+0.1` increments. |
| **Confidence = f(evidence_count, recency, contradiction_count)** | `conf = base * (1 - exp(-evidence_count * k)) * time_decay * (1 - contradiction_penalty)`. Three confirmations with no contradiction = high. One contradiction = sharp drop. |
| **Track contradiction explicitly** | When storing a new memory that conflicts with an existing one, add a `contradicts` field in `related`. At retrieval time, present both and let the LLM or user resolve. |
| **Separate retrieval confidence from factual confidence** | `retrieval_score` (how well it matches the query) vs `belief_score` (how likely this is true). Fuse them separately: `final = w1 * retrieval + w2 * belief`. |
| **Calibration feedback from user signals** | "User applied the suggestion" = positive. "User said no/ignored" = negative. "User explicitly corrected" = strong negative. Feed these back as Bayesian evidence. |

### Phase Address

**Phase 2 (Confidence Scoring)** is the primary phase. Design the scoring formula here.
**Phase 4 (Cross-session)** needs contradiction detection to reduce confidence of superseded memories.

---

## 3. Memory Decay Pitfalls

### Problem Description

You plan to add time+access-frequency decay. The current code has a 7-day half-life in `search_fusion()`:

```python
half_life = 7 * 24 * 3600  # 7 days
time_scores[row[0]] = 2 ** (-(elapsed / half_life))
```

### What Goes Wrong

**3a. Forgetting critical things that are rarely accessed**

"User's database password is X" or "user's project uses Windows paths with backslashes" are critical
but might not be queried for weeks. With a 7-day half-life, they decay to near-zero relevance score.
The `time_decay` weight (0.15) in fusion means this is currently mild, but if you increase decay
influence, critical-but-rare memories die.

**3b. Decay without context-awareness**

Not all memory types should decay equally:
- User preferences should decay slowly (people don't switch tools every week)
- Error lessons should not decay at all (the error still exists)
- Session-specific context should decay fast
- But your current system applies uniform decay to everything

**3c. The "reinforcement trap" with access_count**

If a memory is frequently retrieved (because it is generic, not because it is correct), it gets
reinforced. Meanwhile, a highly specific and correct memory that matches few queries decays. This
creates a "rich get richer" dynamic where vague memories dominate.

**3d. Binary decay vs. graceful degradation**

Your current approach: memory exists with a score. If the score is low enough, it effectively
disappears from search results. But it is still in the database, still consuming storage, and
still potentially matches exact-key lookups. There is no garbage collection.

**3e. Half-life is too aggressive for a personal assistant**

7 days half-life means a memory from 4 weeks ago is at 6.25% of its original score. For a coding
assistant where projects span weeks or months, this is too fast. A user's architecture decision from
3 weeks ago is still highly relevant.

**3f. Two separate systems doing decay differently**

Your `memory_manager.py` uses `expires_at` (hard expiry), while `store.py` uses continuous time
decay in scoring. These are fundamentally different models. A memory can "expire" in one system
but still have a high score in the other. This creates inconsistency.

### Prevention Strategies

| Strategy | Implementation |
|----------|---------------|
| **Type-aware decay rates** | `permanent` = no decay (error lessons, architecture decisions). `long` = 30-day half-life. `short` = 7-day half-life. `temporary` = session-only. You already have `level` field, use it as the decay multiplier. |
| **Floor on decay** | Never let score drop below 0.1. Memories below floor are candidates for garbage collection, not invisible search results. |
| **Access-count boost with diminishing returns** | `boost = log(1 + access_count) / log(1 + max_expected_access)`. Diminishing returns prevents generic memories from dominating. |
| **Explicit garbage collection** | Run periodically (SessionEnd hook): delete memories with score < threshold AND age > threshold AND access_count < threshold. Three-strike rule. |
| **Unify the two systems** | Migrate `memory_manager.py`'s `expires_at` concept into `store.py`. Add an `expires_at` column to `memory_vectors` and use it as a hard cutoff in search. |
| **Increase half-life for personal context** | For user preferences and project context: 30-90 day half-life. For error lessons: no decay. For session context: 1-day half-life. |

### Phase Address

**Phase 3 (Decay)** is the primary phase. But Phase 1 should define the `memory_type` taxonomy
that decay rates map to.

---

## 4. User Profiling Pitfalls

### Problem Description

You plan to build a "structured hierarchical user profile model." This is the highest-risk feature
because it infers things about the user rather than recording explicit facts.

### What Goes Wrong

**4a. Profile ossification**

Once the system believes "user is a Python developer," every interaction is interpreted through that
lens. If the user starts learning Rust, the system may continue recommending Python solutions because
the profile weight is too strong. This is the "filter bubble" problem applied to a personal assistant.

**4b. Inference vs. observation confusion**

The system might infer "user is a beginner" from a few basic questions. But the user might be an
expert testing the system, or asking about an unfamiliar domain. Inferred attributes get stored with
the same confidence as observed ones.

**4c. Profile updates are lossy**

If the profile says `skill_level: intermediate` and new evidence suggests `advanced`, how do you
update? Average them? Replace? The transition is gradual, but storage is discrete. Intermediate
states get lost.

**4d. Privacy boundary creep**

Even in a single-user system, there is a boundary between "what the user told me" and "what I
inferred." The user may not want the system to "know" things they never explicitly stated.
Example: inferring the user's company name from project directory names, then using it in responses.

**4e. Profile fields become stale**

A profile field `preferred_editor: vim` from 6 months ago is meaningless if the user switched to
VS Code. But without explicit contradiction, it persists. Profile fields need their own decay
mechanism, separate from memory decay.

**4f. Cultural and contextual assumptions**

Your preference hook matches "用中文" (use Chinese). But what if the user writes code comments in
English and only chats in Chinese? The profile would record `language: chinese` which is only
partially true. Profile fields need to capture context: "chat language: Chinese, code: English."

### Prevention Strategies

| Strategy | Implementation |
|----------|---------------|
| **Separate observed from inferred** | Store profile facts with a `source` field: `explicit` (user said it), `observed` (system saw it N times), `inferred` (LLM guessed). Never treat `inferred` with the same weight as `explicit`. |
| **Profile fields are claims, not facts** | Each profile field has its own confidence score, evidence list, and last-confirmed timestamp. `preferred_editor: vim, confidence: 0.6, last_seen: 2026-05-01, evidence: [session_123, session_456]` |
| **Contextual profiles** | Don't flatten to single values. Instead: `language.chat = "Chinese"`, `language.code_comments = "English"`, `language.docs = "Mixed"`. |
| **Profile review trigger** | When a retrieved profile fact contradicts current session behavior, flag it for re-evaluation rather than silently applying it. |
| **Expiration on profile fields** | Every profile field has a TTL. If not re-confirmed within 60 days, it drops to "unverified" status and stops influencing behavior. |
| **User-visible profile** | Provide a way to view and edit the profile (even just a CLI command). This is the single most effective mitigation: let the user correct mistakes. |

### Phase Address

**Phase 1 (User Profiling)** is the primary phase. The taxonomy of source types and contextual
fields should be designed here before any storage code is written.

---

## 5. Cross-Session Linking Pitfalls

### Problem Description

You plan to build a "relationship graph" between memories across sessions. This is the feature
most likely to cause subtle, hard-to-debug problems.

### What Goes Wrong

**5a. Semantic similarity is not causal relationship**

Two memories might be semantically similar (both about "Python errors") but have no actual
relationship. Linking them creates a "fact web" that implies connections that do not exist.
When the system follows these links during retrieval, it pulls in irrelevant context.

**5b. Temporal correlation != causation**

"User ran npm install" followed by "user ran npm test" in the same session does not mean there
is a causal link. But a system tracking session patterns might create a chain: "install -> test"
that does not hold in general.

**5c. Context pollution from wrong links**

If memory A (about project X) gets linked to memory B (about project Y) because they both mention
"database migration," then retrieving A for project X questions also surfaces B's context about
project Y. The user gets confused by cross-project contamination.

**5d. Link explosion**

If every memory can link to every other memory, and you have N memories, the potential link count
is O(N^2). At 10K memories, that is 100M potential links. Even if only 1% are created, that is
1M links, making the `related` JSON array in your schema unwieldy.

**5e. The `related` field is JSON in a TEXT column**

Your current schema stores related memories as `TEXT DEFAULT '[]'`:
```sql
related TEXT DEFAULT '[]'
```
This means:
- Cannot query "find all memories related to X" without full table scan
- Cannot enforce referential integrity (what if a related key is deleted?)
- Cannot index relationships for fast graph traversal
- JSON parsing on every search result adds CPU overhead

**5f. No bidirectional linking**

If memory A says `related: ["B"]`, memory B does not automatically know about A. This creates
asymmetric graphs where traversal from B misses A.

### Prevention Strategies

| Strategy | Implementation |
|----------|---------------|
| **Separate relationships table** | Create `memory_relations(source_key, target_key, relation_type, strength, created_at)` with proper foreign keys and indexes. This enables graph queries. |
| **Typed relationships** | `relation_type`: `supersedes`, `contradicts`, `related_topic`, `caused_by`, `same_project`. Not all links are equal. |
| **Bidirectional enforcement** | Trigger or application code ensures A->B implies B->A. Or store both directions explicitly. |
| **Relationship strength** | Not binary. Start at 0.5, increase when co-retrieved and relevant, decrease when one is retrieved and the other is not. |
| **Project-scoped isolation** | Tag memories with project context. Only link memories within the same project unless explicitly cross-project. This prevents context pollution. |
| **Link budget** | Max N relationships per memory. Force the system to keep only the strongest links. |

### Phase Address

**Phase 4 (Cross-session Linking)** is the primary phase. The schema change (separate relations
table) should happen in **Phase 1** because retrofitting it later is painful.

---

## 6. What MemGPT/Letta and Mem0 Get Wrong

### MemGPT/Letta Issues

**6a. Relies on LLM self-awareness for memory management**

MemGPT's core design: the LLM decides when to page in/out of memory. But LLMs are unreliable
at knowing what they do not know. They often proceed with partial context rather than explicitly
seeking more information. This means archival memories that should be retrieved are ignored.

**6b. No contradiction detection**

If core memory says "User lives in Paris" and the user says "I just moved to New York," MemGPT
has no built-in mechanism to detect and resolve this conflict. The LLM might update core memory,
or it might not. It depends entirely on prompt compliance.

**6c. Append-heavy, prune-never**

Archival memory grows without bound. There is no consolidation, summarization, or garbage
collection. Over long-term use, the archival store becomes a junkyard where important memories
are buried under noise.

**6d. Recall memory is just raw conversation history**

No extraction, no distillation. Searching through raw transcripts is expensive and imprecise.
The system relies on embedding quality to find relevant turns, which fails for multi-hop queries.

### Mem0 Issues

**6e. Update vs. create ambiguity**

Mem0's `add()` function must decide: does this new information update an existing memory or
create a new one? The LLM-based decision is unreliable. Users report:
- Redundant memories created for the same fact with slight wording differences
- Updates that overwrite useful detail with less specific versions
- Failures to update when the new info clearly supersedes the old

**6f. Graph memory adds complexity without clear benefit**

Mem0's knowledge graph layer (added later) creates entity-relationship triples from conversations.
But the extraction is noisy: "I used React for my project" might create `(user, used, React)` and
`(user, has_project, unnamed)` -- the latter being useless. The graph grows with many low-value
nodes.

**6g. No memory quality feedback loop**

Neither Mem0 nor MemGPT has a built-in mechanism to track whether a retrieved memory was actually
useful for the task. Without this feedback, there is no way to prune bad memories or reinforce
good ones beyond raw access count.

### Lessons for Your System

| Lesson | Application |
|--------|------------|
| Do not rely on LLM self-awareness | Use explicit triggers (tool errors, user feedback) rather than hoping the LLM will "decide" to store/retrieve |
| Build contradiction detection from day 1 | Your `related` field should support `contradicts` type. Superseded memories should lose confidence. |
| Consolidate, not just append | Periodic SessionEnd summarization: merge similar memories, delete redundant ones |
| Track memory utility | After retrieval, did the user's next action benefit from it? This is your feedback signal. |
| Keep the graph simple | One relationship table, typed edges, bidirectional. Do not build a full knowledge graph. |

---

## 7. SQLite Performance at Scale (10K+ Memories)

### Current System Profile

Your `store.py` loads ALL rows with embeddings into memory for brute-force cosine similarity:

```python
rows = conn.execute(
    "SELECT key, value, source, level, tags, related, embedding, "
    "created_at, updated_at, access_count "
    "FROM memory_vectors WHERE embedding IS NOT NULL"
).fetchall()
```

Then does numpy dot products:
```python
for row in rows:
    db_emb = np.frombuffer(row[6], dtype=np.float32)
    score = float(np.dot(query_emb, db_emb))
```

### Performance Characteristics

| Memory Count | Embedding Size | All Rows Fetch | Dot Products | Total Per Query |
|-------------|---------------|-----------------|--------------|-----------------|
| 100 | 512 * 4 = 2KB | ~200KB | <1ms | ~5ms |
| 1,000 | 2KB each | ~2MB | ~2ms | ~15ms |
| 10,000 | 2KB each | ~20MB | ~15ms | ~100ms |
| 50,000 | 2KB each | ~100MB | ~80ms | ~500ms |
| 100,000 | 2KB each | ~200MB | ~160ms | ~1s+ |

### What Goes Wrong

**7a. The full-table-scan bottleneck**

At 10K memories, each query fetches ~20MB of embedding data from SQLite, parses it with
`np.frombuffer()`, and computes 10K dot products. This is fast enough (~100ms) but:
- Blocks the main thread (no parallelism)
- Competes with write operations (SQLite is single-writer)
- The Python loop over rows is much slower than a single matrix multiplication

**7b. The JSON parsing overhead**

Every search result includes `json.loads(row[5])` for the `related` field. At 10K rows, that
is 10K JSON parses per query. This is surprisingly expensive in Python.

**7c. The access_count UPDATE contention**

After every search, you increment `access_count` for top results:
```python
conn.execute(
    f"UPDATE memory_vectors SET access_count = access_count + 1 WHERE key IN ({placeholders})",
    top_keys,
)
```
This writes on every read, creating write-lock contention in SQLite. Under concurrent hooks
(error + preference + review all running), this causes `database is locked` errors.

**7d. FTS5 trigram index size**

Trigram tokenization creates ~3x the data for FTS indexing. At 10K memories with average 200-char
values, the FTS index alone is ~6MB. The `search_fusion` method does both FTS and vector search,
doubling the query work.

**7e. No connection pooling**

Each hook creates its own `MemoryVectorStore` instance with its own `sqlite3.Connection`:
```python
store = MemoryVectorStore("C:/Users/35955/.claude/memory/vmem.db")
```
No connection sharing, no pooling. Each instance opens and closes the database file.

**7f. The `search_fusion` method materializes ALL rows**

The `search_fusion` method fetches ALL rows with embeddings into Python, then does the fusion
in Python. This is the worst approach for scale. At 10K rows, each query transfers 20MB+ of
data from SQLite to Python just to find the top 10 results.

### Performance Optimization Roadmap

| Optimization | Impact | Effort | Phase |
|-------------|--------|--------|-------|
| **Batch dot products with matrix multiply** | 5-10x speedup | Low | Phase 1 |
| Replace `for row in rows: np.dot(...)` with `embeddings_matrix @ query_emb` (single numpy matmul) | | | |
| **Skip JSON parsing in search** | 2-3x speedup | Low | Phase 1 |
| Add `SELECT` without `related` field for search path. Only fetch `related` on `get()` by key. | | | |
| **Remove access_count UPDATE from search** | Eliminates write contention | Medium | Phase 1 |
| Move access_count tracking to a separate in-memory counter, flush to DB periodically or on SessionEnd. | | | |
| **Add sqlite-vec extension for ANN search** | O(log N) vs O(N) | Medium | Phase 3+ |
| Replace brute-force with sqlite-vec's HNSW index. Worth it only above ~5K records. | | | |
| **Batch embedding encoding** | 3-5x for multi-query | Low | Phase 1 |
| Encode queries in batch rather than one at a time. | | | |
| **Connection pooling / singleton** | Reduces open/close overhead | Low | Phase 1 |
| Singleton store instance with connection reuse across hooks. | | | |

### SQLite-Specific Concerns

| Concern | Reality |
|---------|---------|
| WAL mode concurrency | Good for reads, but single-writer. Your hooks can deadlock if multiple try to write simultaneously. |
| Page size | Default 4096 bytes. Each row with 512 float32 embedding (2048 bytes) + text fits in one page. OK. |
| VACUUM needed | After many DELETE+INSERT cycles (key updates), the DB file fragments. Run VACUUM periodically. |
| FTS5 trigram memory | Trigram tokenizer builds in-memory structures. At 10K rows this is ~20MB RAM. Fine. |

### Phase Address

**Phase 1** should fix the matmul batch, JSON skip, and access_count contention.
**Phase 3** should evaluate sqlite-vec vs. current approach at projected scale.

---

## 8. Summary: Top 10 Pitfalls Ranked by Risk

| Rank | Pitfall | Severity | Likelihood | Phase |
|------|---------|----------|-----------|-------|
| 1 | Auto-capture noise overwhelms useful signal | High | High | 1-2 |
| 2 | LLM-based confidence assessment is overconfident | High | High | 2 |
| 3 | Uniform decay kills important rare memories | High | Medium | 3 |
| 4 | Profile ossification / filter bubble | High | Medium | 1 |
| 5 | Cross-session links create context pollution | Medium | High | 4 |
| 6 | No contradiction detection between memories | High | Medium | 2 |
| 7 | JSON `related` field prevents graph queries | Medium | High | 1 |
| 8 | access_count write contention under concurrent hooks | Medium | High | 1 |
| 9 | Two separate memory systems (vmem.db vs evolution_memory.db) | Medium | High | 1 |
| 10 | Brute-force full-table-scan search beyond 10K records | Low | High | 3 |

---

## 9. Architectural Recommendations

Based on this analysis, the recommended implementation order:

1. **Phase 1 - Foundation**: Fix hash collisions, add memory_type field, switch to matrix multiply
   for search, remove access_count from search path, create relations table, unify the two DB files.

2. **Phase 2 - Intelligence**: Bayesian confidence scoring (not LLM-based), contradiction detection
   at store time, two-pass capture with budget.

3. **Phase 3 - Decay**: Type-aware decay rates, garbage collection, floor thresholds.

4. **Phase 4 - Graph**: Bidirectional typed relationships, project-scoped linking, relationship
   strength scoring.

5. **Phase 5 - Profile**: Observed vs. inferred separation, contextual fields, TTL on profile
   attributes, user-visible profile CLI.

---

*This document is a living reference. Update as new pitfalls are discovered during implementation.*

# AI Memory System Stack Research 2025

> Upgrade plan for the Claude Code vmem system
> Current baseline: SQLite + FTS5 (trigram) + numpy cosine + bge-small-zh-v1.5 (512d)
> Target features: user profiling, causal chains, confidence scoring, decay/reinforcement, cross-session linking, self-reflection

---

## 1. Embedding Models for Short Chinese Text (50-200 chars)

### Current: BAAI/bge-small-zh-v1.5

- Dimensions: 512
- Parameters: ~33M
- Strengths: Fast inference, small footprint, decent Chinese performance
- Weakness: Outperformed by newer models on C-MTEB benchmarks; limited multilingual ability

### Recommendation: Stay on bge-small-zh-v1.5 for now, with a clear upgrade path

#### Tier 1 -- Keep (current, recommended for v1 upgrade)

| Model | Dims | Params | Why |
|---|---|---|---|
| **bge-small-zh-v1.5** | 512 | ~33M | Already deployed. Fast. Good enough for 50-200 char Chinese memory entries. Zero migration cost. |

Rationale: For a memory system where entries are short (50-200 chars of Chinese), the marginal gain from a larger model does not justify the 3-4x latency increase and schema migration (512d -> 768d or 1024d). The FTS5 trigram component already catches what vector search misses on short text.

#### Tier 2 -- Upgrade path (when memory corpus exceeds ~10k entries)

| Model | Dims | Params | Source |
|---|---|---|---|
| **BAAI/bge-m3** | 1024 | ~570M | BAAI, 2024. Multilingual. Supports dense + sparse + ColBERT retrieval simultaneously. Top of C-MTEB. |
| **jina-embeddings-v3** | 1024 | ~570M | Jina AI, 2024. 89 languages. LoRA task adapters for retrieval/classification/clustering. #1 on MTEB. |

When upgrading:
- bge-small-zh-v1.5 (512d) -> bge-m3 (1024d) requires: BLOB column resize, re-encoding all existing vectors, 2x storage increase
- The sparse retrieval mode of bge-m3 could replace FTS5 entirely, simplifying the stack
- jina-embeddings-v3 is a strong alternative if multilingual support becomes needed

#### Tier 3 -- Avoid

| Model | Why not |
|---|---|
| text2vec-base-chinese | Older architecture, consistently outperformed by BGE family on C-MTEB |
| OpenAI text-embedding-3-small | API dependency, latency, cost, no local inference |

### Key insight for short Chinese text

For 50-200 char entries, the **trigram FTS5 index** is doing most of the heavy lifting for exact/near-exact matches. Vector search adds value for semantic similarity when no trigram overlap exists. The hybrid fusion approach (0.60 vec + 0.25 fts + 0.15 time) is well-designed for this text length. Do not sacrifice FTS5 for pure vector search.

---

## 2. SQLite Schema Patterns for Hierarchical User Profiles

### Current system gaps

The current `memory_vectors` table has a flat `level` field (working/short/long/permanent) and a flat `source` field. There is no concept of:
- A user entity with profile attributes
- Hierarchical profile tiers (individual -> session -> project -> global)
- Temporal versioning of profile facts

### Recommended schema: three-layer hierarchy with temporal edges

Inspired by: Letta/MemGPT (core memory + archival tiers), Zep/Graphiti (temporal knowledge graphs), mem0 (user/agent scoped memories).

```sql
-- ============================================================
-- LAYER 1: Identity & Profile (always loaded into context)
-- Analogous to Letta's "Core Memory"
-- ============================================================

CREATE TABLE IF NOT EXISTS user_profiles (
    id              TEXT PRIMARY KEY,       -- e.g., 'default', 'project:xi'
    parent_id       TEXT,                   -- hierarchy: child -> parent
    profile_type    TEXT NOT NULL,          -- 'identity' | 'project' | 'session'
    name            TEXT DEFAULT '',
    summary         TEXT DEFAULT '',        -- LLM-generated 1-2 sentence summary
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL,
    FOREIGN KEY (parent_id) REFERENCES user_profiles(id)
);

CREATE TABLE IF NOT EXISTS profile_attributes (
    id              TEXT PRIMARY KEY,
    profile_id      TEXT NOT NULL,
    category        TEXT NOT NULL,          -- 'preference' | 'habit' | 'skill' | 'constraint' | 'goal'
    key             TEXT NOT NULL,          -- e.g., 'language', 'coding_style', 'editor'
    value           TEXT NOT NULL,
    confidence      REAL DEFAULT 0.5,       -- 0.0-1.0, see Section 3
    source_memory   TEXT,                   -- key of originating memory
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL,
    FOREIGN KEY (profile_id) REFERENCES user_profiles(id)
);

CREATE INDEX idx_pa_profile ON profile_attributes(profile_id);
CREATE INDEX idx_pa_category ON profile_attributes(category);

-- ============================================================
-- LAYER 2: Episodic Memories (current memory_vectors, upgraded)
-- ============================================================

-- Migration: ADD columns to existing memory_vectors table
-- ALTER TABLE memory_vectors ADD COLUMN confidence REAL DEFAULT 0.5;
-- ALTER TABLE memory_vectors ADD COLUMN stability REAL DEFAULT 1.0;
-- ALTER TABLE memory_vectors ADD COLUMN last_reinforced INTEGER;
-- ALTER TABLE memory_vectors ADD COLUMN profile_id TEXT;
-- ALTER TABLE memory_vectors ADD COLUMN memory_type TEXT DEFAULT 'fact';
--   memory_type: 'fact' | 'episode' | 'observation' | 'reflection'
-- ALTER TABLE memory_vectors ADD COLUMN causal_parent TEXT;
--   points to key of the memory that caused this one

-- ============================================================
-- LAYER 3: Cross-Session Links (graph edges)
-- See Section 5 for full design
-- ============================================================

CREATE TABLE IF NOT EXISTS memory_links (
    id              TEXT PRIMARY KEY,
    source_key      TEXT NOT NULL,          -- FK to memory_vectors.key
    target_key      TEXT NOT NULL,          -- FK to memory_vectors.key
    link_type       TEXT NOT NULL,          -- 'caused_by' | 'related_to' | 'contradicts' | 'refines' | 'supersedes'
    confidence      REAL DEFAULT 0.5,
    created_at      INTEGER NOT NULL,
    FOREIGN KEY (source_key) REFERENCES memory_vectors(key),
    FOREIGN KEY (target_key) REFERENCES memory_vectors(key)
);

CREATE INDEX idx_ml_source ON memory_links(source_key);
CREATE INDEX idx_ml_target ON memory_links(target_key);
CREATE INDEX idx_ml_type ON memory_links(link_type);
```

### Hierarchy resolution (inheritance chain)

When a memory is needed, walk the profile hierarchy:

```sql
WITH RECURSIVE profile_chain(id, depth) AS (
    SELECT id, 0 FROM user_profiles WHERE id = :current_profile_id
    UNION ALL
    SELECT up.parent_id, pc.depth + 1
    FROM user_profiles up
    JOIN profile_chain pc ON up.id = pc.id
    WHERE up.parent_id IS NOT NULL AND pc.depth < 5
)
SELECT pa.* FROM profile_attributes pa
JOIN profile_chain pc ON pa.profile_id = pc.id
ORDER BY pc.depth ASC, pa.confidence DESC;
```

This gives you project-specific preferences overriding global ones, with confidence-ranked attributes.

---

## 3. Confidence Scoring for LLM-Generated Memories

### Problem

LLMs extract memories from conversations. Some extractions are precise ("user uses Neovim"), some are uncertain ("user might prefer dark themes"), and some are hallucinated ("user likes Rust" when they never said so). The system needs to track reliability.

### Recommended approach: multi-factor composite scoring

```
confidence = w1 * extraction_confidence
           + w2 * corroboration_bonus
           + w3 * access_reinforcement
           - w4 * contradiction_penalty
```

#### Factor 1: Extraction confidence (from LLM)

When the LLM extracts a memory, ask it to rate its own certainty:

```python
EXTRACTION_PROMPT = """
From the following conversation, extract factual memories about the user.
For each memory, provide:
- fact: the extracted fact (Chinese, 50-200 chars)
- confidence: 0.0-1.0 based on how explicitly the user stated this
  - 1.0 = user explicitly stated this fact
  - 0.7 = strongly implied by context
  - 0.4 = weakly inferred
  - 0.2 = speculative guess
- category: 'preference' | 'habit' | 'skill' | 'constraint' | 'goal'
"""
```

Weight: w1 = 0.40 (this is the starting signal, but not trusted alone)

#### Factor 2: Corroboration bonus

Each time a memory is confirmed by a new observation:

```python
def update_corroboration(memory):
    """Called when a new observation supports an existing memory."""
    memory.corroboration_count += 1
    memory.confidence = min(1.0, memory.confidence + 0.1 * diminishing_factor)

def diminishing_factor(n):
    """Returns decreasing bonus for each corroboration."""
    return 1.0 / (1.0 + 0.3 * n)  # 1.0, 0.77, 0.625, 0.53, ...
```

Weight: w2 = 0.25

#### Factor 3: Access reinforcement

Memories that are frequently retrieved and found useful get a boost. This is the FSRS-inspired component (see Section 4):

```python
access_boost = min(0.2, 0.02 * log(1 + access_count))
```

Weight: w3 = 0.20

#### Factor 4: Contradiction penalty

When a new memory contradicts an existing one:

```python
def apply_contradiction(existing_memory, new_memory):
    """Reduce confidence of both, but more on the older/weaker one."""
    existing_memory.confidence *= 0.6
    new_memory.confidence *= 0.8
    # Create a 'contradicts' link in memory_links
```

Weight: w4 = 0.15

#### Composite formula

```python
def compute_confidence(memory):
    base = memory.extraction_confidence * 0.40
    corrob = min(1.0, memory.corroboration_count * 0.15) * 0.25
    access = min(0.2, 0.02 * math.log(1 + memory.access_count)) * 0.20
    penalty = memory.contradiction_count * 0.10 * 0.15

    raw = base + corrob + access - penalty
    return max(0.01, min(1.0, raw))  # clamp to [0.01, 1.0]
```

#### Confidence thresholds for behavior

| Threshold | Behavior |
|---|---|
| >= 0.8 | Treat as reliable fact. Include in core profile. Use for proactive suggestions. |
| 0.5 - 0.8 | Treat as probable. Include in search results but flag as "inferred". |
| 0.2 - 0.5 | Treat as tentative. Only surface when explicitly asked. |
| < 0.2 | Mark for garbage collection. Remove in next cleanup pass. |

### Reference implementations

- **mem0**: Uses a simpler model -- LLM extracts memories, system tracks history of updates. No explicit confidence field, but version history allows implicit confidence estimation.
- **Zep/Graphiti**: Uses knowledge graph confidence scores on edges, with temporal decay.
- **Letta/MemGPT**: No explicit confidence, but the tiered architecture (core vs archival) acts as an implicit confidence filter -- only high-confidence facts make it to core memory.

---

## 4. Memory Decay and Reinforcement

### Current system

The vmem system has:
- A simple 7-day half-life exponential decay in fusion search: `score = 2^(-(elapsed / half_life))`
- A flat `access_count` integer
- Level-based expiry (working/short/long/permanent) in the evolution_memory.db

This is a good start but lacks:
- Stability growth on successful recall
- Difficulty tracking per memory
- Adaptive intervals

### Recommendation: FSRS-inspired decay model

The **Free Spaced Repetition Scheduler (FSRS)** v4.5/v5 algorithm is the state-of-the-art for modeling human memory. It models each memory with three variables:

| Variable | Meaning |
|---|---|
| **D** (Difficulty) | How hard this memory is to retain, scale 1-10 |
| **S** (Stability) | The interval (in days) at which recall probability drops to 90% |
| **R** (Retrievability) | Current probability of successful recall, 0-1 |

#### Core formula (FSRS v4.5)

```python
def retrievability(elapsed_days: float, stability: float) -> float:
    """
    Modified forgetting curve from FSRS.
    Returns probability of recall given elapsed time and stability.
    """
    return (1 + elapsed_days / (9 * stability)) ** (-1)
```

This is superior to the simple exponential decay `e^(-t/S)` because it has a longer tail -- memories that have been reinforced many times decay much more slowly.

#### Stability update on "recall" (memory accessed and found useful)

```python
import math

def stability_after_success(S: float, D: float, R: float, rating: int) -> float:
    """
    Update stability after successful recall.
    rating: 1=Again, 2=Hard, 3=Good, 4=Easy
    """
    # Default FSRS-4.5 weights (can be optimized per-user later)
    w = [0.4, 0.6, 2.4, 5.8, 4.93, 0.94, 0.86, 0.01, 1.49, 0.14, 0.94, 2.18, 0.05, 0.34, 1.26, 0.29, 2.61]

    hard_penalty = w[6] if rating == 2 else 1.0
    easy_bonus = w[7] if rating == 4 else 1.0

    new_S = S * (
        1
        + math.exp(w[8])
        * (11 - D)
        * S ** (-w[9])
        * (math.exp(w[10] * (1 - R)) - 1)
        * hard_penalty
        * easy_bonus
    )
    return max(new_S, 0.1)  # minimum stability

def stability_after_failure(S: float, D: float, R: float) -> float:
    """Update stability after failed recall (memory not found or incorrect)."""
    w = [0.4, 0.6, 2.4, 5.8, 4.93, 0.94, 0.86, 0.01, 1.49, 0.14, 0.94, 2.18, 0.05, 0.34, 1.26, 0.29, 2.61]

    new_S = (
        w[11]
        * D ** (-w[12])
        * ((S + 1) ** w[13] - 1)
        * math.exp(w[14] * (1 - R))
    )
    return max(new_S, 0.1)
```

#### Difficulty update

```python
def update_difficulty(D: float, rating: int) -> float:
    """Update difficulty after a review. rating 1-4."""
    w = [0.4, 0.6, 2.4, 5.8, 4.93, 0.94, 0.86, 0.01, 1.49, 0.14, 0.94, 2.18, 0.05, 0.34, 1.26, 0.29, 2.61]
    D_delta = -w[2] * (rating - 3)
    return max(1.0, min(10.0, D + D_delta))
```

#### Mapping to memory system events

| Memory System Event | FSRS Rating | Meaning |
|---|---|---|
| Memory retrieved + used successfully in conversation | 3 (Good) | Normal reinforcement |
| Memory retrieved + led to correct user action | 4 (Easy) | Strong reinforcement |
| Memory retrieved + was stale/incorrect | 2 (Hard) | Weak penalty |
| Memory contradicted by new info | 1 (Again) | Reset stability |
| New memory created | N/A | D=5, S=1.0 (default) |
| Memory never accessed | N/A | R decays naturally |

#### Schema changes needed

```sql
-- Add to memory_vectors:
ALTER TABLE memory_vectors ADD COLUMN difficulty REAL DEFAULT 5.0;    -- D: 1-10
ALTER TABLE memory_vectors ADD COLUMN stability REAL DEFAULT 1.0;     -- S: days to 90% decay
ALTER TABLE memory_vectors ADD COLUMN retrievability REAL DEFAULT 1.0; -- R: computed on read
ALTER TABLE memory_vectors ADD COLUMN last_reviewed INTEGER;          -- unix timestamp
ALTER TABLE memory_vectors ADD COLUMN review_count INTEGER DEFAULT 0;
```

#### Decay cleanup job

```python
def cleanup_decayed_memories(conn, threshold=0.05):
    """
    Remove memories whose retrievability has dropped below threshold.
    Run as a periodic job (e.g., daily or on session start).
    """
    now = int(time.time())
    rows = conn.execute(
        "SELECT key, stability, last_reviewed FROM memory_vectors"
    ).fetchall()

    to_delete = []
    for key, stability, last_reviewed in rows:
        if stability is None or stability <= 0:
            continue
        elapsed_days = (now - (last_reviewed or now)) / 86400
        R = (1 + elapsed_days / (9 * stability)) ** (-1)
        if R < threshold:
            to_delete.append(key)

    for key in to_delete:
        conn.execute("DELETE FROM memory_vectors WHERE key = ?", (key,))
        conn.execute("DELETE FROM memory_fts WHERE key = ?", (key,))
        conn.execute("DELETE FROM memory_links WHERE source_key = ? OR target_key = ?", (key, key))
```

### Reference: FSRS implementation

- GitHub: open-spaced-repetition/fsrs4anki
- Built into Anki v23.10+
- Paper: "A Stochastic Shortest Path Algorithm for Optimizing Spaced Repetition Scheduling" (Ye, 2023)
- The 17 default weights above are from FSRS-4.5; they can be optimized per-user with gradient descent once enough review history accumulates

---

## 5. Graph-Based Memory Linking in SQLite

### Current system

The `memory_vectors.related` field stores a JSON array of related keys. This is:
- Not queryable via SQL joins
- No link type differentiation
- No traversal capability

### Recommendation: Adjacency list table + recursive CTE

Use a dedicated `memory_links` edge table (defined in Section 2) with SQLite recursive CTEs for traversal.

#### Why adjacency list over nested sets or closure table

| Pattern | Read Traversal | Write/Update | SQLite Fit |
|---|---|---|---|
| **Adjacency list + recursive CTE** | O(depth * N) | O(1) | Excellent -- native recursive CTE support |
| Nested sets | O(subtree) | O(N) renumbering | Poor for frequent updates |
| Closure table | O(1) per level | O(N) inserts | Good read, heavy write |
| Materialized path | O(1) prefix match | O(1) | Good, but limited traversal types |

For a memory system where:
- Memories are written frequently (every conversation turn)
- Traversals are typically shallow (1-3 hops)
- Link types matter (causal, contradiction, refinement)

**Adjacency list + recursive CTE is the clear winner.**

#### Traversal queries

**1. Causal chain (what caused this memory?)**

```sql
WITH RECURSIVE causal_chain(key, value, link_type, depth) AS (
    SELECT m.key, m.value, ml.link_type, 0
    FROM memory_vectors m
    LEFT JOIN memory_links ml ON ml.target_key = m.key AND ml.link_type = 'caused_by'
    WHERE m.key = :start_key

    UNION ALL

    SELECT m.key, m.value, ml.link_type, cc.depth + 1
    FROM causal_chain cc
    JOIN memory_links ml ON ml.target_key = cc.key AND ml.link_type = 'caused_by'
    JOIN memory_vectors m ON m.key = ml.source_key
    WHERE cc.depth < 10  -- prevent infinite loops
)
SELECT * FROM causal_chain ORDER BY depth;
```

**2. Related memories (undirected, all link types)**

```sql
WITH RECURSIVE related(key, depth) AS (
    SELECT :start_key, 0
    UNION
    SELECT
        CASE WHEN ml.source_key = r.key THEN ml.target_key ELSE ml.source_key END,
        r.depth + 1
    FROM related r
    JOIN memory_links ml ON (ml.source_key = r.key OR ml.target_key = r.key)
    WHERE r.depth < 3
)
SELECT DISTINCT mv.key, mv.value, mv.confidence, mv.stability
FROM related r
JOIN memory_vectors mv ON mv.key = r.key
WHERE r.key != :start_key;
```

**3. Contradiction detection**

```sql
-- Find memories that contradict the given memory
SELECT m2.key, m2.value, ml.confidence
FROM memory_links ml
JOIN memory_vectors m2 ON m2.key = ml.source_key
WHERE ml.target_key = :key AND ml.link_type = 'contradicts';
```

**4. Supersedence chain (what is the latest version of this fact?)**

```sql
WITH RECURSIVE versions(key, depth) AS (
    SELECT :start_key, 0
    UNION ALL
    SELECT ml.target_key, v.depth + 1
    FROM versions v
    JOIN memory_links ml ON ml.source_key = v.key AND ml.link_type = 'supersedes'
    WHERE v.depth < 20
)
SELECT mv.key, mv.value, mv.confidence, mv.created_at
FROM versions v
JOIN memory_vectors mv ON mv.key = v.key
ORDER BY v.depth DESC
LIMIT 1;
```

#### Performance considerations

- SQLite handles recursive CTEs efficiently for shallow traversals (depth < 10)
- For the expected memory corpus size (hundreds to low thousands of entries), linear scans are fast
- Add covering indexes on `memory_links(source_key, link_type)` and `memory_links(target_key, link_type)` for common traversal patterns
- If corpus exceeds 50k entries, consider migrating link queries to a WAL-mode read connection

#### Migration from current `related` JSON field

```python
def migrate_related_to_links(conn):
    """One-time migration: parse existing JSON related fields into memory_links."""
    import json, uuid, time

    rows = conn.execute("SELECT key, related FROM memory_vectors WHERE related != '[]'").fetchall()
    for key, related_json in rows:
        related_keys = json.loads(related_json)
        for target_key in related_keys:
            conn.execute(
                "INSERT OR IGNORE INTO memory_links (id, source_key, target_key, link_type, confidence, created_at) "
                "VALUES (?, ?, ?, 'related_to', 0.5, ?)",
                (str(uuid.uuid4()), key, target_key, int(time.time()))
            )
    conn.commit()
```

---

## 6. Cross-Session Linking

### Problem

Memories from different sessions about the same topic are isolated. Session A learns "user is building project X with Python". Session B learns "user switched project X to Rust". These should be linked and the newer one should supersede the older.

### Recommendation: deterministic key hashing + semantic dedup on store

#### Approach 1: Deterministic keys (recommended for facts)

For factual profile attributes, use a deterministic key derived from category + normalized content:

```python
import hashlib

def deterministic_key(category: str, subject: str, predicate: str) -> str:
    """Generate a stable key for a factual memory."""
    content = f"{category}:{subject.lower().strip()}:{predicate.lower().strip()}"
    return hashlib.sha256(content.encode()).hexdigest()[:16]
```

Example:
- "preference:language:python" -> hash -> "a3f2b1c8d4e5f6a7"
- Later "preference:language:rust" -> same subject, different predicate -> UPDATE existing, create supersedes link

#### Approach 2: Semantic dedup on store (recommended for episodes)

Before storing a new memory, search for similar existing memories:

```python
def store_with_dedup(store, engine, key, value, **kwargs):
    """Store memory with semantic deduplication."""
    query_emb = engine.encode([value])[0]
    similar = store.search(query_emb, top_k=3)

    for existing in similar:
        if existing["score"] > 0.85:  # high similarity threshold
            # Update existing instead of creating new
            create_link(store, key, existing["key"], "refines")
            # Optionally update the existing memory's value
            return existing["key"]

    # No duplicate found, store as new
    store.store(key, value, **kwargs)
    return key
```

#### Approach 3: Session-aware memory consolidation (end-of-session)

At session end, run a consolidation pass:

```python
def consolidate_session_memories(store, session_id):
    """
    Called at session end. Groups related memories from this session,
    creates cross-session links, and promotes high-confidence memories.
    """
    session_memories = store.list_all(source_filter=session_id)

    for mem in session_memories:
        # Find related memories from OTHER sessions
        similar = search_fusion(store, engine, mem["value"], top_k=5)
        for related in similar:
            if related.get("source") != session_id and related["score"] > 0.75:
                create_link(store, mem["key"], related["key"], "related_to")

            # If they share a deterministic key pattern, link as supersedes
            if related.get("key", "").startswith(mem["key"][:8]):
                create_link(store, mem["key"], related["key"], "supersedes")
```

---

## 7. Self-Reflection

### Problem

The memory system should periodically evaluate its own quality: are memories accurate? are there gaps? are stale memories polluting results?

### Recommendation: three reflection mechanisms

#### Mechanism 1: Confidence-based garbage collection (automatic)

Run on session start or daily:

```python
def reflection_gc(store, conn, threshold=0.1):
    """
    Remove memories with very low retrievability and very low confidence.
    These are memories the system is neither confident about nor has reinforced.
    """
    now = int(time.time())
    candidates = conn.execute("""
        SELECT key, value, confidence, stability, last_reviewed
        FROM memory_vectors
        WHERE confidence < 0.2
    """).fetchall()

    for key, value, conf, stability, last_reviewed in candidates:
        if stability is None or stability <= 0:
            continue
        elapsed_days = (now - (last_reviewed or now)) / 86400
        R = (1 + elapsed_days / (9 * stability)) ** (-1)
        if R < threshold:
            store.delete(key)
```

#### Mechanism 2: Contradiction detection on store (real-time)

When storing a new memory, check if it contradicts existing memories:

```python
def check_contradictions(store, engine, new_value, new_key):
    """Detect contradictions between new memory and existing ones."""
    similar = store.search(engine.encode([new_value])[0], top_k=5)

    for existing in similar:
        if existing["score"] > 0.70 and existing["key"] != new_key:
            # Use LLM to check for contradiction
            is_contradiction = llm_check_contradiction(
                existing["value"], new_value
            )
            if is_contradiction:
                create_link(store, new_key, existing["key"], "contradicts")
                # Reduce confidence on both
                reduce_confidence(store, existing["key"], factor=0.6)
```

#### Mechanism 3: Periodic profile synthesis (LLM-driven, on-demand)

Periodically (e.g., weekly or when user asks), synthesize profile attributes from episodic memories:

```python
def synthesize_profile(store, engine, profile_id):
    """
    Analyze all episodic memories and update profile attributes.
    Uses LLM to identify consistent patterns.
    """
    all_memories = store.list_all(limit=200)

    prompt = f"""Analyze these memories about the user and identify consistent patterns.
For each pattern, output:
- category: preference/habit/skill/constraint/goal
- key: short identifier
- value: the pattern description
- confidence: how consistent is this pattern across memories (0-1)

Memories:
{json.dumps([m['value'] for m in all_memories], ensure_ascii=False)}
"""

    patterns = llm_extract_patterns(prompt)
    for p in patterns:
        upsert_profile_attribute(
            conn, profile_id,
            category=p["category"],
            key=p["key"],
            value=p["value"],
            confidence=p["confidence"]
        )
```

---

## 8. Migration Plan: Current System -> Upgraded System

### Phase 1: Schema migration (non-breaking)

```sql
-- Run once, backward compatible
ALTER TABLE memory_vectors ADD COLUMN confidence REAL DEFAULT 0.5;
ALTER TABLE memory_vectors ADD COLUMN difficulty REAL DEFAULT 5.0;
ALTER TABLE memory_vectors ADD COLUMN stability REAL DEFAULT 1.0;
ALTER TABLE memory_vectors ADD COLUMN retrievability REAL DEFAULT 1.0;
ALTER TABLE memory_vectors ADD COLUMN last_reviewed INTEGER;
ALTER TABLE memory_vectors ADD COLUMN review_count INTEGER DEFAULT 0;
ALTER TABLE memory_vectors ADD COLUMN profile_id TEXT;
ALTER TABLE memory_vectors ADD COLUMN memory_type TEXT DEFAULT 'fact';
ALTER TABLE memory_vectors ADD COLUMN causal_parent TEXT;

CREATE TABLE IF NOT EXISTS user_profiles (...);
CREATE TABLE IF NOT EXISTS profile_attributes (...);
CREATE TABLE IF NOT EXISTS memory_links (...);
```

### Phase 2: Migrate existing `related` JSON -> `memory_links` edges

One-time script. See Section 5 migration code.

### Phase 3: Update store.py

- `store()` gains optional `confidence`, `memory_type`, `causal_parent` parameters
- `search_fusion()` incorporates confidence into ranking: `final_score = fusion_score * confidence_weight`
- Add `reinforce()` method for FSRS-style stability updates on recall
- Add `link()` method for creating typed edges

### Phase 4: Update MCP server tools

- `vmem_store`: add confidence, memory_type, causal_parent params
- `vmem_search`: return confidence, retrievability in results
- `vmem_reinforce`: new tool for marking a memory as successfully recalled
- `vmem_reflect`: new tool for running self-reflection
- `vmem_profile`: new tool for querying/updating user profile

### Phase 5: Hooks integration

- `post_tool_use` hook: after vmem_search, automatically call vmem_reinforce
- `session_end` hook: run consolidation + GC
- `session_start` hook: compute retrievability for all memories, surface stale ones

---

## 9. Summary of Recommendations

| Component | Current | Recommended | Rationale |
|---|---|---|---|
| **Embedding model** | bge-small-zh-v1.5 (512d) | Keep. Upgrade to bge-m3 (1024d) when corpus > 10k | Marginal gain not worth migration cost for short text |
| **Vector search** | numpy brute-force | Keep. Consider sqlite-vec if corpus > 50k | sqlite-vec (vec0 virtual table) adds native ANN but adds dependency |
| **Full-text search** | FTS5 trigram | Keep | Excellent for Chinese short text, no change needed |
| **User profiles** | Flat level/source fields | 3-layer hierarchy (profile -> attributes -> memories) | Letta/MemGPT pattern, enables preference inheritance |
| **Confidence scoring** | None | Multi-factor: extraction + corroboration + access - contradiction | Based on mem0/Zep patterns with FSRS access reinforcement |
| **Memory decay** | 7-day half-life exponential | FSRS-4.5 forgetting curve with stability/difficulty | State-of-the-art from spaced repetition research |
| **Memory linking** | JSON array in `related` field | Adjacency list table + recursive CTE | Enables typed edges, traversal, causal chains |
| **Cross-session linking** | None | Deterministic keys + semantic dedup + end-of-session consolidation | Three complementary approaches for different memory types |
| **Self-reflection** | None | GC + contradiction detection + periodic profile synthesis | Automatic quality maintenance |

---

## 10. References

- BAAI/bge-small-zh-v1.5: https://huggingface.co/BAAI/bge-small-zh-v1.5
- BAAI/bge-m3: https://huggingface.co/BAAI/bge-m3
- Jina Embeddings v3: https://huggingface.co/jinaai/jina-embeddings-v3
- MTEB Leaderboard: https://huggingface.co/spaces/mteb/leaderboard
- FSRS Algorithm: https://github.com/open-spaced-repetition/fsrs4anki
- Mem0: https://github.com/mem0ai/mem0
- Letta (MemGPT): https://docs.letta.com/concepts/memory
- Graphiti (Zep): https://github.com/getzep/graphiti
- sqlite-vec: https://github.com/asg017/sqlite-vec
- SQLite Recursive CTEs: https://www.sqlite.org/lang_with.html

# Phase 1: Data Layer Unification - Research

**Researched:** 2026-06-17
**Domain:** SQLite schema migration, FTS5, vector storage
**Confidence:** HIGH

## Summary

Phase 1 unifies the existing vmem.db (25 records, 2 tables) and evolution_memory.db (2 test records, 1 table) into a single vmem.db with 12+ tables. The phase creates 8 new tables (user_profiles, profile_attributes, causal_links, closure_table, memory_links, topics, session_topics, decay_state), adds a schema_migrations tracking table, performs column cleanup on memory_vectors (rename level->importance, drop access_count, convert tags to JSON), extends FTS5 coverage, and establishes indexing patterns for all downstream phases.

The current codebase is clean and well-structured. MemoryVectorStore in `store.py` is the single storage class with clear initialization flow (`_init_db()` -> `_get_conn()`). Three hooks (error, preference, review) write directly to SQLite via memory_vectors, bypassing the MCP server — this means migration code must be backward-compatible at the raw SQL level, not just the Python API level.

**Primary recommendation:** Execute migrations as idempotent SQL scripts in `vmem/migrations.py`, triggered by `MemoryVectorStore.__init__()`. Use `schema_migrations` table for version tracking. All new tables use `CREATE TABLE IF NOT EXISTS` for idempotency. The column rename (`level` -> `importance`) requires coordinated updates across store.py, vmem-server.py, and all 3 hooks.

<user_constraints>
## User Constraints (from CONTEXT.md)

### Locked Decisions
- **D-01:** Extend vmem.db in-place (ADD TABLE / ADD COLUMN), no new database. 25 existing records stay in place.
- **D-02:** evolution_memory.db (2 test records only) migrated then deleted, no backup.
- **D-03:** Post-migration auto-verify: run vmem_stats to confirm 25 records exist, sample 3 vmem_search results to verify search works.
- **D-04:** `related` (JSON array) column kept as-is. Phase 4 memory_links table handles migration later.
- **D-05:** `access_count` column dropped. Phase 6 FSRS decay_state starts from zero.
- **D-06:** `level` renamed to `importance`. Distinguishes user-annotated importance from Phase 5 system-assessed confidence.
- **D-07:** `tags` converted from comma-separated string to JSON array. SQLite native JSON functions for queries.
- **D-08:** New `schema_migrations` table tracks migration versions (migration_name, applied_at).
- **D-09:** MCP server startup auto-checks and runs pending migrations (vmem-server.py -> get_store() -> run_migrations()).
- **D-10:** Migration code concentrated in `vmem/migrations.py`, store.py initialization calls run_migrations().
- **D-11:** No down migrations / rollback. Restore from file backup on error.
- **D-12:** Single-column indexes on all FK columns: profile_id, from_id, to_id, ancestor, descendant, memory_key, session_id, topic_id.
- **D-13:** Composite indexes: causal_links(from_id, relation), memory_links(from_id, link_type).
- **D-14:** FTS5 extended to profile_attributes.attr_value and causal_links (fields TBD).
- **D-15:** topics.centroid uses full-table cosine similarity scan (topic count < 100, no ANN index needed).

### Claude's Discretion
- New table column names and types follow REQUIREMENTS.md definitions; planner decides details.
- FTS5 trigram tokenizer continues from existing configuration.
- WAL mode and busy_timeout continue from existing configuration.

### Deferred Ideas (OUT OF SCOPE)
None -- discussion stayed within phase scope.
</user_constraints>

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| DATA-01 | Unify all memories into single vmem.db (merge evolution_memory.db) | Merge strategy: read 2 records from evolution_memory.db, INSERT INTO vmem.db memory_vectors with `evo:` prefix, then delete evolution_memory.db. |
| DATA-02 | Add user_profiles table (id, parent_id, name, level, created_at) | Pure DDL. Self-referential FK via parent_id for hierarchy. |
| DATA-03 | Add profile_attributes table (profile_id, attr_key, attr_value, category, confidence, source, updated_at) | FK to user_profiles.id. FTS5 on attr_value. Index on profile_id. |
| DATA-04 | Add causal_links table (from_id, to_id, relation, strength, created_at) | FK to memory_vectors.key. Composite index on (from_id, relation). |
| DATA-05 | Add closure_table (ancestor, descendant, depth) for fast ancestor queries | Adjacency list + closure table pattern. Both ancestor and descendant FK to memory_vectors.key. |
| DATA-06 | Add memory_links table (from_id, to_id, link_type, strength, created_at) | FK to memory_vectors.key. Composite index on (from_id, link_type). |
| DATA-07 | Add topics table (id, name, centroid BLOB, session_count, created_at) | centroid stored as float32[512] BLOB, same format as memory_vectors.embedding. |
| DATA-08 | Add session_topics table (session_id, topic_id, similarity, created_at) | FK to topics.id. Index on session_id. |
| DATA-09 | Add decay_state table (memory_key, difficulty, stability, retrievability, last_review) | FK to memory_vectors.key. FSRS-4.5 parameters. |
| DATA-10 | Backward-compatible migration -- existing 25+ records migrated losslessly | Column rename (level->importance), column drop (access_count), tags conversion. All via ALTER TABLE + UPDATE. |
</phase_requirements>

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Schema definition (DDL) | Python/migrations.py | SQLite engine | Python owns migration sequencing; SQLite executes DDL |
| Migration execution | Python/MemoryVectorStore.__init__ | MCP server entry | Store initialization is the single entry point for all DB access |
| Data migration (level->importance, tags) | SQLite (UPDATE statements) | Python (validation) | In-place UPDATE is fastest; Python validates post-migration |
| FTS5 index management | SQLite FTS5 engine | Python (schema definition) | FTS5 handles index maintenance internally |
| Hook compatibility | Python/hook files | store.py API | Hooks write raw SQL; must update column references in hooks |

## Standard Stack

### Core

| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| sqlite3 (stdlib) | 3.50.4 | Database engine | Built into Python 3.14, no external dependency |
| numpy | 2.4.6 | Vector operations (cosine similarity) | Already in use, proven in current codebase |
| sentence-transformers | (installed) | Embedding generation | Already in use via bge-small-zh-v1.5 |

### Supporting

| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| json (stdlib) | — | JSON serialization for tags/related | Always — for tags conversion and new JSON columns |
| hashlib (stdlib) | — | Stable hash for key generation | Error hook dedup keys |
| time (stdlib) | — | Unix timestamps for created_at/updated_at | All new tables |

### Alternatives Considered

| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| In-place ALTER TABLE | Recreate table + copy data | ALTER TABLE RENAME COLUMN is simpler and atomic in SQLite 3.25+ |
| Python migration framework (e.g., yoyo-migrations) | Raw SQL in migrations.py | Overkill for single-file SQLite; adds dependency |
| JSON1 extension for tags | Separate tags table with M:N relation | JSON array sufficient for <20 tags per record; SQLite 3.50 has native JSON support |

**Installation:** No new packages needed. All dependencies already installed.

## Package Legitimacy Audit

No new packages are installed in this phase. All dependencies are Python stdlib or already-present packages (numpy, sentence-transformers).

| Package | Registry | Age | Downloads | Source Repo | slopcheck | Disposition |
|---------|----------|-----|-----------|-------------|-----------|-------------|
| sqlite3 | Python stdlib | — | — | python/cpython | N/A | Built-in |
| json | Python stdlib | — | — | python/cpython | N/A | Built-in |
| numpy | PyPI | 20+ yrs | billions | numpy/numpy | N/A | Pre-verified |

**Packages removed:** none
**Packages flagged:** none

## Architecture Patterns

### System Architecture Diagram

```
                        ┌──────────────────────────────────────┐
                        │         Claude Code Host             │
                        └──────┬───────────┬───────────┬───────┘
                               │           │           │
                    UserPromptSubmit  SessionEnd   ToolError
                               │           │           │
                               v           v           v
                   ┌──────────────────────────────────────────┐
                   │     Hooks (3 files, raw SQL writers)     │
                   │  preference-hook.py  review-hook.py      │
                   │  error-hook.py                           │
                   └────────────────┬─────────────────────────┘
                                    │  raw sqlite3.connect()
                                    v
                   ┌──────────────────────────────────────────┐
                   │         vmem-server.py (MCP)             │
                   │  get_store() → MemoryVectorStore()       │
                   │       │                                  │
                   │       v                                  │
                   │  ┌─────────────────────────────────┐    │
                   │  │   MemoryVectorStore (store.py)   │    │
                   │  │   __init__() → _init_db()        │    │
                   │  │          │                        │    │
                   │  │          v                        │    │
                   │  │   migrations.py                   │    │
                   │  │   run_migrations(conn)            │    │
                   │  │          │                        │    │
                   │  │          v                        │    │
                   │  └─────────────────────────────────┘    │
                   └────────────────┬─────────────────────────┘
                                    │
                                    v
                   ┌──────────────────────────────────────────┐
                   │              vmem.db (SQLite)            │
                   │                                          │
                   │  Existing:                               │
                   │    memory_vectors (25 rows)              │
                   │    memory_fts (FTS5 trigram)             │
                   │                                          │
                   │  New (Phase 1):                          │
                   │    schema_migrations                     │
                   │    user_profiles                         │
                   │    profile_attributes + FTS5             │
                   │    causal_links + FTS5                   │
                   │    closure_table                         │
                   │    memory_links                          │
                   │    topics                                │
                   │    session_topics                        │
                   │    decay_state                           │
                   └──────────────────────────────────────────┘
```

### Recommended Project Structure

```
.claude/mcp-servers/vmem/
├── __init__.py              # existing: exports MemoryVectorStore
├── store.py                 # existing: MemoryVectorStore + EmbeddingEngine (modified)
├── backfill.py              # existing: no changes needed
└── migrations.py            # NEW: all migration logic, schema version tracking
```

### Pattern 1: Migration Runner

**What:** Version-tracked, idempotent migration execution at store initialization.
**When to use:** Always — this is the core migration pattern for the entire project lifecycle.
**Example:**

```python
# vmem/migrations.py

import sqlite3
import time

MIGRATIONS = [
    ("001_add_schema_migrations", migrate_001),
    ("002_add_user_profiles", migrate_002),
    ("003_add_profile_attributes", migrate_003),
    # ... etc
]

def run_migrations(conn: sqlite3.Connection):
    """Execute pending migrations in order. Idempotent."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            migration_name TEXT PRIMARY KEY,
            applied_at INTEGER NOT NULL
        )
    """)
    conn.commit()

    applied = {row[0] for row in conn.execute(
        "SELECT migration_name FROM schema_migrations"
    ).fetchall()}

    for name, func in MIGRATIONS:
        if name not in applied:
            func(conn)
            conn.execute(
                "INSERT INTO schema_migrations (migration_name, applied_at) VALUES (?, ?)",
                (name, int(time.time()))
            )
            conn.commit()
```

### Pattern 2: Column Rename Migration

**What:** Rename `level` to `importance` using ALTER TABLE RENAME COLUMN (SQLite 3.25+).
**When to use:** One-time migration step in the column cleanup migration.
**Example:**

```python
def migrate_005_cleanup_memory_vectors(conn):
    """D-05: Drop access_count, D-06: Rename level->importance, D-07: Convert tags to JSON."""
    # D-05: access_count — no longer needed, FSRS starts fresh
    # SQLite doesn't support DROP COLUMN < 3.35, but 3.50.4 does
    # However, to be safe and avoid table rebuild, we just stop using it.
    # Actually SQLite 3.35+ supports DROP COLUMN:
    conn.execute("ALTER TABLE memory_vectors DROP COLUMN access_count")

    # D-06: Rename level -> importance
    conn.execute("ALTER TABLE memory_vectors RENAME COLUMN level TO importance")

    # D-07: Convert tags from comma-separated to JSON array
    rows = conn.execute("SELECT key, tags FROM memory_vectors WHERE tags != ''").fetchall()
    for key, tags_str in rows:
        tag_list = [t.strip() for t in tags_str.split(",") if t.strip()]
        tags_json = json.dumps(tag_list, ensure_ascii=False)
        conn.execute("UPDATE memory_vectors SET tags = ? WHERE key = ?", (tags_json, key))
```

### Pattern 3: FTS5 Virtual Table Extension

**What:** Add FTS5 trigram indexes for new text columns (profile_attributes.attr_value, causal_links).
**When to use:** When creating tables whose text fields need full-text search.
**Example:**

```python
def migrate_003_add_profile_attributes(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS profile_attributes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_id INTEGER NOT NULL,
            attr_key TEXT NOT NULL,
            attr_value TEXT NOT NULL,
            category TEXT NOT NULL,
            confidence REAL DEFAULT 0.5,
            source TEXT DEFAULT '',
            updated_at INTEGER NOT NULL,
            FOREIGN KEY (profile_id) REFERENCES user_profiles(id)
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_profile_attr_profile_id
        ON profile_attributes(profile_id)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_profile_attr_category
        ON profile_attributes(category)
    """)
    # FTS5 for attr_value search
    conn.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS profile_attr_fts USING fts5(
            attr_key, attr_value,
            content='profile_attributes',
            content_rowid='id',
            tokenize='trigram'
        )
    """)
```

### Anti-Patterns to Avoid

- **Don't rebuild memory_vectors table:** SQLite 3.50.4 supports ALTER TABLE RENAME COLUMN and DROP COLUMN natively. No need for the classic "create new table, copy data, drop old, rename" pattern.
- **Don't modify FTS5 content tables directly:** FTS5 manages its own internal tables. Use `INSERT INTO memory_fts` and `DELETE FROM memory_fts` — never touch `memory_fts_data`, `memory_fts_idx`, etc.
- **Don't create FTS5 with `content=` for external content unless you manage sync triggers:** For new FTS5 tables backed by a content table, either use `content='table_name'` with manual sync, or maintain a separate FTS5 table that mirrors the content. The existing pattern in store.py manually syncs FTS on store/delete — follow the same pattern.
- **Don't use `INSERT OR REPLACE` on tables with AUTOINCREMENT PKs:** It deletes and re-inserts, resetting the rowid. Use `INSERT ... ON CONFLICT DO UPDATE` instead for profile_attributes.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Schema migration tracking | Custom version table with manual checks | schema_migrations pattern (shown above) | Standard pattern, 15 lines of code, proven in every migration framework |
| JSON parsing in Python | Manual string splitting for tags | `json.loads()` / `json.dumps()` | Tags already sometimes contain commas within values; JSON is unambiguous |
| Cosine similarity | Custom dot product on normalized vectors | Continue using `np.dot()` on L2-normalized vectors | Already working in store.py; embeddings are pre-normalized |
| FTS5 query building | String concatenation for MATCH queries | Parameterized queries with `?` placeholders | FTS5 trigram handles query sanitization; SQL injection prevention |

## Common Pitfalls

### Pitfall 1: Column Rename Breaks Hooks and Raw SQL
**What goes wrong:** After renaming `level` to `importance`, all code that references `level` in SQL breaks silently — hooks write raw SQL directly to memory_vectors.
**Why it happens:** Three hooks (error, preference, review) bypass MemoryVectorStore and use raw `sqlite3.connect()` with hardcoded column names.
**How to avoid:** Update all 3 hooks and store.py in the SAME migration task. Files to update:
- `store.py` — `store()`, `search()`, `search_fts()`, `search_fusion()`, `get()`, `list_all()`, `get_stats()` all reference `level`
- `vmem-server.py` — `vmem_store()` and `vmem_search()` have `level` parameter names
- `hermes-error-hook.py` line 118: `store_without_embedding()` INSERT references `level`
- `hermes-preference-hook.py` line 117: `store.store()` call passes `level="long"`
- `hermes-review-hook.py` line 340: `store.store()` call passes `level=` parameter
**Warning signs:** Any `sqlite3.OperationalError: no such column: level` after migration.

### Pitfall 2: Tags Conversion Loses Data
**What goes wrong:** Converting `"error,bash,auto"` to `["error","bash","auto"]` is straightforward, but tags with embedded commas or spaces (e.g., `"error, bash tool, auto"`) might produce inconsistent results.
**Why it happens:** Naive `.split(",")` doesn't strip whitespace consistently.
**How to avoid:** Use `[t.strip() for t in tags_str.split(",") if t.strip()]` which handles whitespace and empty entries. Verify the conversion with: `SELECT key, tags, json_array_length(tags) FROM memory_vectors`.
**Warning signs:** Tags with leading/trailing spaces in the JSON array.

### Pitfall 3: FTS5 Sync After Schema Changes
**What goes wrong:** After renaming columns in memory_vectors, the FTS5 memory_fts table still references the old schema implicitly. FTS5 content sync (DELETE + INSERT in store.py) may break.
**Why it happens:** FTS5 virtual tables store column names internally. If memory_fts was created with `key, value, source, tags`, it doesn't care about memory_vectors column names — BUT the sync code in `store.py` uses column names from memory_vectors in INSERT statements.
**How to avoid:** memory_fts columns are `key, value, source, tags` — these DON'T change. Only memory_vectors.columns change. The FTS5 sync code in store.py writes to memory_fts using FTS5 column positions, not memory_vectors column names. Verify by running a store + search cycle post-migration.
**Warning signs:** FTS search returns 0 results after migration.

### Pitfall 4: evolution_memory.db Has Different Schema
**What goes wrong:** Trying to INSERT evolution_memory.db records directly into memory_vectors fails because column types differ (TIMESTAMP vs INTEGER, no embedding column).
**Why it happens:** evolution_memory.db uses ISO timestamps (`2026-06-03T20:44:55`) while memory_vectors uses Unix timestamps (INTEGER). Also no embedding, source, tags columns.
**How to avoid:** Migration code must convert ISO timestamps to Unix timestamps, and provide default values for missing columns. The existing backfill.py already handles this with `evo:` prefix — follow the same pattern.
**Warning signs:** `sqlite3.OperationalError: datatype mismatch` on INSERT.

### Pitfall 5: access_count Column Used in Multiple Places
**What goes wrong:** Dropping access_count breaks store.py `search()` and `search_fts()` which increment access_count on every query.
**Why it happens:** `search()`, `search_fts()`, `search_fusion()`, and `get()` all execute `UPDATE memory_vectors SET access_count = access_count + 1`.
**How to avoid:** Remove ALL access_count references from store.py in the same migration:
- `store()` method: lines 136-141 (SELECT access_count, INSERT access_count)
- `search()` method: lines 206-213 (UPDATE access_count)
- `search_fts()` method: lines 258-263 (UPDATE access_count)
- `search_fusion()` method: lines 396-401 (UPDATE access_count)
- `get()` method: lines 425-428, 439 (UPDATE access_count, return access_count)
- `get_stats()` method: no direct reference, but output includes access_count via dict keys
- `search_fusion()` convenience function: passes through access_count in results
**Warning signs:** `sqlite3.OperationalError: no such column: access_count`.

## Runtime State Inventory

This phase involves renaming and dropping columns, not a full rename/refactor. The runtime state inventory is scoped to column changes.

| Category | Items Found | Action Required |
|----------|-------------|-----------------|
| Stored data | vmem.db: 25 rows in memory_vectors with `level` and `access_count` columns, `tags` as comma-separated strings | SQL UPDATE for tags conversion; ALTER TABLE for rename/drop |
| Live service config | None — no external services reference column names | — |
| OS-registered state | None — no OS-level registrations | — |
| Secrets/env vars | None — no env vars reference column names | — |
| Build artifacts | None — no build step for Python scripts | — |

## Code Examples

Verified patterns from the current codebase:

### Current _get_conn() Pattern (Reuse for All New Connections)

```python
# Source: .claude/mcp-servers/vmem/store.py lines 77-82
def _get_conn(self) -> sqlite3.Connection:
    if self._conn is None:
        self._conn = sqlite3.connect(self._db_path, timeout=10)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
    return self._conn
```

### Current _init_db() — Entry Point for Migrations

```python
# Source: .claude/mcp-servers/vmem/store.py lines 84-105
# Modified to call run_migrations() after base table creation
def _init_db(self):
    conn = self._get_conn()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS memory_vectors (
            key         TEXT PRIMARY KEY,
            value       TEXT NOT NULL,
            source      TEXT DEFAULT '',
            level       TEXT DEFAULT '',    -- will be renamed to importance
            tags        TEXT DEFAULT '',    -- will be converted to JSON
            related     TEXT DEFAULT '[]',
            embedding   BLOB,
            created_at  INTEGER NOT NULL,
            updated_at  INTEGER NOT NULL,
            access_count INTEGER DEFAULT 0  -- will be dropped
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
            key, value, source, tags,
            tokenize='trigram'
        );
    """)
    conn.commit()
    # NEW: run schema migrations
    from vmem.migrations import run_migrations
    run_migrations(conn)
```

### Existing store() Method — Column References to Update

```python
# Source: .claude/mcp-servers/vmem/store.py lines 111-164
# After migration, 'level' becomes 'importance' in all SQL:
def store(self, key, value, source="", level="", ...):
    # 'level' parameter name stays for backward compat,
    # but SQL writes to 'importance' column:
    conn.execute(
        """INSERT OR REPLACE INTO memory_vectors
            (key, value, source, importance, tags, related, embedding, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (key, value, source, level, tags_json, related_json, embedding, created_at, now),
    )
```

### FTS5 Trigram Tokenizer Configuration

```python
# Source: .claude/mcp-servers/vmem/store.py lines 100-103
# All new FTS5 tables use the same tokenizer:
CREATE VIRTUAL TABLE IF NOT EXISTS <name>_fts USING fts5(
    <columns>,
    tokenize='trigram'
);
```

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| Separate evolution_memory.db | Single vmem.db | Phase 1 (this phase) | Simplify all data access |
| `level` column | `importance` column | Phase 1 (this phase) | Clear semantics: user-annotated vs system-assessed |
| access_count column | FSRS decay_state table | Phase 1 (drop) + Phase 6 (reintroduce via FSRS) | Better memory decay model |
| Comma-separated tags | JSON array tags | Phase 1 (this phase) | Native JSON queries in SQLite |

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | SQLite 3.50.4 supports `ALTER TABLE DROP COLUMN` (introduced in 3.35.0) | Common Pitfalls, Pattern 2 | Would need table rebuild pattern instead |
| A2 | FTS5 `content='table_name'` with `content_rowid` can be used for external content FTS tables | Pattern 3 | Would need separate FTS5 table with manual sync |
| A3 | The 3 hooks (error, preference, review) are the ONLY code that writes directly to vmem.db outside of store.py | Pitfall 1 | Unknown writers could break on column rename |
| A4 | 12 tables means: memory_vectors, memory_fts, schema_migrations, user_profiles, profile_attributes, profile_attr_fts, causal_links, causal_fts, closure_table, memory_links, topics, session_topics, decay_state (13 if counting FTS separately, 9 base tables + 2-3 FTS + 1 migrations) | Success Criteria | Table count depends on whether FTS5 virtual tables count |

**Verification note:** A1 was verified: `python -c "import sqlite3; c=sqlite3.connect(':memory:'); c.execute('CREATE TABLE t(a TEXT)'); c.execute('ALTER TABLE t DROP COLUMN a')"` succeeds on SQLite 3.50.4. [VERIFIED: local test]

**Verification note:** A3 was verified by grepping for `sqlite3.connect` and `memory_vectors` across the codebase. Found exactly 3 hooks + store.py + backfill.py + memory_manager.py. backfill.py is a one-time migration script (already executed). memory_manager.py is the old implementation to be deleted. [VERIFIED: codebase grep]

## Open Questions

1. **FTS5 for causal_links — which columns?**
   - What we know: D-14 says "FTS5 extended to causal_links (fields TBD)"
   - What's unclear: Which columns of causal_links need FTS? Likely `relation` (short text like "caused_by") — possibly not worth FTS at all.
   - Recommendation: Add FTS5 on `(relation, notes)` if causal_links gets a `notes` text field, otherwise skip FTS for causal_links in Phase 1 and add it in Phase 3 when the content pattern is clearer.

2. **Exact 12 table count in success criteria**
   - What we know: Success criteria says "single vmem.db with 12 tables"
   - What's unclear: Does this count FTS5 virtual tables separately? Currently there are 7 FTS-related internal tables (memory_fts, memory_fts_data, memory_fts_idx, memory_fts_content, memory_fts_config, memory_fts_docsize). Counting user-visible tables: memory_vectors + 8 new + schema_migrations = 10, plus 2-3 new FTS5 tables = 12-13.
   - Recommendation: Interpret "12 tables" as user-created tables (excluding FTS5 internal tables). The exact count depends on how many FTS5 tables are created for new content.

3. **D-07 tags migration for existing tags with inconsistent formatting**
   - What we know: Some tags are comma-separated with spaces (e.g., `"error, bash, auto"`), some without.
   - What's unclear: Whether downstream code parses tags expecting specific formatting.
   - Recommendation: Normalize all tags to `["tag1","tag2"]` JSON array with no whitespace in individual tags.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Python | All code | Yes | 3.14.5 | — |
| SQLite | All database operations | Yes | 3.50.4 | — |
| numpy | Vector operations (store.py) | Yes | 2.4.6 | — |
| sentence-transformers | Embedding engine | Yes | (installed) | — |
| bge-small-zh-v1.5 model | Embedding generation | Yes | C:/Users/35955/bge-small-zh-v1.5 | — |
| FTS5 trigram | Full-text search | Yes | (built into SQLite 3.50.4) | — |
| SQLite JSON functions | Tags JSON queries | Yes | (built into SQLite 3.50.4) | — |

**Missing dependencies with no fallback:** None
**Missing dependencies with fallback:** None

## Validation Architecture

### Test Framework

| Property | Value |
|----------|-------|
| Framework | pytest (to be installed if not present) |
| Config file | none -- see Wave 0 |
| Quick run command | `pytest tests/test_migrations.py -x -q` |
| Full suite command | `pytest tests/ -x -v` |

### Phase Requirements to Test Map

| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| DATA-01 | evolution_memory.db merged into vmem.db | integration | `pytest tests/test_migrations.py::test_evolution_merge -x` | No, Wave 0 |
| DATA-02 | user_profiles table created with correct schema | unit | `pytest tests/test_migrations.py::test_user_profiles_schema -x` | No, Wave 0 |
| DATA-03 | profile_attributes table with FK and FTS5 | unit | `pytest tests/test_migrations.py::test_profile_attributes_schema -x` | No, Wave 0 |
| DATA-04 | causal_links table with composite index | unit | `pytest tests/test_migrations.py::test_causal_links_schema -x` | No, Wave 0 |
| DATA-05 | closure_table with both FK indexes | unit | `pytest tests/test_migrations.py::test_closure_table_schema -x` | No, Wave 0 |
| DATA-06 | memory_links with composite index | unit | `pytest tests/test_migrations.py::test_memory_links_schema -x` | No, Wave 0 |
| DATA-07 | topics table with centroid BLOB | unit | `pytest tests/test_migrations.py::test_topics_schema -x` | No, Wave 0 |
| DATA-08 | session_topics with FK index | unit | `pytest tests/test_migrations.py::test_session_topics_schema -x` | No, Wave 0 |
| DATA-09 | decay_state with FSRS columns | unit | `pytest tests/test_migrations.py::test_decay_state_schema -x` | No, Wave 0 |
| DATA-10 | 25 existing records survive migration, search still works | integration | `pytest tests/test_migrations.py::test_backward_compat -x` | No, Wave 0 |

### Sampling Rate

- **Per task commit:** `pytest tests/test_migrations.py -x -q`
- **Per wave merge:** `pytest tests/ -x -v`
- **Phase gate:** Full suite green before `/gsd:verify-work`

### Wave 0 Gaps

- [ ] `tests/test_migrations.py` — covers DATA-01 through DATA-10
- [ ] `tests/conftest.py` — shared fixtures (temp vmem.db copy, MemoryVectorStore instance)
- [ ] pytest install check: `pip show pytest` (install if missing)
- [ ] Test helper: function to create a temp copy of vmem.db for safe migration testing

## Sources

### Primary (HIGH confidence)

- Current codebase: `.claude/mcp-servers/vmem/store.py` — MemoryVectorStore implementation, all column references, FTS5 configuration
- Current codebase: `.claude/mcp-servers/vmem-server.py` — MCP server entry points, parameter names
- Current codebase: `.claude/hooks/hermes-error-hook.py` — Raw SQL column references
- Current codebase: `.claude/hooks/hermes-preference-hook.py` — Raw SQL column references
- Current codebase: `.claude/hooks/hermes-review-hook.py` — Store API usage
- Local environment test: SQLite 3.50.4 supports ALTER TABLE RENAME COLUMN and DROP COLUMN

### Secondary (MEDIUM confidence)

- Context.md locked decisions (D-01 through D-15) — user-verified choices
- REQUIREMENTS.md DATA-01 through DATA-10 — approved requirements

### Tertiary (LOW confidence)

- Assumption A4 on exact table count — interpretation of "12 tables" in success criteria

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — SQLite 3.50.4, Python 3.14, numpy 2.4.6 all verified locally
- Architecture: HIGH — existing codebase is clean and well-understood, migration pattern is standard
- Pitfalls: HIGH — all pitfalls identified from reading actual source code, not guesswork

**Research date:** 2026-06-17
**Valid until:** 2026-07-17 (30 days — SQLite schema migration is stable technology)

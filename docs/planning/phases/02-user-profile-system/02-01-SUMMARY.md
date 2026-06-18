# Plan 01 Summary — Profile Store Methods

**Phase:** 02-user-profile-system | **Wave:** 1 | **Status:** ✅ Complete

## What Was Built

Added 4 profile CRUD methods to `MemoryVectorStore` and migration 011 for the unique index.

### Files Modified
- `.claude/mcp-servers/vmem/store.py` — Added `_ensure_default_profile`, `profile_set`, `profile_get`, `profile_summary`
- `.claude/mcp-servers/vmem/migrations.py` — Added migration 011 (unique index on profile_attributes)
- `tests/conftest.py` — Added WAL checkpoint before DB copy (fixed "malformed DB" issue)
- `tests/test_profile_store.py` — 12 unit tests (all passing)

### Key Decisions
1. **FTS5 rebuild instead of manual DELETE+INSERT** — Content-sync FTS5 tables with `trigram` tokenizer don't auto-sync on INSERT/UPDATE. Manual row-level sync caused "database disk image is malformed" errors. Using `INSERT INTO profile_attr_fts(profile_attr_fts) VALUES('rebuild')` after each mutation is cleaner and more reliable.
2. **WAL checkpoint before DB copy in tests** — Copying a WAL-mode SQLite DB without checkpointing loses uncommitted pages, causing corruption in test fixtures.

### Migration 011
```sql
CREATE UNIQUE INDEX IF NOT EXISTS idx_profile_attr_unique
ON profile_attributes(profile_id, attr_key)
```
Ensures one attribute per key per profile, enabling safe upsert logic.

### Test Results
```
tests/test_profile_store.py — 12/12 passed
Full suite — 44/44 passed
```

### Requirements Covered
- PROF-01: profile_set upserts attributes ✅
- PROF-02: profile_get queries by key or category ✅
- PROF-03: profile_summary returns markdown ✅
- PROF-04: _ensure_default_profile creates root user ✅
- PROF-05: profile_attr_fts stays in sync ✅

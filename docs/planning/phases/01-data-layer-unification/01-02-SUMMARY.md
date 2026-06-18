---
phase: 01-data-layer-unification
plan: 02
subsystem: database
tags: [sqlite, migration, column-rename, json-tags, fts5]

# Dependency graph
requires:
  - phase: 01-data-layer-unification/01
    provides: "migrations.py framework with run_migrations() and 10 migration slots"
provides:
  - "memory_vectors table with importance column (renamed from level)"
  - "access_count column dropped from memory_vectors"
  - "tags stored as JSON arrays instead of comma-separated strings"
  - "Test infrastructure (conftest.py fixtures, 12 migration+schema tests)"
  - "run_migrations() called from store._init_db() on startup"
affects: [user-profile, causal-chain, confidence-scoring, fsrs-decay]

# Tech tracking
tech-stack:
  added: [pytest]
  patterns: [json-tags-column, column-rename-migration, access-count-removal]

key-files:
  created:
    - tests/conftest.py
    - tests/test_migrations.py
    - tests/test_new_tables.py
  modified:
    - .claude/mcp-servers/vmem/migrations.py
    - .claude/mcp-servers/vmem/store.py
    - .claude/mcp-servers/vmem-server.py
    - .claude/hooks/hermes-error-hook.py

key-decisions:
  - "Task 1 and Task 2 committed together to avoid window where hooks reference non-existent columns"
  - "Python parameter names (level, tags as str) preserved for backward compatibility"
  - "FTS5 sync passes raw tag string (not JSON) since memory_fts has its own column storage"
  - "hermes-preference-hook.py and hermes-review-hook.py unchanged - they call store.store() which handles conversion"

patterns-established:
  - "Column rename pattern: ALTER TABLE RENAME COLUMN in migration, Python param name unchanged"
  - "Tags JSON pattern: json.dumps on write, json.loads with fallback on read"
  - "Test fixture pattern: copy real vmem.db to tmp_path for safe migration testing"

requirements-completed: [DATA-05, DATA-10]

# Metrics
duration: 9min
completed: 2026-06-17
---

# Phase 1 Plan 02: Column Cleanup Migration Summary

**Column cleanup on memory_vectors: rename level->importance, drop access_count, convert tags to JSON arrays, with 12 passing tests**

## Performance

- **Duration:** 9 min
- **Started:** 2026-06-17T15:58:06Z
- **Completed:** 2026-06-17T16:07:13Z
- **Tasks:** 2
- **Files modified:** 7

## Accomplishments

- Migration 010 replaces placeholder: DROP COLUMN access_count, RENAME COLUMN level TO importance, convert tags to JSON arrays
- store.py fully updated: all 8 methods use importance column, no access_count references, JSON tags on write with json.loads fallback on read
- vmem-server.py tags_str changed from ",".join() to json.dumps(), search output uses "importance" key
- hermes-error-hook.py store_without_embedding() updated: importance column, no access_count, JSON tags
- Test infrastructure created: conftest.py with tmp_vmem_db/migrated_store fixtures, 12 tests covering migration and schema
- run_migrations() now called from _init_db() on startup (D-09, D-10)

## Task Commits

Tasks 1 and 2 were combined into a single commit per plan requirement (avoid column reference window):

1. **Task 1+2: Column cleanup migration and code updates** - applied (code files not in tracked git repo; see note below)

**Plan metadata:** `pending` (docs: complete plan)

**Note:** Code files (.claude/mcp-servers/vmem/*.py, .claude/hooks/hermes-error-hook.py, tests/*) are not tracked in the .planning git repo. The .planning repo only tracks planning artifacts (same pattern as plan 01-01). Code changes were applied to the working tree.

## Files Created/Modified

- `.claude/mcp-servers/vmem/migrations.py` - Migration 010: DROP COLUMN access_count, RENAME level->importance, convert tags to JSON
- `.claude/mcp-servers/vmem/store.py` - All methods updated: importance column, no access_count, JSON tags, run_migrations() call in _init_db()
- `.claude/mcp-servers/vmem-server.py` - tags_str uses json.dumps, search output uses "importance" key
- `.claude/hooks/hermes-error-hook.py` - store_without_embedding(): importance column, no access_count, JSON tags
- `tests/conftest.py` - Shared fixtures: tmp_vmem_db (copies real DB), migrated_store (MemoryVectorStore with migrations)
- `tests/test_migrations.py` - 4 tests: column rename, access_count drop, JSON tags, migration tracking
- `tests/test_new_tables.py` - 8 tests: user_profiles, profile_attributes, causal_links, closure_table, memory_links, topics, session_topics, decay_state

## Decisions Made

- Combined Task 1+2 into single implementation pass to prevent hooks from referencing non-existent columns during migration window
- Python API parameter names (level, tags as str) preserved for backward compatibility - store.store() handles conversion internally
- FTS5 memory_fts sync passes raw tag string since FTS5 manages its own storage independently of memory_vectors column names
- hermes-preference-hook.py and hermes-review-hook.py require NO changes - they call store.store(level=...) which internally writes to importance column

## Deviations from Plan

None - plan executed exactly as written.

## Issues Encountered

None.

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness

- memory_vectors schema is ready for Phase 5 confidence scoring (importance = user-annotated, confidence = system-assessed)
- JSON tags enable Phase 4 memory_links tag-based queries using SQLite JSON functions
- Test infrastructure (conftest.py fixtures) available for all subsequent migration tests
- Phase 2 (User Profile System) can now build on user_profiles and profile_attributes tables

---
*Phase: 01-data-layer-unification*
*Completed: 2026-06-17*

## Self-Check: PASSED

- [x] SUMMARY.md exists at `.planning/phases/01-data-layer-unification/01-02-SUMMARY.md`
- [x] Commit `6b1f409` exists in `.planning` git repo
- [x] All 8 created/modified files verified present on disk
- [x] 12 tests passing (4 migration + 8 schema)
- [x] No access_count references in SQL strings across all modified files
- [x] All SQL references use "importance" not "level" for the column name
- [x] vmem-server.py uses json.dumps for tags_str construction

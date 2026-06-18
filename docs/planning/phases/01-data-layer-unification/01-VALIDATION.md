---
phase: 1
slug: data-layer-unification
status: draft
nyquist_compliant: false
wave_0_complete: false
created: 2026-06-17
---

# Phase 1 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest 8.x |
| **Config file** | none — Wave 0 installs |
| **Quick run command** | `python -m pytest tests/test_migrations.py -v` |
| **Full suite command** | `python -m pytest tests/ -v` |
| **Estimated runtime** | ~10 seconds |

---

## Sampling Rate

- **After every task commit:** Run `python -m pytest tests/test_migrations.py -v`
- **After every plan wave:** Run `python -m pytest tests/ -v`
- **Before `/gsd:verify-work`:** Full suite must be green
- **Max feedback latency:** 10 seconds

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 01-01-01 | 01 | 1 | DATA-01 | — | N/A | unit | `python -m pytest tests/test_migrations.py::test_schema_migrations_table -v` | ❌ W0 | ⬜ pending |
| 01-01-02 | 01 | 1 | DATA-02~09 | — | N/A | unit | `python -m pytest tests/test_migrations.py::test_new_tables_created -v` | ❌ W0 | ⬜ pending |
| 01-01-03 | 01 | 1 | DATA-10 | — | N/A | unit | `python -m pytest tests/test_migrations.py::test_existing_data_preserved -v` | ❌ W0 | ⬜ pending |
| 01-02-01 | 02 | 2 | DATA-01 | — | N/A | unit | `python -m pytest tests/test_migrations.py::test_column_rename_level_to_importance -v` | ❌ W0 | ⬜ pending |
| 01-02-02 | 02 | 2 | DATA-01 | — | N/A | unit | `python -m pytest tests/test_migrations.py::test_access_count_dropped -v` | ❌ W0 | ⬜ pending |
| 01-02-03 | 02 | 2 | DATA-01 | — | N/A | unit | `python -m pytest tests/test_migrations.py::test_tags_json_array -v` | ❌ W0 | ⬜ pending |
| 01-03-01 | 03 | 3 | DATA-01 | — | N/A | integration | `python -m pytest tests/test_migrations.py::test_vmem_search_after_migration -v` | ❌ W0 | ⬜ pending |
| 01-03-02 | 03 | 3 | DATA-01 | — | N/A | integration | `python -m pytest tests/test_migrations.py::test_vmem_store_after_migration -v` | ❌ W0 | ⬜ pending |
| 01-03-03 | 03 | 3 | DATA-01 | — | N/A | integration | `python -m pytest tests/test_backward_compat.py -v` | ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `tests/test_migrations.py` — stubs for DATA-01 ~ DATA-10
- [ ] `tests/conftest.py` — shared fixtures (temp vmem.db copy, sample data)
- [ ] `pip install pytest` — if not already installed

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| MCP server starts without errors after migration | DATA-01 | Requires MCP server stdio handshake | Start vmem-server.py, verify no errors in stderr |
| evolution_memory.db deleted | DATA-01 | File system state check | `ls .claude/memory/evolution_memory.db` should return "not found" |

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 10s
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending

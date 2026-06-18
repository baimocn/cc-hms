# Plan 02 Summary — MCP Tools + Error Hook Rewrite

**Phase:** 03-causal-chain-memory | **Wave:** 2 | **Status:** ✅ Complete

## What Was Built

Added causal chain MCP tools and rewrote error hook to create structured causal chains.

### Files Modified
- `.claude/mcp-servers/vmem-server.py` — Added `vmem_causal_chain`, `vmem_causal_add`, `vmem_causal_get`
- `.claude/hooks/hermes-error-hook.py` — Rewritten to create causal chains (problem→cause→resolution)
- `tests/test_causal_hook.py` — 9 tests for pattern matching and causal fields

### Key Changes

**MCP Tools:**
- `vmem_causal_chain(key, max_depth)` — Query causal chain ancestors
- `vmem_causal_add(from, to, relation, strength)` — Create causal link
- `vmem_causal_get(key)` — Get direct causal links

**Error Hook Rewrite:**
- Each PATTERNS entry now has `cause` and `resolution` fields
- On error match, creates 3 memory entries: problem, cause, resolution
- Links: problem ←caused_by← cause ←resolved← resolution
- Fallback: if causal chain creation fails, stores flat lesson (backward compat)

### Test Results
```
tests/test_causal_hook.py — 9/9 passed
Full suite — 64/64 passed
```

### Requirements Covered
- CAUS-02: hermes-error-hook creates causal chains ✅
- CAUS-05: MCP tool vem_causal_chain returns chains ✅

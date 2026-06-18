# Plan 01 Summary — FSRS Memory Decay

**Phase:** 06-fsrs-memory-decay | **Wave:** 1 | **Status:** ✅ Complete

## What Was Built

Implemented FSRS-4.5 adaptive memory decay, replacing the fixed 7-day half-life.

### Files Modified
- `.claude/mcp-servers/vmem/store.py` — Added `_base_stability`, `decay_init`, `decay_recall`, `decay_retrievability`; modified `store()` and `search_fusion()`
- `tests/test_decay.py` — 14 unit tests (all passing)

### FSRS Formula
```
R(t) = (1 + t / (9 × S))^(-1)
```
Where R = retrievability, t = days since last review, S = stability (in days)

### Type-Based Base Stability
| Memory Type | Base Stability |
|------------|---------------|
| error / lesson | 90 days |
| preference / profile | 180 days |
| session | 7 days |
| default | 30 days |

### Key Design Decisions
1. **decay_init** called automatically from `store()` — every new memory gets a decay_state entry
2. **decay_recall** increases stability by 10% per successful recall (compounds)
3. **decay_recall** auto-initializes if no decay_state exists
4. **Retrievability** replaces fixed half-life in `search_fusion()`
5. **Decay only affects ranking** — never deletes data (retrievability floor = 0.01)

### Test Results
```
tests/test_decay.py — 14/14 passed
Full suite — 100/100 passed
```

### Requirements Covered
- DECA-01: FSRS-4.5 replaces fixed 7-day half-life ✅
- DECA-02: Type-based base stability ✅
- DECA-03: Recall reinforcement (stability += 10%) ✅
- DECA-04: Decay only affects ranking ✅
- DECA-05: decay_state tracks all changes ✅

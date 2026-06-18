# Plan 02 Summary — MCP Tools + Preference Hook + SessionStart Hook

**Phase:** 02-user-profile-system | **Wave:** 2 | **Status:** ✅ Complete

## What Was Built

Wired profile methods into MCP server, rewrote preference hook to store structured profile attributes, and created SessionStart hook for profile summary injection.

### Files Modified
- `.claude/mcp-servers/vmem-server.py` — Added `vmem_profile_get` and `vmem_profile_set` MCP tools
- `.claude/hooks/hermes-preference-hook.py` — Rewritten to use `store.profile_set()` instead of `store.store(key="pref:...")`
- `.claude/hooks/hermes-profile-session-hook.py` — New file; SessionStart hook that injects profile summary
- `.claude/settings.json` — Registered `hermes-profile-session-hook.py` in `hooks.SessionStart` array
- `tests/test_profile_hook.py` — 11 tests (8 extraction + 3 session hook), all passing

### Key Changes

**MCP Tools:**
- `vmem_profile_get(key, category)` — Query profile attributes from Claude Code
- `vmem_profile_set(key, value, category, confidence)` — Set profile attributes from Claude Code

**Preference Hook Rewrite:**
- Now writes to `profile_attributes` table via `profile_set()`, NOT to `memory_vectors` via `store()`
- Added `_CATEGORY_MAP` mapping regex tags → (profile_category, attr_key)
- Added `_CATEGORY_CONFIDENCE` with initial confidence per tag
- Reordered patterns: tool/avoid/language checked before explicit to avoid false matches (e.g., "用中文回复" matches language, not explicit)
- Value merging: if same attr_key exists with different value, appends with "; " separator

**SessionStart Hook:**
- Reads stdin JSON, calls `store.profile_summary()`, outputs `hookSpecificOutput.additionalContext` JSON
- Registered in settings.json with `async: true`, `timeout: 5`

### Pattern Reorder Rationale
The broad `explicit` pattern (`用 + <word>`) overlapped with more specific patterns:
- "用python代替bash" → tool, not explicit
- "用中文回复" → language, not explicit
- "不要用bash" → avoid, not explicit (via "用bash")

Solution: put specific patterns (tool → avoid → language) before broad `explicit`.

### Test Results
```
tests/test_profile_hook.py — 11/11 passed
Full suite — 44/44 passed
```

### Requirements Covered
- PROF-01: vmem_profile_set stores to profile_attributes ✅
- PROF-04: preference hook maps regex tags to profile dimensions ✅
- PROF-05: SessionStart hook injects profile summary ✅
- PROF-06: SessionStart hook registered in settings.json ✅

### Checkpoint: Human Verification Required
Restart Claude Code and verify:
1. "## User Profile" appears in session context (may say "(no profile data)" initially)
2. Send a message with preference signal (e.g., "用中文回复我，直接做")
3. Next session should show the captured profile attributes

# Phase 2: User Profile System - Research

**Researched:** 2026-06-18
**Domain:** User profile data modeling, hook-based preference extraction, MCP tool design
**Confidence:** HIGH

## Summary

Phase 1 already created the `user_profiles` and `profile_attributes` tables (migrations 002 and 003) with all columns, indexes, and FTS5 trigram index. The schema is production-ready. Phase 2's work is entirely application-layer: rewrite the preference hook to write structured profile attributes instead of scattered memory entries, add two MCP tools for profile access, and create a SessionStart hook to inject profile summaries.

The current `hermes-preference-hook.py` detects preference signals via 6 regex pattern categories (explicit, avoid, tool, style, language, efficiency) and stores each detection as a separate memory entry (`pref:{type}:{hash}`). This needs to be replaced with an aggregation strategy: each detection should update a profile attribute with accumulated confidence, last-seen timestamp, and source attribution. The 6 profile dimensions (identity/skills/preferences/tools/efficiency/projects) map roughly but not 1:1 to the 6 existing regex categories.

**Primary recommendation:** Add profile methods to `MemoryVectorStore` (same DB, same connection), rewrite `hermes-preference-hook.py` to write to `profile_attributes`, and create a separate `hermes-profile-session-hook.py` for SessionStart context injection.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Preference extraction (regex) | Python Hook (UserPromptSubmit) | -- | Hooks run on user input, no other tier has access |
| Profile storage (CRUD) | SQLite via store.py | -- | Same DB as memory_vectors, reuse connection |
| Profile query (MCP tools) | MCP Server (vmem-server.py) | -- | Claude Code calls MCP tools for profile data |
| Profile summary injection | Python Hook (SessionStart) | -- | Only hooks can inject into session context |
| Confidence scoring | store.py | -- | Profile attributes already have confidence column |

## Standard Stack

### Core
| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| Python stdlib (sqlite3, json, re, signal, threading) | 3.14 | Hook runtime + DB access | Already used by all existing hooks |
| mcp (FastMCP) | 1.27.1 | MCP tool definitions | Already used by vmem-server.py |

**No new packages required.** This phase uses only what is already installed.

### Alternatives Considered
| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| Add methods to MemoryVectorStore | Separate ProfileStore class | Extra connection management, same DB anyway |
| Separate hermes-profile-session-hook.py | Extend hermes-review-hook.py | Review hook runs at SessionEnd, profile needs SessionStart -- different timing |
| SQLite UPSERT with attr_key uniqueness | INSERT OR REPLACE on (profile_id, attr_key) | UPSERT is cleaner for confidence merge logic |

## Package Legitimacy Audit

No new packages are installed in this phase. All dependencies are Python stdlib or already installed (mcp, numpy, sentence-transformers).

| Package | Registry | Age | Downloads | Source Repo | slopcheck | Disposition |
|---------|----------|-----|-----------|-------------|-----------|-------------|
| *(none)* | -- | -- | -- | -- | -- | No new packages |

## Architecture Patterns

### System Architecture Diagram

```
User types prompt
        |
        v
[UserPromptSubmit Hook: hermes-preference-hook.py]
        |
        |-- regex extraction (6 pattern categories)
        |-- map to profile dimension (identity/skills/preferences/tools/efficiency/projects)
        |-- upsert into profile_attributes (merge confidence, update value)
        v
[SQLite vmem.db: profile_attributes table]
        |                                              ^
        |                                              |
[SessionStart Hook: hermes-profile-session-hook.py]    |
        |                                              |
        |-- query profile_attributes grouped by category
        |-- format summary text
        |-- output to stdout (Claude reads as context)
        v
[Claude session context: user profile summary injected]
        |
        v
[Claude calls MCP tools as needed]
        |
        |-- vmem_profile_get(key) -> query profile_attributes
        |-- vmem_profile_set(key, value, category) -> upsert profile_attributes
```

### Recommended Project Structure
```
.claude/
├── mcp-servers/
│   ├── vmem/
│   │   ├── store.py              # ADD: profile_get(), profile_set(), profile_summary()
│   │   ├── migrations.py         # NO CHANGE (tables already exist)
│   │   └── ...
│   └── vmem-server.py            # ADD: vmem_profile_get(), vmem_profile_set() MCP tools
├── hooks/
│   ├── hermes-preference-hook.py # REWRITE: write to profile_attributes
│   ├── hermes-profile-session-hook.py  # NEW: SessionStart profile summary injection
│   └── ...
└── settings.json                 # ADD: SessionStart hook entry for hermes-profile-session-hook.py
tests/
├── test_profile_store.py         # NEW: profile CRUD tests
├── test_profile_hook.py          # NEW: preference extraction + mapping tests
└── ...
```

### Pattern 1: Profile Attribute Upsert with Confidence Merge

The `profile_attributes` table has no UNIQUE constraint on (profile_id, attr_key). To implement upsert semantics, add a unique index via migration 011, then use INSERT ... ON CONFLICT DO UPDATE.

```python
# In store.py — new methods

def profile_set(self, attr_key: str, attr_value: str, category: str,
                confidence: float = 0.5, source: str = "auto") -> bool:
    """Upsert a profile attribute. Merges confidence if existing."""
    conn = self._get_conn()
    now = int(time.time())

    # Ensure default profile exists
    profile_id = self._ensure_default_profile()

    # Check existing
    existing = conn.execute(
        "SELECT confidence FROM profile_attributes WHERE profile_id = ? AND attr_key = ?",
        (profile_id, attr_key)
    ).fetchone()

    if existing:
        # Merge: take higher confidence, update value and timestamp
        new_conf = max(existing[0], confidence)
        conn.execute(
            "UPDATE profile_attributes SET attr_value=?, confidence=?, source=?, updated_at=? "
            "WHERE profile_id=? AND attr_key=?",
            (attr_value, new_conf, source, now, profile_id, attr_key)
        )
    else:
        conn.execute(
            "INSERT INTO profile_attributes (profile_id, attr_key, attr_value, category, confidence, source, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (profile_id, attr_key, attr_value, category, confidence, source, now)
        )

    # Sync FTS5
    conn.execute("DELETE FROM profile_attr_fts WHERE rowid IN "
                 "(SELECT id FROM profile_attributes WHERE profile_id=? AND attr_key=?)",
                 (profile_id, attr_key))
    rowid = conn.execute(
        "SELECT id FROM profile_attributes WHERE profile_id=? AND attr_key=?",
        (profile_id, attr_key)
    ).fetchone()
    if rowid:
        conn.execute(
            "INSERT INTO profile_attr_fts(rowid, attr_key, attr_value) VALUES (?,?,?)",
            (rowid[0], attr_key, attr_value)
        )

    conn.commit()
    return True

def profile_get(self, attr_key: str = None, category: str = None) -> list:
    """Query profile attributes. If attr_key given, returns single item. If category, returns all in category."""
    conn = self._get_conn()
    profile_id = self._ensure_default_profile()

    if attr_key:
        row = conn.execute(
            "SELECT attr_key, attr_value, category, confidence, source, updated_at "
            "FROM profile_attributes WHERE profile_id=? AND attr_key=?",
            (profile_id, attr_key)
        ).fetchone()
        if row:
            return [{"attr_key": row[0], "attr_value": row[1], "category": row[2],
                     "confidence": row[3], "source": row[4], "updated_at": row[5]}]
        return []

    if category:
        rows = conn.execute(
            "SELECT attr_key, attr_value, category, confidence, source, updated_at "
            "FROM profile_attributes WHERE profile_id=? AND category=? ORDER BY confidence DESC",
            (profile_id, category)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT attr_key, attr_value, category, confidence, source, updated_at "
            "FROM profile_attributes WHERE profile_id=? ORDER BY category, confidence DESC",
            (profile_id,)
        ).fetchall()

    return [{"attr_key": r[0], "attr_value": r[1], "category": r[2],
             "confidence": r[3], "source": r[4], "updated_at": r[5]} for r in rows]

def profile_summary(self) -> str:
    """Generate a human-readable profile summary grouped by category."""
    attrs = self.profile_get()
    if not attrs:
        return "(no profile data)"

    by_cat = {}
    for a in attrs:
        by_cat.setdefault(a["category"], []).append(a)

    lines = []
    for cat in ["identity", "skills", "preferences", "tools", "efficiency", "projects"]:
        items = by_cat.get(cat, [])
        if items:
            lines.append(f"### {cat}")
            for item in items:
                conf = f" ({item['confidence']:.0%})" if item["confidence"] < 0.8 else ""
                lines.append(f"- {item['attr_key']}: {item['attr_value']}{conf}")
            lines.append("")

    return "\n".join(lines) if lines else "(no profile data)"

def _ensure_default_profile(self) -> int:
    """Get or create the default user profile (single-user system)."""
    conn = self._get_conn()
    row = conn.execute("SELECT id FROM user_profiles WHERE parent_id IS NULL LIMIT 1").fetchone()
    if row:
        return row[0]
    now = int(time.time())
    conn.execute(
        "INSERT INTO user_profiles (parent_id, name, level, created_at) VALUES (NULL, 'default', 'root', ?)",
        (now,)
    )
    conn.commit()
    return conn.execute("SELECT id FROM user_profiles WHERE parent_id IS NULL LIMIT 1").fetchone()[0]
```

### Pattern 2: Preference-to-Profile Dimension Mapping

The current hook has 6 regex categories. Map them to the 6 profile dimensions:

```python
# Mapping: regex_tag -> (profile_category, attr_key_template, confidence)
_CATEGORY_MAP = {
    "explicit":   ("preferences", "user_statement"),   # generic preference
    "avoid":      ("preferences", "avoidance"),
    "tool":       ("tools",       "tool_preference"),
    "style":      ("preferences", "style"),
    "language":   ("identity",    "language"),
    "efficiency": ("efficiency",  "work_style"),
}
```

### Pattern 3: SessionStart Hook Output Format

```python
# hermes-profile-session-hook.py
def main():
    raw = sys.stdin.read()
    data = json.loads(raw)
    # SessionStart provides: { "session_id": "..." }

    store = MemoryVectorStore(DB_PATH)
    summary = store.profile_summary()

    output = {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": f"## User Profile\n\n{summary}"
        }
    }
    print(json.dumps(output))
```

**Note:** This pattern is based on Claude Code's hook output specification. The hook outputs JSON to stdout; Claude Code reads the `additionalContext` field. [ASSUMED: exact JSON output format for SessionStart context injection -- needs verification against Claude Code docs]

### Anti-Patterns to Avoid

- **Storing profile as memory entries:** The whole point of PROF-01 is to stop writing profile data to memory_vectors. Profile attributes are structured, queryable, and have merge semantics -- memory entries do not.
- **One memory per detection:** Current hook creates `pref:tool:{hash}` for each match. Profile should aggregate: `tools.preferred_cli = "python, bash"` updated in place.
- **Embedding profile attributes:** Profile attributes are key-value pairs, not free text. Do not generate embeddings for them. FTS5 trigram search is sufficient for profile queries.
- **Creating a separate ProfileStore class:** Same DB, same connection pool. Add methods to MemoryVectorStore to avoid connection management overhead.
- **Hard-coding profile_id:** Single-user system, but use `_ensure_default_profile()` to lazily create, not hard-code id=1.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Profile attribute search | Custom LIKE queries | Existing FTS5 profile_attr_fts (trigram) | Already created in migration 003, trigram handles Chinese |
| Upsert semantics | Manual SELECT then INSERT/UPDATE | SQLite INSERT ON CONFLICT + unique index | Atomic, no race conditions |
| Confidence merge | Custom arithmetic | max(existing, new) for now; Phase 5 adds Bayesian | Phase 5 will replace this with CONF-02 logic |
| Profile summary formatting | Complex template engine | Simple grouped dict + string join | Readable, minimal, matches CLAUDE.md style |

**Key insight:** Phase 1 already did the hard work (schema design, migration framework, FTS5 setup). Phase 2 is pure application logic on top of existing infrastructure.

## Common Pitfalls

### Pitfall 1: FTS5 Content Table Sync
**What goes wrong:** profile_attr_fts is a content-sync FTS5 table (content='profile_attributes'). INSERT/UPDATE/DELETE on profile_attributes does NOT auto-sync to the FTS table. Manual triggers or explicit sync required.
**Why it happens:** FTS5 content tables require explicit sync -- unlike regular FTS5 tables, they don't auto-update.
**How to avoid:** Always execute corresponding INSERT/DELETE on profile_attr_fts after modifying profile_attributes. OR: use FTS5 triggers (CREATE TRIGGER ... AFTER INSERT/UPDATE/DELETE ON profile_attributes).
**Warning signs:** Profile search returns stale results after updates.

### Pitfall 2: Hook Timeout on First Run (Cold Embedding Engine)
**What goes wrong:** First call to MemoryVectorStore loads sentence-transformers model (~200ms). If the 5-second timeout is tight, this eats into budget.
**Why it happens:** The EmbeddingEngine is lazy-loaded. Profile operations don't need embeddings, but MemoryVectorStore.__init__ imports migrations.py which does NOT load the model.
**How to avoid:** Profile methods (profile_set, profile_get) do NOT call self._engine. The embedding engine is only used when encoding text for memory_vectors. The store initializes without loading the model.
**Warning signs:** Hook timeout errors on first preference detection after system restart.

### Pitfall 3: Confidence Accumulation Without Decay
**What goes wrong:** Confidence always takes max(old, new), so it only ever increases. Over time, all attributes reach 1.0.
**Why it happens:** Simple max merge is the Phase 2 approach. Phase 5 (Confidence Scoring) will add Bayesian updates.
**How to avoid:** Document this as a known limitation. Phase 5's CONF-02 will replace max-merge with `evidence +0.15, contradiction -0.20, access +0.05`. For Phase 2, max-merge is acceptable because auto-detected preferences have low initial confidence (0.3-0.4) and only increase when the user repeats/affirms.
**Warning signs:** All profile attributes at confidence 1.0 after extended use.

### Pitfall 4: Profile Category Mismatch
**What goes wrong:** The 6 regex pattern tags (explicit/avoid/tool/style/language/efficiency) don't map 1:1 to the 6 profile dimensions (identity/skills/preferences/tools/efficiency/projects). Wrong mapping causes messy categorization.
**Why it happens:** The regex categories are extraction-time labels; profile dimensions are semantic domains.
**How to avoid:** Use the mapping table in Pattern 2. Some regex tags map to "preferences" (explicit, avoid, style), one maps to "tools", one to "identity", one to "efficiency". The "skills" and "projects" dimensions have no automatic extraction -- they're populated by MCP tools or future hooks.
**Warning signs:** Profile has all attributes in "preferences" category, nothing in "skills" or "projects".

### Pitfall 5: SessionStart Hook JSON Format
**What goes wrong:** SessionStart hook outputs raw text instead of structured JSON. Claude Code ignores the context injection.
**Why it happens:** Unclear whether Claude Code's SessionStart expects plain stdout text or JSON with specific fields.
**How to avoid:** Verify the exact output format before implementation. Two options: (a) JSON with `hookSpecificOutput.additionalContext` field, or (b) plain text that Claude Code appends to system prompt. Test with a minimal hook first.
**Warning signs:** Profile summary never appears in session context.

## Code Examples

### Example 1: Rewritten Preference Hook (core logic)

```python
# hermes-preference-hook.py — rewritten for profile system
import sys, json, re, signal, time

_CATEGORY_MAP = {
    "explicit":   ("preferences", "user_statement",   0.4),
    "avoid":      ("preferences", "avoidance",        0.4),
    "tool":       ("tools",       "tool_preference",   0.3),
    "style":      ("preferences", "style",             0.3),
    "language":   ("identity",    "language",           0.5),
    "efficiency": ("efficiency",  "work_style",         0.4),
}

# Existing regex patterns (unchanged from current hook)
_PATTERNS = [
    ("explicit", re.compile(r"(?:我(?:喜欢|想要|偏好|希望|习惯|觉得应该)|...)", re.IGNORECASE)),
    ("avoid",    re.compile(r"(?:不要|不喜欢|别用|别再|...)", re.IGNORECASE)),
    ("tool",     re.compile(r"(?:用\s*(?:python|bash|git|node|...)", re.IGNORECASE)),
    ("style",    re.compile(r"(?:极简|暗色|深色|...)", re.IGNORECASE)),
    ("language", re.compile(r"(?:用中文|中文回复|...)", re.IGNORECASE)),
    ("efficiency", re.compile(r"(?:快点|不要废话|直接(?:做|给)|...)", re.IGNORECASE)),
]

def main():
    if hasattr(signal, "SIGALRM"):
        signal.signal(signal.SIGALRM, lambda s, f: (_ for _ in ()).throw(TimeoutError()))
        signal.alarm(5)
    try:
        data = json.loads(sys.stdin.read())
        prompt = data.get("prompt", "")
        if not prompt or len(prompt) > 2000:
            return

        sys.path.insert(0, "C:/Users/35955/.claude/mcp-servers")
        from vmem.store import MemoryVectorStore
        store = MemoryVectorStore("C:/Users/35955/.claude/memory/vmem.db")

        for tag, pattern in _PATTERNS:
            for match in pattern.finditer(prompt):
                text = match.group(0).strip()
                if not text:
                    continue
                cat, attr_key, conf = _CATEGORY_MAP[tag]
                # Accumulate: append new value to existing
                existing = store.profile_get(attr_key=attr_key)
                if existing:
                    old_val = existing[0]["attr_value"]
                    if text not in old_val:
                        new_val = f"{old_val}; {text}"
                    else:
                        new_val = old_val  # duplicate, skip update
                    store.profile_set(attr_key, new_val, cat, confidence=conf, source="auto-preference")
                else:
                    store.profile_set(attr_key, text, cat, confidence=conf, source="auto-preference")
    except Exception:
        pass
    finally:
        if hasattr(signal, "SIGALRM"):
            signal.alarm(0)
```

### Example 2: Profile MCP Tools

```python
# vmem-server.py — new tools

@mcp.tool()
def vmem_profile_get(key: str = "", category: str = "") -> str:
    """查询用户画像属性。

    Args:
        key: 属性键名（精确查询）
        category: 画像维度类别（返回该类别所有属性）
    """
    store = get_store()
    results = store.profile_get(attr_key=key if key else None, category=category if category else None)
    return json.dumps(results, ensure_ascii=False, indent=2)

@mcp.tool()
def vmem_profile_set(key: str, value: str, category: str = "preferences", confidence: float = 0.5) -> str:
    """设置用户画像属性。

    Args:
        key: 属性键名
        value: 属性值
        category: 画像维度 (identity/skills/preferences/tools/efficiency/projects)
        confidence: 置信度 (0.0-1.0)
    """
    store = get_store()
    ok = store.profile_set(attr_key=key, attr_value=value, category=category,
                           confidence=confidence, source="user-explicit")
    return json.dumps({"ok": ok, "key": key, "category": category})
```

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| Preferences stored as memory_vectors entries | Profile attributes in dedicated table | Phase 2 (this phase) | Structured, queryable, mergeable |
| No profile summary at session start | SessionStart hook injects summary | Phase 2 (this phase) | Claude "knows" user from first message |
| Regex categories as storage key prefix | Regex mapped to profile dimensions | Phase 2 (this phase) | Semantic categorization instead of extraction labels |

**Deprecated/outdated:**
- `pref:{type}:{hash}` keys in memory_vectors: Will no longer be written after Phase 2. Existing entries remain for backward compatibility but new preferences go to profile_attributes.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | SessionStart hook outputs JSON with `hookSpecificOutput.additionalContext` for context injection | Pattern 3 | Hook may need plain text output instead; requires testing |
| A2 | Profile attribute value accumulation (append with "; " separator) is the desired merge strategy | Code Example 1 | May need smarter deduplication or LLM-based merging |
| A3 | Default profile confidence for auto-detected preferences: explicit=0.4, tool/style/efficiency=0.3, language=0.5 | Pattern 2 | These are heuristic starting points; Phase 5 Bayesian updates will refine them |
| A4 | Single root profile (parent_id IS NULL) is sufficient for single-user system | Pattern 1 | If multi-profile support needed later, user_profiles hierarchy enables it |
| A5 | profile_attr_fts content table requires manual sync (no auto-triggers) | Pitfall 1 | If triggers are already set up in migration, manual sync is redundant but harmless |
| A6 | Profile methods on MemoryVectorStore do NOT trigger EmbeddingEngine lazy load | Pitfall 2 | If __init__ loads the engine regardless, profile operations will be slower |

## Open Questions

1. **SessionStart hook output format**
   - What we know: Claude Code hooks can output JSON or plain text to stdout
   - What's unclear: Exact JSON schema for SessionStart context injection (hookSpecificOutput vs other format)
   - Recommendation: Implement both formats, test with a trivial hook first, then use the one that works

2. **Profile value accumulation strategy**
   - What we know: Current hook stores each detection as separate entry; new approach should merge
   - What's unclear: Whether "; "-delimited accumulation is sufficient or needs smarter merging
   - Recommendation: Start with simple append + dedup. If values get too long (>200 chars), truncate oldest entries. Phase 8 (INTR-03) will periodically re-synthesize profile from episodic memories.

3. **Migration for unique index on (profile_id, attr_key)**
   - What we know: Current schema has no UNIQUE constraint; needed for clean UPSERT
   - What's unclear: Whether to add via migration 011 or handle in Python with SELECT-then-INSERT/UPDATE
   - Recommendation: Use Python SELECT-then-INSERT/UPDATE for Phase 2 (no migration needed). Add UNIQUE index in a future cleanup migration if needed.

4. **Existing pref: entries in memory_vectors**
   - What we know: Current hook has written ~N pref: entries to memory_vectors
   - What's unclear: Whether to migrate them to profile_attributes or leave as-is
   - Recommendation: Leave existing entries. They remain searchable via vmem_search. New preferences go to profile_attributes only. Phase 8 (INTR-03) can extract and reconcile.

## Environment Availability

> No external dependencies beyond what Phase 1 already verified.

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Python | All hooks + store | Yes | 3.14.5 | -- |
| SQLite | vmem.db | Yes | 3.50.6 | -- |
| pytest | Tests | Yes | 9.0.3 | -- |
| mcp (FastMCP) | MCP tools | Yes | 1.27.1 | -- |
| numpy | store.py (existing) | Yes | -- | -- |

**Missing dependencies with no fallback:** None

**Missing dependencies with fallback:** None

## Validation Architecture

### Test Framework
| Property | Value |
|----------|-------|
| Framework | pytest 9.0.3 |
| Config file | none (pytest auto-discovers tests/*.py) |
| Quick run command | `python -m pytest tests/test_profile_store.py tests/test_profile_hook.py -x` |
| Full suite command | `python -m pytest tests/ -x` |

### Phase Requirements -> Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| PROF-01 | hermes-preference-hook writes to profile_attributes | unit | `pytest tests/test_profile_hook.py::test_preference_writes_to_profile -x` | No -- Wave 0 |
| PROF-02 | 6 profile dimensions supported | unit | `pytest tests/test_profile_store.py::test_profile_dimensions -x` | No -- Wave 0 |
| PROF-03 | Attributes have confidence and source | unit | `pytest tests/test_profile_store.py::test_confidence_and_source -x` | No -- Wave 0 |
| PROF-04 | vmem_profile_get(key) returns profile | integration | `pytest tests/test_profile_store.py::test_profile_get -x` | No -- Wave 0 |
| PROF-05 | vmem_profile_set(key, value, category) updates profile | integration | `pytest tests/test_profile_store.py::test_profile_set -x` | No -- Wave 0 |
| PROF-06 | SessionStart hook outputs profile summary | smoke | `pytest tests/test_profile_hook.py::test_session_hook_output -x` | No -- Wave 0 |

### Sampling Rate
- **Per task commit:** `python -m pytest tests/test_profile_store.py tests/test_profile_hook.py -x`
- **Per wave merge:** `python -m pytest tests/ -x`
- **Phase gate:** Full suite green before `/gsd:verify-work`

### Wave 0 Gaps
- [ ] `tests/test_profile_store.py` -- covers PROF-02, PROF-03, PROF-04, PROF-05
- [ ] `tests/test_profile_hook.py` -- covers PROF-01, PROF-06
- [ ] Add unique index on profile_attributes(profile_id, attr_key) or document SELECT-then-INSERT pattern

## Sources

### Primary (HIGH confidence)
- `.claude/mcp-servers/vmem/store.py` -- Current MemoryVectorStore implementation, all methods reviewed
- `.claude/mcp-servers/vmem/migrations.py` -- user_profiles (002) and profile_attributes (003) table schemas confirmed
- `.claude/hooks/hermes-preference-hook.py` -- Current preference extraction logic, 6 regex patterns, storage pattern
- `.claude/hooks/hermes-review-hook.py` -- Reference for hook patterns (timeout, stdin JSON, vmem store access)
- `.claude/hooks/hermes-error-hook.py` -- Reference for hook patterns (direct SQLite fallback, Windows threading timeout)
- `.claude/settings.json` -- Hook wiring: UserPromptSubmit for preference, SessionStart already has entries
- `.planning/REQUIREMENTS.md` -- PROF-01 through PROF-06 definitions
- `.planning/phases/01-data-layer-unification/01-CONTEXT.md` -- Phase 1 decisions (D-01 through D-15)

### Secondary (MEDIUM confidence)
- Phase 1 summaries (01-SUMMARY.md, 01-02-SUMMARY.md, 01-03-SUMMARY.md) -- Confirm 21 tests passing, migration framework working

### Tertiary (LOW confidence)
- SessionStart hook JSON output format (A1) -- Not verified against Claude Code docs; based on hook documentation patterns

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH -- No new packages, all existing and verified in Phase 1
- Architecture: HIGH -- Tables already exist, patterns follow Phase 1 conventions
- Pitfalls: MEDIUM -- FTS5 sync and SessionStart format need validation during implementation

**Research date:** 2026-06-18
**Valid until:** 2026-07-18 (stable -- depends on Phase 1 schema which is locked)

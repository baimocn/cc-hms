---
phase: 2
slug: user-profile-system
status: draft
nyquist_compliant: false
wave_0_complete: false
created: 2026-06-17
---

# Phase 2 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest 9.x |
| **Config file** | tests/conftest.py (from Phase 1) |
| **Quick run command** | `python -m pytest tests/test_profile.py -v` |
| **Full suite command** | `python -m pytest tests/ -v` |
| **Estimated runtime** | ~10 seconds |

---

## Sampling Rate

- **After every task commit:** Run `python -m pytest tests/test_profile.py -v`
- **After every plan wave:** Run `python -m pytest tests/ -v`
- **Before `/gsd:verify-work`:** Full suite must be green
- **Max feedback latency:** 10 seconds

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 02-01-01 | 01 | 1 | PROF-01, PROF-03 | — | N/A | unit | `python -m pytest tests/test_profile.py::test_profile_write -v` | ❌ W0 | ⬜ pending |
| 02-01-02 | 01 | 1 | PROF-02 | — | N/A | unit | `python -m pytest tests/test_profile.py::test_profile_dimensions -v` | ❌ W0 | ⬜ pending |
| 02-02-01 | 02 | 2 | PROF-04, PROF-05 | — | N/A | unit | `python -m pytest tests/test_profile.py::test_profile_mcp_tools -v` | ❌ W0 | ⬜ pending |
| 02-02-02 | 02 | 2 | PROF-06 | — | N/A | integration | `python -m pytest tests/test_profile.py::test_session_start_injection -v` | ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `tests/test_profile.py` — stubs for PROF-01 ~ PROF-06
- [ ] `tests/conftest.py` — extend existing fixtures with profile store helper

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| SessionStart hook injects profile into Claude context | PROF-06 | Requires MCP stdio handshake | Restart Claude Code, verify profile appears in session context |

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 10s
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending

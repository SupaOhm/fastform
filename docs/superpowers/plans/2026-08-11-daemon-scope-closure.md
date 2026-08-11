# Daemon Scope Closure Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Record in tracked documentation that the Phase 7 daemon and experiment E6 are closed out of scope, that E9 remains open, and that cookie auto-refresh is a measured no-go — so no reader mistakes any of them for pending work.

**Architecture:** Four Markdown edits across two surfaces. The user-facing surface (`README.md`) gets the decision plus the reopen trigger; the contributor-facing surface (`CLAUDE.md` and the 2026-08-05 design spec) gets the same decision aimed at whoever edits the code next. No code changes.

**Tech Stack:** Markdown only. No Python touched, no tests changed.

**Source spec:** `docs/superpowers/specs/2026-08-11-daemon-scope-closure-design.md` (committed as `ced7665`)

## Global Constraints

- **Documentation only.** Nothing under `fastform/` or `tools/` may change. `git diff` must show only `.md` files.
- **The test suite must remain at 255 passing**, untouched.
- **The 2026-08-05 design document's body is not edited** — only its `**Status:**` line and a new banner directly beneath it. The Phase 7 sections, the state machine, and the build-order table stay exactly as written; they are a dated design record.
- **Every new claim must be verifiable against the repo.** No statement about what exists or was measured goes in without checking.
- **Match each file's existing style** — prose wrapped at roughly 79 columns, same heading depth and tone as its neighbours.
- **Repo root:** `/Users/supa/projects/active/fastform`. Branch off `main`; do not commit directly to `main`.

## File Structure

- **Modify** `README.md` — two independent edits: the Status section's closing paragraph (lines 263–265, currently the final lines of the file) and the auth-refresh sentence (lines 99–101).
- **Modify** `CLAUDE.md` — one edit to the "Built and tested / Unbuilt" sentence (lines 71–73).
- **Modify** `docs/superpowers/specs/2026-08-05-fastform-design.md` — replace the `**Status:**` line (line 4) and insert a dated banner beneath it.

---

### Task 1: Close the daemon out in `README.md`

**Files:**
- Modify: `README.md:263-265` (Status section) and `README.md:99-101` (auth refresh note)

**Interfaces:**
- Consumes: the decision recorded in `docs/superpowers/specs/2026-08-11-daemon-scope-closure-design.md`.
- Produces: the user-facing statement of scope that Task 2's `CLAUDE.md` edit points readers at.

- [ ] **Step 1: Confirm the starting state**

Run: `sed -n '263,265p' README.md`
Expected, exactly:

```
Not yet built: the rest of Phase 5's long-running experiments — connection
survival over hours (E9) and token/`fbzx` staleness when arming early (E6) —
and the full daemon with clipboard intake and a persistent hold state (Phase 7).
```

Run: `wc -l < README.md` → `265`. The Status section is the last in the file, so the new subsection appends safely with nothing following it.

- [ ] **Step 2: Replace the "Not yet built" paragraph**

Replace those three lines (263–265) with:

```markdown
Not yet built: connection survival over hours (E9), the last of Phase 5's
long-running experiments. It stays open because a long `race --lead` makes it
answerable with shipped code.

### Deliberately out of scope

The **Phase 7 daemon** — clipboard/LAN intake, a persistent `ARMED_HOLDING`
state, and a TUI — will not be built, and **E6** (token/`fbzx` staleness when
arming early) closes with it, since it existed only to de-risk holding a
compiled payload for hours.

`race` already covers the scheduled fire, connection pre-warm, open-polling and
bounded retry the daemon was going to provide, and `dryrun` surfaces unmatched
required answers hours ahead in one command. What remains is a few seconds of
URL-intake latency — not worth a long-running process, a 5 ms clipboard poll,
and an HTTP listener on your LAN that can arm a tool which submits as you.

If intake latency ever proves to be the real bottleneck at a live event, add a
`--watch-clipboard` flag to `race` (~20 lines, replacing `-u`) rather than
reopening the daemon. Full reasoning:
`docs/superpowers/specs/2026-08-11-daemon-scope-closure-design.md`.
```

- [ ] **Step 3: Correct the auto-refresh sentence**

Run: `sed -n '99,101p' README.md`
Expected, exactly:

```
`auth-check` confirms the pasted header authenticates and prints which account
it resolves to. There is no auto-refresh yet — the stored header lasts **~20
minutes** before Google rotates it stale, so re-paste it before each session.
```

The word "yet" implies planned work. Replace all three lines with:

```markdown
`auth-check` confirms the pasted header authenticates and prints which account
it resolves to. There is no auto-refresh, and none is planned — a spike against
Google's RotateCookies endpoint returned only the `*SIDCC` cookies, never the
`__Secure-1PSIDTS` token that actually expires. The stored header lasts **~20
minutes** before Google rotates it stale, so re-paste it before each session.
```

- [ ] **Step 4: Verify**

```bash
grep -n "Deliberately out of scope" README.md          # the new subsection exists
grep -n "watch-clipboard" README.md                    # reopen trigger discoverable
grep -c "no auto-refresh yet" README.md                # must be 0
grep -n "E9" README.md                                 # E9 still listed as open
git diff --stat                                        # README.md only
```

Expected: the first two return a hit, the third returns `0`, E9 appears in the not-yet-built sentence, and the diff touches only `README.md`.

- [ ] **Step 5: Commit**

```bash
git add README.md
git commit -m "docs: mark the Phase 7 daemon and E6 out of scope in the README"
```

---

### Task 2: Close it out for contributors — `CLAUDE.md` and the original design spec

**Files:**
- Modify: `CLAUDE.md:71-73`
- Modify: `docs/superpowers/specs/2026-08-05-fastform-design.md:4`

**Interfaces:**
- Consumes: the README wording from Task 1 (the `CLAUDE.md` sentence points at `README.md` Status as authoritative).

- [ ] **Step 1: Confirm the `CLAUDE.md` starting state**

Run: `sed -n '71,73p' CLAUDE.md`
Expected, exactly:

```
multi-attempt), `dryrun`, `calibrate`, `probe`, and `scaffold`. Unbuilt: the
clipboard/hold daemon (`intake.py`/`tui.py`/`daemon.py`) and cookie
auto-refresh. See `README.md` Status for the current, authoritative list.
```

- [ ] **Step 2: Separate "decided" from "merely unbuilt"**

Replace those three lines with:

```markdown
multi-attempt), `dryrun`, `calibrate`, `probe`, and `scaffold`. Out of scope by
decision: the clipboard/hold daemon (`intake.py`/`tui.py`/`daemon.py`) and
experiment E6 — see
`docs/superpowers/specs/2026-08-11-daemon-scope-closure-design.md`. Cookie
auto-refresh is a measured no-go: RotateCookies returns only the `*SIDCC`
cookies, never the expiring `__Secure-1PSIDTS`. See `README.md` Status for the
current, authoritative list.
```

- [ ] **Step 3: Confirm the design spec's starting state**

Run: `sed -n '1,5p' docs/superpowers/specs/2026-08-05-fastform-design.md`
Expected, exactly:

```
# FastForm — Google Form speed-submission system

**Date:** 2026-08-05
**Status:** Approved design, not yet implemented

```

That `**Status:**` line is now false — Phases 0–6 shipped.

- [ ] **Step 4: Replace the Status line and add the banner**

Replace line 4 (`**Status:** Approved design, not yet implemented`) with:

```markdown
**Status:** Phases 0–6 implemented; Phase 7 closed. See the banner below.

> **Update (2026-08-11):** Phases 0–6 shipped — `README.md` Status is the
> authoritative list of what exists. **Phase 7 (the daemon — intake channels,
> `ARMED_HOLDING`, the TUI) will not be built**, and experiment **E6**
> (token/`fbzx` staleness when arming early) closes with it. The sections below
> that describe them are kept as the original design record, not as planned
> work. Decision and rationale:
> `docs/superpowers/specs/2026-08-11-daemon-scope-closure-design.md`.
```

Change nothing else in this file.

- [ ] **Step 5: Verify the body was not touched**

```bash
git diff docs/superpowers/specs/2026-08-05-fastform-design.md
```
Expected: exactly one hunk, at the top of the file, replacing the `**Status:**` line and adding the banner. If any hunk appears elsewhere in the file, revert and redo — the design body must stay intact.

```bash
grep -c "Unbuilt: the" CLAUDE.md        # must be 0
grep -n "measured no-go" CLAUDE.md      # auto-refresh correctly labelled
grep -n "will not be built" docs/superpowers/specs/2026-08-05-fastform-design.md
git diff --stat                          # only the two .md files
```

- [ ] **Step 6: Commit**

```bash
git add CLAUDE.md docs/superpowers/specs/2026-08-05-fastform-design.md
git commit -m "docs: mark Phase 7 closed for contributors and label auto-refresh a no-go"
```

---

## Final validation

- [ ] **No tracked document presents the daemon or E6 as pending.**

```bash
grep -rn "intake.py\|tui.py\|daemon.py" --include="*.md" . | grep -v "2026-08-05-fastform-design.md" | grep -v "2026-08-11-daemon-scope-closure"
```
Expected: only lines that describe them as out of scope. Any phrasing like "not yet built", "planned", or "unbuilt" attached to the daemon is a failure.

- [ ] **The reopen trigger is discoverable from the README.**

```bash
grep -n "watch-clipboard" README.md
```

- [ ] **Auto-refresh is labelled a measured no-go, not merely unbuilt.**

```bash
grep -rn "auto-refresh" README.md CLAUDE.md
```
Expected: neither file says "yet" or "unbuilt" about it; both give the RotateCookies reason.

- [ ] **Nothing but Markdown changed, and the suite is unaffected.**

```bash
git diff --name-only main...HEAD          # every path ends in .md
python3 -m unittest discover -s tests     # 255 tests, OK
```

**Expected final state:** four Markdown files changed across two commits (`README.md`; `CLAUDE.md` + the 2026-08-05 spec), zero code changes, 255 tests still passing, and no tracked document describing the daemon, E6, or cookie auto-refresh as pending work.

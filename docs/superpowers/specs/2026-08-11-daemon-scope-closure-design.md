# Closing the Phase 7 daemon out of scope

**Date:** 2026-08-11
**Status:** Approved decision. Documentation-only change; no code.

## Decision

The **Phase 7 daemon** — `intake.py` (stdin/clipboard/LAN URL intake), `tui.py`,
and `daemon.py` with a persistent `ARMED_HOLDING` state — **will not be built.**

Experiment **E6** (token/`fbzx` staleness when arming early) closes with it: it
existed only to de-risk holding a compiled payload for hours, and nothing in the
shipped code holds one.

Experiment **E9** (connection survival over hours) stays open. Unlike E6 it is
reachable with shipped code — a long `race --lead` warms a connection for as
long as you ask it to — so it remains an answerable question about real usage.

## Why

The daemon was specced on 2026-08-05, before `race.py` existed. `race` has since
absorbed most of its reason to exist.

| Daemon capability | Covered today by |
|---|---|
| Fire at a scheduled time | `race --at` |
| Pre-warm the connection, heartbeat it | `race --lead` |
| Poll until the form opens | `race` |
| Bounded retry with stop guards | `race` |
| Surface unmatched answers before firing | `dryrun` (one command, GET-only) |
| Grab the URL without typing | *nothing — genuinely unbuilt* |
| Live re-validation during a hold | partly: `race` re-parses fresh every attempt |

What remains unique to the daemon is a few seconds of **URL-intake latency**,
plus an hours-long hold whose central benefit — discovering an unmatched
required question early — `dryrun` already delivers in one command.

Against that: a long-running process, a 5 ms clipboard poll, a TUI, and an HTTP
listener on the LAN that can arm a tool which submits as the operator. That
listener is a genuine security surface, and none of it is backed by a
measurement showing intake is the bottleneck. Every other decision in this
codebase rests on a measured fact (see `CLAUDE.md`, "Non-obvious facts about
Google Forms"); this one would not.

The spec's own strongest argument for holding was:

> "An unmatched required question discovered at 1pm is an answer-bank edit; the
> same question discovered at 3:30:00 is the loss."

That remains true, and it is why `dryrun` exists. The daemon would automate
remembering to run it — not provide a capability that is otherwise missing.

## What changes

Documentation only. Five edits:

1. **New** `docs/superpowers/specs/2026-08-11-daemon-scope-closure-design.md` —
   this file, the durable record of the decision.
2. `README.md` Status — split the sentence that bundles E9, E6 and the daemon.
   E9 stays listed as not-yet-built; the daemon and E6 move to a new
   "Deliberately out of scope" subsection carrying the reasoning and the reopen
   trigger.
3. `README.md:100` — "There is no auto-refresh **yet**" implies planned work.
   The RotateCookies spike measured it as a no-go; drop the "yet" and say so.
4. `CLAUDE.md:71-73` — currently files the daemon and cookie auto-refresh
   together under "Unbuilt". Separate *out of scope by decision* (daemon, E6)
   from *measured no-go* (auto-refresh), and point at this file.
5. `docs/superpowers/specs/2026-08-05-fastform-design.md` — add a dated status
   banner. Its header currently reads "Status: Approved design, not yet
   implemented", which is false: Phases 0–6 shipped. The banner corrects that
   and marks Phase 7 and E6 closed. The design text below is left intact as the
   original record.

## The auto-refresh label

Cookie auto-refresh is not merely unbuilt. A spike POSTed to Google's
RotateCookies endpoint and measured the result: HTTP 500 on an empty body, and
the `Set-Cookie` headers returned only the `*SIDCC` family — never
`__Secure-1PSIDTS`, the rotating token that actually expires. Obtaining it would
mean reverse-engineering an undocumented RPC format.

That verdict currently exists only in a git-ignored scratch file, so every
reader of the tracked docs sees "unbuilt" and may reasonably assume it is
pending. Recording it as a measured no-go is part of this change.

## What is NOT changing

- No code. No test changes. `fastform/` and `tools/` are untouched.
- The 2026-08-05 design document's body — the Phase 7 sections, the state
  machine, the build-order table — stays as written. It is a dated design
  record, and rewriting history would lose the reasoning.
- E9 remains an open measurement.
- `race.py`, `dryrun.py`, and every other shipped entrypoint are unaffected.

## Reopen trigger

This is a decision with an off-ramp, not a dead end. If URL-intake latency ever
proves to be the real bottleneck at a live event:

> Add a `--watch-clipboard` flag to `race.py` (~20 lines) that takes the URL
> from the clipboard instead of `-u`. Not a daemon, not a TUI, not a LAN
> listener.

That captures the one capability the daemon uniquely offered, at a fraction of
the surface area. Reopening the full Phase 7 design should require evidence that
the clipboard flag was insufficient.

## Success criteria

1. No tracked document describes the daemon, `intake.py`, `tui.py`, `daemon.py`,
   or E6 as planned or pending work.
2. A reader landing on `2026-08-05-fastform-design.md` learns within the first
   screen that Phase 7 is closed and Phases 0–6 shipped.
3. Cookie auto-refresh is labelled a measured no-go, with the reason, in tracked
   documentation.
4. The reopen trigger is discoverable from `README.md`.
5. `git diff` touches only Markdown; the test suite is unaffected (255 passing).

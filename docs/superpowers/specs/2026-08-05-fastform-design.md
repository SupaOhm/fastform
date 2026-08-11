# FastForm — Google Form speed-submission system

**Date:** 2026-08-05
**Status:** Phases 0–6 implemented; Phase 7 closed. See the banner below.

> **Update (2026-08-11):** Phases 0–6 shipped — `README.md` Status is the
> authoritative list of what exists. **Phase 7 (the daemon — intake channels,
> `ARMED_HOLDING`, the TUI) will not be built**, and experiment **E6**
> (token/`fbzx` staleness when arming early) closes with it. The sections below
> that describe them are kept as the original design record, not as planned
> work. Decision and rationale:
> `docs/superpowers/specs/2026-08-11-daemon-scope-closure-design.md`.

## Problem

A competition distributes a Google Form URL through an unknown channel at an
unknown time. Roughly 1,000 people compete; the first three valid submissions
win. Google sign-in is required. The goal is to minimize elapsed time between
the URL reaching the operator and a valid response being recorded, running from
one machine on a residential connection.

Nothing about the target form is known in advance: not the URL, not the opening
time, not the question set. No practice replica is available. The system must
therefore discover everything at runtime and keep every assumption in config.

## Scope boundary: knowable vs. unknowable

The design splits along what can be learned before the event.

**Knowable now, by experiment against forms we own.** Auth and cookie mechanics;
what success, validation-rejection, closed-form, and already-responded responses
look like; whether a closed-form POST is a no-op; whether a second POST
overwrites the first; `pageHistory` behavior across sections; `fbzx` staleness;
connection warm-up latency and jitter; rate-limit thresholds. None of this
depends on the target form.

**Unknowable until the URL lands, therefore pure runtime discovery.** Entry IDs,
question text, question types, required flags, section count, whether sign-in is
required, whether limit-to-one is on, whether a file upload exists. Nothing here
is pre-baked.

## Design decisions and their rationale

### Clock sync is not the problem; open-detection is

Google Forms has no native scheduled open. An announced opening time means a
human toggles "accepting responses" (seconds of slop), an Apps Script trigger
fires (minute granularity, 15–45s drift is routine), or the form was already
open and the announced time is just when the link drops. In none of these cases
does millisecond clock accuracy help. The system polls to detect open rather
than firing on a clock.

### A closed form may not be parseable

If the organizer opens by toggling, a GET before open returns the "not accepting
responses" page with no `FB_PUBLIC_LOAD_DATA_` — no entry IDs, no structure. The
payload cannot be compiled. This forces a slower path (poll GET until it renders,
then arm, then POST — roughly two extra round trips) and no part of the design
can avoid it. Acknowledged, not solved.

### No browser in the hot path, but cookies must be read live

Authentication needs cookies, not a browser. The fire path is one stdlib HTTPS
POST with a Cookie header. This removes the largest dependency and eliminates a
hard failure mode: `launch_persistent_context` fails outright if Chrome is
already running on the target profile, which it will be on the day.

**Cookies cannot be captured once and reused.** This was measured, not assumed:
a Cookie header copied from DevTools authenticated for about seven minutes and
was dead across all of Google within twenty. Chrome continuously rotates
`__Secure-1PSIDTS` — in the profile under test it had been refreshed four
minutes earlier, while `__Secure-1PSID` was thirty-five hours old — and once it
rotates, the captured value stops working. The browser session stays perfectly
healthy; only the snapshot dies.

So the tool reads Chrome's cookie store at run time rather than replaying a
saved header. On macOS that is: the encryption secret from the login Keychain
(`security find-generic-password -s "Chrome Safe Storage"`), a key derived with
PBKDF2-HMAC-SHA1 over `saltysalt` at 1003 iterations, and AES-128-CBC over each
`v10`-prefixed value with a sixteen-space IV. Verified end to end with zero
Python dependencies, using an `openssl enc` subprocess for the cipher.

Two consequences worth stating plainly. A boot-time cookie check hours before
the event proves nothing about the cookie that will exist at fire time. And
profile choice is a real decision, not a detail — the machine under test had two
signed-in Chrome profiles on different Google accounts.

### Connection warm-up is the largest deterministic win

Cold DNS + TCP + TLS to `docs.google.com` on residential is 150–350ms with high
variance — likely larger and jitterier than everything else combined. The system
holds 2–3 warm TLS connections with a keep-alive heartbeat and fires on an
already-handshaken socket. Multiple sockets give microsecond failover instead of
a fresh handshake when a send raises.

### Classify by structure, not by string

Google renders these pages in the account's UI language, so string markers are
fragile. The structural signals below were measured against real responses, and
they replace an earlier guess that was wrong in a dangerous direction:

| Signal | Meaning |
|---|---|
| `data-sign-in-to-continue="true"` | Signed out. Google serves this as HTTP 200 with the full form, never a redirect. |
| Response still contains `<form action="…formResponse"` | The form came back for another attempt — not recorded. |
| No form element in the response | A terminal page: recorded, closed, or already responded. |
| HTTP 400 | Rejected. A bad payload does not come back 200. |

**`FB_PUBLIC_LOAD_DATA_` is useless as a success signal** — it is present on the
confirmation page *and* on the rejection page. An earlier version of this design
treated its reappearance as proof of rejection, and that heuristic reported
`REJECTED` on a submission that had in fact been recorded. Treating a success as
a failure is the worst error this system can make, because it invites a retry.

Also disproven: the `freebirdFormviewerViewResponseConfirm*` class names do not
appear in current Forms markup at all. Any marker set should be re-derived from
captured fixtures rather than inherited.

One useful accident: "Your response has been recorded." renders in English even
when the account's Forms UI is Thai. Usable as a secondary check, but the
form-element test is stronger and assumes no language.

### The browser is a free parallel fallback

The instant a URL arrives, before anything else, shell out to `open <url>`. The
tab loads in parallel with parsing, costs one line and no dependency, and
carries no duplicate risk because the tab does nothing until touched. The
operator arbitrates between the automated path and the rendered tab.

### Stage the fallback, do not race it

The POST resolves in 200–400ms; a manual browser fill takes 2–5s. Firing the
browser 400ms later costs about 10% of the fallback's own latency and removes
duplicate risk entirely. Sequential with an aggressive timeout, not parallel.

## Architecture

Single long-running Python process (a reactive daemon) built over a two-script
seam: parse/compile and transport remain independently runnable, so if the
daemon misbehaves the operator runs two commands by hand and loses automation,
not capability.

```
fastform/
  config/
    answers.toml      # answer bank: text patterns -> values
    profile.toml      # timeouts, poll intervals, gate threshold, hold policy
    classify.toml     # response markers (emitted by calibration, not hand-written)
    cookies.txt       # extracted Google auth cookies (gitignored)
  fastform/
    cookies.py        # Chrome profile -> cookie header; freshness check
    parse.py          # URL or HTML bytes -> FormSpec
    match.py          # FormSpec + answer bank -> FilledForm (+ gaps, confidence)
    compile.py        # FilledForm -> raw HTTP request bytes
    transport.py      # warm connection pool, keep-alive, send, timing
    classify.py       # response bytes -> Outcome
    strategy.py       # the fire loop and its stop conditions
    intake.py         # clipboard / stdin / LAN -> one URL queue
    tui.py            # state display + confirm gate
    daemon.py         # state machine, wires the above
  tools/
    calibrate.py      # experiments against our own forms -> classify.toml
    dryrun.py         # build request, print it, do not send
```

### Data types

- **`FormSpec`** — form id, action URL, page count, sign-in required,
  limit-to-one, and `Question(entry_id, text, type, required, options,
  validation)` list. Produced only by `parse.py`. Pure data, no network.
- **`FilledForm`** — `entry.N=value` pairs, `gaps` (required questions nothing
  matched), `blockers` (file uploads, unsupported types), confidence score.
- **`RequestBlob`** — literal bytes for the socket, plus host and port. Nothing
  downstream of this knows what a form is.
- **`Outcome`** — `RECORDED | REJECTED | CLOSED | ALREADY_RESPONDED |
  AUTH_FAIL | UNKNOWN`. `classify.py` is a pure function from response bytes to
  this enum, so it tests trivially against saved fixtures. It classifies both
  POST responses and probe-GET bodies — `ALREADY_RESPONDED` in particular is
  normally only observable on a GET, not in the POST response itself.

### Module boundaries

`parse` makes no policy decisions. `transport` does not know what a form is.
`classify` is pure. `strategy` is the only module that decides whether to send
again — every "will this double-submit me" question lives in one readable file.

### Dependencies

Hot path is stdlib only: `http.client`, `ssl`, `socket`, `json`, `re`,
`difflib`, `threading`, `http.server`, `tomllib`. No web framework, no database,
no ORM. Config is three TOML files plus a cookie file.

The one place stdlib fights us is the clipboard: `pbpaste` forks a subprocess per
poll, so polling it at 10ms is wasteful and jittery. Primary approach is a ~30
line `ctypes` binding to `NSPasteboard.changeCount` (an integer read, effectively
free at 5ms polling), keeping the project at zero dependencies. If that binding
proves troublesome during Phase 7, the fallback order is
`pyobjc-framework-Cocoa` as a single dependency, then `pbpaste` at 25ms as a
degraded no-dependency mode.

## Runtime behavior

### State machine

`WAITING → ARMING → ARMED → FIRING → SETTLED`, with connection warm-up running
as a background service throughout.

Two sub-states:

- **`PRE_OPEN`** (under `ARMING`) — the URL resolved to a form that is not yet
  accepting responses, so there is no structure to parse. See ARMING below.
- **`ARMED_HOLDING`** (under `ARMED`) — the payload is built but `open_at` has
  not yet arrived. See Holding below.

**Boot** happens hours early and is where failures belong: load config, load
cookies, then perform a real authenticated GET and confirm the account email
comes back. Dead cookies found at T-2h are an inconvenience; found at T+0 they
are the loss.

**Warm pool** maintains 2–3 open TLS connections to `docs.google.com` and to
`forms.gle` (the URL may arrive shortened), heartbeating every 5–10s.

### Intake

Three channels feed one queue in `intake.py`, all optional and independently
toggleable, because the delivery channel is unknown:

- **stdin** — the operator types or pastes into the waiting prompt. Covers the
  "URL read out verbally" case. Always available; the only channel present in
  the Phase 1–4 version.
- **clipboard** — `NSPasteboard.changeCount` polled at 5ms, so copying the URL
  is the operator's only action. Any URL-shaped string on the clipboard arms the
  system.
- **LAN listener** — `http.server` in a thread with a single endpoint, paired
  with an iOS share-sheet Shortcut, for the case where the URL lands on a phone.

Whichever channel delivers first triggers arming. Intake does **not** shut down
at that point: during `ARMED_HOLDING` a later URL that differs from the held one
supersedes it and re-arms, because an organizer replacing the form with a new
link is a real possibility and the held payload would be worthless. A repeat of
the same URL is ignored. Intake stops only on entering `FIRING`.

All three channels normalize through the same path described below.

### ARMING

First action on URL receipt, before anything else: `open <url>`, fire and forget.

Then: normalize the URL (strip trailing punctuation from a chat paste, unwrap
redirect wrappers, resolve `forms.gle` on the warm socket, handle both
`/d/e/<id>/viewform` and the rarer `/d/<id>/` published path, drop `?usp=`), GET
over a warm socket, parse, match, compile.

The GET has four outcomes:

| Response | Action |
|---|---|
| Form renders | Parse, match, compile. Full speed available. |
| Closed page | No entry IDs, cannot compile. Enter `PRE_OPEN`. |
| Sign-in redirect | Cookies dead. Stop loud, hand to the browser tab. |
| 404 | Bad URL. Return to `WAITING`, keep listening. |

**`PRE_OPEN`** GET-polls at `poll_ms` until the form renders, then completes
arming (parse, match, compile) and proceeds to `FIRING`. Because the form is
known open on exit from `PRE_OPEN`, firing always uses `single` — `optimistic`
has nothing left to save. `PRE_OPEN` is the slow path, costing roughly two extra
round trips versus arriving at an already-open form, and that cost is
structural.

On successful arming the system enters `ARMED_HOLDING` if `open_at` is set and
still in the future, and `FIRING` otherwise.

### Holding

If `open_at` is set in `profile.toml` and has not yet passed, arming completes
into `ARMED_HOLDING` rather than firing. This is the "URL leaked early" case,
and holding is the default because firing early is a one-way door: a submission
recorded two hours before the announced open may be discarded by the organizer,
and under limit-to-one there is no second attempt. If `open_at` is unset,
arming proceeds directly to `FIRING`.

The point of holding is not the wait — it is that **parsing, matching, and gap
reporting all happen immediately on URL receipt**, hours before they matter. An
unmatched required question discovered at 1pm is an answer-bank edit; the same
question discovered at 3:30:00 is the loss. The gate renders as soon as arming
completes and stays on screen for the duration of the hold, showing the filled
payload, any gaps, and a countdown.

During the hold:

- **Gaps stay editable.** Fill them at any point; the payload recompiles.
- **The form is re-validated** on an interval. An organizer may edit the form,
  close it to reset, or replace it between leak and open. If the question set
  changes, entry IDs may go stale, so a re-GET that detects a structural change
  re-runs matching and flags it loudly rather than firing a payload built
  against a form that no longer exists.
- **A replacement URL supersedes the held one.** Intake stays live throughout
  the hold; a different URL re-arms from scratch.
- **A keypress fires early**, overriding the hold, for the case where the
  operator judges that the announced time is not binding.

At `open_at`, firing proceeds automatically using whichever mode applies.

### Matching

Confidence ladder, highest first:

1. Explicit regex from `answers.toml` matches question text → 1.0
2. Exact normalized equality (casefolded, depunctuated, whitespace-collapsed) → 0.95
3. All pattern tokens present in the question text → 0.8
4. `difflib.SequenceMatcher` ratio above threshold → the ratio itself
5. No match → gap

For choice-type questions the *value* must also match an entry in the option
list. An answer of "Bangkok" against an option of "Bangkok Metropolitan Region"
is a silent-rejection generator, so a value matching no option counts as a gap
even when the question matched perfectly.

Auto-fire requires `confidence >= threshold AND no gaps AND no blockers`.

Gaps go to the gate. **Blockers bypass the gate entirely** and go straight to
browser handoff — a file upload cannot be resolved with a keypress at a
terminal, and presenting it at the gate would waste the seconds that matter.

### The gate

Full-screen terminal render: every question, matched value, confidence, gaps in
red. Choice gaps get numbered options so one keypress fills them; free-text is
typed. Bare `Enter` fires; `b` abandons to the already-loaded browser tab. Raw
tty so single keypresses register without Enter. Renders in under 50ms,
pre-rendered as far as possible during ARMING.

Policy on unknown required questions is config (`unknown_required` =
`prompt` | `first_valid_option` | `abort`), defaulting to `prompt`. Required free
text is never auto-guessed under any policy — `first_valid_option` applies only
to choice-type questions, and falls back to `prompt` for free text.

Unmatched **non-required** questions are omitted from the payload entirely rather
than filled with a guess. They cannot cause a rejection, and omitting them keeps
the payload minimal.

### FIRING

Two modes in `strategy.py`, selected at runtime from what `parse.py` learned
rather than guessed in config:

- **`single`** — one POST, classify, done. Used whenever the form is known open
  at the moment of firing: no hold was configured, or the hold expired with the
  form still accepting. Always used on exit from `PRE_OPEN`, since the form is
  known open there by definition.
- **`optimistic`** — POST every `poll_ms` until terminal. Reachable in exactly
  one situation: we hold a parsed `FormSpec` from `ARMED_HOLDING`, and hold-time
  re-validation shows the form has since closed — the organizer shut it to reset
  before the announced open. Because entry IDs are already in hand, POST-polling
  through the reopen saves the full round trip that `PRE_OPEN` cannot avoid.

  **Now high-risk, and off by default.** It was gated on a closed-form POST
  being a no-op, which holds — a closed form answers 302 to `/closedform` and
  records nothing. But it also implicitly assumed some server-side duplicate
  protection, and measurement found none: every accepted POST appends a row. A
  single missed stop, or one ambiguous timeout mid-poll, writes duplicate
  entries. Enable only with `max_sends` of 2 or 3 and only after rehearsing the
  stop path; otherwise this case degrades to `PRE_OPEN` and costs one round trip.

  A further catch: `token` is per-page-load, so a POST-poll cannot reuse one
  payload indefinitely. Token lifetime is unmeasured — treat it as a calibration
  item before relying on this mode.

Stop conditions:

| Outcome | Action |
|---|---|
| `RECORDED` | Hard stop. No further sends under any circumstance. |
| `ALREADY_RESPONDED` | Stop. Treated as success. Measured absent on this form — retained only in case a differently configured form produces it. |
| `REJECTED` | Stop. Payload is wrong; repeating will not help. Surface to gate. |
| `CLOSED` | Keep polling — expected pre-open state. |
| `AUTH_FAIL` | Stop loud, hand to browser. |
| `UNKNOWN` | Stop sending. Probe once; if inconclusive, hand to browser with a loud warning that submission status is undetermined. Never resend on an unclassifiable response. |
| timeout / socket error | Probe, never blind-retry. Behavior depends on limit-to-one, below. |

Plus a hard `max_sends` cap and a wall-clock deadline, both config.

**Timeout behaviour: resend, because nothing else is available.** This replaces
an earlier design that was built on a mechanism which turns out not to exist.

Three protections were assumed and all three were measured absent:

| Assumed protection | Measured reality |
|---|---|
| `fbzx` deduplicates repeats | No. Three identical POSTs sharing one `fbzx`, `token` and `tag` produced three separate rows. |
| "Limit to 1 response" blocks a second entry | No. With the setting on and prior responses from the same account, a direct POST appended a new row and changed nothing existing. |
| `ALREADY_RESPONDED` is observable | No such state on either verb. The GET returns an ordinary form; the POST returns an ordinary confirmation. |

So there is **no server-side idempotency of any kind**, and no signal that
distinguishes "your send landed" from "your send was lost". The check-then-act
policy this spec originally specified has nothing to check.

Given that, on a timeout the choice is between a possible duplicate row and a
possible missing submission. Resend, up to `max_sends`. In a first-three-wins
race the organizer takes the earliest qualifying entry, so a duplicate costs
approximately nothing while a lost submission costs everything.

Two consequences worth stating plainly:

- **The client is the only safeguard.** `RECORDED` must hard-stop the loop, and
  that stop is enforced by nothing but our own code. A bug there produces real
  duplicate entries.
- **Duplicates are visible to the organizer.** Several identical rows under one
  account may read as abuse even where the rules permit automation. Keep
  `max_sends` low — 2 or 3, not 10.

`UNKNOWN` remains more conservative than a timeout: a timeout means the send may
not have landed, while an unclassifiable response means it may well have. Stop
and surface it rather than resending blind.

### Jitter control

- `gc.freeze()` on entering ARMED, moving everything allocated so far into the
  permanent generation. `gc.disable()` only across the actual send window, not
  from ARMED to SETTLED — in `PRE_OPEN` or a long `optimistic` run that window is
  minutes long and allocates a response body per poll, so the collector stays on
  between polls and is disabled only around each send.
- Blob fully materialized at arm time; the send path allocates nothing.
- Fire on the main thread. **Intake threads stop on entering `FIRING`**, not on
  arming — a replacement URL during `ARMED_HOLDING` must still be able to land.
  Stopping them matters because the 5ms clipboard poll is a spin loop, not a
  blocked read, and would otherwise contend during exactly the window being
  protected.
- Stage timestamps via `perf_counter_ns()` into a preallocated list, flushed
  after SETTLED. No logging I/O in the hot path.
- Run under `caffeinate -dimsu` in a foreground terminal to avoid App Nap and
  timer coalescing.
- Ethernet where available. Wi-Fi power-save adds 100ms+ to the first packet
  after idle and cannot be fixed in software.

Every failure path terminates in either a definitive `Outcome` or the
already-loaded browser tab. Nothing degrades silently.

## Testing and calibration

### Test bed (Phase 0, operator-created)

Four forms in our own Google account, chosen to cover branches rather than to be
realistic:

- **F1** — one section, sign-in required, **limit-to-1 ON**, three required
  short answers. Auth and overwrite testbed.
- **F2** — identical but **limit-to-1 OFF**. Duplicate semantics; load-test
  target, since extra rows are harmless.
- **F3** — three sections, mixed types (short answer, paragraph, multiple choice
  with "Other", checkboxes, dropdown, linear scale, date, time), mixed required
  flags, one section branch. `pageHistory` testbed.
- **F4** — regex validation on a short answer, a number range, email format,
  length limits, plus one **file upload** question. Rejection-path and
  blocker-detection testbed.

### Experiments

Each emits fixtures and populates config.

- **E1 — cookie-only POST works?** Submit to F1 with nothing but a Cookie
  header; confirm the row lands in the responses sheet under the account. This
  is the go/no-go for the entire approach. On failure, diff against a DevTools
  "copy as cURL" to find what is missing.
- **E2 — response fingerprints.** Capture full response bytes for success,
  validation-rejected, closed, already-responded, and dead-cookies. These become
  `classify.py`'s unit tests. Record status codes, redirects, and whether
  `FB_PUBLIC_LOAD_DATA_` reappears. Note locale strings without depending on them.
- **E3 — overwrite semantics.** ANSWERED. Three identical POSTs sharing one
  `fbzx`/`token`/`tag` produced three rows; with "Limit to 1 response" on, a
  direct POST still appended a row and altered nothing existing. There is no
  server-side deduplication and no overwrite. Re-run only to check whether this
  changes.
- **E4 — is a closed-form POST a no-op?** Toggle a form closed, POST, reopen,
  verify nothing from the closed window appears. Optimistic polling is unsafe
  without this.
- **E5 — `pageHistory` on F3.** Does one POST with `0,1,2` satisfy all sections?
  What happens when it is wrong or short? Does the branch change what is accepted?
- **E6 — `fbzx` staleness.** Arm from a page load, wait two hours, fire — still
  accepted? Does a self-generated random `fbzx` work, or must it come from the
  page? Determines whether arming hours early is a real capability.
- **E7 — latency and jitter profile.** Fifty submissions to F2, cold socket vs.
  warm, recording p50/p95/max. Sets the send timeout (from p95, not p50 — the
  timeout exists to catch the tail) and quantifies what warm-up actually buys.
  `max_sends` is a safety cap, not a latency figure, and is set from E3's
  overwrite findings instead.
- **E8 — rate limiting.** Poll GET at the intended interval for 60s. Any 429 or
  captcha? Sets a safe `poll_ms`.
- **E9 — warm connection survival.** Hold a TLS connection to `docs.google.com`
  with the intended heartbeat for three hours, then fire on it and confirm the
  submission lands. Google may reap idle connections, NAT mappings expire, and
  consumer routers drop state. The entire warm-pool premise rests on this and
  nothing else tests it. If connections do not survive, the fix is a shorter
  heartbeat or periodic reconnection — determine which, and set the heartbeat
  interval from the measured survival time rather than the assumed 5–10s.

### Highest-value single test

Manually submit F3 in Chrome with DevTools open, "copy as cURL", then run
`tools/dryrun.py` against the same form and diff the two requests field by
field. This catches every missing token at once. It must be a repeatable script,
re-run after every parser change.

### Unit tests

All pure-function-against-fixture: `parse.py` on saved HTML, `classify.py` on
saved responses, `match.py` on synthetic `FormSpec`s built to be nasty
(near-duplicate question text, a value matching no option, an unmatched required
question).

### Rehearsal

End-to-end against F3 with a stopwatch, both scenarios (URL arrives early, URL
arrives at open), repeated until the gate keystrokes are muscle memory. At least
one rehearsal with something deliberately broken, so the degraded path has been
practiced rather than met for the first time on the day.

## Build order

| Phase | Contents | Runnable result |
|---|---|---|
| 0 | Create F1–F4, capture a manual cURL | — |
| 1 | `cookies.py` + a 20-line hardcoded POST to F1 | **E1 go/no-go gate** |
| 2 | `parse.py` + fixtures + tests | `parse <url>` prints FormSpec |
| 3 | `match.py`, `answers.toml`, `compile.py`, `dryrun.py` | URL → request bytes; run the cURL diff |
| 4 | `classify.py` + E2 fixtures, `transport.py` warm pool, **single-shot sender** | Two-script seam complete, usable by hand |
| 5 | Calibration harness: E3–E9 | emits `classify.toml`, measured `profile.toml` |
| 6 | `strategy.py` with the stop-condition table | driven by Phase 5 findings |
| 7 | `intake.py` (stdin → clipboard → LAN), `tui.py`, `daemon.py` incl. `ARMED_HOLDING` | the daemon |
| 8 | Rehearsals | — |

**Phase 1 is a hard gate.** If cookie-only POST does not work the design changes
fundamentally and everything after Phase 1 is wasted. Build nothing past it
until E1 passes.

**Phase 4's sender fires exactly once.** One POST, classify, print the outcome,
stop. It contains no loop and no resend path, so it cannot double-submit — the
safety is structural, not logical, which matters because at Phase 4 no
calibration has run and there is nothing on which to base correct retry
behavior. `strategy.py` in Phase 6 replaces it with measured retry discipline.
Until then, a timed-out send is treated as a loss and handed to the browser.

**Holding is manual before Phase 7.** `ARMED_HOLDING` lives in `daemon.py`, so
in the Phase 1–4 version the operator holds by running the parse step early and
the send step at the chosen moment. The two-script seam makes this natural, and
it preserves the property that matters most — gaps surface at parse time, hours
before firing.

**Phases 1–4 are the first usable version.** Paste a URL in a shell, get a
submission in roughly one to two seconds including typing. It is competitive on
its own, and it is what to fall back to if later phases are incomplete when the
event arrives. What Phases 5–8 add is speed and the ability to *recover*:
without `strategy.py`, a timed-out send is simply a loss, because nothing is
allowed to investigate or resend. That is an acceptable trade for a version with
no measurements behind it, but it is a real limitation, not a rough edge.

The event date is unknown, so there is no deadline to plan against. Build in
phase order and stop wherever you are; every phase boundary is a usable state.

## Out of scope

Deliberately not built:

- Playwright or any browser automation. The browser fallback is a tab the
  operator drives.
- Millisecond clock synchronization. The opening event is not clock-driven.
- A Chrome extension.
- Headless-browser fallback.
- Retry-with-backoff in any form. Retry is check-then-act or nothing.

Relative to the Phase 1–4 version, these are gold-plating and may be dropped if
time runs short: the LAN listener (stdin works), the ctypes clipboard binding
(stdin works), the multi-socket warm pool (one socket works), optimistic polling
(single-shot works), the TUI (a printed table and `input()` works).

## Known risks

- **Cookie-only POST may not be accepted.** Mitigated by making it Phase 1 and a
  hard gate rather than an assumption.
- **The form may be closed and unparseable when the URL arrives**, forcing the
  slow path. Structural, unfixable, and affects every competitor equally.
- **The answer bank may not match the real question text**, producing gaps. The
  gate exists precisely for this and must be rehearsed.
- **A file upload question breaks the direct-POST path entirely.** Detected at
  parse time as a blocker and routed to the browser. Detection is cheap; solving
  it is not, and would lose the race anyway.
- **Google cookies may hit a "verify it's you" challenge** on the day. The
  boot-time authenticated GET only partly mitigates this. It detects a signed-out
  session by the redirect to `accounts.google.com`, but a captcha, consent, or
  "unusual traffic" interstitial served with HTTP 200 is indistinguishable from a
  signed-in page by status alone, and would be reported as authenticated. Closing
  that gap needs a captured sample of such a page to derive a marker from, which
  calibration should collect if one ever appears. Until then, treat a green
  boot-time check as necessary but not sufficient, and confirm by eye that a form
  actually renders.
- **The form may be edited between an early leak and the announced open**,
  staling the entry IDs a held payload was built against. Mitigated by hold-time
  re-validation, which re-runs matching on a detected structural change. A
  wholly different replacement URL is handled by intake staying live through the
  hold, but only if that new URL actually reaches the operator.
- **Organizer rules may forbid automated submission.** A disqualification risk
  independent of any technical decision here; the operator has accepted it.

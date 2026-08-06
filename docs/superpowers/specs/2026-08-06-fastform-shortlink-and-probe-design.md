# fastform: forms.gle resolution + rate-limit probe — design

**Date:** 2026-08-06
**Status:** design, pending review

Two small, independent additions bundled into one plan because both are small
and were requested together:

- **A — forms.gle resolution:** accept a shortened `forms.gle/xxx` link
  anywhere a `viewform` URL is accepted, resolving it to the full URL before use.
- **B — rate-limit probe (Phase 5, experiment E8):** measure whether Google
  throttles a poller at `race`'s GET interval, so the default `--interval` is
  validated against real behaviour rather than assumed safe.

Neither touches the send path. `fire` stays single-shot; `race`'s guards are
unchanged.

---

## Feature A — forms.gle resolution

### Problem

`fire`, `race`, `dryrun`, and `calibrate` all require the full
`https://docs.google.com/forms/d/e/.../viewform` URL. A shortened
`https://forms.gle/xxxx` link — the form Google hands out by default when you
click "Send" — is not resolved. Today it lands in `parse.NotParseable`, and
`fire` prints a hint to expand it by hand. The operator has to open the link in
a browser, copy the redirected URL, and paste it back — exactly the slow manual
step the tool exists to remove.

### Design

A new module `fastform/resolve.py` with one public function:

```python
def resolve_short_link(url: str) -> str:
    """Expand a forms.gle short link to its full viewform URL.

    A non-short-link URL is returned unchanged with no network call. A
    forms.gle link is followed (unauthenticated, up to MAX_HOPS redirects)
    to the docs.google.com viewform URL it points at. Raises ResolveError if
    the link does not resolve to a Google Forms URL within the hop budget.
    """
```

Rules:

- **Trigger is narrow.** Resolution runs only when
  `urlsplit(url).netloc == "forms.gle"`. Any other host (including a full
  `docs.google.com` URL) is returned unchanged, untouched, with no network
  call. This keeps the common path — a full URL — exactly as it is today. Other
  historical shorteners (`goo.gl/forms`) are out of scope (YAGNI; Google retired
  them).
- **No cookies.** Short links redirect publicly; resolution sends no `Cookie`
  header and does not read the Chrome store. It is a plain unauthenticated GET.
- **Bounded redirect follow.** `http.client` does not auto-follow. `resolve`
  loops: open an HTTPS connection to the current URL's netloc, `GET` its path,
  and if the status is a redirect (301/302/303/307/308) resolve the `Location`
  (which may be relative — join it against the current URL) and repeat. Stop
  when the response is not a redirect, or a hop cap `MAX_HOPS = 4` is reached.
  Return the URL at that point.
- **Validate the destination.** If the resolved URL's host is not
  `docs.google.com` or the path does not contain `/forms/`, raise
  `ResolveError` — a `forms.gle` link that points somewhere unexpected should
  fail loudly, not submit blind. (A short link that 404s, or points at a deleted
  form, surfaces here rather than as a confusing parse error later.)
- **Network out of `parse` stays intact.** Resolution is its own module using
  `http.client` directly; `parse` still makes no network calls.

`ResolveError` is a module-level `Exception` subclass, mirroring
`parse.NotParseable` and `compile.MissingToken`.

### Wiring

Each of the four entrypoints calls `resolve_short_link(args.url)` immediately
after arg-parse and before anything else (before profile resolution, before any
warm connection). On success, if the URL changed, print one line so the operator
sees the real target before it counts:

```
resolved  forms.gle/xxxx -> https://docs.google.com/forms/d/e/FORM_ID/viewform
```

On `ResolveError`, print the reason and exit with the entrypoint's existing
"bad URL / not parseable" code:

- `fire`: `NOT_PARSEABLE` (2)
- `race`: `CONFIG` (7) — matches how `race` already treats a bad `--at`
- `dryrun`: `NOT_PARSEABLE` (2)
- `calibrate`: `CONFIG` (7) — matches its other pre-flight refusals

The resolved URL is then used for everything downstream (the warm connection's
netloc, the GET path, and the `url` passed to `parse.parse`).

### Testing

All offline, against a local `http.server`:

- A handler that 302-redirects `forms.gle`-style paths to a
  `docs.google.com/forms/d/e/ID/viewform` URL. Because `resolve` keys on the
  literal netloc `forms.gle`, the test drives `resolve` through a small seam:
  the redirect-follow loop is factored so the connection factory (host -> a
  connection object) can be injected in tests, letting a local server stand in
  for both `forms.gle` and `docs.google.com`. Production uses the default
  factory (`http.client.HTTPSConnection`).
- Cases: single-hop resolution returns the target; a non-short-link URL is
  returned unchanged and makes no connection; a redirect chain within
  `MAX_HOPS` resolves; exceeding `MAX_HOPS` raises `ResolveError`; a redirect to
  a non-Forms host raises `ResolveError`; a relative `Location` is joined
  correctly.

---

## Feature B — rate-limit probe (E8)

### Problem

`race` polls the form with a GET every `--interval` (default 0.25s) for up to
`--deadline` seconds (default 60). That is up to ~240 GETs to
`docs.google.com` in a minute from one IP. If Google throttles that — HTTP 429,
a `google.com/sorry` captcha interstitial, or silent latency degradation — the
race loses at the moment it matters most, and the failure would look like a
generic network error. The default interval was chosen for responsiveness, not
measured against Google's tolerance. E8 measures it.

### Design

A new tool `tools/probe.py`, structured like `tools/calibrate.py` (sys.path
bootstrap, reuses the pipeline, does not modify `fastform/`).

**Safety — the defining property: the probe only ever GETs.** It never builds or
sends a POST, so it appends **zero** rows to any response sheet. Unlike
`calibrate` (which submits `2xN` real rows and demands `--yes`), the probe is
safe to point at any live form, including one the operator does not own, and
needs no confirmation gate. This must be stated in the tool's docstring and
`--help`.

Behaviour:

1. Resolve profile (same as `race`/`calibrate`: `--profile` or
   `config/profile.toml`; unset -> list accounts, exit `CONFIG`). Read cookies
   live from Chrome — a real `race` poll carries them, so the probe should too
   to be representative.
2. Open **one** warm connection to the form's host and `connect()` — the
   faithful replica of `race`, which polls on a single pre-warmed connection.
3. From a start instant, fire a GET every `--interval` seconds for `--duration`
   seconds. For each GET record `(request_index, elapsed_ms, status, location,
   throttled: bool)`.
4. After the run, print a report and exit `OK`.

**Throttle detection** — a request is flagged throttled if **any** of:

- `status == 429` (Too Many Requests), or
- `status == 403` (Forbidden), or
- a redirect whose `Location` host is `google.com`/`www.google.com` with path
  starting `/sorry` (Google's captcha/abuse interstitial), or
- the body contains a sorry/captcha marker (`b"/sorry/"` or `b"unusual traffic"`
  — both render even on a non-English UI as they are on Google's abuse page), or
- **latency spike:** `elapsed_ms` exceeds `3x` the running median of all
  prior successful (non-throttled) requests in this run. The running median
  needs a small warm-up: the spike rule is not applied until at least 5 prior
  samples exist, so early jitter does not false-positive.

The first four are hard signals (Google actively pushing back); the latency
spike is a soft signal (Google slowing you without an error). The report
distinguishes them.

**Report** (reuses a percentile helper; may share `calibrate`'s by importing it,
or duplicate the tiny function — decided in the plan):

```
probe: 240 GETs at 0.25s over 60.0s to
  https://docs.google.com/forms/d/e/ID/viewform  (account 'Profile 5')

status    200 x238 · 429 x2
latency   p50 631ms · p95 812ms · max 1290ms
throttle  2 hard (first at request #191) · 3 latency-spike
verdict   THROTTLED at 0.25s after ~48s — raise race --interval

```

Verdict logic:

- No hard signals and no latency spikes -> `SAFE at <interval>s over <duration>s`.
- Latency spikes only (no hard signals) -> `SOFT — latency degraded, no hard
  throttle`, with the spike count.
- Any hard signal -> `THROTTLED at <interval>s after ~<seconds to first hard
  signal>s`, suggesting a larger interval (the interval that would have kept the
  hard-signal rate at zero is not computable from one run, so the suggestion is
  qualitative: "raise race --interval").

### CLI

```
-u, --url        (required) the viewform URL to poll (accepts forms.gle via A)
-n, --interval   seconds between GETs (default 0.25, matches race)
-d, --duration   seconds to keep polling (default 60, matches race deadline)
-p, --profile    Chrome profile; overrides config/profile.toml
```

No `--yes`: GET-only means no rows, so no confirmation is warranted.

### Testing

All offline:

- `throttle detection` is a pure function `is_throttled(status, location, body,
  elapsed_ms, running_median, sample_count)` -> bool, tested exhaustively
  against each signal (429, 403, /sorry redirect, body marker, latency spike
  above 3x with >=5 samples, and NOT flagged with <5 samples or within 3x).
- `percentiles` / report rendering tested like `calibrate`'s (pure functions
  over lists and dicts).
- `verdict` selection tested: SAFE / SOFT / THROTTLED from synthetic sample
  lists.
- The polling loop's clock is injected (a `now_fn`/`sleep_fn` seam like
  `race.race_loop`) so a test can drive N iterations deterministically with no
  real time and a fake connection returning scripted responses. No real network,
  no real form.

---

## Non-goals (YAGNI)

- No auto-adjust of `race`'s interval from probe output — the probe reports; the
  operator decides. Wiring probe results back into `race` is not built.
- No resolution of shorteners other than `forms.gle`.
- No POSTs in the probe, ever — not even opt-in. If someone wants POST-latency
  numbers, that is `calibrate`.
- E6 (token/`fbzx` staleness) and E9 (connection survival over hours) remain
  unbuilt; this spec covers E8 only.

## Success criteria

- `resolve_short_link` returns a full `viewform` URL for a `forms.gle` link,
  returns any other URL unchanged with no network call, and raises
  `ResolveError` on a chain that does not reach a Google Forms URL — all proven
  by offline tests.
- All four entrypoints accept a `forms.gle` URL and print the resolved target.
- `tools/probe.py` runs GET-only (no row ever appended), reports status
  histogram + latency percentiles + hard/soft throttle counts + a verdict, and
  its throttle-detection and verdict logic are covered by offline tests.
- `fire` remains exactly one `conn.send`; `race`'s send guards are unchanged.
- Full suite stays green and network-free.

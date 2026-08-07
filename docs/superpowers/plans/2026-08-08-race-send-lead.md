# race `--send-lead` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Add an explicit `-s/--send-lead` flag to `fastform.race` that begins firing at `T − send_lead` instead of `T`.

**Architecture:** One pure helper computes/validates `fire_start` from `(target, send_lead, lead)`; `main` uses it to bound the heartbeat loop. No new module.

**Tech Stack:** Python stdlib, `unittest`.

## Global Constraints

- stdlib only; `unittest` not pytest; no network in tests.
- `fire` untouched; single-shot and `--max-attempts` guarantees intact.
- Default `send_lead = 0.0` → byte-for-byte current behaviour.
- Validation failure exits `CONFIG` (7), matching other pre-flight errors.

---

### Task 1: Pure `compute_fire_start(target, send_lead, lead)` + validation

**Files:**
- Modify: `fastform/race.py` (add function near `parse_target_time`, ~line 61)
- Test: `tests/test_race.py`

**Interfaces:**
- Produces: `compute_fire_start(target: datetime, send_lead: float, lead: float) -> datetime`. Returns `target - timedelta(seconds=send_lead)`. Raises `ValueError` if `send_lead < 0` or `send_lead > lead`.

- [ ] **Step 1: Write failing tests**

```python
class TestComputeFireStart(unittest.TestCase):
    def test_zero_lead_is_target(self):
        t = datetime(2026, 8, 8, 17, 59, 30)
        self.assertEqual(race.compute_fire_start(t, 0.0, 30.0), t)

    def test_positive_lead_moves_earlier(self):
        t = datetime(2026, 8, 8, 17, 59, 30)
        self.assertEqual(
            race.compute_fire_start(t, 0.25, 30.0),
            t - timedelta(seconds=0.25),
        )

    def test_negative_raises(self):
        t = datetime(2026, 8, 8, 17, 59, 30)
        with self.assertRaises(ValueError):
            race.compute_fire_start(t, -1.0, 30.0)

    def test_exceeding_lead_raises(self):
        t = datetime(2026, 8, 8, 17, 59, 30)
        with self.assertRaises(ValueError):
            race.compute_fire_start(t, 31.0, 30.0)
```

- [ ] **Step 2: Run — expect FAIL** (`AttributeError: module 'fastform.race' has no attribute 'compute_fire_start'`)

Run: `python3 -m unittest tests.test_race.TestComputeFireStart -v`

- [ ] **Step 3: Implement** (add after `parse_target_time`)

```python
def compute_fire_start(target: datetime, send_lead: float, lead: float) -> datetime:
    """When to begin firing: target minus send_lead. Firing cannot start before
    the connection is warmed (target - lead), and the lead cannot be negative."""
    if send_lead < 0:
        raise ValueError(f"--send-lead must be >= 0, got {send_lead}")
    if send_lead > lead:
        raise ValueError(f"--send-lead {send_lead} exceeds --lead {lead}")
    return target - timedelta(seconds=send_lead)
```

- [ ] **Step 4: Run — expect PASS**

Run: `python3 -m unittest tests.test_race.TestComputeFireStart -v`

- [ ] **Step 5: Commit** — `git add fastform/race.py tests/test_race.py && git commit`

---

### Task 2: Wire the flag into `main`

**Files:**
- Modify: `fastform/race.py:main` (arg parser ~169; validation after `target` ~198; startup print ~208; heartbeat loop ~210-218)
- Test: `tests/test_race.py`

**Interfaces:**
- Consumes: `compute_fire_start` from Task 1.

- [ ] **Step 1: Write failing tests**

```python
class TestSendLeadCli(unittest.TestCase):
    def test_help_lists_send_lead(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(buf):
            race.main(["--help"])
        self.assertIn("--send-lead", buf.getvalue())

    def test_send_lead_over_lead_exits_config(self):
        # target far in the future so main returns at validation, no real wait.
        future = (datetime.now() + timedelta(hours=1)).strftime("%H:%M:%S")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = race.main([
                "-u", "https://docs.google.com/forms/d/e/ID/viewform",
                "-t", future, "-p", "Profile 1", "-l", "30", "-s", "40",
            ])
        self.assertEqual(code, int(ExitCode.CONFIG))
        self.assertIn("send-lead", buf.getvalue())
```

Note: `-p "Profile 1"` supplies a profile so `main` passes the profile gate and
reaches cookie decryption. If cookie decryption for a nonexistent profile
returns `CONFIG` *before* the send-lead check, reorder so send-lead validation
runs immediately after `parse_target_time` (before cookie load) — validation of
CLI args should not depend on Chrome state. Confirm ordering in Step 3.

- [ ] **Step 2: Run — expect FAIL** (no `--send-lead` in help)

Run: `python3 -m unittest tests.test_race.TestSendLeadCli -v`

- [ ] **Step 3: Implement**

Add to the arg parser (after `--lead`, ~line 169):

```python
    ap.add_argument("-s", "--send-lead", type=float, default=0.0,
                    help="seconds before T to begin firing (default 0.0)")
```

Immediately after the `parse_target_time` try/except block (~line 198), before
cookie load, validate and compute `fire_start`:

```python
    try:
        fire_start = compute_fire_start(target, args.send_lead, args.lead)
    except ValueError as exc:
        print(f"BAD SEND-LEAD: {exc}")
        return int(ExitCode.CONFIG)
```

Update the startup print (~line 208) to include the lead:

```python
    print(f"target {target:%H:%M:%S}  send-lead {args.send_lead}s  "
          f"account {profile!r}  on-unknown={args.on_unknown}  max={args.max_attempts}")
```

Change the heartbeat loop bound from `target` to `fire_start` (~lines 215, 217):

```python
        while datetime.now() < fire_start:
            time_mod.sleep(min(5.0, max(0.0, (fire_start - datetime.now()).total_seconds())))
            if datetime.now() < fire_start:
                conn.heartbeat(heartbeat_path, cookie)
```

Leave `_sleep_until(target - timedelta(seconds=args.lead))` and the
`deadline_at=target + timedelta(...)` expression unchanged.

- [ ] **Step 4: Run — expect PASS**

Run: `python3 -m unittest tests.test_race.TestSendLeadCli -v`

- [ ] **Step 5: Full suite**

Run: `python3 -m unittest discover -s tests -v`
Expected: all green (was 188 + new tests).

- [ ] **Step 6: Commit** — `git add fastform/race.py tests/test_race.py && git commit`

---

### Task 3: Document the flag

**Files:**
- Modify: `README.md` (race flag table ~line 137)

- [ ] **Step 1: Add the row to the race flag table**

```
| `-s, --send-lead` | 0.0 | seconds before T to begin firing |
```

- [ ] **Step 2: Commit** — `git add README.md && git commit`

## Self-Review

- Spec coverage: flag (T2), fire_start arithmetic (T1), validation→CONFIG (T1+T2), startup print (T2), default preserves behaviour (T1 `test_zero_lead_is_target`), docs (T3). ✓
- No placeholders. ✓
- Type consistency: `compute_fire_start(datetime, float, float) -> datetime` used identically in T1 and T2. ✓

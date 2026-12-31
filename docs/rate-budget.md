# Geni rate budget, carried across runs

Geni answers `X-API-Rate-Limit`, `X-API-Rate-Remaining` and `X-API-Rate-Window`
on every API response (Geni's own rate-limit page). When the remaining count
reaches zero, every request is refused until that window ends. Two runs in the
same window therefore compete for one budget: a `plan` that spends it makes the
`run` that follows fail on its first GET with HTTP 429, and nothing says why.

This change makes the budget a first-class, persisted fact.

## What changed

- **The window is recorded in `upload-status.yaml`.** After the target loop, and
  again on a throttle stop, the client writes
  `rate: {limit, window, remaining, reset_at, observed_at}` next to the items.
  That file is already committed and pushed back to the private repo, so the
  next container - a plan, an upload, or a retry - starts from the real
  remaining budget instead of an empty guess.
- **The window's end is recorded, not just its exhaustion.** Any response that
  carries `X-API-Rate-Window` sets `reset_at` to now + window, which is an upper
  bound (a window cannot end later than that) even when the run joined it
  part-way through. A 429 records the same thing from its own cooldown, with
  `remaining` set to zero, so a run that was told "too many requests" always
  leaves that fact behind - even when Geni sent no rate headers with it. Without
  this a partly spent window was never checked and the next run walked straight
  into the same refusal.
- **A run that cannot fit is refused before its first request.** `plan` and
  `run` both call `ensure_rate_budget()`: if the recorded `reset_at` is still in
  the future and `remaining` is smaller than the conservative estimate for this
  manifest, the run stops with exit 7 and prints when the window resets. A
  refusal costs no request, so it can be retried freely after that time.
- **A restored window also sets the pace.** The interval derived from the
  recorded `window / limit` replaces the default before the second request, so a
  run that starts inside a partly spent window does not open at full speed.
- **A bare remaining count is recorded too.** A response can carry
  `X-API-Rate-Remaining` with no window header; the count is stored, and no
  cooldown is invented for it, so the next run knows what is left without being
  told to wait for a window nobody observed.
- **Pacing carries jitter.** The interval derived from
  `window / limit` now gets up to 20% of jitter on top, so a retry or a second
  job does not line up on the same second.
- **A 429 cooldown prefers `Retry-After`.** When Geni sends `Retry-After`, that
  is the cooldown recorded; otherwise `X-API-Rate-Window`; otherwise 15s. The
  standing rule is unchanged: a 429 still stops the run with no automatic
  retry.
- **Fewer GETs per run.** A target whose manifest lists no photos no longer
  spends a GET listing its photos, and each target's identity is verified once
  per run instead of once per item that tags it.

## Estimate

`estimate_calls()` counts, per target: two identity GETs (profile and the guid
fallback), one listing per non-empty kind, and add + tag + tag readback per
item, plus two per extra tag target. It is deliberately conservative: refusing
a run that would just have fitted is cheap, discovering the shortfall as a 429
after a deployment approval is not.

## What this does not do

- It does not retry a 429. Stop-on-throttle stays; a retry is a fresh,
  deliberate attempt.
- It does not reserve budget. Two runs started at the same moment still race;
  the upload workflow's `geni-upload` concurrency group is what serialises them.
- It cannot see requests made outside this tool (for example a browser session),
  so the recorded `remaining` is a floor, not a total.

## Testing

`tests/test_rate_budget.py` covers the estimator, the refusal, the round trip
through the status file, a partly spent window, jitter bounds, the `Retry-After`
preference, the stop-on-throttle rule, the skipped empty-kind listing, the
single identity GET per target, the 429 round trip when the response carries no
rate headers, the skipped-versus-used pair that warns only when a kind that has
sources is missing its listing, pacing restored from a recorded window, a bare
zero remaining recorded without inventing a cooldown, the remaining count
recorded when the window header is absent, and exit 7 through `main` when the
budget refuses the run. No test makes a Geni request.


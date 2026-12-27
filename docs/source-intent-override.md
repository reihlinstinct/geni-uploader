# One-shot operator decision for an unknown source create

Use ordinary reconciliation first. A lost response leaves the original create
intent intact and unknown. A tagged-list miss, a recent-upload miss or even a
complete listing miss is not proof that the request failed. If an exact object
is found, stop and reconcile that object instead. Never remove intent markers.

The executor's `run --resolve-intent-override SHA256` is a separate opt-in for a
single URL-backed document, with no photos or files. Normal RUNs cannot use an
instruction just because it exists in the data repo. Do not use the option in a
hosted workflow until the new image digest has passed the normal release and
image pin checks, and that workflow explicitly passes the option only inside the
existing protected write job with a fresh operator approval.

- The private data commit pins the unchanged manifest, journal, and bounded
  `resolve-intent-override.json` alongside them. The workflow pins that commit
  and the operator supplies the SHA-256 of the exact JSON bytes as the direct
  dispatch input. Reusable workflow callers cannot supply it. Its fields are:
  - `operation`: `resolve-intent-override`.
  - `manifest_sha256`: digest of the unchanged manifest bytes.
  - `journal_record_sha256`: SHA-256 of the exact v1 item's canonical JSON
    (`sort_keys=True`, `ensure_ascii=True`, separators `(',', ':')`).
  - `expected_account`: the verified numeric OAuth account profile ID.
  - `approval_record_sha256`: digest of `resolve-intent-approval.age`, a bounded
    encrypted record of the decision and the evidence shown to the operator.
    Both files, the manifest and the journal must be tracked and clean at the
    pinned commit. Keep decision text and private evidence out of public logs,
    inputs, and the code repository. This digest is an audit pointer, not an
    authentication substitute for the protected deployment approval.
  - `decision`: `accept_duplicate_risk_for_one_attempt`.
  - `observation`: `not_observed_in_partial_lists` or
    `not_observed_in_complete_lists`. Neither is proof of absence.
  - `approved_at`, `expires_at`: UTC epoch seconds; the reviewed approval can be
    valid at most six hours. Use a fresh decision after expiry.
- The source, OAuth account, target identities and journal binding must match.
  A possible tagged match or unavailable primary listing stops the override.
  Use a fresh local state directory, as in the hosted container. A reused
  state with earlier work can stop the override; do not clear the repo journal.
- Before the second POST the repo must durably record the new decision under
  `intent_override` with a unique attempt ID and `previous_outcome: unknown`.
  The original intent is preserved. A rejected push or expiry stops the request;
  after the consumption checkpoint there is no reuse, even if the process dies
  before it can send the POST. If `acknowledged_object_id` is present, the
  second request returned that object ID; tag/readback still matter. If it is
  absent after consumption, the second POST may not have been sent, or its
  response may have been lost. Treat that as unresolved and reconcile manually,
  never with a third create.
- After any consumed attempt, inspect both the prior intent and the second run
  for intended success and duplicates. Record the observation against the
  consumed attempt, with an exact document ID for any match where available.
  Treat a missing or incomplete result as such; report possible cleanup to the
  operator. The uploader does not delete duplicates.

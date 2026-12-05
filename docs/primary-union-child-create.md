# Primary exact-union child consumer

Engineering preparation only. This change adds no environment, secret, permission,
config, token or dispatch. Existing primary household and secondary union consumers
remain unchanged. There is no correction, move, delete, merge, surname-edit, source
upload or credential refresh path. Issue #894.

The new workflow is `.github/workflows/primary-union-child-create.yml`, backed by
`geni_uploader.runners.primary_union_child_create`. It requires an independently
protected `primary-union-child-create` environment, exact master SHA, first dispatch
attempt by the expected actor, required separate human reviewer, self-review
prevention, no admin bypass, only master deployment policy, encrypted debug evidence,
exact config hash and private source hash. Missing protection blocks execution.
Do not provision that environment merely because this code is merged.

The config validator is the existing primary exact-package validator, reused without
global mutation. The primary custody reader verifies owner identity and the matching
finalized bundle/token. Ready custody is normally required. The existing exact
package permission branch requires its separately approved exact owner, plan,
executor, source commit/path and expiry plus an explicit confirmation; it does not
upgrade custody, make a source package ready or grant any other run. No secondary
credential is read and no credential substitution or refresh is permitted.

The private plan uses the union child model, with mandatory `declared_children`,
positive exact count, mode child, explicit existing target union and strict two-parent
baseline. The live union read must match the target pair before the first send.
Transport is POST to that exact union's add-child route, never profile/add-child.
Each decoded raw ACK is encrypted before interpretation; a union-shaped, malformed
or lost ACK stops. A profile ACK must be followed by exact profile payload, private,
living, unclaimed, description, reciprocal family and union/anchor graph proof.
A pending latch and per-child before/consume/ack/final sequence prevent advancing on
an unresolved create. There is no retry. Existing immutable consume marker semantics
are shared with the older models and do not depend on workflow, union or expiry.

A changed payload, such as adding surnames, changes a marker. Marker absence for a
changed payload is NOT evidence that the person does not already exist. A new package
must reconcile ALL prior old/new before/consume/ack/final records, exclude every
already-created person regardless of payload hash, and read the live baseline after
any manual repair signal. Never include an existing profile in a create package.
Preparing or merging this entrypoint does not authorize replaying any prior package.

## Vendor contract caveats

Official endpoint reference: https://www.geni.com/platform/developer/help/api?path=union/add-child
The endpoint targets a union. The current reference does not fully specify bilingual
names support and has inconsistent profile/union response descriptions. A prior
consumer exists, but this document does not claim particular prior payloads were
verified. Exact locale behavior and a profile-shaped response remain required runtime
proofs; do not relax checks or try another route if the API differs.

## Environment and invocation surface

`PRIMARY_UNION_CONFIG_JSON` is private `PRIMARY_UNION_CHILD_CREATE_JSON` secret bytes.
`PRIMARY_UNION_CONFIG_SHA256` pins those exact bytes.
`PRIMARY_UNION_EXECUTOR_SHA` pins the reviewed master executor commit.
`PRIMARY_UNION_CONFIRM` is `CREATE_APPROVED_PRIMARY_UNION_CHILDREN`.
`PRIMARY_UNION_EXISTING_CONFIRM` is empty normally, or
`USE_EXISTING_PRIMARY_FOR_EXACT_PACKAGE` with a separately approved exact permission.
`PRIMARY_UNION_DEBUG` must be 1 or true.
`PRIMARY_UNION_OUTPUT_DIR` must be a fresh absolute encrypted-evidence directory.
`PRIMARY_UNION_TREE_PAT` is the narrowly scoped private evidence writer, not a Geni token.
`GENI_ACCESS_TOKEN` and `GENI_OAUTH_REFRESH_BUNDLE` are the existing primary identity
and finalized custody bundle, not secondary credentials.

Before activation: independent exact-head review and green hosted checks, exact
new private source/config preview and effect authority, current owner and family
reads, prior-effect reconciliation, separately verified environment protection and
short-lived writer cleanup plan. Live execution is a separate protected approval.


## Exact birth dates (issue #897)

The primary consumer alone opts into optional `birth: {date: {year, month, day}}`.
All three values must be integers, not booleans or numeric strings, and form a
real Gregorian calendar date. Approximate, partial and ranged input, locations,
arbitrary event fields and every other event type remain rejected. The legacy
household and secondary union entrypoints retain their date-rejecting defaults.
No existing profile update route is added.

Preserve the original calendar date and source attribution in the reviewed
bilingual description and private package provenance. A conversion is a derived
value, not independent verification of the family report. Resolve calendar,
year and evening rules before building the exact package. Do not replace a
source date with the date a calendar reminder happens to fall on.

The primary scoped GET field set requests birth explicitly. The isolated POST
edge encodes the already validated date digits as bracketed form strings, using
the unchanged shared encoder. Readback requires matching integer year/month/day,
no approximation or range, and no end-date qualifiers. Display-only event name
and formatted date do not require textual equality. Missing, changed or
ambiguous birth readback stops before another send; no date repair or retry is
attempted. Raw ACK encryption, exact union/family proofs and the pending latch
are unchanged. Synthetic tests prove the admitted wire shape and stop behavior;
they are not evidence of live API acceptance.

Adding dates or provenance changes payload hashes. Reconcile old and revised
consume/receipt markers and live existing people before every revised plan.
Changed payloads never authorize recreating an existing person. Date-inclusive
packages need their own exact preview approval and new protected executor pin.

Official event/date references:
- https://www.geni.com/platform/developer/help/api?path=event
- https://www.geni.com/platform/developer/help/api?path=date
- https://www.geni.com/platform/developer/help/api?path=union/add-child

## Deceased profiles (opt-in, primary models only)

The primary partner and primary union-child models accept `is_alive: false` for new entries. `public` must still be false and `is_alive` must be a bool. The legacy secondary models stay living-only. Created profiles are verified with the same `is_alive` value. No death date or place is accepted here; birth-date rules are unchanged.

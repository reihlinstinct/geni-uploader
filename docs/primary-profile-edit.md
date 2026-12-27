# Primary profile edit + parent-pair consumer

Engineering preparation plus one intentional manual entry point. This change
adds no environment, secret, config or token, and makes no write, admin
or repository-level permission change. It adds a deliberate
workflow_dispatch trigger on the new workflow: dispatching is the only way to
run the consumer, and every dispatch is gated by the independently protected
primary-union-child-create environment (required separate human reviewer,
self-review prevention, no admin bypass, master-only deployment policy), by
exact master SHA and expected-actor first-attempt checks in the job condition,
by the exact config and private source hashes, and by the immutable consume
latch that makes each approved package single-use. Merging this change never
runs it. Existing primary household, union child and source consumers remain
unchanged. There is no correction, move, delete, merge, surname-edit, source
upload or credential refresh path.

The new workflow is `.github/workflows/primary-profile-edit.yml`, backed by
`geni_uploader.runners.primary_profile_edit`. It reuses the independently
protected `primary-union-child-create` environment: exact master SHA, first
dispatch attempt by the expected actor, required separate human reviewer,
self-review prevention, no admin bypass, only master deployment policy,
encrypted debug evidence, exact config hash and private source hash. Missing
protection blocks execution.

The config validator is the existing primary exact-package validator, reused
without global mutation. The primary custody reader verifies owner identity and
the matching finalized bundle/token. Ready custody is required. No secondary
credential is read and no credential substitution or refresh is permitted.

The private plan holds one to six sequential entries of two kinds.
`update_basics` writes an exact subset of `about_me`, `birth` and `death` to one
existing private profile; every field to be written must still read back empty
before the send, so the consumer never overwrites existing values. `add_parent`
creates one parent of an exact in-graph anchor, either starting a root parent
pair when no parent union exists yet, or joining the pair created by an earlier
entry in the same package via `parent_union: {from_entry: <key>}` with the
opposite gender. Unknown life status is rejected on primary creates.

Transport is POST to the exact profile's update-basics or add-parent route,
never any other route. Each decoded raw ACK is encrypted before interpretation;
a malformed, error or lost ACK stops. An update ACK must be followed by exact
field readback with integer date parts, no approximation or range qualifiers.
A parent ACK must be followed by exact profile payload, reciprocal family and
union graph proof; the newly created union becomes readable only after it
appears inside an admitted immediate-family read of an in-scope profile.
A pending latch and per-entry before/consume/ack/final sequence prevent
advancing on an unresolved send. There is no retry. Immutable consume marker
semantics are shared with the older models and do not depend on workflow or
expiry; markers carry the `primary-profile-edit-consumed-v1-` prefix.

A changed payload changes a marker. Marker absence for a changed payload is NOT
evidence that the person does not already exist. A new package must reconcile
ALL prior old/new before/consume/ack/final records, exclude every
already-created person and every already-written field, and read the live
baseline after any manual repair signal. Never include an existing value in an
edit package. Preparing or merging this entrypoint does not authorize replaying
any prior package.

## Vendor contract caveats

Official endpoint references:
- https://www.geni.com/platform/developer/help/api?path=profile/update-basics
- https://www.geni.com/platform/developer/help/api?path=profile/add-parent
- https://www.geni.com/platform/developer/help/api?path=event
- https://www.geni.com/platform/developer/help/api?path=date

The update-basics reference documents about_me, birth, death, baptism, burial,
cause_of_death and names; this consumer admits only about_me, birth and death,
with exact Gregorian year-only or full dates and small text locations. No circa
or range input is accepted and none is tolerated on readback. Exact response
shapes remain required runtime proofs; do not relax checks or try another route
if the API differs.

## Environment and invocation surface

`PRIMARY_EDIT_CONFIG_JSON` is private `PRIMARY_PROFILE_EDIT_JSON` secret bytes.
`PRIMARY_EDIT_CONFIG_SHA256` pins those exact bytes.
`PRIMARY_EDIT_EXECUTOR_SHA` pins the reviewed master executor commit.
`PRIMARY_EDIT_CONFIRM` is `EDIT_APPROVED_PRIMARY_PROFILE_EDITS`.
`PRIMARY_EDIT_DEBUG` must be 1 or true.
`PRIMARY_EDIT_OUTPUT_DIR` must be a fresh absolute encrypted-evidence directory.
`PRIMARY_EDIT_TREE_PAT` is the narrowly scoped private evidence writer, not a Geni token.
`GENI_ACCESS_TOKEN` and `GENI_OAUTH_REFRESH_BUNDLE` are the existing primary identity
and finalized custody bundle, not secondary credentials.

Before activation: independent exact-head review and green hosted checks, exact
new private source/config preview and effect authority, current owner and family
reads, prior-effect reconciliation, separately verified environment protection
and short-lived writer cleanup plan. Live execution is a separate protected approval.

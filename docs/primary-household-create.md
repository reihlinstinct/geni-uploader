# Separate primary household create consumer

Refs #889. This is a new protected entry point for the unchanged household create
model, not a credential substitution in the existing secondary workflow. No live
run, environment provisioning, OAuth, custody promotion or secret migration is
part of this change. Development and merge are not approval to create people.

By default the primary bundle must be the exact finalized primary upload-ready
form with its owner equal to the private config. The separately bound existing
primary permission described below also admits finalized primary custody, without
changing that historical attestation. Secondary, pending, wrong-owner or malformed
input stops before private source access or vendor creation. Provider write scope
remains UNPROVED. Real read-only versus read+write OAuth links remain separate work.

A distinct `primary-household-create` environment must be separately configured
and live-verified: sole human reviewer, no self-review or admin bypass, custom
master-only branch policy. No existing environment credentials are moved.
The consumer independently checks current run SHA, actor, attempt1, workflow and
live environment rules before other I/O. Workflow dispatch pins executor and raw
private config hash. Expiry is at most one hour away. The environment must have
no primary token/bundle shadow from a different account. Live token-self and
explicit owner checks precede profile effects in the unchanged core protocol.

Only GENI_ACCESS_TOKEN is passed to the bounded vendor. There is no secondary
fallback, refresh or retry. The old secondary consumer remains unchanged.
The existing private source loader, canonical plan hash, exact config/plan
matching, immutable consumption markers, encrypted receipts, closed route
transport and post-create proofs remain in use. New private names distinguish
the create config from read configs. Private evidence writer access is required.

An exact plan permits one new partner in a new union or1-4children at an exact
two-parent union. Only the primary partner mode may carry an optional exact birth date and an
optional exact death date, each independently pinned in the approved payload and read
back after creation. Child dates remain rejected here; the separate exact-union child
consumer owns that opt-in.
No merge, existing-profile/fact edit, photos, email or
invitation is added. Bilingual payload, living/private status, complete visible
anchor graph, boundary edges and each risk acceptance must be part of the exact
reviewed package. Full visibility is never asserted. Partial or uncertain sends
stay consumed and require separate read-only reconciliation, never replay.

## Qualification and eventual execution

Synthetic tests invoke the actual new entry point through real private-source
decoding, the primary credential constructor, inherited transport and core
post-create proofs. They also prove fail-closed custody, envelope, owner and hash
mismatches. These are offline proofs, not live scope or provider-behavior proof.

Before an actual run: independent exact-head review, green tests, normal signed
merge, protected environment qualification, primary-ready custody qualification,
exact private package audit and user approval, then one dispatch and the user's
protected deployment approval. Inspect decrypted receipts and final graph before
claiming completion. Current custody-only credentials remain blocked by design.
Do not ask the user to reconnect merely because this code exists.

## Fixed environment inputs

PRIMARY_CREATE_CONFIG_JSON comes from the private PRIMARY_HOUSEHOLD_CREATE_JSON
secret. PRIMARY_CREATE_CONFIG_SHA256 pins its raw bytes.
PRIMARY_CREATE_EXECUTOR_SHA equals the reviewed run SHA. PRIMARY_CREATE_CONFIRM
is CREATE_APPROVED_PRIMARY_HOUSEHOLD. PRIMARY_CREATE_DEBUG is1ortrue.
PRIMARY_CREATE_OUTPUT_DIR is a fresh absolute encrypted-evidence directory.
PRIMARY_CREATE_TREE_PAT is the private evidence writer, not a Geni token.
These are fixed workflow bindings, not caller-selected credential destinations.


## Exact existing-primary permission (#892)

A user may explicitly authorize the already stored primary credential for an
exact household package without repeating OAuth. This is a new consumer-only
admission branch, not an attestation promotion or a provider-scope claim.
Historical custody attestation is preserved unchanged in every receipt. Old
upload consumers still reject custody-only credentials. Secondary, legacy,
pending, contradictory and wrong-owner bundles remain refused.

The optional private config field `existing_primary_permission` has exactly
schema1, kind `existing-primary-exact-household-v1`, owner, plan_sha256,
executor_sha, expires_at and source_message_id. Owner/plan/expiry must equal the
outer config. Executor must equal the live run SHA. The source message reference
records the original authenticated user permission; it is provenance, not a
cryptographic proof of authorship or of approval of the eventual package.
Operators must recover and verify that original permission, separately present
the exact plan and risks, and obtain exact package approval before dispatch.
The protected sole-human deployment approval remains separately mandatory.

The workflow binds PRIMARY_CREATE_EXISTING_CONFIRM from its optional
existing_primary_confirm input. The value must be exactly
USE_EXISTING_PRIMARY_FOR_EXACT_PACKAGE when this field exists, and empty when
it does not. The entire private config hash binds this permission, while the
plan hash binds the immutable source. Missing/mismatched confirmation, owner,
plan, executor or expiry fails before private source access. No bundle/secret is
rewritten by this path. Ready-only behavior is unchanged without the field.
Live owner checks, unknown-merge and hidden-duplicate risk decisions, graph and
boundary-edge checks, consumption markers, no-retry receipts and post-create
proofs remain unchanged. The code does not independently prove provider write
scope, does not refresh and does not fall back to another credential.

## Optional exact partner birth date

A primary partner entry may include `birth: {date: {year: 2004, month: 2, day: 29}}`
with exactly three integer calendar fields. Partial dates, booleans, strings,
impossible dates, approximate/ranged dates, locations and extra birth fields
are refused. Existing undated payloads and their consumption markers stay
unchanged. The legacy secondary household consumer remains date-rejecting.

The primary adapter requests birth in profile readback only for a dated plan.
The existing form encoder sends bracketed birth date fields with string values;
the private approved payload and plan hash still bind integers. Raw decoded ACK
is saved into encrypted evidence before interpreting its ID. Verification needs
an exact integer readback with no circa, range or end-date semantics, plus the
same privacy, claimed-state, reciprocal edge and new-union proofs as before.
A mismatched or missing birth leaves the consumed operation held, never retried.

This code is not an approval of a person's name, date, private package or create.
The source date and any calendar conversion belong in the exact package preview.
All existing custody, actor, executor, expiry, environment and human approval
gates remain mandatory. No workflow, protected environment or secret changes
are needed or authorized by this support.

## Deceased profiles (opt-in, primary models only)

The primary partner and primary union-child models accept `is_alive: false` for new entries. `public` must still be false and `is_alive` must be a bool. The legacy secondary models stay living-only. Created profiles are verified with the same `is_alive` value. No death date or place is accepted here; birth-date rules are unchanged.

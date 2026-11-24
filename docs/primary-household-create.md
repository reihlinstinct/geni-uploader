# Separate primary household create consumer

Refs #889. This is a new protected entry point for the unchanged household create
model, not a credential substitution in the existing secondary workflow. No live
run, environment provisioning, OAuth, custody promotion or secret migration is
part of this change. Development and merge are not approval to create people.

The primary bundle must be the exact finalized primary upload-ready form with
its owner equal to the private config. Custody-only, secondary, pending, wrong
owner or malformed input stops before private source access or vendor creation.
The consumer does not change the bundle. Its token's provider write scope remains
UNPROVED. Real read-only versus read+write OAuth links remain separate work.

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
two-parent union. No merge, existing-profile/fact edit, dates, photos, email or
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

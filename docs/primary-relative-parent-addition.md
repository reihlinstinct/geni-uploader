# Separate primary relative parent addition consumer

Refs the primary household create consumer and the secondary relative parent
addition. This is a new protected entry point for the unchanged bounded
relative-parent model, not a credential substitution in the existing secondary
workflow. No live run, environment provisioning, OAuth, custody promotion or
secret migration is part of this change. Development and merge are not approval
to add a parent.

The primary bundle must be the exact finalized primary upload-ready form with
its owner equal to the private config, or the separately bound existing primary
permission (`existing-primary-exact-relative-parent-v1`, distinct from the
household grant kind) may admit finalized primary custody for one exact
package. Secondary, pending, wrong-owner or malformed input stops before
private source access or vendor creation. Provider write scope remains
UNPROVED.

The run binds to the existing `primary-household-create` environment and
independently checks current run SHA, actor, attempt 1, workflow path and the
live environment rules (sole human reviewer, no self-review, no admin bypass,
custom master-only branch policy) before other I/O. Workflow dispatch pins
executor and raw private config hash. Expiry is at most one hour away. Live
token-self and explicit owner checks precede profile effects in the unchanged
core protocol.

Only GENI_ACCESS_TOKEN is passed to the bounded vendor. There is no secondary
fallback, refresh or retry. The old secondary consumer remains unchanged. The
existing private source loader, canonical plan hash, exact config/plan
matching, immutable consumption markers, encrypted receipts, closed route
transport and post-create proofs remain in use. Private evidence writer access
is required.

An exact plan permits one new parent at a pinned relative anchor reached
through a pinned owner-relative path. Unknown life status stays explicit
locally and is omitted from vendor fields, never asserted. No merge,
existing-profile edit, dates, places, partner or sibling creation, invite,
email, adopt/foster or automatic repair. Bilingual payload, complete visible
anchor graph, whole-union path baselines and each risk acceptance must be part
of the exact reviewed package. Full visibility is never asserted. Partial or
uncertain sends stay consumed and require separate read-only reconciliation,
never replay.

## Fixed environment inputs

PRIMARY_RELATIVE_PARENT_CONFIG_JSON comes from the private
PRIMARY_RELATIVE_PARENT_ADDITION_JSON secret.
PRIMARY_RELATIVE_PARENT_CONFIG_SHA256 pins its raw bytes.
PRIMARY_RELATIVE_PARENT_EXECUTOR_SHA equals the reviewed run SHA.
PRIMARY_RELATIVE_PARENT_CONFIRM is CREATE_APPROVED_PRIMARY_RELATIVE_PARENT.
PRIMARY_RELATIVE_PARENT_EXISTING_CONFIRM is the optional
USE_EXISTING_PRIMARY_FOR_EXACT_PACKAGE confirmation for the exact permission
branch. PRIMARY_RELATIVE_PARENT_DEBUG is 1 or true.
PRIMARY_RELATIVE_PARENT_OUTPUT_DIR is a fresh absolute encrypted-evidence
directory. PRIMARY_RELATIVE_PARENT_TREE_PAT is the private evidence writer,
not a Geni token. These are fixed workflow bindings, not caller-selected
credential destinations.

# Protected source approval workflow

Issue #691. Separate from the unchanged user-only source workflow.

## Contract

Automation dispatches one plan or one upload, each as a new run requiring the
existing master-only protected environment and human reviewer. No bypass,
rerun, schedule, pull-request trigger, automatic upload or retry. Dispatch
inputs contain only mode, executor SHA, configuration SHA256, prior plan run
ID and fixed confirmation. All source identifiers remain in a separate
private environment secret. The existing pinned container is reused; no new
Geni client or token leaves GitHub.

## Checking GitHub's native approval flow without an upload

Use the separate `Geni approval flow probe (no package)` workflow. Its
`source-approval-probe-only` concurrency group is independent of the
`geni-upload` group used by the production PLAN and RUN workflows. It does
not take a package identifier, PLAN run ID, or any credential-related input.

Before enabling this probe, the repository administrator must provision and
read back the dedicated `source-approval-probe` environment: only `master`,
normal human review by `reihl`, self-review prevented, admin bypass disabled,
and no environment secrets or variables. Do not change `father-create` or
any production settings. GitHub can otherwise create an unprotected missing
environment automatically. Keep the repository variable
`SOURCE_APPROVAL_PROBE_READY_SHA` unset until that readback is complete, then
set it to the exact reviewed current `master` SHA for this test. If the value
is absent or mismatched the deployment job is skipped. Check the dedicated
environment again immediately before dispatch, and clear the variable after
the test. This variable is an operator attestation, not an API policy check.

From the authorized repository owner account, dispatch a first-attempt run
on `master` with that same SHA as `executor_sha` and `CHECK_GATE_ONLY` as
`confirm`. Look for the `Approval flow probe (no upload)` job waiting for
human review in the dedicated environment. If approved, the job prints one
fixed line; it has no secret reference, package, checkout, container, or
network command. Stop and investigate if it is skipped or starts without
waiting. A waiting run proves that a native approval can be queued on this
isolated probe. It does not prove `father-create` itself, package custody,
Geni access, or upload success.

An HTTP 403 at GitHub dispatch does not mean Geni refused an upload. Record the
HTTP status, provider request ID if available, and a safe description of the
provider error. Check for a run before retrying after any ambiguous result.
Use the normal owner dispatch form or verified repository Actions-write
authority; do not change reviewers, branch rules, presets, or credentials to
make a diagnostic pass. A real package still needs its own bound PLAN and
its own first-attempt upload approval.

## Immutable package

Private JSON fields: schema, private_repo_url, private_ref, private_expect_sha,
manifest_path and recipient. Canonical JSON SHA256 is the public package pin.
Reject unknown fields, unsafe repository/ref/path/recipient values and missing
pins. Before the container starts, validate automation actor, master, first
attempt, exact executor SHA and package digest. Check the protected environment
still has required human review, prevents self-review, forbids administrator
bypass and allows master only. No environment settings are changed by a run.

## Plan to upload

Plan confirmation is PLAN_SOURCES. Upload confirmation is UPLOAD_SOURCES and
requires a successful prior plan from this separate workflow, first attempt,
same exact executor and package digest, dispatched by the automation account,
within 24 hours. The prior run's fixed hash-only run name binds mode/package;
GitHub run metadata must match. Each plan admits only one upload dispatch, including failed, rejected or uncertain attempts. Serialized source concurrency checks the workflow history before starting a container; a truncated or over-limit history stops. A fresh plan is needed after any prior upload dispatch. A successful process is necessary, not enough:
the human reviews decrypted identity, listing, duplicate/blocked state and
safe-to-run result before separately approving the upload deployment. Plan
approval never approves upload. A moved source branch fails its exact SHA
check; stop and prepare/review a fresh package and plan. Source status commits
may move the branch after upload; no blind repin or rerun.

## Output and effects

Mount temporary token files read-only, use the existing container's source
loader and exact git SHA check, capture all stdout/stderr privately, and never
publish raw exceptions or identifying values. Encrypt captured output and
plan report to the package recipient, retain encrypted artifacts for one day,
and remove temporary plaintext in an always step. Do not commit log files
back to the source branch: a plan must not invalidate its own data pin.
Container failures still preserve encrypted evidence and fail the job.
Uncertain writes require evidence review, not retry. Source documents only;
no profile edit, details repair, fact changes or invitations in this route.

## Tests

Synthetic tests kill actor/ref/attempt/executor/config/mode/confirmation and
prior-plan identity/hash/age/result gates. Test private values never enter
public output, container image digest is fixed, secrets are not CLI values,
plan/run remain separate human approvals, failed container evidence is
preserved, original user-only workflow is byte-for-byte unchanged, and no
runtime network or dispatch happens in tests. Independent exact-head review
and green CI precede signed normal merge. Live execution still needs exact
owner authority and the human deployment approval.

## Environment

SOURCE_EXECUTOR_SHA and SOURCE_CONFIG_SHA256 bind exact code/package.
SOURCE_MODE is plan or run; SOURCE_CONFIRM is PLAN_SOURCES or UPLOAD_SOURCES.
SOURCE_PLAN_RUN_ID is empty for plan and the reviewed prior plan ID for run.
SOURCE_PACKAGE_JSON comes from PROTECTED_SOURCE_PACKAGE_JSON_V2. SOURCE_TREE_PAT
and GENI_ACCESS_TOKEN fill temporary read-only token mounts. SOURCE_TEMP is a
new absolute runner directory. GITHUB_TOKEN reads only current/prior run and
environment protection metadata. Workflow-provided GITHUB_REPOSITORY,
GITHUB_EVENT_NAME, GITHUB_REF, GITHUB_ACTOR, GITHUB_TRIGGERING_ACTOR,
GITHUB_RUN_ATTEMPT, GITHUB_SHA and GITHUB_RUN_ID are independently checked.

## Secret custody and runtime setup gate

Before any dispatch, the operator must verify PROTECTED_SOURCE_PACKAGE_JSON_V2,
FAMILY_TREE_PAT and GENI_ACCESS_TOKEN exist in father-create environment
secrets, not rely on repository-level fallback. GitHub expressions do not
expose a secret's scope, so this is an explicit pre-dispatch setup check,
not a claim that the job can distinguish fallback values. None of these
three environment secrets has been installed by this implementation.
Missing setup is a hard live-use blocker; never dispatch to test it.
Source credentials must be copied from an authorized saved secret through
the approved secret-sync route, without printing or passing values in chat.

The shared geni-upload concurrency is deliberate: both source workflows
must not race on status or duplicate listing. The existing workflow remains
unchanged. Containers explicitly run as uid0 inside Docker; host token files
remain0600 and directories0700. A no-secret CI smoke uses the exact pinned
production container with network disabled to prove token readability and
plan-directory writes. It makes no Geni request.

## Test contract follow-up

Issue #693: expression normalization must preserve every character inside
single-quoted GitHub expression literals, including doubled-quote escapes.
Only whitespace outside literals may be removed. Artifact checks normalize
action-reference casing before classifying all upload-artifact steps.
Negative synthetic mutations cover changed literal whitespace and mixed-case
extra plaintext uploads. Runtime and workflow permissions are unchanged.

## Primary repository pair aliases (#863)

The existing dispatch path remains the only caller and retains its run name,
actor, exact executor/package, same-workflow PLAN and one-use checks. It calls
`protected-source-executor.yml` by a local same-commit path. The caller has no
environment and passes only the repository primary token and refresh bundle as
`PRIMARY_SOURCE_TOKEN` and `PRIMARY_SOURCE_BUNDLE`. The reusable executor has
no direct dispatch trigger. Its actual operation remains behind `father-create`
human deployment review. The operator starts the prepared operation; the human
approves the deployment. PLAN approval does not approve RUN.

The new aliases prevent the old environment `GENI_ACCESS_TOKEN` from silently
replacing the repository primary token. The old environment credential stays
untouched for other workflows. No credential copy, secret deletion, OAuth
change, privileged writer or new permission is part of this route. The private
package and source-repository credential still use the existing environment
secrets. The earlier setup requirement for an environment `GENI_ACCESS_TOKEN`
is superseded for this route only: the required primary pair is the explicitly
mapped repository pair, not environment fallback.

Immediately before BOTH PLAN and RUN dispatch, inspect the complete live
`father-create` environment secret-name list through the authenticated setup
identity, with bounded pagination and failure on unavailable/truncated results.
Neither alias may exist there, case-insensitively. A collision means stop and
investigate, never delete it automatically. Also verify the package and source
PAT environment entries, current protected environment policy and exact code
qualification. Do not assume `GITHUB_TOKEN` can list environment secrets. There
is no runtime secret-name inspection and no metadata credential is injected.
This is an operator setup gate, not an atomic guarantee: an administrator can
change environment configuration after inspection. Exact-head review, explicit
mapping and observed alias absence are the provenance evidence; they do not
prove origin against concurrent administrator changes.

Both PLAN and RUN require a nonempty exact finalized primary bundle with the
explicit `pinned-primary-upload-ready-v1` policy, upload readiness true and
storage-only false. Empty, malformed, pending, legacy unattested and custody-only
bundles stop before temporary credential files or a container are created. The
existing custody validator checks every attestation field and binds the exact
alias token live to its attested owner. That same unchanged token is mounted
for the uploader. Old environment variable names cannot rescue a missing alias.
This closes the previous gap where read-only PLAN did not check RUN readiness.
Unknown merge status remains unknown, not false. An approved connection/readiness
flow and the human's separate execution approval are still required.

Repository secrets are resolved when a run queues, environment secrets when a
job starts. Reconnect or partial-write races are not claimed atomic: pending
bundle fields and owner mismatches fail closed, but owner binding alone cannot
prove two tokens for the same owner came from one OAuth transaction. Reinspect
connection metadata immediately before dispatch and stop if a connection write
is in progress or uncertain. Never manufacture or edit an attestation to pass.

## Unattended read-only preparation (#867)

The owner approved hosted nonwriting tests without a deployment click. The same
fixed dispatch caller now has disjoint jobs: PLAN uses a local reusable
`source-plan-executor.yml` without an environment; RUN uses the existing
protected executor and still requires the human deployment review. No global
environment rule is changed. Earlier references above to human PLAN deployment
approval are superseded for this route only. The caller path/run title and
workflow identity remain unchanged.

The PLAN callee has only executor SHA and package digest inputs, not a mode,
confirmation, prior run, command, manifest or account selector. Explicit required
secrets are the primary aliases, dedicated repository FAMILY_TREE_PAT and
SOURCE_PLAN_PACKAGE_JSON. The latter is separately staged from the exact same
canonical private config used by protected RUN; matching digest is mandatory.
Repository secret custody is not suddenly environment-only. No old environment
credential fallback, privileged writer or new account permission is introduced.
The operator verifies current metadata and alias absence before both dispatches.

The fixed plan entry point refuses write-mode/confirmation/prior-proof overrides
and ambient uploader action flags (the GENI plus UPLOAD prefix). It validates the normal exact actor/master/SHA/
package envelope and reads environment protection metadata only, not a deployment
approval for PLAN. It requires the same strict primary readiness and live owner
binding as RUN. Only literal plan argv is sent to the pinned container, without
YES or an upload confirmation. It requires a complete successful plan report,
then preserves encrypted output/report with one-day retention. No audit commit,
source-status mutation, upload or secret write occurs in this path.

Protected RUN now also reads the prior run's bounded jobs page and requires one
successful `plan / prepare` job and its completed successful fixed preparation
step. A successful workflow with no executed PLAN, a skipped/failed/cancelled
step, duplicate job or truncated/over-limit job list is not proof. Existing
exact workflow ID/path/title/actor/attempt/executor/digest, freshness and
consume-on-attempt history checks remain. Plan success is technical evidence,
not upload authorization; inspect decrypted identity, duplicates and semantic
readiness privately before starting the separately approved protected RUN.

For the current single-target, ten-document, no-photo package, the existing PLAN
call tree performs at most two target identity GETs and ten document-listing
pages. Each GET has at most three transient transport attempts, default ten-
second/adaptive spacing and immediate stop on HTTP429. The custody check adds
one bounded owner GET. Source data is never executed. Generic packages may
have more targets/kinds, so this is not a universal request-count claim. No
parallel Geni source operation is allowed: both jobs share caller concurrency.

Live use is blocked until the redirect-safe immutable image from #865 is built,
its baked files/release descriptor verified and its digest reviewed and pinned.
The old image is not made safe by this source patch. Synthetic hosted tests can
run independently of readiness; real preparation may correctly refuse a
custody-only bundle. Neither synthetic green nor a refusal is a successful live
PLAN. Response byte caps are not claimed by this route.

## Value-free checkpoints (#876)

Target paths: `src/geni_uploader/runners/protected_source_approval.py` and
`tests/test_protected_source_approval.py`. Public logs contain only literal
`source-gate` start/pass markers for the current-run metadata, environment
protection, environment branch policy, primary pair shape, readiness attestation,
final custody plus live owner binding, and container boundaries. A start marker
without its pass marker identifies the failing gate, not the underlying exception
or an HTTP permission diagnosis. Failure before the first marker remains an
unclassified dispatch/configuration boundary failure.

No external response, exception, verdict text, HTTP status, URL, secret, owner or
package value enters these messages. Metadata access and custody remain separate:
a metadata pass does not establish readiness, and custody failure says nothing
about source identity checks that have not run. Existing checks, ordering,
nonwriting mode and human-only upload approval are unchanged. No retry is added.
The runner is not baked into the uploader image, so these diagnostics do not
change the qualified image or its descriptor.


### Readiness subgates

The readiness region additionally emits literal start/pass markers for attestation
object shape, exact policy equality, storage-only being false, and readiness being
true. These preserve the original short-circuit order and strict type-sensitive
comparisons. They report no actual policy string or flag value. A policy refusal
therefore does not prove a custody-only policy; it means only that the required
reviewed policy did not match. The final custody and live owner check still runs
only after every readiness subgate passes. No reconnect, retry or bypass follows
from a failed marker.

The package secret is named PROTECTED_SOURCE_PACKAGE_JSON_V2. The earlier name may exist as a stale environment secret in father-create, which would override the repository value with different content and fail the digest check before any source access. A fresh name has no environment copy to shadow it.

### Optional PLAN-only SSH checkout

If private package HTTPS authentication fails, an operator may stage
`FAMILY_TREE_PLAN_SSH_KEY` as a temporary repository Actions secret containing a
new read-only deploy key for the exact package repository. The secret is mapped
only to the read-only preparation job as `SOURCE_PLAN_SSH_KEY`. Do not use the
key for RUN or change any
approval setting. Run one newly approved PLAN on the reviewed master executor.
When the run finishes or is stopped, revoke the deploy key, delete the temporary
Actions secret, and verify both removals. Do not retry automatically or use the
old HTTPS route if an explicitly configured SSH checkout fails.

The workflow fetches only the configured branch over SSH to GitHub with its
pinned Ed25519 host key. The runner sets its own `GIT_SSH_COMMAND` with strict
host verification, without inheriting one from the environment. It checks the fetched commit against
`private_expect_sha`. It removes the SSH key after the fetch and passes only the
manifest directory's regular Git blobs to the unchanged pinned client, using a
read-only mount and a fixed `plan` command. The temporary checkout is removed;
the installed SSH key is never mounted to the image and source output stays
encrypted. The SSH path stops if a repository-root `geni-upload-state.json`
exists, rather than skipping a client state file. When the optional secret is
absent, the existing HTTPS PLAN remains unchanged. RUN has no SSH mapping and
continues to require its existing HTTPS configuration and native approval.

### Protected PLAN pacing

The separate live owner lookup is not tracked by the container's per-process
limiter. Before launching the client for a protected PLAN, wait 60 seconds after
owner binding. The recovered SSH path also enforces a 35-second floor between
live client requests even if rate headers lower the client's adaptive interval. A
longer server interval or cooldown wins. The older HTTPS fallback keeps the
client's original adaptive spacing after the same initial gap. No identity,
listing or package check is skipped; hitting HTTP 429 still stops without an
automatic retry. If the job cannot complete within its existing timeout, no
partial report qualifies. Protected RUN is not paced differently by this change.

### Isolated PLAN slot

Set `isolated_plan` for an authorized PLAN using the isolated package and its
separate read-only private-repository credential. The executor still verifies
that the canonical package matches the supplied digest before any Geni request.
The PLAN caller selects secret names before looking up values, so an empty
isolated slot cannot fall back to the defaults. Missing isolated setup stops
before starting the source executor. No credential or package value belongs in
workflow inputs, code or logs. No isolated selector is accepted by RUN, and the
existing RUN package mapping and protected approval environment are unchanged.
A successful isolated PLAN does not stage or authorize any RUN.

### Separate strict package slot

The default route and isolated PLAN-only route retain their bindings before
strict activation. Setting a strict image pin stops legacy schema-1 execution
through this workflow, even if the configured pin is unusable. The
optional `separate_package` input is mutually exclusive with `isolated_plan` and
requires the strict schema and an independently qualified strict image pin. An
unset pin stops both PLAN and RUN. Neither the package nor the dispatch input
can supply the image reference or choose the legacy image for this slot.

`SOURCE_SEPARATE_PACKAGE` is set by the reviewed workflow from that Boolean
input, not by the package. The runner accepts only `true` and `false`; `false`
is the default. It rejects a separate slot without the strict package and the
scoped HTTPS read credential.

The separate RUN secret names (`SEPARATE_SOURCE_RUN_PACKAGE_JSON`,
`SEPARATE_SOURCE_RUN_TREE_PAT`) are deliberately not passed through the reusable
workflow by this change: the `workflow_call` secrets block declares only the
four legacy secrets `PRIMARY_SOURCE_TOKEN`, `PRIMARY_SOURCE_BUNDLE`,
`PROTECTED_SOURCE_PACKAGE_JSON_V2` and `FAMILY_TREE_PAT`, and the caller passes
neither separate RUN name. With `separate_package` set, the RUN slot therefore
resolves empty and the run stops before any Geni request. That is a deliberate
fail-closed hold, not an oversight in the selection logic; wiring the two names
through the `workflow_call` block and the caller is a separate activation step.

PLAN reads the approved package and the scoped HTTPS read credential from the
separate PLAN bindings. RUN reads its separate package and credential only in
`father-create`; the caller does not pass separate RUN secrets. Provision only
under existing authorization, with the same canonical package in both slots
and no repository-scope copies of the RUN names. Do not dispatch against an
empty, mismatched, or ambiguous binding. The slot marker, exact digest and
executor are included in the run name, so a legacy/isolated PLAN result cannot
be substituted for a separate PLAN. The existing mandatory deployment review,
expiry, one-use gate, fixed confirmations and encrypted outputs still apply.

## One-target identity receipt (GET only)

The separate `one-target-identity-read.yml` workflow can discover the served
internal node for one independently pinned GUID and name. It first checks the
existing app's attested owner, then makes only the field-limited profile GET.
It never reads tagged documents, relatives, or account-wide listings. It never
refreshes a credential, clears a journal, or authorizes uploads.

Use a dedicated `ONE_TARGET_READ_CONFIG_JSON` only inside the existing
`secondary-readonly-evidence` protection, with no repository-scope copy. The
closed JSON contains `schema` (1), `owner_id`, `target_guid`, `target_name`,
`source_sha256` for the approved source, `recipient` (only the specifically
approved user-controlled age public recipient) and `expires_at` (Unix epoch
within the next hour). Use the existing attested app credential in place.
Do not touch shared package slots or change the native review gate. Remove the
one-use configuration after the run, not while it is awaiting approval.

Maintainer stages a first-attempt `master` dispatch with only the reviewed
executor SHA, the canonical private configuration SHA-256 (key-sorted UTF-8,
compact separators), and `READ_ONLY_ONE_TARGET_IDENTITY`. The existing sole
reviewer authorizes the exact run. `ONE_TARGET_READ_EXECUTOR_SHA`,
`ONE_TARGET_READ_CONFIG_SHA256`, and `ONE_TARGET_READ_CONFIRM` come only from
the validated dispatch. `ONE_TARGET_READ_OUTPUT_DIR` is the runner scratch
path for ciphertext. The workflow refuses to start the Geni read if sealing
its preflight evidence fails.

Only the short-lived encrypted result contains served ID, GUID, a match Boolean,
explicit Boolean `is_alive`, and run/config/source bindings. The public log
contains only fixed execution status; do not publish decrypted evidence. The
receipt is identity evidence for private review, not proof of duplicate coverage
or a write authorization. Access denial and throttling stop without retries.

### Fixed receipt schema

The encrypted result and the public status are two different things. The public
log prints one line, `one-target-identity-read: <status>`, and the run exits 0
only for `complete`; every other status exits 1. The status vocabulary is fixed
and value-free, so it never carries an exception message, a response body, a
redirect target or a URL:

| Status | Meaning |
| --- | --- |
| `complete` | Both field-limited GETs succeeded and the identity matched the pinned GUID and name. |
| `access-denied` | The provider answered 401 or 403. |
| `rate-limited` | The provider answered 429. |
| `transport` | A socket or protocol failure: a truncated reply, a bad chunk header. |
| `transport-or-json` | The reply was not usable JSON. |
| `setup-or-policy` | Anything else stopped the run before a receipt could be written; it holds without details. |

Nothing is retried: a failure ends the run with the status above.

The encrypted `result.age` is the receipt, and the same status appears in its
`status` field. Its fields are fixed:

- `phase` — `preflight-seal` in `preflight.age`, `READ_COMPLETE` on success, `STOPPED` otherwise.
- `config_sha256`, `run_id`, `executor_sha`, `source_sha256` — the bindings the run was dispatched with.
- `writes` — always `0`; this reader never writes to the provider.
- `credential_changes` — always `false`; the run never refreshes or replaces a credential.
- `write_ready` — always `false`; a successful identity match is not a write authorization.
- `duplicate_clearance` — always `unproved`; the receipt is not duplicate coverage.
- `documents_read` — always `false`; tagged documents and account-wide listings are never read.
- `identity_match`, `served_id`, `guid`, `is_alive` — present only on `complete`.

A synthetic completion receipt, with placeholder values only:

```json
{
  "config_sha256": "<config sha256 from the dispatch>",
  "run_id": "<run id>",
  "executor_sha": "<reviewed executor sha>",
  "source_sha256": "<approved source sha256>",
  "writes": 0,
  "credential_changes": false,
  "phase": "READ_COMPLETE",
  "write_ready": false,
  "duplicate_clearance": "unproved",
  "documents_read": false,
  "identity_match": true,
  "served_id": "<served profile id>",
  "guid": "<pinned target guid>",
  "is_alive": false,
  "status": "complete"
}
```

A stopped run writes the same bindings with `phase: "STOPPED"` and one of the
failure statuses above, and none of the four identity fields.

### Merged, pending and unknown profiles

A receipt proves an identity match for the one read it records, and nothing
more. It does not say that the profile behind that match is usable for another
operation, so a downstream consumer must bring the profile state it established
through its own approved check and must not infer it from the match.

`downstream_usable(receipt, profile_state=...)` is the fixed definition:

- Only `active` is usable, and even then the result carries `write_ready: false`
  and the receipt's `duplicate_clearance` unchanged, so identity evidence never
  becomes a write authorization or duplicate coverage.
- `merged`, `pending` and `unknown` are refused. A merged profile means the
  served node was folded into another one, so the GUID and name that matched may
  no longer identify the same profile; a pending one has not settled; an unknown
  one was never established.
- Any state outside that vocabulary is refused rather than treated as unknown.
- A receipt that is not `complete`, or one whose `identity_match` is not exactly
  `true`, is refused before the state is even considered.

Nothing here authorizes an additional request, a live operation or a write.

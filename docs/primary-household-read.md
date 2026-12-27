# Primary bounded household evidence

Refs #886. A separately approved read run may use a finalized primary credential
without changing custody flags. Custody is not a read grant. CONNECTIONS #846
requires each future consumer to validate owner and its own policy; upload-capable
paths remain blocked by their unchanged ready preflight. This consumer never
calls an upload path or edits that preflight. It preserves unknown merge status.

The fixed master-only workflow requires exact executor SHA, raw private config
SHA256, first attempt, fixed actor and explicit READ_ONLY_PRIMARY_HOUSEHOLD.
It retains secondary-readonly-evidence's nonbypassable sole-human approval and independently
checks current run metadata and protected environment rules before vendor I/O.
No new environment, secret migration, OAuth or automatic approval is included.

The separately provisioned PRIMARY_HOUSEHOLD_READ_JSON uses the existing exact
household configuration schema (owner, expected owner name, expiry, age recipient,
profiles, unions and schema-2 max_gets where applicable). Its raw hash is the
run input. The maximum remaining lifetime is one hour. Real identities belong
only in the private config, never in public code, issue text or run inputs.

The bundle must be exact finalized primary custody or primary-ready form,
with its attested owner equal to the approved config. Legacy, pending, secondary,
malformed, contradictory or unknown policies stop before any vendor request.
GENI_ACCESS_TOKEN is the only vendor credential. There is no fallback or refresh.
The inherited household transport requires token-self and explicit owner profile
identity/name matches before targets, then the exact bounded GET-only sequence,
15-second spacing, at most 50 requests, no retries, redirects or traversal.
Ciphertext-only local evidence preserves every response before body validation.
Wrong identity stops before target reads. Existing household tests cover this
closed sequence and transport rejection language; new tests cover admission,
exact workflow envelope and the real new entrypoint with controlled I/O.

The token itself is NOT asserted read-scoped. Evidence marks that unproved.
The reader is GET-only; custody remains unchanged and cannot authorize writes.
Missing children and merge fields stay unknown, never absence or permission to
create. Live success requires inspecting encrypted results, not a green badge.
Genuine provider-scoped read-only versus read+write OAuth request links remain
separate work and are not satisfied by this bounded consumer.

Schema 3 handles an approved website GUID when its canonical API node has not
been established. It pins owner/name, target_guid/target_name, recipient and
expiry only. Two owner checks precede one fixed /api/profile-gGUID resolution.
The response must match GUID and target name and supply a canonical profile ID.
Only then may a fourth GET read that exact ID's immediate family. No arbitrary
URL, union guesses, followed edges or profile-GUID substitution is allowed.
This captures one visible family graph and canonical nodes for later exact
reconciliation, not complete subtree/dedupe. The four-read client is closed and
retains encrypted responses before validation; invalid resolution stops before
family access. This route requires the same protected separate read approval.

Environment inputs: PRIMARY_READ_CONFIG_JSON is the private config JSON supplied
from PRIMARY_HOUSEHOLD_READ_JSON. PRIMARY_READ_CONFIG_SHA256 is its exact raw-byte
SHA256. PRIMARY_READ_EXECUTOR_SHA is the reviewed executor matching GITHUB_SHA.
PRIMARY_READ_CONFIRM is the explicit read confirmation. PRIMARY_READ_OUTPUT_DIR
is a new absolute local output directory. These are fixed workflow bindings,
not caller-selected credential destinations.

## Existing protected environment and primary secret resolution

The environment name secondary-readonly-evidence is a legacy administrative label,
not a credential selector. Live metadata on 2026-11-24 showed it has no token or
bundle overrides, and has the same sole-human, no-bypass, custom-master protection.
This workflow binds only repository GENI_ACCESS_TOKEN and GENI_OAUTH_REFRESH_BUNDLE.
It does not bind GENI_SECONDARY_ACCESS_TOKEN. The father-create environment has an
older source-slot GENI_ACCESS_TOKEN override, so it cannot select current primary
credentials reliably and is deliberately NOT used. Its override is untouched.
The separate new primary private config name prevents reusing secondary config.
Live token identity must still match the primary bundle and approved read config;
no environment label or secret name establishes token ownership on its own.

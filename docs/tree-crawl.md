# Tree crawl (read-only)

GET-only breadth-first walk of the owner's tree through Geni's immediate-family
route, for a private repository to import. Own protected environment tree-crawl-read (required reviewer), actor,
attempt-1 and manual deployment approval gates as the bounded tree snapshot. No
vendor write, create, invitation, deletion, token refresh, retry or repository
mutation. Issue #929.

## Scope

Two owner GETs (identity check by owner ID and name), then up to
`max_family_reads` (1 to 1400) immediate-family reads, one route per profile,
fixed 15 second pacing (a 1400-read run needs about 5.8 hours, inside the 6 hour
job limit). Each read asks for names, gender, is_alive, birth, death, burial and
merge facts only. Profiles first seen are queued; nothing is read twice.
Response cap 512KiB, 1000 nodes per response, 96MiB cumulative.

Stop on any auth, rate, challenge, transport, schema, storage or expiry error. No
retry, including after 429. No completeness claim: phase CRAWL_BUDGET_REACHED
means the frontier is non-empty, CRAWL_QUEUE_EMPTY means every reachable profile
was read, and neither claims hidden or private nodes.

## Resume

Resume state lives only in the private encrypted final record: `frontier`
(unread profiles) and `state_done_z` (every other known profile, delta encoded,
zlib, base64). The next config sets `seeds` to the frontier and `done_z` to that
value (40000 characters at most). Each run needs its own explicit approval and a
new config digest.

## Evidence

Every response is encrypted to the config recipient before it is written, one
immutable file per response (`crawl-00000.age`, ...), then a final record. Only
a fixed status line reaches the public console; no names, IDs or counts.

## Environment contract

CRAWL_CONFIG_JSON holds the private exact config (schema, owner, expect_name,
recipient, expires_at, max_family_reads, seeds, done_z); CRAWL_CONFIG_SHA256
pins its bytes. CRAWL_EXECUTOR_SHA must match the execution commit. CRAWL_CONFIRM
must be READ_ONLY_TREE_CRAWL. CRAWL_OUTPUT_DIR must be an absolute new
directory. GENI_ACCESS_TOKEN is the owner's read credential, stored only in the protected tree-crawl-read environment (required reviewer, master only); no refresh secret is passed, so an expired token stops the run.

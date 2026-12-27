# Durable source resume

A source create intent is committed and pushed before POST. The acknowledged object ID is committed and pushed before any tag or readback. Each tag has an intent, acknowledged, and verified phase. Every checkpoint is atomic and fsynced locally; normal container execution requires a successful remote push before continuing. Failure stops. `--no-repo-sync` is for offline or deliberately persistent local operation only, never the disposable production container.

A pending journal binds the full upload payload (including file bytes), primary target, extra targets and served identities. Changed inputs fail closed. A new run uses the known object ID, checks already attempted tags through GET, and sends only tags with no prior intent. It never repeats add or an attempted tag. Readback waits up to twelve 30-second intervals, with the shared rate limiter still active; 429 stops immediately, including photo listings.

A create intent without an acknowledged ID is not safe to replay, even if a title appears in a listing. It needs explicit reviewed manual reconciliation. Interrupted target identity or tag requests block continuation. Acknowledged readback lag remains pending and can resume through reads after a fresh user decision to run. Legacy uncertain/resolved records are not silently migrated. Changing only status to not_found does not erase a journal intent. Do not delete a journal as a retry mechanism.

No new endpoints, credential sources, profile edits, automated dispatch, or production calls are added. A new reviewed image must be published and pinned before this implementation is used by the upload workflow. Publishing code alone does not change the currently pinned runtime image.

## Plan presence proof and reconcile-marked journals

The plan's duplicate/completion check accepts the journal's object-id as a
presence proof in the server listing, in addition to the legacy title anchor,
because the server may normalize a stored title after upload. A reviewed,
reconcile-marked interrupted tag journal (`reconcile_readback: true` with
reason `interrupted target/tag`, an acknowledged create intent, a numeric
object ID and only acknowledged/verified tag phases) is reported as RESUME
when the object-id is present in the listing; run mode still re-proves every
tag GET-only before any mutation. Any other blocked journal shape, or a
reconcile-marked record whose object is absent from the listing, remains a
hard BLOCKED stop.

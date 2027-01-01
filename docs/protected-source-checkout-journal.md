# Read-only checkout for protected source upload

Design for #956. This document and its offline regression test do not change the
protected workflow, image, credential configuration, or live behavior.

## Why checkout alone is not an upload path

The protected uploader currently uses a pinned HTTPS Git checkout and commits
`upload-status.yaml` beside the manifest on the private source ref. The
write-ahead checkpoint must reach that remote before each source creation or
new tag. The acknowledgement and later verified phase must also be durable.
A disposable runner cannot replace this with a local status file, an end-of-run
artifact, or a server title comparison. In particular, do not enable
`--no-repo-sync` for hosted production upload.

The reviewed PLAN checkout has a pinned GitHub host key, one exact private ref
and commit, and bounded ordinary data blobs. It deletes the SSH key before the
container starts and never mounts a private Git credential in the container.
Its data-only output is suitable for PLAN, but has no writable remote journal.
The offline test covers two ways the current repository sync can fail: a
writable package directory without Git metadata, and a local Git remote whose
receiver rejects every update. Both must stop before any source create or tag
call. Neither case models a read-only mount, a separate writer, or live setup.

## Candidate design, not enabled

1. Reuse the existing bounded, exact-SHA materializer for source files in the
   native protected upload job, behind the unchanged human deployment gate.
   Keep its read-only credential out of the image and destroy it immediately
   after checkout. Treat the checkout as data: no hooks, executable files or
   unrelated paths. Preserve the manifest, file bytes and pending journal
   state checked by PLAN.
2. Qualify a separate private journal writer for the exact approved source
   ref and manifest-directory journal path. It must accept only a reviewed
   next journal transition and reject unexpected parent or content changes.
   Scope the underlying credential to the private data repository, never to a
   broader account. The credential scope alone is not branch or path control.
   Run the broker as a separate host process inside the approved job, outside
   the uploader container. Give the container only a run-bound capability for
   a local Unix socket; never a GitHub credential, signer, generic writer URL,
   or caller-chosen path. The broker also checks the socket peer and uses an
   immutable approved context: run, executor, package digest, ref and journal
   path. Do not trust those values if supplied only by the client. Each
   request carries the expected parent/journal digest and the proposed next
   transition. Validate the transition, commit only the fixed journal file,
   advance the approved ref without force, then read back the resulting commit
   and exact journal before acknowledging acceptance. Treat a refusal as a
   stop, a stale parent as a conflict, and missing or ambiguous readback as
   unknown acceptance. These outcomes never permit the next source mutation.
3. Make remote acceptance of each write-ahead checkpoint mandatory before the
   next source-service mutation. On denial, conflict or unknown acceptance,
   stop without further mutations. A fresh process must recover the same
   private journal, retain unresolved intents and use the existing GET-only
   acknowledgement recovery. Do not infer absence from a later title lookup.

No existing credential-transfer workflow is a journal back end. A future
implementation needs its own reviewed custody and persistence test, including
no-mutation on denied first checkpoint, loss after acknowledgement, failed tag
checkpoint, stale ref and package/hash mismatch. Use only local or synthetic
repositories and stubbed service calls for those tests. If the separately
scoped journal writer cannot be qualified, leave hosted RUN blocked rather than
using a read-only key or a wider account credential as a substitute.

Retain the same protected reviewer, branch, actor, first-attempt, owner
binding, identity, duplicate listing, immutable package and one-use 24-hour
PLAN gates. A new executor requires a new exact matching PLAN before a newly
approved RUN. This design does not authorize either dispatch.

# geni-uploader: container usage guide

A generic container that uploads sources (documents, photos) to Geni
profiles from a manifest in YOUR git repository. You run it; nothing runs
for you. The image is immutable and carries a pinned, reviewed uploader;
your repository supplies DATA only (manifest, scans, status) and its code
is never executed.

Everything below reflects the actual published image. Where behavior is
known from observation rather than Geni documentation, it says so.

Before setup, read [independent setup status](independent-setup-status.md) for
selected-repository token scope, current image-pin discovery and the missing
full provenance proof. This is the owner-local existing-profile upload path,
not a generic assistant service or people-creation release. Local uploads do not
inherit the earlier creation design's paid private-ruleset requirements.

## 1. Install and pull

Requirements: Linux (or macOS with a Linux VM) with Podman. Check your
architecture first - the published image is linux/amd64:

    uname -m        # x86_64: run natively. arm64 (Apple Silicon): see below.

Pull the image BY DIGEST (a tag can be repointed; a digest cannot):

    podman pull ghcr.io/reihlinstinct/geni-uploader@sha256:<pinned-digest>

Verify what you got before running:

    podman inspect ghcr.io/reihlinstinct/geni-uploader@sha256:<pinned-digest> \
      --format '{{.Digest}} {{.Architecture}}'

On Apple Silicon, run with `--arch amd64` (emulated) or build locally from
this repository's Dockerfile instead.

## 2. Credentials: local files only

Two credentials, both mounted read-only at runtime; neither is baked into
the image, printed, or committed:

- GitHub token (read+write on your data repo): save in `~/.gh-token`,
  mode 600. Mounted at `/run/gh-token`. Inside the container it reaches
  git only through an ask-pass helper that answers github.com prompts
  exclusively; interactive prompts are disabled. The entrypoint reads it
  from `GH_TOKEN_FILE` (default `/run/gh-token`).
- Geni access token: save in `~/.geni-token`, mode 600 (see
  docs/geni-token.md). Mounted at `/run/geni-token`.

Create the files with a restrictive umask, and if a file already exists
with wider permissions, fix them explicitly:

    umask 077
    touch ~/.gh-token ~/.geni-token
    chmod 600 ~/.gh-token ~/.geni-token
    # then write each secret with your editor or the helper in geni-token.md

Never pass secrets via `-e NAME=value` on the command line: command lines
are visible in shell history and process listings. The image accepts the
Geni token only as a file mount (or a GENI_ACCESS_TOKEN environment
variable if you deliberately choose it).

## 3. Code vs data: image, repo, ref, pin

- The IMAGE is immutable: `ghcr.io/reihlinstinct/geni-uploader@sha256:...`
  always means the same bytes. The uploader code lives ONLY in the image.
- Your REPO (`GENI_UPLOAD_REPO`) is cloned fresh into an in-memory tmpfs
  on every run and supplies data: the upload manifest, the scanned files,
  and the status file. Code in the repo is never executed.
- `GENI_UPLOAD_REF` (optional) selects the branch to clone. If your
  manifest is not on the default branch, you MUST set it.
- The repo URL must be an https github.com URL; anything else is refused.
- `GENI_UPLOAD_EXPECT_SHA` (optional but recommended) pins the exact
  commit: after cloning, the container compares the checked-out HEAD and
  refuses to run on a mismatch. This protects you from silent branch
  moves.

IMPORTANT for repeat/resume runs: the pin is a point in time. After a
successful run, the tool commits and pushes the updated status file back
to the same branch - so the branch head MOVES and the old EXPECT_SHA no
longer matches. Before re-running, re-derive the pin:

    git ls-remote https://github.com/<you>/<repo>.git refs/heads/<branch>

and use the printed SHA as the new GENI_UPLOAD_EXPECT_SHA (or omit it,
trusting the branch). Never assume a previously used SHA is still the head.

## 4. The manifest and packaging assets

One YAML file in your repo, for example
`packages/my-batch/upload-manifest.yaml`:

    targets:
      - profile_id: "990001"   # the Geni profile number
        expect_name: "ZZ Sample Person"      # >= 2 words; checked against Geni
        documents:
          - title: "Short descriptive title"
            source_url: "https://example.org/source-page"  # or use file:
            description_en: "Describe this source in English, with date, attribution and limits."
            description: "Optional Hebrew or original-language text."
            labels: "source"
        photos:
          - title: "Another scan"
            description_en: "Describe the scan, its provenance and evidence limits in English."
            file: "scan-page-12.jpg"        # relative to THIS manifest file
            also_tag: ["990002"]  # optional: tag the SAME object
                                               # to these profiles too
      - profile_id: "990002"
        expect_name: "ZZ Second Person"
        documents: []
        photos: []

Rules enforced by the loader (it fails loudly, before any network call):

- `profile_id` and `expect_name` are required for every target;
  `expect_name` must be a distinctive full name, not a bare first name.
- `profile_id` is the number from the profile's website URL. That
  number is usually the profile's **guid**, not its API node id; the
  tool resolves it automatically (fail-closed, with the name guard)
  before any other call. See [guid-resolution.md](guid-resolution.md).
- Every item needs a `title` and a human-reviewed English `description_en`.
  Documents need `source_url` or `file`; photos need `file`.
- `description` is optional supplementary Hebrew or original-language text.
  It does not replace `description_en`. English appears first in the rendered
  API description. Local checks reject missing, URL-only or non-Latin-only
  English sections, but cannot verify language or translation accuracy.
- `file:` paths resolve relative to the MANIFEST's own directory (not the
  repository root), must stay inside that directory, and must exist. Keep
  scans next to the manifest and reference them by bare filename.
- `also_tag` (optional, per item) is a list of OTHER profile ids from the
  same manifest. One source scan often belongs on several profiles (a
  group photo, a shared record): instead of uploading a duplicate object
  per profile, the item is uploaded ONCE under its own target and the same
  object is then tagged to each `also_tag` profile. Every listed id must
  be another target in the manifest (so it passes the same name guard),
  must not be the item's own target, and must not repeat. After the
  primary tag verifies, each extra profile is name-verified, tagged, and
  confirmed by its own GET read-back. ANY interruption there - identity
  failure, tag or read-back error, or a 429 - records the partial result
  (`also_tagged` confirmed so far, `also_tag_pending` the rest), marks the
  item `uncertain`, and stops the run; the extra tag is never auto-retried
  and the item is never left looking done. Resolve it by checking Geni and
  setting the entry to `resolved` - NOT `not_found`, which would upload a
  new duplicate object.
- Large binary scans belong in the repo as plain files; the tool reads
  whatever the clone contains.

## 5. Dry run: plan (read-only)

    podman run --rm --tmpfs /work \
      -e GENI_UPLOAD_REPO=https://github.com/<you>/<repo>.git \
      -e GENI_UPLOAD_REF=<branch> \
      -e GENI_UPLOAD_EXPECT_SHA=<full-40-char-sha> \
      -v ~/.gh-token:/run/gh-token:ro,Z \
      -v ~/.geni-token:/run/geni-token:ro,Z \
      ghcr.io/reihlinstinct/geni-uploader@sha256:<pinned-digest> \
      --token-file /run/geni-token plan \
      --manifest packages/my-batch/upload-manifest.yaml

Set `GENI_PLAN_REPORT` to a file path to also write a value-free,
machine-readable plan report (counts and check statuses only, never
manifest values); a new run deletes any stale report at that path first,
and a failed plan writes a report with `complete: false`. Only a report
that itself fails validation or cannot be written is removed.

`plan` performs only GET requests: it loads the manifest, checks every
referenced file, fetches each profile and its document/photo listings,
verifies the expected name, and reports which items would upload and
which would be skipped as already present.

Exit codes for plan (currently published image): 0 = the command ran;
note that THIS image build exits 0 even when profile checks fail - judge
the run by the PER-PROFILE lines, not the exit code or header. (Fixed in
the next image build: a neutral header, a verdict printed after the
checks, and exit 1 when any profile check fails.)

NOTE (known issue in the currently published image): it prints
"PLAN (VERIFIED)" in its header before the profile checks run. A line
like `profile <id>: OK (<name>)` is a real verification; a line with
`HTTP 401` or another error means that profile was NOT verified,
regardless of the header.

## 6. Upload: run

Only after a clean plan:

    podman run --rm --tmpfs /work \
      -e GENI_UPLOAD_REPO=https://github.com/<you>/<repo>.git \
      -e GENI_UPLOAD_REF=<branch> \
      -e GENI_UPLOAD_EXPECT_SHA=<full-40-char-sha> \
      -v ~/.gh-token:/run/gh-token:ro,Z \
      -v ~/.geni-token:/run/geni-token:ro,Z \
      ghcr.io/reihlinstinct/geni-uploader@sha256:<pinned-digest> \
      --token-file /run/geni-token run \
      --manifest packages/my-batch/upload-manifest.yaml \
      --confirm YES

Useful flags: `--smoke` uploads only the first item, then stops (verify it
on Geni before the full run); `--state <path>` relocates the state file;
`--no-repo-sync` skips committing the status file back to the repo;
`--log <path>` relocates the diagnostic log.

Exit codes: 0 = done; 1 = failure (see log); 2 = refused (missing
`--confirm YES` or missing token); 3 = an upload's outcome is UNCERTAIN
(network failure after send - the item may or may not exist on Geni; the
run stops so you can resolve it by hand); 4 = a write was acknowledged but
the read-back verification failed; 5 = uploads verified on Geni but the
status-file push back to the repo failed (the next run retries the sync);
6 = another run holds the lock (concurrent runs are refused); 7 = refused
before any request because the recorded Geni rate window cannot cover this run
(the message says when the window resets - see docs/rate-budget.md).

## 7. What happens on run: verification, status, resume

- Before touching anything, the tool re-verifies each profile by name. A
  failed check (for example HTTP 401) aborts before any write.
- Each upload is followed by a GET read-back: the item must appear in the
  profile's listing, tagged to that profile, or the run stops (exit 4).
- Items with `also_tag` are then tagged to each extra profile in turn,
  each confirmed by its own GET read-back. The status entry records
  `also_tagged: [...]` for the confirmed extra profiles.
- Idempotency: completed items are recorded in a local state file
  (`geni-upload-state.json`, atomically written) AND in
  `upload-status.yaml` next to the manifest, which is committed and
  pushed back to your repo (best effort; exit 5 if the push fails).
  Items already present on Geni are skipped - but only when the profile
  listing actually shows them; a recorded item the listing does NOT
  confirm is marked `uncertain` and the run STOPS - nothing is
  re-uploaded automatically.
- Resume = run the same command again (with a re-derived pin, see section
  3). Completed items are skipped; interrupted items are retried. The
  local state file lives inside the ephemeral clone and is discarded when
  the container exits; the durable record is `upload-status.yaml`, read
  back from your repo on the next run (or pass `--state` on a mounted
  path to keep the local file too).
- Uncertain items (exit 3) stay marked `uncertain` until YOU check Geni
  and set the entry in `upload-status.yaml` to `not_found` (retry) or
  `resolved` (fixed on Geni). Deleting the entry does NOT unblock it -
  the local marker survives. The tool never auto-retries an uncertain
  write, so a duplicate can never be created silently.
- The diagnostic log records progress, exit codes and errors. It never
  contains tokens, headers, payloads, or personal names/titles (items are
  logged as short hashes). It is safe to share when asking for help.

## 8. Failures you may see, and what they mean

- `manifest not found: ...` - wrong `--manifest` path, or the manifest is
  not on the branch you cloned. Set GENI_UPLOAD_REF to the branch that
  carries it.
- `file not found: ...` or `file escapes the manifest directory` - asset
  path wrong relative to the manifest; keep scans beside the manifest and
  use bare filenames.
- `cloned HEAD ... != GENI_UPLOAD_EXPECT_SHA ...` - the branch moved
  (often because a previous run pushed the status file). Re-derive the
  pin (section 3).
- `HTTP 401: Invalid access token` - the Geni token is expired, revoked,
  or was saved incorrectly. Regenerate it with docs/geni-token.md. No
  writes were attempted.
- `HTTP 429` - Geni rate limit. The client paces requests (adapting to
  Geni's rate headers) and STOPS on 429 with no automatic retry - wait
  for the rate window, then re-run as a fresh, deliberate attempt. The
  state file makes resuming safe. The window that was in force is written
  to `upload-status.yaml`, so the next run refuses to start (exit 7)
  rather than spending its first GET on a 429, and a plan run can no
  longer silently starve the upload that follows it - see
  docs/rate-budget.md.
- `PUSH FAILED` / exit 5 - uploads are verified on Geni; only the repo
  status commit failed (read-only GitHub token or a moved remote). The
  next run retries the sync.

## Diagnostic subcommands

Read-only diagnostics, run directly against the pinned uploader in the image
(or a checkout). All take the global `--token-file`; all but `auth-url` and
`whoami` require `--manifest`:

```
python src/geni_uploader/client/upload.py --token-file <private-file> auth-url --client-id <verified-client-id>
python src/geni_uploader/client/upload.py --token-file <private-file> whoami
python src/geni_uploader/client/upload.py --token-file <private-file> contrast --manifest <file>
python src/geni_uploader/client/upload.py --token-file <private-file> guidmap --manifest <file>
python src/geni_uploader/client/upload.py --token-file <private-file> pguid --manifest <file>
python src/geni_uploader/client/upload.py --token-file <private-file> listing-shape --manifest <file>
```

`auth-url` prints the OAuth authorization URL (`--redirect-uri` only when your
app settings define a callback URL). `whoami` prints the token's user shape.
`contrast`, `guidmap`, `pguid` and `listing-shape` are read-only diagnostics
for the allowlisted listing endpoints.

## 9. Revoking access when you are done

- Geni: remove the application in your Geni account settings
  (privacy/applications section). That revokes its tokens.
- GitHub: delete the token you created for this tool
  (https://github.com/settings/tokens).
- Local: `rm ~/.geni-token ~/.gh-token`. The container is `--rm` and its
  clone lived in memory (tmpfs); note that a host kernel may swap tmpfs
  pages, so the token files on disk are the only durable copies to remove.

## Existing-source details (user-only, pending image release)

See [source-details design](source-details-design.md). The user alone manually
triggers the source-upload/details service workflow (`geni-upload.yml`) from the
personal account. Agents do not dispatch, schedule or invoke that write workflow,
and code CI uses mocks only. The separately scoped read-only evidence workflow
is not a details-repair or creation executor; see [workflow authority](workflow-authority.md). The target list comes from
private git data. An endpoint being available is not permission to use it.

The new `details-plan` and `details-repair` modes use a separate JSON manifest.
Each item has `key`, `kind` (`document` or `photo`), verified API `object_id`,
`expect` (exact old title and/or source URL), `set` (approved metadata), `targets`
(each with `profile_id` and `expect_name`), and `manual_facts` (instructions for
the user's manual citations). The top level has `schema_version: 1` and `items`.
No webpage GUID is guessed as a source node ID. Empty or mismatched reads stop.

Run `python src/geni_uploader/client/source_details.py validate --manifest <file>` offline first.
All four metadata modes have container aliases: `details-validate`,
`details-plan`, `details-repair` and `details-snapshot`.
`details-snapshot` also requires `--output <private-file>` for the
allowlisted-field export, and refuses to run without it. `details-repair`
requires `--state <durable-path>` for its flock-protected checkpoint
journal, and `--sync-state` commits the pending checkpoint to the private
git data branch before any mutation.

Container metadata modes must be the first argument, before `--token-file`,
so the entrypoint selects the metadata CLI. For example:
`<pinned-image> details-plan --token-file /run/geni-token --manifest <file>`.
Legacy upload modes retain `--token-file <file> plan` argument order.
`details-plan` verifies all source and deceased-profile identities without writes.
`details-repair` also requires `confirm: YES`; a pending checkpoint in the private
data branch is pushed before any mutation. An unconfirmed result leaves that
checkpoint pending and the next run refuses it. Reconcile on Geni manually before
changing its status to verified. Never delete a pending checkpoint to retry.

Source descriptions, dates and tags are verified separately. Fact citations are
not supported by the documented API surface reviewed: enter them manually and
keep the item incomplete until verified. Photo Event and burial-profile edits
remain manual. An attachment/tag is not a fact citation.

Two offline helpers prepare citation work without any write. Run
`python src/geni_uploader/client/citation_manifest.py validate --manifest <file>`
to check a citation manifest (schema v1: per item a stable id, expected profile
and document GUIDs, a fixed English fact label, the exact current fact text,
the citation Value and Note, and a status of planned, verified or incomplete).
Then `python src/geni_uploader/client/citation_plan.py --manifest <file>
--observations <dir>` classifies each item from an operator-supplied
observation as ready, stopped:<reason> or mismatch. A ready result is a
diagnostic only: it never writes, and a citation is verified only through
read-back. Both tools are offline and reject unknown fields and malformed
content with fixed messages. See docs/citation-ui-checker-design.md.

The workflow now pins the reviewed metadata-capable image and explicitly enables
its readiness flag. Without that flag, metadata modes still refuse to run.
Run `details-plan` first: it reads source/profile identities and metadata without
writes. Inspect the private plan result before considering `details-repair` with
`confirm: YES`. Every expected name token must match the served profile identity.
Only the user triggers the service workflow from the personal account `reihl`.
No production run has been verified for this feature. The private Actions quota may block execution until
1 November; no paid workaround is configured.

### Unknown source create

`--resolve-intent-override SHA256` is a separate, protected, one-shot operator
option; see [source intent override](source-intent-override.md) for scope,
audit rules, and the required duplicate check. It is not a retry flag for a
normal RUN and does not treat a listing miss as proof of absence.

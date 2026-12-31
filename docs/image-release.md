# Image release descriptor and provenance check (#100)

`geni-upload.yml` runs `IMAGE`, a container image pinned by digest. Before this
change, the readiness and pin tests only inspected literal workflow strings.
Nothing linked that digest to the engine code that was reviewed, so a fix could
merge while the workflow kept running an older image. `tools/image_provenance.py`
closes that gap offline, against a release descriptor.

## Descriptor (schema 1)

A JSON object with exactly these keys:

| Key | Value |
|---|---|
| `schema` | `1` |
| `image` | `ghcr.io/reihlinstinct/geni-uploader@sha256:<64 lowercase hex>`. Tags are refused. |
| `engine_revision` | the full 40-hex commit the image was built from |
| `entrypoint` | the image `ENTRYPOINT` path |
| `files` | `{ "<path in image>": "<sha256 hex>" }` for every Dockerfile `COPY` |

## What the check refuses

`python tools/image_provenance.py <descriptor>` (optional `--root <repo>`,
defaulting to the repository containing the tool) exits 1 on the first mismatch:

1. A malformed descriptor: unknown or missing keys, a tag instead of a digest, another
   registry path, a short or upper-case revision, a bad hash.
2. The workflow's single `IMAGE` pin is not the descriptor digest.
3. The descriptor's file set is not exactly the Dockerfile's `COPY` destinations.
   Only plain `COPY <file> <path>` is accepted (no `ADD`, flags or multi-source).
4. A `COPY` source in the repo doesn't hash to the descriptor. This means the image
   is **stale**: the engine, a helper or `entrypoint.sh` changed and the image wasn't rebuilt.
5. `ENTRYPOINT` (exec form, one path) differs from the descriptor, or isn't
   where `entrypoint.sh` is copied.
6. Routing in the upload workflow:
   - every `docker run` targets `"$IMAGE"` exactly once and names no other image
   - every `/opt/*.py` it calls is in the image
   - `--entrypoint` is only `python` with such a script, and it only appears literally
     on a `docker run` line, never hidden in an argument array
   - runs chained on one line (`&&`, `;`) are checked one by one, and comment lines are ignored
7. The descriptor's files don't match `git show <engine_revision>:<path>`. When the
   commit isn't in the local clone the check fails closed. `--allow-missing-revision`
   downgrades this to an explicit "NOT verified" note.

Messages name paths and reasons, never file contents or token values.

## Publishing a change to a baked source

Rule 4 is what a rebuild exists to clear: while a change to a baked file waits
for its image, the descriptor still describes the old bytes and the check fails
with "the image is stale". `publish-image` therefore runs its pre-build guard
with `--allow-stale-image`, which downgrades **only** rule 4 to a note
(`stale against the descriptor, allowed for a rebuild: <src> differs from
<dest>`) and keeps every other rule, including the descriptor-versus-
`engine_revision` proof. Nothing is excused after the build: the byte check
compares every `COPY` destination inside the built image with the repo file and
fails on any difference, and the descriptor it emits records the new revision
and hashes.

The publisher runs from the revision the descriptor describes: the guard reads
`engine_revision` out of `docs/image-release.json` and requires this checkout's
`Dockerfile` to be the one that revision shipped. The descriptor moves forward
with each release, so a fixed revision in the guard would refuse every publish
after the first rebuild. Publishing from an older build root, or from a
checkout whose `Dockerfile` no longer matches the described root, still refuses
before Docker or the registry login.

## Tests

`tests/test_image_provenance.py` builds synthetic repositories in a temporary git repo.
Matching cases pass, and each refusal above has a failing case. A further test runs
the routing half against the shipped `Dockerfile` and `geni-upload.yml`. A local
mutation run that disables each guard in turn was killed by the suite every time.

## Emitting the descriptor (publish-image)

After the push, `publish-image.yml` runs `tools/image_descriptor.py`:

1. `--list-destinations` prints every Dockerfile `COPY` destination;
   `--list-copies` prints `<repo source> <destination>` pairs (the byte-check
   step uses it to compare every baked file, not only `/opt/geni_upload.py`).
   The full interface: `--root <repo>` (default as above) and either
   `--list-destinations`, `--list-copies` or all four of `--image <ref>`,
   `--revision <sha>`, `--hashes <file>` and `--out <file>`.
2. `docker run --rm --network none --entrypoint sha256sum "$TAG" <destinations>` hashes
   those files **inside the pushed image**.
3. The tool builds a schema-1 descriptor from the pushed digest (`RepoDigests`),
   `GITHUB_SHA` and those hashes, and runs every check above except the `IMAGE` pin
   (`check_pin=False`), because the new image isn't pinned yet. It refuses a hash list
   that misses, repeats or adds a destination, any line that isn't `sha256sum` output,
   and baked files that differ from the repo at `GITHUB_SHA`. A refused descriptor is
   not written.
4. The descriptor goes to the step summary and to the `image-release-descriptor`
   artifact (90 days).

The next `IMAGE` pin PR commits that exact descriptor. The strict CLI then also checks
the pin. `tests/test_image_descriptor.py` covers each refusal and the workflow step.

## Qualified release (#872)

The committed descriptor is `docs/image-release.json`. The `IMAGE` pin lives in
`.github/workflows/geni-upload.yml` and the fixed protected executor, both checked
for equality. The real-repository release test checks the exact qualified build context
the descriptor itself names - its `engine_revision`, read from the descriptor
rather than fixed in the test, the same way the publisher guard works - against
the committed descriptor and the current legacy workflow. It checks all
legacy COPY bytes, the entrypoint, the pin and workflow routing. The separate
runtime test still imports the protected executor and checks its actual IMAGE.
CI must fetch the full Git history for this check, including inside the test
container. Missing history is a failure, not an exception.

[Publish run 45400095411](https://github.com/reihlinstinct/geni-uploader/actions/runs/45400095411)
built reviewed engine `5dab7d2ffec431f5b1ac01f5436a8996b5c1782e`, verified all
14 Dockerfile COPY destinations inside the image, audited history, pushed the
immutable digest and emitted the exact descriptor committed here. An independent
registry read verified the manifest digest, config and COPY-bearing layer blob
hashes, all 14 baked file hashes, and the entrypoint. Both baked uploader paths
contain the reviewed no-redirect transport from #866. No Geni token was used. The exact entrypoint hash happens to contain a phone-shaped
digit substring; its single line-anchored scanner baseline entry is a verified
cryptographic-hash false positive, not personal data.

Changing the baked sources of a shipped image requires a separately qualified
image and matching descriptor. This pin does not approve a live upload, repair a
custody-only OAuth bundle, or bypass protected deployment review.

## Offline lane preflight

```sh
python tools/image_lane_preflight.py --root . legacy
python tools/image_lane_preflight.py --root . strict-candidate --revision SOURCE_COMMIT --tree SOURCE_TREE --baked-hashes BAKED_SHA256_FILE
```

`legacy` checks the frozen legacy Git inputs and both current legacy pin references.
It does not check that the working root is safe for the legacy publisher; the normal
`python tools/image_provenance.py docs/image-release.json` still checks that working
root. `strict-candidate` compares a separately authenticated no-push receipt against
the named exact commit/tree and all of its baked source blobs. It produces inventory
evidence only. It does not authenticate the receipt, inspect a registry, produce a
release descriptor or qualify a strict runtime pin. The existing CI candidate
Docker build and baked-byte comparison still run without publishing.

## Limits
- Verifying the digest itself, meaning that the registry serves those bytes under that
  digest, needs registry access and stays out of offline CI. The emitting step trusts
  the digest Docker reports right after its own push.
- No change to `src/geni_uploader/client/upload.py`, the Dockerfile or `entrypoint.sh`. No Geni, dispatch,
  token or publishing in tests.

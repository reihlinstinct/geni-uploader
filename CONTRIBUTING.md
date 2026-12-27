# Contributing

- Work on a branch or fork and open a PR. One focused change per PR, tests included; `ruff check .` and `pytest` must pass.
- Never push directly to `master`. The account that opened a PR may merge it after an independent review and green CI. Follow any required repository checks and approvals.
- `src/geni_uploader/client/upload.py` is byte-synced with a reviewed private copy: changes to it are synced to both repos identically and pinned in a new reviewed image.
  `src/geni_uploader/client/source_details.py` and `src/geni_uploader/client/cli_spec.py` are part of the same reviewed unit (`src/geni_uploader/client/upload.py` and `src/geni_uploader/client/source_details.py` import `src/geni_uploader/client/cli_spec.py` at module load): sync all three files identically and pin them in the same new image. The release descriptor hashes every Dockerfile `COPY` destination, including `/opt/source_details.py` and `/opt/cli_spec.py`.
- No personal data, real names, profile IDs, tokens or GEDCOM content in any file, issue or PR. Use invented examples.

## Issues: labels, milestones and order

The same scheme is used in every public repo, defined in
[collaboration-docs CONTRIBUTING](https://github.com/reihlinstinct/collaboration-docs/blob/main/CONTRIBUTING.md).
Do not add parallel label schemes.

**Labels** (every open issue has one type, one area and one priority)
- `type: feature | fix | task | docs | security` - the kind of work.
- `area: ...` - the part of the project. In this repo: `area: uploader`, `area: ci`, `area: containers`, `area: docs`, `area: security`, `area: quality`.
- `priority: high | medium | low` - high is done first.
- `status: blocked | held | in-progress | needs-review` - only when it applies. `status: in-progress` means someone claimed it.
- `needs-triage` - not sorted yet. Remove it when the three labels above are set.
- `good first issue` - small and clear, a good place to start.

The older GitHub default labels (`bug`, `enhancement`, `documentation`, ...) stay for history; new issues use the scheme above.

**Milestones:** `Now` (in progress or due this week), `Next` (planned after Now), `Later` (backlog). High priority goes to Now, medium to Next, low to Later, unless the maintainer decides otherwise.

**Picking an issue:** filter by milestone `Now`, then `Next`. Take high priority first. Skip blocked, held and in-progress items. Comment "taking this" on the issue, then open a PR that references it (`fixes #N` / `refs #N`).

## File placement (enforced)

Decide where a file lives BEFORE creating it; moving afterwards does not happen. New code never goes in the repository root: library and runner code goes under `src/geni_uploader/`, one-off utilities under `tools/` or `scripts/`, tests under `tests/`. The contract in `.repo-layout.yml` lists the allowed directories, the file types permitted in each, and the required community-standards files; `tools/check_repo_layout.py` enforces it in CI (`tests/test_repo_layout.py`). A new kind of file means updating the contract in the same PR. Every design doc states the target paths of the files it introduces; the layout map lives in `ARCHITECTURE.md`.

## Placeholder data in public files (enforced)

Public docs, tests and examples never contain real or ad-hoc invented personal data (names, surnames, phones, national IDs, profile IDs). Use the canonical personas in `synthetic/personas.json`; the values are provably non-real (see `docs/synthetic-personas.md`). `tools/check_public_placeholders.py` enforces the rule in CI against a line-anchored baseline; new violations fail the build. Real names are still a review responsibility - the scanner is pattern-only.

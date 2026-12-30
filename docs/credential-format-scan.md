# Credential-format scan

`tools/check_credentials.py` is the offline guard against a credential pasted
into the tree. It matches the credential shapes themselves, so it needs no key,
no policy file and no network, and it runs on every pull request in the `layout`
job of `.github/workflows/ci.yml`.

It complements the keyed private-term scanner in
[keyed public terms](keyed-public-terms-design.md): that one matches the terms a
private policy lists, and it cannot see a credential nobody listed. Neither one
is a secret scanner over git history; both read the current tree only.

```sh
python tools/check_credentials.py [--root DIR] [--findings]
```

## Families

| Family | Shape |
| --- | --- |
| `github-token` | `ghp_`, `gho_`, `ghu_`, `ghs_` (installation) or `ghr_`, then exactly 36 base62 characters, at a token boundary |
| `github-fine-grained` | `github_pat_`, 22 base62 characters, `_`, then 59 base62 characters |
| `pem-private-key` | a `-----BEGIN ... PRIVATE KEY-----` header, including the armored `PGP PRIVATE KEY BLOCK` form, with a whole line of at least 32 characters of base64 key material within the next three non-empty, non-armor lines; armor header lines such as `Version:` or `Comment:` are stepped over without counting toward that limit |

A bare PEM header is not a finding, and neither is a header followed by a
placeholder such as `synthetic-test-key`: the header carries no secret on its
own and the repository documents the format in code and tests. Key material is
what makes a finding.

## Output and exit codes

Findings are `PATH:LINE:FAMILY` with `--findings`; without it the result line
carries only the count. Every match counts, in all three families, so two tokens
of one family on one line are two findings, and so are two PEM headers on one
line. The matched text is never printed, logged or put into an
exception message, including on the error path, which names a fixed reason and
no path. A path that itself looks like a credential is shown as `<file #N>`, its
1-based position in globally sorted relative-path order, the same convention the
private-term scanner uses.

- `credential scan: clean (0 findings)`, exit 0.
- `credential scan: blocked (N findings)`, exit 1.
- `credential scan: not evaluated (<reason>)`, exit 2: the root is not a
  directory, a directory could not be listed, a path could not be inspected, a
  file could not be read, or the file cap was exceeded. A scan that could not
  run never reports clean, so an unreadable directory is a failure rather than a
  silent skip.

Files are read as bytes, skipped when they look binary (a NUL byte in the first
8 KiB) or exceed 4 MiB, and symlinks and special files are never followed. The
walk is deterministic: sorted paths, sorted findings.

## Test fixtures

The suite in `tests/test_check_credentials.py` assembles every credential-shaped
string at run time from fragments, so the repository carries no literal that a
scanner would have to allowlist, and one test asserts the tree itself scans
clean. Documentation that needs to show a token shows its shape or a bracketed
description, never a value.

## Limits

- The PEM lookahead steps over armor header lines without counting them, so
  there is no bound on how many of them may sit between the header and the key
  material: an armored block whose armor section is long is still found. The
  armor form it recognises is any single-line `Label:` or `Label: value`, which
  also covers a bare `Label:`; `Label:value` with no space is not treated as
  armor and counts as an ordinary line. At most two other non-empty lines may
  sit between the header and the material, and a third line that is not the
  material ends the lookahead; a line starting with five dashes ends it at once.
- The scan is pattern-only. A credential in an unfamiliar format, an encoded
  copy, a credential split across lines, or one already in git history is not
  detected here. The PEM heuristic also accepts a whole line of 32 or more
  base64 characters behind a header, so a 64-character hex digest alone on such
  a line would be reported as a finding. The material must be the whole stripped
  line: a key pasted as `key=<material>`, inside a JSON or YAML value, or with a
  space inside the line is not found.
- Detection is not remediation. A finding means the value must be rotated and
  the tree cleaned; deleting the line alone leaves the value in history.
- The walk skips `.git` directories and never follows symlinks or special
  files. It stops after 20,000 files and reports `not evaluated` rather than a
  partial result.
- No workflow dispatches, credentials or hosted runs are involved. The check is
  read-only and stdlib-only.

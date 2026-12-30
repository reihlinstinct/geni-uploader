"""Offline credential-format scan: value-free findings (#845).

The keyed private-term scanner (`tools/check_private_terms.py`) matches the
terms of a supplied private policy; it cannot see a credential that was never
listed as a term. This checker covers the credential shapes themselves, so a
token pasted into a doc, a test or a workflow fails the ordinary offline CI job
without any key, network call or private policy.

Families (fixed, no configuration):
  - `github-token`: a GitHub classic token, `ghp_`, `gho_`, `ghu_`, `ghs_`
    (installation) or `ghr_`, followed by exactly 36 base62 characters.
  - `github-fine-grained`: `github_pat_`, 22 base62 characters, `_`, then 59
    base62 characters.
  - `pem-private-key`: a `-----BEGIN ... PRIVATE KEY-----` header, including
    the armored `PGP PRIVATE KEY BLOCK` form, followed within the next three
    non-empty, non-armor lines by at least 32 characters of base64 key material.
    Armor header lines (`Key: value`) are stepped over without counting toward
    that limit, so any number of them may sit between the header and the
    material. A bare header, or a header
    followed by a non-base64 placeholder such as `synthetic-test-key`, is not a
    finding: the header alone carries no secret and the repository documents
    the format. Every match on a line is counted, for all three families, so two
    tokens of one family on one line are two findings and so are two headers.

Output is value-free by construction: a finding is `PATH:LINE:FAMILY` with
`--findings`, and the default result line carries only the count. The matched
text is never printed, never logged and never put into an exception message,
including on the error path, which reports a fixed reason and no path. A path
that itself looks like a credential is shown as `<file #N>`, its 1-based
position in globally sorted relative-path order, the same convention the
private-term scanner uses.

Symlinks and special files are skipped, never followed. Usage:
  python tools/check_credentials.py [--root DIR] [--findings]
Exit 0 clean, 1 findings, 2 not evaluated: the root is not a directory, a
directory could not be listed, a path could not be inspected, a file could not
be read, or the file cap was exceeded. Standard library only.
"""

from __future__ import annotations

import argparse
import os
import re
import stat
import sys

SCANNER_VERSION = 1
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_FILES = 20000
PEM_LOOKAHEAD = 3

GITHUB_CLASSIC = re.compile(r'(?<![A-Za-z0-9])gh[pousr]_[A-Za-z0-9]{36}(?![A-Za-z0-9])')
GITHUB_FINE_GRAINED = re.compile(
    r'(?<![A-Za-z0-9])github_pat_[A-Za-z0-9]{22}_[A-Za-z0-9]{59}(?![A-Za-z0-9])')
PEM_HEADER = re.compile(r'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----')
PEM_MATERIAL = re.compile(r'[A-Za-z0-9+/]{32,}={0,2}')
ARMOR_HEADER = re.compile(r'[A-Za-z][A-Za-z0-9-]*:( .*)?')

FAMILIES = ('github-token', 'github-fine-grained', 'pem-private-key')


class Stop(Exception):
    """The scan cannot be evaluated; the message is value-free."""


def _lines(text):
    return text.split('\n')


def _pem_finding(lines, index):
    """A PEM header only counts with real key material close behind it."""
    seen = 0
    for line in lines[index + 1:]:
        stripped = line.strip()
        if not stripped or ARMOR_HEADER.fullmatch(stripped):
            continue
        if stripped.startswith('-----'):
            return False
        if PEM_MATERIAL.fullmatch(stripped):
            return True
        seen += 1
        if seen >= PEM_LOOKAHEAD:
            return False
    return False


def scan_text(text):
    """Yield (line_number, family) for one file's decoded text, in order."""
    lines = _lines(text)
    for number, line in enumerate(lines, start=1):
        for _ in GITHUB_CLASSIC.finditer(line):
            yield number, 'github-token'
        for _ in GITHUB_FINE_GRAINED.finditer(line):
            yield number, 'github-fine-grained'
        for _ in PEM_HEADER.finditer(line):
            if _pem_finding(lines, number - 1):
                yield number, 'pem-private-key'


def _decode(raw):
    if b'\0' in raw[:8192]:
        return None
    return raw.decode('utf-8', 'replace')


def _relative_files(root):
    """Sorted (absolute, relative) pairs; no symlinks, no special files."""
    if not os.path.isdir(root):
        raise Stop('root is not a directory')
    out = []

    def failed(error):
        raise Stop('a directory could not be listed')

    for base, dirs, files in os.walk(root, onerror=failed):
        dirs[:] = sorted(d for d in dirs if d != '.git')
        for name in sorted(files):
            path = os.path.join(base, name)
            try:
                info = os.lstat(path)
            except OSError:
                raise Stop('a path could not be inspected') from None
            if stat.S_ISLNK(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            out.append((path, os.path.relpath(path, root)))
            if len(out) > MAX_FILES:
                raise Stop('file cap exceeded')
    out.sort(key=lambda item: item[1])
    return out


def scan(root):
    """Return the sorted findings as (display_path, line, family) tuples."""
    results = []
    for position, (path, relative) in enumerate(_relative_files(root), start=1):
        try:
            if os.path.getsize(path) > MAX_FILE_BYTES:
                continue
            with open(path, 'rb') as handle:
                raw = handle.read(MAX_FILE_BYTES + 1)
        except OSError:
            raise Stop('a file could not be read') from None
        text = _decode(raw)
        if text is None:
            continue
        found = list(scan_text(text))
        if not found:
            continue
        display = relative
        if any(scan_text(relative)):
            display = f'<file #{position}>'
        for number, family in found:
            results.append((display, number, family))
    return sorted(results, key=lambda item: (item[0], item[1], item[2]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--root', default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    parser.add_argument('--findings', action='store_true',
                        help='print PATH:LINE:FAMILY for each finding')
    args = parser.parse_args(argv)
    try:
        results = scan(args.root)
    except Stop as stop:
        print(f'credential scan: not evaluated ({stop})')
        return 2
    if not results:
        print('credential scan: clean (0 findings)')
        return 0
    if args.findings:
        for display, number, family in results:
            print(f'{display}:{number}:{family}')
    print(f'credential scan: blocked ({len(results)} findings)')
    return 1


if __name__ == '__main__':
    sys.exit(main())

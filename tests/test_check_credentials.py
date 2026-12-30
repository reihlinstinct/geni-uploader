"""Credential-format scan contracts (#845). Synthetic fixtures only.

Every credential-shaped string in this file is assembled at run time from
fragments, so the repository never carries a literal that the scanner (or a
hosted scanner) would have to allowlist. The sentinel tests check the value-free
contract: a finding names its family, never the matched text.
"""
import subprocess
import sys
from pathlib import Path

import pytest

import tools.check_credentials as checker

ROOT = Path(__file__).resolve().parent.parent
SCANNER = ROOT / 'tools' / 'check_credentials.py'

CLASSIC_PREFIXES = ('ghp', 'gho', 'ghu', 'ghs', 'ghr')


def classic(prefix='ghp', length=36, filler='A'):
    return f'{prefix}_{filler * length}'


def fine_grained(first=22, second=59, filler='b'):
    return f'github_pat_{filler * first}_{filler * second}'


def pem(*lines):
    return '\n'.join(lines)


PEM_HEADER = '-----BEGIN ' + 'RSA PRIVATE KEY' + '-----'
PEM_END = '-----END ' + 'RSA PRIVATE KEY' + '-----'


def run_checker(*args, cwd=ROOT):
    return subprocess.run([sys.executable, str(SCANNER), *args],
                          check=False, capture_output=True, text=True, cwd=cwd)


def write(tmp_path, name, text):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return path


@pytest.mark.parametrize('prefix', CLASSIC_PREFIXES)
def test_every_classic_prefix_is_a_finding(prefix):
    token = classic(prefix)
    assert list(checker.scan_text(f'x {token} y')) == [(1, 'github-token')]


def test_fine_grained_token_is_a_finding():
    assert list(checker.scan_text(fine_grained())) == [(1, 'github-fine-grained')]


def test_pem_key_material_is_a_finding():
    body = 'MIIEow' + 'A' * 60
    text = pem(PEM_HEADER, body, PEM_END)
    assert list(checker.scan_text(text)) == [(1, 'pem-private-key')]


@pytest.mark.parametrize('text', [
    'ghp_' + 'A' * 35,                      # one character short
    'ghp_' + 'A' * 37,                      # one character long
    'ghx_' + 'A' * 36,                      # unknown prefix
    'xghp_' + 'A' * 36,                     # not a token boundary
    'ghp_' + '<' + 'your token here' + '>',  # documented placeholder
    'github_pat_' + 'b' * 22,               # fine-grained without the second half
    'github_pat_' + 'b' * 22 + '_' + 'b' * 58,
    PEM_HEADER,                              # header alone carries no secret
    pem(PEM_HEADER, 'synthetic-test-key', PEM_END),  # non-base64 placeholder body
    pem(PEM_HEADER, PEM_END),                # empty body
])
def test_near_misses_are_not_findings(text):
    assert list(checker.scan_text(text)) == []


def test_header_and_key_split_across_blank_lines_still_counts():
    body = 'MIIEow' + 'A' * 60
    assert list(checker.scan_text(pem(PEM_HEADER, '', body))) == [(1, 'pem-private-key')]


def test_armored_pgp_private_key_is_a_finding():
    body = 'MIIEow' + 'A' * 60
    header = '-----BEGIN ' + 'PGP PRIVATE KEY BLOCK' + '-----'
    end = '-----END ' + 'PGP PRIVATE KEY BLOCK' + '-----'
    text = pem(header, 'Version: GnuPG v2', '', body, end)
    assert list(checker.scan_text(text)) == [(1, 'pem-private-key')]


def test_two_tokens_of_one_family_on_a_line_are_two_findings():
    text = f'{classic()} and {classic()}'
    assert list(checker.scan_text(text)) == [(1, 'github-token'), (1, 'github-token')]


def test_armor_headers_do_not_hide_the_key_material():
    body = 'MIIEow' + 'A' * 60
    text = pem(PEM_HEADER, 'Comment: synthetic', 'Key: value', 'Proc-Type: 4,ENCRYPTED', body)
    assert list(checker.scan_text(text)) == [(1, 'pem-private-key')]


def test_scan_reports_path_line_and_family(tmp_path):
    token = classic()
    write(tmp_path, 'docs/leak.md', f'first line\ntoken: {token}\n')
    assert checker.scan(tmp_path) == [('docs/leak.md', 2, 'github-token')]


def test_scan_is_sorted_and_ignores_git_and_binaries(tmp_path):
    write(tmp_path, 'b.md', classic())
    write(tmp_path, 'a.md', classic())
    write(tmp_path, '.git/config', classic())
    (tmp_path / 'blob.bin').write_bytes(b'\0\0' + classic().encode())
    assert [row[0] for row in checker.scan(tmp_path)] == ['a.md', 'b.md']


def test_unreadable_directory_is_not_evaluated(tmp_path, monkeypatch, capsys):
    write(tmp_path, 'a.md', 'nothing here\n')

    def walk(root, onerror=None, **kwargs):
        if onerror is not None:
            onerror(PermissionError('denied'))
        return iter(())

    monkeypatch.setattr(checker.os, 'walk', walk)
    assert checker.main(['--root', str(tmp_path)]) == 2
    assert 'credential scan: not evaluated (a directory could not be listed)' in capsys.readouterr().out


def test_file_positions_are_globally_sorted(tmp_path):
    """<file #N> is the sorted relative-path position, not the walk's order.

    The credential-shaped directory sorts before the plain file, while the walk
    lists the root's files before descending; only the global sort makes the
    token file #1 rather than #2.
    """
    token = classic(filler='M')
    write(tmp_path, 'zzz.md', f'token: {token}\n')
    write(tmp_path, f'{token}-dir/x.md', f'token: {token}\n')
    result = run_checker('--root', str(tmp_path), '--findings')
    assert token not in result.stdout
    assert '<file #1>:1:github-token' in result.stdout
    assert 'zzz.md:1:github-token' in result.stdout


def test_two_headers_on_one_line_are_two_findings():
    body = 'MIIEow' + 'A' * 60
    text = f'{PEM_HEADER} {PEM_HEADER}\n{body}'
    assert list(checker.scan_text(text)) == [(1, 'pem-private-key'), (1, 'pem-private-key')]


def test_an_empty_valued_armor_header_is_stepped_over():
    body = 'MIIEow' + 'A' * 60
    text = pem(PEM_HEADER, 'Comment:', 'Key:', 'Version:', body)
    assert list(checker.scan_text(text)) == [(1, 'pem-private-key')]


def test_clean_tree_exits_zero(tmp_path):
    write(tmp_path, 'README.md', '# nothing to see\n')
    result = run_checker('--root', str(tmp_path))
    assert result.returncode == 0
    assert result.stdout.strip() == 'credential scan: clean (0 findings)'


def test_finding_exits_one_and_never_prints_the_value(tmp_path):
    token = classic(filler='Z')
    write(tmp_path, 'notes.md', f'token: {token}\n')
    result = run_checker('--root', str(tmp_path), '--findings')
    assert result.returncode == 1
    assert token not in result.stdout and token not in result.stderr
    assert token[:12] not in result.stdout and token[:12] not in result.stderr
    assert 'notes.md:1:github-token' in result.stdout
    assert 'credential scan: blocked (1 findings)' in result.stdout


def test_default_output_carries_only_the_count(tmp_path):
    write(tmp_path, 'notes.md', classic())
    result = run_checker('--root', str(tmp_path))
    assert result.returncode == 1
    assert result.stdout.strip() == 'credential scan: blocked (1 findings)'


def test_error_path_is_value_free(tmp_path, monkeypatch, capsys):
    """The sentinel survives an unreadable file: no value, no traceback."""
    token = classic(filler='Q')
    path = write(tmp_path, 'notes.md', f'token: {token}\n')

    real_open = open

    def fail(target, *args, **kwargs):
        if str(target) == str(path):
            raise PermissionError(f'denied for {token}')
        return real_open(target, *args, **kwargs)

    monkeypatch.setattr('builtins.open', fail)
    assert checker.main(['--root', str(tmp_path)]) == 2
    out, err = capsys.readouterr()
    assert token not in out and token not in err
    assert 'credential scan: not evaluated (a file could not be read)' in out


def test_missing_root_is_not_evaluated(tmp_path):
    result = run_checker('--root', str(tmp_path / 'absent'))
    assert result.returncode == 2
    assert result.stdout.strip() == 'credential scan: not evaluated (root is not a directory)'


def test_a_credential_shaped_path_is_not_echoed(tmp_path):
    """A finding in a file whose own name looks like a token hides the name."""
    name_token, body_token = classic(filler='P'), classic(filler='K')
    write(tmp_path, f'{name_token}.md', f'token: {body_token}\n')
    result = run_checker('--root', str(tmp_path), '--findings')
    assert result.returncode == 1
    assert name_token not in result.stdout and body_token not in result.stdout
    assert '<file #1>:1:github-token' in result.stdout


def test_the_repository_itself_is_clean():
    """The tree ships no literal credential shape (fixtures are assembled)."""
    result = run_checker()
    assert result.returncode == 0, result.stdout

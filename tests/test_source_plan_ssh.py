"""Use local Git objects; only the mocked fetch avoids network access."""
import subprocess

import pytest

from geni_uploader.runners import source_plan_ssh as ssh

KEY = '-----BEGIN OPENSSH PRIVATE KEY-----\nsynthetic-test-key\n-----END OPENSSH PRIVATE KEY-----'


def git(directory, *args):
    return subprocess.check_output(['/usr/bin/git', '-C', str(directory), *args]).strip().decode()


@pytest.mark.parametrize('bad', [None, 'moved', 'symlink', 'executable', 'missing', 'root-state', 'other-host', 'fetch-error'])
def test_materializes_only_ordinary_pinned_package(tmp_path, bad):
    remote = tmp_path / 'upstream'
    remote.mkdir()
    git(remote, 'init', '-q')
    git(remote, 'symbolic-ref', 'HEAD', 'refs/heads/ZZ-source')
    folder = remote / 'packages' / 'ZZ'
    folder.mkdir(parents=True)
    archived = folder / ('extra.yaml' if bad == 'missing' else 'manifest.yaml')
    archived.write_bytes(b'ZZ exact data bytes\n')
    (remote / 'unrelated.txt').write_bytes(b'not in the package\n')
    if bad == 'symlink':
        (folder / 'link').symlink_to('../../unrelated.txt')
    if bad == 'executable':
        archived.chmod(0o755)
    if bad == 'root-state':
        (remote / ssh.ROOT_STATE).write_text('{}')
    git(remote, 'add', '.')
    git(remote, '-c', 'user.email=zz@example.invalid', '-c', 'user.name=ZZ',
        '-c', 'commit.gpgsign=false', 'commit', '-qm', 'Synthetic pinned package')
    actual = git(remote, 'rev-parse', 'HEAD')
    temp = tmp_path / 'stage'
    temp.mkdir()
    ssh_url = 'ssh://git@github.com/ZZ/ZZ-data.git'
    checked = []
    def call(argv, **kwargs):
        if 'fetch' in argv:
            assert ssh_url in argv and 'refs/heads/ZZ-source' in argv
            assert all(flag in kwargs['env']['GIT_SSH_COMMAND'] for flag in (
                'StrictHostKeyChecking=yes', 'IdentityAgent=none', 'HostKeyAlgorithms=ssh-ed25519'))
            assert set(kwargs['env']) == {'PATH','HOME','LC_ALL','GIT_CONFIG_NOSYSTEM',
                'GIT_CONFIG_GLOBAL','GIT_TERMINAL_PROMPT','GIT_SSH_VARIANT','GIT_SSH_COMMAND'}
            assert (temp / 'plan-known-hosts').read_text() == ssh.HOST_KEY
            assert (temp / 'plan-ssh-key').stat().st_mode & 0o777 == 0o600
            if bad == 'fetch-error':
                raise subprocess.CalledProcessError(1, argv)
            argv = [str(remote) if x == ssh_url else x for x in argv]
            checked.append('fetch')
        if 'ls-tree' in argv:
            assert not (temp / 'plan-ssh-key').exists()
        assert kwargs.pop('check') is True
        return subprocess.run(argv, check=True, **kwargs)
    config = {'private_repo_url': ('https://github.com/ZZ/ZZ-data.git' if bad != 'other-host'
                                   else 'https://other.invalid/ZZ/ZZ-data.git'),
              'private_ref': 'ZZ-source', 'private_expect_sha': 'a'*40 if bad=='moved' else actual,
              'manifest_path': 'packages/ZZ/manifest.yaml'}
    with (tmp_path / 'log').open('wb') as log:
        if bad:
            with pytest.raises((ValueError, subprocess.CalledProcessError)):
                ssh.materialize(config, KEY, temp, log, call)
            assert not (temp / 'source-package').exists()
        else:
            assert ssh.materialize(config, KEY, temp, log, call) == 'manifest.yaml'
            assert checked == ['fetch']
            package = temp / 'source-package'
            assert [p.name for p in package.iterdir()] == ['manifest.yaml']
            assert (package / 'manifest.yaml').read_bytes() == archived.read_bytes()
    assert not (temp / 'checkout').exists() and not (temp / 'plan-ssh-key').exists()
    assert 'synthetic-test-key' not in (tmp_path / 'log').read_text()

"""Fetch the exact private data package for a read-only PLAN, never for RUN."""
import re
import shlex
import shutil
import subprocess
from pathlib import PurePosixPath

HTTPS_REPO = re.compile(r'https://github\.com/([A-Za-z0-9_-]+/[A-Za-z0-9_.-]+\.git)\Z')
ROOT_STATE = 'geni-upload-state.json'
# https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints
HOST_KEY = 'github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl\n'
MAX_FILES = 100
MAX_BYTES = 128 * 1024 * 1024
SAFE_PART = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}\Z')


def require(ok):
    if not ok:
        raise ValueError('invalid pinned PLAN checkout')


def materialize(config, value, temp, log, call=subprocess.run):
    repo = HTTPS_REPO.fullmatch(config['private_repo_url'])
    require(repo is not None)
    ssh_url = 'ssh://git@github.com/' + repo[1]
    require(re.fullmatch(r'[0-9a-f]{40}', config['private_expect_sha']))
    manifest = PurePosixPath(config['manifest_path'])
    require(len(manifest.parts) > 1 and all(SAFE_PART.fullmatch(p) for p in manifest.parts))
    require(type(value) is str and 0 < len(value) <= 4096
            and value.startswith('-----BEGIN OPENSSH PRIVATE KEY-----\n')
            and value.rstrip('\n').endswith('\n-----END OPENSSH PRIVATE KEY-----'))
    checkout = temp / 'checkout'
    key, hosts = temp / 'plan-ssh-key', temp / 'plan-known-hosts'
    checkout.mkdir(mode=0o700)
    env = {'PATH': '/usr/local/bin:/usr/bin:/bin', 'HOME': str(temp), 'LC_ALL': 'C',
           'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': '/dev/null',
           'GIT_TERMINAL_PROMPT': '0', 'GIT_SSH_VARIANT': 'ssh'}
    ssh = ['/usr/bin/ssh', '-F', '/dev/null', '-i', str(key),
           '-o', 'IdentitiesOnly=yes', '-o', 'IdentityAgent=none', '-o', 'BatchMode=yes',
           '-o', 'StrictHostKeyChecking=yes', '-o', 'GlobalKnownHostsFile=/dev/null',
           '-o', f'UserKnownHostsFile={hosts}', '-o', 'HostKeyAlgorithms=ssh-ed25519',
           '-o', 'ConnectTimeout=15']
    env['GIT_SSH_COMMAND'] = shlex.join(ssh)

    def git(*args, data=False):
        result = call(['/usr/bin/git', '-C', str(checkout), *args], env=env,
                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if data else log,
                      stderr=log, check=True, timeout=90)
        return result.stdout if data else None

    try:
        key.write_text(value.rstrip('\n') + '\n')
        key.chmod(0o600)
        hosts.write_text(HOST_KEY)
        hosts.chmod(0o600)
        ref = 'refs/heads/' + config['private_ref']
        git('check-ref-format', ref)
        git('init', '--quiet', '--template=')
        git('fetch', '--quiet', '--no-tags', '--no-recurse-submodules', '--depth=1', ssh_url, ref)
        key.unlink()
        require(git('rev-parse', '--verify', 'FETCH_HEAD^{commit}', data=True).strip().decode()
                == config['private_expect_sha'])
        # The pinned client normally runs at the repo root. Do not silently
        # omit a root state file when using the bounded package-only checkout.
        require(not git('ls-tree', '-z', 'FETCH_HEAD', '--', ROOT_STATE, data=True))
        parent = manifest.parent.as_posix()
        raw = git('ls-tree', '-r', '-z', '--full-tree', 'FETCH_HEAD', '--', parent, data=True)
        items = raw.split(b'\0')
        require(items.pop() == b'' and 0 < len(items) <= MAX_FILES)
        files = {}; total = 0
        for item in items:
            header, filename = item.split(b'\t', 1)
            mode, kind, oid = header.decode().split()
            require(mode == '100644' and kind == 'blob' and re.fullmatch(r'[0-9a-f]{40}', oid))
            relative = PurePosixPath(filename.decode('ascii')).relative_to(manifest.parent)
            require(relative.parts and all(SAFE_PART.fullmatch(p) for p in relative.parts))
            require(relative not in files)
            size = int(git('cat-file', '-s', oid, data=True))
            total += size
            require(size >= 0 and total <= MAX_BYTES)
            files[relative] = (oid, size)
        require(PurePosixPath(manifest.name) in files)
        dest = temp / 'source-package'
        dest.mkdir(mode=0o700)
        for relative, (oid, size) in files.items():
            blob = git('cat-file', 'blob', oid, data=True)
            require(len(blob) == size)
            path = dest.joinpath(*relative.parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('xb') as f:
                f.write(blob)
        return manifest.name
    finally:
        key.unlink(missing_ok=True)
        hosts.unlink(missing_ok=True)
        shutil.rmtree(checkout)

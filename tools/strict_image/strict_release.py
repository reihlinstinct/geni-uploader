"""Stage exact tracked build inputs and check local or registry release evidence.

Registry commands use anonymous public pull access to a fixed package. This
helper neither builds nor pushes images, reads standing credentials, sets pins,
nor accesses Geni. Independent receipt checks accept pre-collected blob bytes.
"""
import hashlib
import json
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parents[2] / 'docs' / 'strict-image-release'
HEAD = '7c8e6953765b36645c350c3a7a924e3a64e5094b'
TREE = '4f90bac02135e5847fc0c8b8d46d23d563e5d547'
PACKAGE = 'ghcr.io/reihlinstinct/geni-uploader'
TAG = f'{PACKAGE}:strict-{HEAD}'
SOURCE_URL = 'https://github.com/reihlinstinct/geni-uploader'
ENTRYPOINT = '/usr/local/bin/geni-uploader-entrypoint'
HEX = re.compile(r'[a-f0-9]{64}')
D32 = re.compile(r'sha256:[a-f0-9]{64}')
MANIFESTS = {
    'application/vnd.oci.image.manifest.v1+json',
    'application/vnd.docker.distribution.manifest.v2+json',
}
CONFIGS = {'application/vnd.oci.image.config.v1+json', 'application/vnd.docker.container.image.v1+json'}
LAYERS = {'application/vnd.oci.image.layer.v1.tar+gzip', 'application/vnd.docker.image.rootfs.diff.tar.gzip'}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    out = {}
    for key, value in pairs:
        need(key not in out, 'duplicate JSON key')
        out[key] = value
    return out


def doc(data):
    result = json.loads(data, object_pairs_hook=unique)
    need(type(result) is dict, 'JSON object required')
    return result


def inventory():
    expected = doc((HERE / 'reviewed-inventory.json').read_bytes())
    hosted = doc((HERE / 'hosted-no-push-receipt.json').read_bytes())
    # Reuse the already-reviewed hash for the unchanged generic entrypoint.
    # The complete normalized receipts below still bind that value independently.
    marker = 'ref:legacy-entrypoint-digest'
    need(expected['destinations'][ENTRYPOINT]['sha256'] == marker
         and hosted['baked_and_source_sha256'][ENTRYPOINT] == marker, 'entrypoint reference binding')
    legacy = doc((HERE.parent / 'image-release.json').read_bytes())['files'][ENTRYPOINT]
    need(type(legacy) is str and HEX.fullmatch(legacy), 'legacy entrypoint digest shape')
    expected['destinations'][ENTRYPOINT]['sha256'] = legacy
    hosted['baked_and_source_sha256'][ENTRYPOINT] = legacy
    expected_commitments = (
        '0962d20a8b2279ab85034befa75d617403d44275d9edf8e0b5dbdd18926b0876',
        '1852a27a5b7492333a7712eae42cccdb538b9948029c97b6029d81bd7a628b77',
    )
    need(tuple(sha(json.dumps(receipt, sort_keys=True, separators=(',', ':')).encode())
               for receipt in (expected, hosted)) == expected_commitments, 'reviewed receipt commitment changed')
    need(hosted['source_head'] == HEAD and hosted['source_tree'] == TREE
         and hosted['comparison_tree'] == expected['reviewed_tree'], 'hosted source binding')
    need(hosted['entrypoint_expected'] == expected['entrypoint'] == ENTRYPOINT, 'entrypoint evidence')
    need(len(expected['destinations']) == 17 and all(type(row) is dict
         and set(row) == {'source', 'sha256'} for row in expected['destinations'].values()), 'inventory shape')
    need({p: item['sha256'] for p, item in expected['destinations'].items()}
         == hosted['baked_and_source_sha256'], 'hosted byte evidence')
    return expected


def git(repo, *args):
    return subprocess.check_output(['git', '--no-replace-objects', '-C', repo, *args])


def reviewed_context(repo):
    """Return Dockerfile and only reviewed COPY sources, none from the working tree."""
    expected = inventory()
    need(git(repo, 'show', '-s', '--format=%H %T', HEAD).decode().strip()
         == f'{HEAD} {TREE}', 'exact source tree')
    rows = expected['destinations']
    sources = {'Dockerfile': expected['dockerfile_sha256']}
    for dest, entry in rows.items():
        path, digest = entry['source'], entry['sha256']
        need(re.fullmatch(r'(?:src/geni_uploader/(?:[a-z_]+/)*[a-z_]+\.py|entrypoint\.sh)', path)
             and dest.startswith(('/opt/', '/usr/local/bin/')) and HEX.fullmatch(digest), 'unsafe inventory entry')
        need(sources.get(path, digest) == digest, 'duplicate source disagrees')
        sources[path] = digest
    data = {}
    modes = {}
    for path, digest in sources.items():
        meta = git(repo, 'ls-tree', HEAD, '--', path).split()
        need(len(meta) >= 2 and meta[0] in (b'100644', b'100755') and meta[1] == b'blob',
             f'not a reviewed regular blob: {path}')
        modes[path] = int(meta[0], 8) & 0o777
        data[path] = git(repo, 'show', f'{HEAD}:{path}')
        need(sha(data[path]) == digest, f'source digest mismatch: {path}')
    dockerfile = data['Dockerfile'].decode()
    copy_lines = [line.split() for line in dockerfile.splitlines() if line.startswith('COPY ')]
    need(all(len(row) == 3 for row in copy_lines) and len(copy_lines) == 17 and
         {dest: src for _, src, dest in copy_lines} == {dest: row['source'] for dest, row in rows.items()},
         'Dockerfile and allowlist disagree')
    return data, modes


def stage(repo, empty_path):
    """Write the reviewed build context into a new local directory, never a checkout."""
    data, modes = reviewed_context(repo)
    root = Path(empty_path)
    root.mkdir(mode=0o700)
    for path, raw in data.items():
        target = root / path
        target.parent.mkdir(exist_ok=True, parents=True)
        with target.open('xb') as f:
            f.write(raw)
        target.chmod(modes[path])
    return len(data)


def verify_blob(folder, desc, media_types, *, return_bytes=False):
    need(type(desc) is dict and set(desc) <= {'mediaType', 'digest', 'size', 'annotations'}
         and desc.get('mediaType') in media_types and type(desc.get('digest')) is str
         and D32.fullmatch(desc['digest']) and type(desc.get('size')) is int and desc['size'] > 0,
         'unsupported descriptor')
    path = folder / desc['digest'][7:]
    need(path.is_file() and not path.is_symlink(), 'descriptor blob missing or unsafe')
    digest = hashlib.sha256()
    total = 0
    chunks = []
    with path.open('rb') as f:
        while block := f.read(1 << 20):
            total += len(block)
            digest.update(block)
            if return_bytes:
                need(total <= 2 << 20, 'config too large')
                chunks.append(block)
    need(total == desc['size'] and f'sha256:{digest.hexdigest()}' == desc['digest'], 'blob bytes differ')
    return b''.join(chunks)


def registry_receipt(ref, manifest_raw, blob_dir, baked):
    """Return a digest-bound receipt; no evidence of ACL, acquisition or publication authority."""
    digest = ref.removeprefix(PACKAGE + '@')
    need(ref == PACKAGE + '@' + digest and D32.fullmatch(digest), 'immutable strict ref required')
    need('sha256:' + sha(manifest_raw) == digest, 'raw manifest digest mismatch')
    manifest = doc(manifest_raw)
    need(type(manifest.get('schemaVersion')) is int and manifest['schemaVersion'] == 2
         and manifest.get('mediaType') in MANIFESTS and set(manifest) <=
         {'schemaVersion', 'mediaType', 'config', 'layers', 'annotations'}, 'expected one image manifest, not an index')
    folder = Path(blob_dir)
    cfg = doc(verify_blob(folder, manifest['config'], CONFIGS, return_bytes=True))
    layers = manifest.get('layers')
    need(type(layers) is list and 0 < len(layers) <= 40, 'layer list shape')
    for desc in layers:
        verify_blob(folder, desc, LAYERS)
    runtime = cfg.get('config', {})
    diff_ids = cfg.get('rootfs', {}).get('diff_ids')
    labels = runtime.get('Labels') or {}
    need(cfg.get('os') == 'linux' and cfg.get('architecture') == 'amd64'
         and cfg.get('rootfs', {}).get('type') == 'layers' and type(diff_ids) is list
         and len(diff_ids) == len(layers) and all(type(x) is str and D32.fullmatch(x) for x in diff_ids), 'config platform and rootfs')
    need(runtime.get('Entrypoint') == [ENTRYPOINT] and runtime.get('Cmd') in (None, [])
         and labels.get('org.opencontainers.image.source') == SOURCE_URL
         and labels.get('org.opencontainers.image.revision') == HEAD, 'strict image identity')
    need(baked == {p: row['sha256'] for p, row in inventory()['destinations'].items()}, 'pulled baked bytes differ')
    return {'image': ref, 'source_head': HEAD, 'source_tree': TREE, 'config': manifest['config']['digest'],
            'layers': [layer['digest'] for layer in layers], 'entrypoint': ENTRYPOINT, 'files': baked}


LEGACY_TAG = '8447ae01fa634b194e4f0fee5f1bb15c444867db'
LEGACY_DIGEST = 'sha256:d60157c57eb3e957bcbcc3f0ebeae0c8eb3fbb813728c6c5e5dade0b5d8479fb'
ALLOWED_ENV = {'PATH', 'LANG', 'GPG_KEY', 'PYTHON_VERSION', 'PYTHON_SHA256',
               'PYTHONDONTWRITEBYTECODE', 'PYTHONUNBUFFERED', 'PYTHONPATH'}


def check_build(inspect_raw, baked_raw, history_raw):
    image, = json.loads(inspect_raw, object_pairs_hook=unique)
    cfg = image['Config']
    labels = cfg.get('Labels') or {}
    need(image['Os'] == 'linux' and image['Architecture'] == 'amd64'
         and not image.get('RepoDigests') and D32.fullmatch(image['Id']), 'unexpected local image identity')
    need(cfg['Entrypoint'] == [ENTRYPOINT] and cfg.get('Cmd') in (None, [])
         and labels == {'org.opencontainers.image.source': SOURCE_URL,
                        'org.opencontainers.image.revision': HEAD}, 'unexpected local runtime config')
    need({e.partition('=')[0] for e in cfg.get('Env', [])} <= ALLOWED_ENV, 'unexpected baked environment key')
    baked = {}
    for line in baked_raw.splitlines():
        digest, path = line.split(None, 1)
        need(path not in baked and HEX.fullmatch(digest), 'unexpected hash output')
        baked[path] = digest
    need(baked == {p: row['sha256'] for p, row in inventory()['destinations'].items()}, 'baked file mismatch')
    history = [doc(line) for line in history_raw.splitlines()]
    need(0 < len(history) <= 40, 'image history is missing or too broad')
    forbidden = re.compile(r'--mount=type=secret|(?:git|api)\s+clone|ghp_[a-z0-9]|github_pat_[a-z0-9]|'
                           r'geni_(?:access|oauth)|family_tree|private_packages|research/private', re.IGNORECASE)
    need(all(isinstance(row.get('CreatedBy'), str) and not forbidden.search(row['CreatedBy'])
             for row in history), 'unexpected history material')


def public_registry():
    from urllib.error import HTTPError
    from urllib.request import HTTPRedirectHandler, Request, build_opener

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = build_opener(NoRedirect())
    path = PACKAGE.split('/', 1)[1]
    root = 'https://ghcr.io'
    with opener.open(f'{root}/token?service=ghcr.io&scope=repository:{path}:pull', timeout=15) as response:
        token = doc(response.read(32769))['token']
    need(type(token) is str and 0 < len(token) <= 8192 and not re.search(r'\s', token), 'invalid public pull grant')

    def get(ref):
        need(ref in {LEGACY_TAG, LEGACY_DIGEST, TAG.split(':', 1)[1]} or D32.fullmatch(ref), 'unexpected ref')
        rq = Request(f'{root}/v2/{path}/manifests/{ref}', headers={
            'Authorization': 'Bearer ' + token, 'Accept': ', '.join(sorted(MANIFESTS))})
        try:
            with opener.open(rq, timeout=15) as response:
                raw = response.read(2 << 20)
                digest = 'sha256:' + sha(raw)
                need(response.status == 200 and response.headers.get('Docker-Content-Digest') == digest,
                     'registry response digest mismatch')
                item = doc(raw)
                need(item.get('mediaType') in MANIFESTS and item.get('schemaVersion') == 2,
                     'registry did not return one image manifest')
                return digest, item
        except HTTPError as err:
            if err.code == 404:
                return None
            raise ValueError('registry read failed') from None

    return get


def registry_legacy(get):
    by_tag, by_digest = get(LEGACY_TAG), get(LEGACY_DIGEST)
    need(by_tag is not None and by_digest is not None and by_tag[0] == by_digest[0] == LEGACY_DIGEST,
         'legacy tag or digest changed')


def registry_before(get):
    registry_legacy(get)
    need(get(TAG.split(':', 1)[1]) is None, 'strict tag already exists, refuses overwrite')


def registry_after(get, expected_id):
    need(D32.fullmatch(expected_id), 'unexpected candidate image id')
    result = get(TAG.split(':', 1)[1])
    need(result is not None, 'strict tag cannot be read back')
    digest, manifest = result
    need(D32.fullmatch(digest) and digest != LEGACY_DIGEST and get(digest) == result
         and manifest.get('config', {}).get('digest') == expected_id,
         'strict registry manifest does not bind to the loaded image')
    registry_legacy(get)
    return f'{PACKAGE}@{digest}'


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('source')
    sub.add_parser('tag')
    sub.add_parser('paths')
    sub.add_parser('registry-before')
    staging = sub.add_parser('stage')
    staging.add_argument('repo')
    staging.add_argument('context')
    check = sub.add_parser('build-check')
    for name in ('inspect', 'baked', 'history'):
        check.add_argument(name, type=Path)
    after = sub.add_parser('registry-after')
    after.add_argument('id')
    args = parser.parse_args(argv)
    if args.action == 'source':
        print(HEAD)
    elif args.action == 'tag':
        print(TAG)
    elif args.action == 'paths':
        print('\n'.join(sorted(inventory()['destinations'])))
    elif args.action == 'stage':
        stage(args.repo, args.context)
    elif args.action == 'build-check':
        check_build(args.inspect.read_bytes(), args.baked.read_text(), args.history.read_bytes())
    elif args.action == 'registry-before':
        registry_before(public_registry())
    else:
        print(registry_after(public_registry(), args.id))


if __name__ == '__main__':
    main()

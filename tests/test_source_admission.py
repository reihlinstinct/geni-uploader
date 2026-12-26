"""Offline PLAN/RUN boundary tests. All host APIs and journal pushes are faked."""
import json
from types import SimpleNamespace

import pytest
import yaml

from geni_uploader.client import upload as u
from geni_uploader.core import source_preflight as p
from geni_uploader.runners import protected_source_approval as runner

OWNER = 'profile-990001'
TARGET = 'profile-990002'
EXTRA = 'profile-990003'
GUID = '201'
EXTRA_GUID = '301'
IMAGE = 'sha256:' + 'b' * 64
SHA = 'a' * 40
URL = 'https://example.invalid/source/8'
TITLE = 'Synthetic crop'
KEY = GUID + ':documents:' + TITLE


@pytest.fixture
def package(tmp_path, monkeypatch):
    crop = tmp_path / 'crop.jpg'
    crop.write_bytes(b'test bytes')
    data = {'targets': [
        {'profile_id': GUID, 'expect_name': 'Test Example', 'documents': [
            {'title': TITLE, 'file': crop.name, 'source_url': URL,
             'description_en': 'Synthetic crop for protected uploader tests.'}]},
    ]}
    path = tmp_path / 'manifest.yaml'
    raw = yaml.safe_dump(data).encode()
    path.write_bytes(raw)
    spec = {'locators': [URL], 'asset': crop.name, 'targets': [TARGET]}
    targets = {TARGET: {'guid': GUID, 'expected_name': 'Test Example'}}
    pin = {'account': OWNER, 'commit': SHA, 'manifest_sha256': p.bytes_hash(raw),
           'assets': {crop.name: p.bytes_hash(crop.read_bytes())}, 'image_digest': IMAGE,
           'matrix_sha256': p.matrix_hash(targets, [dict(spec, journal_object=None,
                                                         unresolved_create=False)])}
    config = {'pin': pin, 'targets': targets, 'sources': [spec]}
    f = tmp_path / 'trusted.json'
    f.write_text(json.dumps(config))
    monkeypatch.setenv('GENI_SOURCE_PREFLIGHT_PATH', '/run/source-preflight.json')
    monkeypatch.setenv('GENI_SOURCE_IMAGE_DIGEST', IMAGE)
    monkeypatch.setenv('GENI_SOURCE_DATA_SHA', SHA)
    monkeypatch.setenv('GENI_ACCESS_TOKEN', 'fake-token')
    monkeypatch.setenv('GENI_PLAN_REPORT', str(tmp_path / 'plan.json'))
    monkeypatch.delenv('GENI_VISUAL_PLAN', raising=False)
    monkeypatch.setattr(u, 'read_strict_config', lambda _: json.loads(f.read_text()))
    args = SimpleNamespace(manifest=str(path), no_repo_sync=False, smoke=False,
                           protected_source=True,
                           resolve_intent_override='', confirm='YES',
                           state=str(tmp_path / 'state.json'), log='')
    class API:
        def __init__(self):
            self.calls = []
            self.alive = False
            self.owner = OWNER
            self.target_list = {'results': []}
            self.owner_list = {'results': []}
            self.detail = {'id': 'document-801', 'source_url': URL, 'tags': [TARGET]}
            self.name = 'Test Example'
            self.failure = None
            self.add_id = 'document-801'

        def __call__(self, method, kind, url, token, payload=None):
            path = url.split('/api/', 1)[1]
            self.calls.append((method, path))
            if method == 'POST':
                if path == 'document/add':
                    if self.failure:
                        raise self.failure
                    return {'id': self.add_id}
                if path == 'document-801/tag/' + TARGET:
                    self.target_list = {'results': [{'id': 'document-801', 'source_url': URL}],
                                        'total_count': 1}
                    return {}
                pytest.fail('unexpected POST')
            assert kind == 'strict_source_preflight' and token == 'fake-token'
            if path == 'profile?fields=id':
                return {'id': self.owner}
            if path.startswith('profile-g' + GUID + '?'):
                return {'guid': GUID, 'id': TARGET, 'display_name': self.name, 'is_alive': self.alive}
            if path == TARGET + '/documents?page=1&per_page=50':
                return self.target_list
            if path == 'user/uploaded-documents?page=1&per_page=50':
                return self.owner_list
            if path == 'document-801?fields=id,source_url,tags':
                return self.detail
            pytest.fail('unexpected GET')
    api = API()
    monkeypatch.setattr(u, 'execute', api)
    checkpoints = []
    monkeypatch.setattr(u, 'repo_sync', lambda *_:
                        checkpoints.append(u.load_status(path, strict=True)['items'][KEY].copy())
                        or True)
    return args, api, checkpoints, tmp_path, crop


def test_plan_is_read_only_and_run_proves_tags_using_identical_preflight(package):
    args, api, checkpoints, root, _ = package
    assert u.cmd_plan(args) == 0
    preflight = api.calls[:]
    assert len(preflight) == 4 and all(method == 'GET' for method, _ in preflight)
    assert json.loads((root / 'plan.json').read_text())['complete'] is True
    assert not checkpoints and not (root / u.STATUS_NAME).exists()
    api.calls.clear()
    assert u.cmd_run(args) == 0
    assert api.calls[:4] == preflight
    assert api.calls[4:] == [('POST', 'document/add'), ('POST', 'document-801/tag/' + TARGET),
                             ('GET', 'document-801?fields=id,source_url,tags'),
                             ('GET', TARGET + '/documents?page=1&per_page=50')]
    assert checkpoints[0]['create_intent'] is True
    assert checkpoints[0]['object_id'] is None
    assert checkpoints[1]['object_id'] == '801' and checkpoints[-1]['status'] == 'uploaded'


@pytest.mark.parametrize('problem', ['not-deceased', 'name', 'owner', 'listing', 'old-title',
                                     'cannot-compare', 'crop', 'journal', 'renamed-journal'])
@pytest.mark.parametrize('mode', ['plan', 'run'])
def test_bad_evidence_never_reaches_a_journal_or_post(package, problem, mode):
    args, api, checkpoints, root, crop = package
    if problem == 'not-deceased':
        api.alive = None
    elif problem == 'name':
        api.name = 'Tester Exampleton'
    elif problem == 'owner':
        api.owner = 'profile-' + '990009'
    elif problem == 'listing':
        api.owner_list = {'results': [], 'page': 1, 'total_count': 2}
    elif problem in ('old-title', 'cannot-compare'):
        api.owner_list = {'total_count': 1, 'results': [
            {'id': 'document-801', 'title': 'Old title',
             'source_url': URL if problem == 'old-title' else 'https://example.invalid/archive/item'}]}
    elif problem == 'crop':
        crop.write_bytes(b'a different crop')
    else:
        key = KEY if problem == 'journal' else KEY + ' old title'
        u.save_status(args.manifest, {'items': {key: {'create_intent': True, 'object_id': None}}})
    before = (root / u.STATUS_NAME).read_bytes() if problem.endswith('journal') else None
    if mode == 'plan':
        with pytest.raises(u.ApiError):
            u.cmd_plan(args)
        assert not json.loads((root / 'plan.json').read_text())['complete']
    else:
        assert u.cmd_run(args) == 1
    assert not checkpoints and not any(method == 'POST' for method, _ in api.calls)
    if before is not None:
        assert (root / u.STATUS_NAME).read_bytes() == before
    else:
        assert not (root / u.STATUS_NAME).exists()


def test_no_retry_after_transport_uncertainty_even_with_empty_listings(package):
    args, api, checkpoints, _, _ = package
    api.failure = u.UncertainWrite('synthetic lost acknowledgement')
    assert u.cmd_run(args) == 3
    assert checkpoints[-1]['status'] == 'uncertain' and checkpoints[-1]['object_id'] is None
    assert sum(method == 'POST' for method, _ in api.calls) == 1
    api.calls.clear()
    assert u.cmd_run(args) == 1
    assert not any(method == 'POST' for method, _ in api.calls)


def test_protected_transport_attempts_only_once_on_rate_limit(monkeypatch):
    import urllib.error
    calls = []
    monkeypatch.setattr(u, '_pace', lambda: None)
    monkeypatch.setattr(u, '_RATE', {'retry_after': 0})
    def throttle(request, **kwargs):
        calls.append(request.full_url)
        raise urllib.error.HTTPError(request.full_url, 429, 'rate limit', None, None)
    monkeypatch.setattr(u, 'transport_open', throttle)
    with pytest.raises(u.ThrottledError):
        u.strict_source_read('fake', '/api/profile?fields=id')
    with pytest.raises(u.ApiError):
        u.strict_source_read('fake', '/api/document/add')
    assert len(calls) == 1


def test_executor_lanes_never_cross_and_strict_argv_is_identical_across_operations(package, monkeypatch):
    _, _, _, root, _ = package
    config = {'schema': 3, 'private_repo_url': 'https://github.com/ZZ/ZZ.git',
              'private_ref': 'ZZ-pinned', 'private_expect_sha': SHA,
              'manifest_path': 'ZZ/manifest.yaml', 'recipient': 'age1' + 'a' * 58,
              'preflight': json.loads((root / 'trusted.json').read_text())}
    legacy = dict(config, schema=1)
    del legacy['preflight']
    strict = {'expected_schema': runner.STRICT_SCHEMA}
    raw = runner.canonical(config)
    legacy_raw = runner.canonical(legacy)
    for unavailable in (None, 'zz:latest', 'ghcr.io/reihlinstinct/geni-uploader@sha256:' + 'e' * 64):
        monkeypatch.setattr(runner, 'STRICT_SOURCE_IMAGE', unavailable)
        with pytest.raises(runner.Blocked):
            runner.configuration(raw, p.bytes_hash(raw), **strict)
        if unavailable is None:
            assert runner.configuration(legacy_raw, p.bytes_hash(legacy_raw)) == legacy
        else:
            with pytest.raises(runner.Blocked):
                runner.configuration(legacy_raw, p.bytes_hash(legacy_raw))
    image = 'ghcr.io/reihlinstinct/geni-uploader@' + IMAGE
    monkeypatch.setattr(runner, 'STRICT_SOURCE_IMAGE', image)
    assert runner.configuration(raw, p.bytes_hash(raw), **strict) == config
    with pytest.raises(runner.Blocked):
        runner.configuration(legacy_raw, p.bytes_hash(legacy_raw))
    with pytest.raises(runner.Blocked):
        runner.configuration(raw, p.bytes_hash(raw))
    with pytest.raises(runner.Blocked):
        runner.configuration(legacy_raw, p.bytes_hash(legacy_raw), **strict)
    with pytest.raises(runner.Blocked):
        runner.configuration(raw, 'e' * 64, **strict)
    for args in [runner.ssh_plan_command(root, 'manifest.yaml', config, **strict),
                 runner.command(config, 'plan', root, **strict),
                 runner.command(config, 'run', root, **strict)]:
        assert image in args and runner.IMAGE not in args and '--protected-source' in args
        assert 'GENI_SOURCE_PREFLIGHT_PATH=/run/source-preflight.json' in args
        assert f'GENI_SOURCE_IMAGE_DIGEST={IMAGE}' in args and f'GENI_SOURCE_DATA_SHA={SHA}' in args
        assert f'{root}/source-preflight.json:/run/source-preflight.json:ro' in args
    with pytest.raises(runner.Blocked):
        runner.ssh_plan_command(root, 'manifest.yaml', legacy)
    monkeypatch.setattr(runner, 'STRICT_SOURCE_IMAGE', None)
    for args in [runner.ssh_plan_command(root, 'manifest.yaml', legacy),
                 runner.command(legacy, 'plan', root), runner.command(legacy, 'run', root)]:
        assert runner.IMAGE in args and image not in args and '--protected-source' not in args
        assert not any('GENI_SOURCE_' in arg or 'source-preflight.json' in arg for arg in args)
    with pytest.raises(runner.Blocked):
        runner.command(legacy, 'run', root, **strict)
    with pytest.raises(runner.Blocked):
        runner.ssh_plan_command(root, 'manifest.yaml', legacy, **strict)
    with pytest.raises(runner.Blocked):
        runner.command(config, 'run', root)
    with pytest.raises(runner.Blocked):
        runner.ssh_plan_command(root, 'manifest.yaml', config)


@pytest.mark.parametrize('with_flag', [True, False])
def test_no_legacy_fallback_if_flag_and_mount_disagree(package, monkeypatch, with_flag):
    args, api, checkpoints, _, _ = package
    args.protected_source = with_flag
    if with_flag:
        monkeypatch.delenv('GENI_SOURCE_PREFLIGHT_PATH')
    for command in (u.cmd_plan, u.cmd_run):
        with pytest.raises(u.ApiError, match='mount disagree'):
            command(args)
    assert not api.calls and not checkpoints


def test_failed_tag_readback_preserves_object_and_never_retries_post(package):
    args, api, checkpoints, _, _ = package
    api.detail['tags'] = []
    assert u.cmd_run(args) == 4
    assert checkpoints[-1]['object_id'] == '801'
    assert checkpoints[-1]['tags'][GUID]['phase'] == 'acknowledged'
    assert sum(method == 'POST' for method, _ in api.calls) == 2
    api.calls.clear()
    assert u.cmd_run(args) == 1
    assert not any(method == 'POST' for method, _ in api.calls)


@pytest.mark.parametrize('add_id', ['801', 'document-801'])
def test_add_accepts_bare_or_prefixed_object_id(package, add_id):
    args, api, checkpoints, _, _ = package
    api.add_id = add_id
    assert u.cmd_run(args) == 0
    assert checkpoints[-1]['object_id'] == '801' and checkpoints[-1]['status'] == 'uploaded'


@pytest.mark.parametrize('add_id', [801, '0801', 'document-', 'photo-801', None, '8 01'])
def test_bad_add_id_is_journaled_uncertain_and_blocks_replay(package, add_id):
    args, api, checkpoints, _, _ = package
    api.add_id = add_id
    assert u.cmd_run(args) == 3
    assert checkpoints[-1]['status'] == 'uncertain' and checkpoints[-1]['object_id'] is None
    api.calls.clear()
    assert u.cmd_run(args) == 1
    assert not any(method == 'POST' for method, _ in api.calls)


def test_resumed_verified_journal_advances_without_post(package):
    args, api, checkpoints, root, _ = package
    api.detail['tags'] = []
    assert u.cmd_run(args) == 4
    listing = {'results': [{'id': 'document-801', 'source_url': URL}], 'total_count': 1}
    api.detail['tags'] = [TARGET]
    api.target_list = api.owner_list = listing
    api.calls.clear()
    assert u.cmd_run(args) == 0
    assert not any(method == 'POST' for method, _ in api.calls)
    assert checkpoints[-1]['status'] == 'uploaded'
    assert checkpoints[-1]['tags'][GUID]['phase'] == 'verified'
    assert KEY in json.loads((root / 'state.json').read_text())['uploaded']
    api.calls.clear()
    assert u.cmd_run(args) == 0 and not any(method == 'POST' for method, _ in api.calls)


@pytest.mark.parametrize('field,value', [('no_repo_sync', True), ('smoke', True),
                                         ('resolve_intent_override', 'a' * 64)])
def test_strict_run_refuses_unsafe_modes(package, field, value):
    args, api, checkpoints, _, _ = package
    setattr(args, field, value)
    assert u.cmd_run(args) == 1
    assert not api.calls and not checkpoints


def test_file_package_admitted_only_with_pinned_owner_review_of_existing_documents(package):
    args, api, checkpoints, root, _ = package
    api.owner_list = {'total_count': 1, 'results': [
        {'id': 'document-87', 'source_url': 'https://example.invalid/other'}]}
    assert u.cmd_run(args) == 1 and not checkpoints
    config = json.loads((root / 'trusted.json').read_text())
    config['reviewed'] = {'document-87': p.bytes_hash(b'reviewed different bytes')}
    spec = dict(config['sources'][0], journal_object=None, unresolved_create=False)
    config['pin']['matrix_sha256'] = p.matrix_hash(config['targets'], [spec], config['reviewed'])
    (root / 'trusted.json').write_text(json.dumps(config))
    api.calls.clear()
    assert u.cmd_run(args) == 0
    assert checkpoints[-1]['status'] == 'uploaded'


@pytest.mark.parametrize('field,value', [('description_en', 'A different English description here.'),
                                         ('date', '1916'), ('labels', 'other'),
                                         ('text', 'changed text')])
def test_resume_refuses_a_repinned_payload_with_the_same_title_locator_and_asset(
        package, field, value):
    args, api, checkpoints, root, _ = package
    api.detail['tags'] = []
    assert u.cmd_run(args) == 4
    listing = {'results': [{'id': 'document-801', 'source_url': URL}], 'total_count': 1}
    api.detail['tags'] = [TARGET]
    api.target_list = api.owner_list = listing
    manifest = yaml.safe_load((root / 'manifest.yaml').read_text())
    manifest['targets'][0]['documents'][0][field] = value
    raw = yaml.safe_dump(manifest).encode()
    (root / 'manifest.yaml').write_bytes(raw)
    config = json.loads((root / 'trusted.json').read_text())
    config['pin']['manifest_sha256'] = p.bytes_hash(raw)
    (root / 'trusted.json').write_text(json.dumps(config))
    api.calls.clear()
    before = len(checkpoints)
    assert u.cmd_run(args) == 1
    assert not any(method == 'POST' for method, _ in api.calls)
    assert len(checkpoints) == before and checkpoints[-1]['status'] != 'uploaded'


@pytest.mark.parametrize('sync_result', [False, None])
def test_verified_resume_keeps_matching_journals_if_push_unconfirmed(package, monkeypatch, sync_result):
    args, api, _, root, _ = package
    api.detail['tags'] = []
    assert u.cmd_run(args) == 4
    listing = {'results': [{'id': 'document-801', 'source_url': URL}], 'total_count': 1}
    api.detail['tags'] = [TARGET]
    api.target_list = api.owner_list = listing
    api.calls.clear()
    attempts = []

    def repo_sync(*_):
        state = json.loads((root / 'state.json').read_text())
        record = u.load_status(args.manifest, strict=True)['items'][KEY]
        attempts.append((state, record))
        return sync_result if len(attempts) == 1 else True

    monkeypatch.setattr(u, 'repo_sync', repo_sync)
    assert u.cmd_run(args) == 1
    assert len(attempts) == 1
    assert api.calls and all(method == 'GET' for method, _ in api.calls)
    state, record = attempts[0]
    assert record['status'] == 'uploaded' and record['object_id'] == '801'
    assert record['create_intent'] is True and record['tags'][GUID]['phase'] == 'verified'
    assert state['pending'][KEY] == record and KEY not in state['uploaded']
    assert json.loads((root / 'state.json').read_text()) == state

    # Separate synthetic invocation after a fresh GET proof; no remote write replay.
    api.calls.clear()
    assert u.cmd_run(args) == 0
    assert len(attempts) == 2 and api.calls and all(method == 'GET' for method, _ in api.calls)
    committed = json.loads((root / 'state.json').read_text())
    assert KEY in committed['uploaded'] and KEY not in committed['pending']
    assert committed['objects'][KEY] == {'id': '801', 'verified': True}

"""Primary relative parent entrypoint synthetic integration. No real account or network."""
import base64
import json

import pytest

import geni_uploader.runners.primary_relative_parent_addition as p
from geni_uploader.core.people import Blocked
from tests.test_bounded_relative_parent import IO, OWNER, plan

TOKEN = 'ZZ-not-a-real-token'


def bundle():
    return {'schema': 1, 'client_id': 'ZZclient', 'client_secret': 'ZZsecret',
            'redirect_uri': 'https://example.invalid/callback', 'refresh_token': 'ZZrefresh',
            'owner_attestation': {'owner_node': OWNER, 'merge_status': 'unknown',
                'observed_at': '2026-01-01T00:00:00+00:00',
                'policy_version': 'pinned-primary-upload-ready-v1',
                'credential_storage_only': False, 'upload_ready': True}}


def config(c):
    return {'schema': 1, 'data_repo': 'ZZ-owner/ZZ-source', 'data_sha': 'a' * 40,
        'data_path': 'ZZ/ZZ-plan.json', 'owner': c['owner'], 'anchor': c['anchor'],
        'expect_name': c['expect_name'], 'recipient': 'age1' + 'a' * 58,
        'allow_unknown_merge': True, 'accept_hidden_parent_risk': True,
        'accept_private_create_risk': True, 'expires_at': c['expires_at'],
        'plan_sha256': p.base.sha(p.base.canonical(c))}


def env(c, tmp_path):
    cfg = config(c)
    raw = p.base.canonical(cfg)
    return {'PRIMARY_RELATIVE_PARENT_DEBUG': 'true',
        'PRIMARY_RELATIVE_PARENT_CONFIRM': p.CONFIRM,
        'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_EVENT_NAME': 'workflow_dispatch',
        'GITHUB_REPOSITORY': 'reihlinstinct/geni-uploader', 'GITHUB_REF': 'refs/heads/master',
        'GITHUB_ACTOR': 'reihlinstinct', 'GITHUB_TRIGGERING_ACTOR': 'reihlinstinct',
        'GITHUB_SHA': 'b' * 40, 'PRIMARY_RELATIVE_PARENT_EXECUTOR_SHA': 'b' * 40,
        'PRIMARY_RELATIVE_PARENT_CONFIG_JSON': raw.decode(),
        'PRIMARY_RELATIVE_PARENT_CONFIG_SHA256': p.base.sha(raw),
        'PRIMARY_RELATIVE_PARENT_OUTPUT_DIR': str(tmp_path / 'ZZ-out'), 'GITHUB_RUN_ID': '991001',
        'PRIMARY_RELATIVE_PARENT_TREE_PAT': TOKEN, 'GITHUB_TOKEN': TOKEN,
        'GENI_ACCESS_TOKEN': 'ZZ-primary-token',
        'GENI_SECONDARY_ACCESS_TOKEN': 'ZZ-secondary-must-not-be-used',
        'GENI_OAUTH_REFRESH_BUNDLE': json.dumps(bundle())}


def github(path):
    if path == 'actions/runs/991001':
        return {'head_sha': 'b' * 40, 'run_attempt': 1, 'path': p.WORKFLOW,
                'head_branch': 'master', 'event': 'workflow_dispatch',
                'actor': {'login': 'reihlinstinct'}, 'triggering_actor': {'login': 'reihlinstinct'}}
    if path == 'environments/primary-household-create':
        return {'can_admins_bypass': False,
                'deployment_branch_policy': {'protected_branches': False,
                                             'custom_branch_policies': True},
                'protection_rules': [{'type': 'branch_policy'}, {'type': 'required_reviewers',
                    'prevent_self_review': True, 'reviewers': [{'reviewer': {'login': 'reihl'}}]}]}
    assert path == 'environments/primary-household-create/deployment-branch-policies'
    return {'total_count': 1, 'branch_policies': [{'name': 'master', 'type': 'branch'}]}


def existing_environment(c, tmp_path):
    e = env(c, tmp_path)
    cfg = json.loads(e['PRIMARY_RELATIVE_PARENT_CONFIG_JSON'])
    cfg['existing_primary_permission'] = {
        'schema': 1, 'kind': 'existing-primary-exact-relative-parent-v1',
        'owner': cfg['owner'], 'plan_sha256': cfg['plan_sha256'],
        'executor_sha': e['GITHUB_SHA'], 'expires_at': cfg['expires_at'],
        'source_message_id': 'phonemsg-01AAAAAAAAAAAAAAAAAAAAAAAA'}
    e['PRIMARY_RELATIVE_PARENT_CONFIG_JSON'] = p.base.canonical(cfg).decode()
    e['PRIMARY_RELATIVE_PARENT_CONFIG_SHA256'] = p.base.sha(p.base.canonical(cfg))
    b = bundle()
    b['owner_attestation'].update(policy_version='pinned-primary-custody-v1',
        credential_storage_only=True, upload_ready=False)
    e['GENI_OAUTH_REFRESH_BUNDLE'] = json.dumps(b)
    e['PRIMARY_RELATIVE_PARENT_EXISTING_CONFIRM'] = 'USE_EXISTING_PRIMARY_FOR_EXACT_PACKAGE'
    return e


def replay(tmp_path, monkeypatch, *, existing=False, mutate=None, stop_at_vendor=False,
           change_env=None):
    c = plan()
    c['entry']['payload']['names']['he']['first_name'] = 'ZZ-אב'
    if mutate:
        mutate(c)
    e = (existing_environment if existing else env)(c, tmp_path)
    if change_env:
        change_env(e)
    calls = []
    snapshots = []
    model = IO(c)

    class Git:
        def __init__(self, *a, **k):
            pass

        def request(self, method, route, body=None):
            calls.append((method, route))
            assert method == 'GET'
            if route == '/repos/ZZ-owner/ZZ-source':
                return {'private': True, 'full_name': 'ZZ-owner/ZZ-source'}
            assert route == '/repos/ZZ-owner/ZZ-source/contents/ZZ/ZZ-plan.json?ref=' + 'a' * 40
            raw = json.dumps(c).encode()  # ASCII serialization intentionally differs from canonical
            return {'type': 'file', 'encoding': 'base64', 'size': len(raw),
                    'content': base64.b64encode(raw).decode()}

    class Vendor:
        def __init__(self, token, approved):
            assert token == 'ZZ-primary-token' and approved == c
            if stop_at_vendor:
                raise OSError('ZZ-offline-boundary')
            self.plan = approved

    class Store:
        def __init__(self, private):
            self.private = private

        def receipt(self, marker, stage, ciphertext):
            assert ciphertext.startswith(b'age-encryption.org/v1\n')

        def consume(self, marker):
            pass

    def encrypt(recipient, raw):
        snapshots.append(raw)
        return b'age-encryption.org/v1\nZZ-cipher'
    monkeypatch.setattr(p.base, 'HTTPS', Git)
    monkeypatch.setattr(p.base, 'ScopedVendor', Vendor)
    monkeypatch.setattr(p.base, 'IO', lambda vendor, **k: model)
    monkeypatch.setattr(p.base, 'Store', Store)
    monkeypatch.setattr(p.base, 'encrypt', encrypt)
    return p.execute(e, github, clock=lambda: 200), calls, snapshots, model, e


def test_real_private_source_decode_and_canonical_hash_replay(tmp_path, monkeypatch):
    ok, calls, snapshots, model, _ = replay(tmp_path, monkeypatch)
    assert ok and len(calls) == 2 and len(model.posts) == 1
    reports = [json.loads(x) for x in snapshots[1:]]
    assert reports[-1]['phase'] == 'VERIFIED'
    assert reports[-1]['executor_sha'] == 'b' * 40
    assert reports[-1]['production_enabled'] is True
    assert reports[-1]['mode'] == 'primary_relative_parent'
    assert reports[-1]['run_id'] == '991001'
    assert reports[-1]['credential_admission'] == 'primary_ready_attestation'
    assert reports[-1]['custody_attestation']['policy_version'] == 'pinned-primary-upload-ready-v1'
    assert reports[-1]['existing_primary_permission'] is None
    assert reports[-1]['credential_changes'] is False and not reports[-1]['refresh']
    assert len(list((tmp_path / 'ZZ-out').glob('*.age'))) == len(reports)


def test_exact_existing_permission_real_entrypoint_unchanged_custody(tmp_path, monkeypatch):
    ok, _, snapshots, model, e = replay(tmp_path, monkeypatch, existing=True)
    assert ok and len(model.posts) == 1
    final = json.loads(snapshots[-1])
    assert final['phase'] == 'VERIFIED'
    assert final['credential_admission'] == 'exact_existing_primary_permission'
    assert final['custody_attestation']['upload_ready'] is False
    assert final['custody_attestation']['credential_storage_only'] is True
    assert final['existing_primary_permission']['kind'] == 'existing-primary-exact-relative-parent-v1'
    assert final['existing_primary_permission']['plan_sha256'] == json.loads(
        e['PRIMARY_RELATIVE_PARENT_CONFIG_JSON'])['plan_sha256']
    assert final['credential_changes'] is False and not final['refresh']


def test_dry_replay_stops_at_vendor_boundary_without_post(tmp_path, monkeypatch):
    ok, calls, snapshots, model, _ = replay(tmp_path, monkeypatch, stop_at_vendor=True)
    assert not ok and len(calls) == 2 and not model.posts
    assert json.loads(snapshots[-1])['failure']['setup_stage'] == 'vendor_credential'


@pytest.mark.parametrize('key,value', [('PRIMARY_RELATIVE_PARENT_DEBUG', 'false'),
    ('GITHUB_RUN_ATTEMPT', '2'), ('GITHUB_EVENT_NAME', 'push'), ('GITHUB_REF', 'refs/heads/ZZ'),
    ('GITHUB_ACTOR', 'ZZ'), ('GITHUB_TRIGGERING_ACTOR', 'ZZ'), ('GITHUB_REPOSITORY', 'ZZ/ZZ'),
    ('PRIMARY_RELATIVE_PARENT_EXECUTOR_SHA', 'c' * 40),
    ('PRIMARY_RELATIVE_PARENT_CONFIG_SHA256', '0' * 64),
    ('PRIMARY_RELATIVE_PARENT_CONFIRM', 'ZZ')])
def test_bad_entry_env_blocks_before_credentials(tmp_path, monkeypatch, key, value):
    e = env(plan(), tmp_path)
    e[key] = value
    monkeypatch.setattr(p.base, 'HTTPS', lambda *a, **k: pytest.fail('credential boundary reached'))
    with pytest.raises(Blocked):
        p.execute(e, github, clock=lambda: 200)


@pytest.mark.parametrize('mutate', [
    lambda r: r.update(head_sha='c' * 40),
    lambda r: r.update(run_attempt=2),
    lambda r: r.update(path='.github/workflows/relative-parent-addition.yml'),
    lambda r: r.update(head_branch='ZZ'),
    lambda r: r.update(event='push'),
    lambda r: r.update(actor={'login': 'ZZ'}),
    lambda r: r.update(triggering_actor={'login': 'ZZ'}),
])
def test_live_run_record_mismatch_never_private(tmp_path, monkeypatch, mutate):
    def get(path):
        r = github(path)
        if path == 'actions/runs/991001':
            mutate(r)
        return r
    monkeypatch.setattr(p.base, 'HTTPS', lambda *a, **k: pytest.fail('private constructed'))
    with pytest.raises(Blocked):
        p.execute(env(plan(), tmp_path), get, clock=lambda: 200)


@pytest.mark.parametrize('mutate', [
    lambda r: r.update(can_admins_bypass=True),
    lambda r: r.update(deployment_branch_policy={'protected_branches': True,
                                                 'custom_branch_policies': False}),
    lambda r: r.update(protection_rules=[{'type': 'branch_policy'}]),
    lambda r: r['protection_rules'][1].update(prevent_self_review=False),
    lambda r: r['protection_rules'][1].update(reviewers=[]),
    lambda r: r['protection_rules'][1]['reviewers'][0].update(reviewer={'login': 'ZZ'}),
])
def test_live_environment_mismatch_never_private(tmp_path, monkeypatch, mutate):
    def get(path):
        r = github(path)
        if path == 'environments/primary-household-create':
            mutate(r)
        return r
    monkeypatch.setattr(p.base, 'HTTPS', lambda *a, **k: pytest.fail('private constructed'))
    with pytest.raises(Blocked):
        p.execute(env(plan(), tmp_path), get, clock=lambda: 200)


@pytest.mark.parametrize('policies', [
    {'total_count': 0, 'branch_policies': []},
    {'total_count': 2, 'branch_policies': [{'name': 'master', 'type': 'branch'},
                                           {'name': 'ZZ', 'type': 'branch'}]},
    {'total_count': 1, 'branch_policies': [{'name': 'ZZ', 'type': 'branch'}]},
])
def test_live_branch_policy_mismatch_never_private(tmp_path, monkeypatch, policies):
    def get(path):
        if path == 'environments/primary-household-create/deployment-branch-policies':
            return policies
        return github(path)
    monkeypatch.setattr(p.base, 'HTTPS', lambda *a, **k: pytest.fail('private constructed'))
    with pytest.raises(Blocked):
        p.execute(env(plan(), tmp_path), get, clock=lambda: 200)


@pytest.mark.parametrize('expires', [200, 200 + 3601])
def test_expired_or_excess_lifetime(tmp_path, monkeypatch, expires):
    c = plan()
    c['expires_at'] = expires
    monkeypatch.setattr(p.base, 'HTTPS', lambda *a, **k: pytest.fail('private constructed'))
    with pytest.raises(Blocked):
        p.execute(env(c, tmp_path), github, clock=lambda: 200)


@pytest.mark.parametrize('mutation', [
    lambda b: b['owner_attestation'].update(owner_node='profile-990004'),
    lambda b: b['owner_attestation'].update(policy_version='pinned-primary-custody-v1'),
    lambda b: b['owner_attestation'].update(policy_version='pinned-secondary-custody-v1'),
    lambda b: b['owner_attestation'].update(upload_ready=False),
    lambda b: b.update(pending_access_token='ZZpending'),
])
def test_wrong_custody_never_private_or_vendor(tmp_path, monkeypatch, mutation):
    e = env(plan(), tmp_path)
    b = json.loads(e['GENI_OAUTH_REFRESH_BUNDLE'])
    mutation(b)
    e['GENI_OAUTH_REFRESH_BUNDLE'] = json.dumps(b)
    monkeypatch.setattr(p.base, 'HTTPS', lambda *a, **k: pytest.fail('private constructed'))
    monkeypatch.setattr(p.base, 'ScopedVendor', lambda *_: pytest.fail('vendor constructed'))
    with pytest.raises(Blocked):
        p.execute(e, github, clock=lambda: 200)


@pytest.mark.parametrize('key,value', [
    ('owner', 'profile-990004'), ('plan_sha256', 'f' * 64),
    ('executor_sha', 'c' * 40), ('expires_at', 899), ('schema', True),
    ('kind', 'existing-primary-exact-household-v1'), ('source_message_id', ''),
    ('extra', 'ZZ'),
])
def test_existing_permission_mismatch_never_private_or_vendor(tmp_path, monkeypatch, key, value):
    e = existing_environment(plan(), tmp_path)
    cfg = json.loads(e['PRIMARY_RELATIVE_PARENT_CONFIG_JSON'])
    cfg['existing_primary_permission'][key] = value
    e['PRIMARY_RELATIVE_PARENT_CONFIG_JSON'] = p.base.canonical(cfg).decode()
    e['PRIMARY_RELATIVE_PARENT_CONFIG_SHA256'] = p.base.sha(p.base.canonical(cfg))
    monkeypatch.setattr(p.base, 'HTTPS', lambda *a, **k: pytest.fail('private constructed'))
    monkeypatch.setattr(p.base, 'ScopedVendor', lambda *_: pytest.fail('vendor constructed'))
    with pytest.raises(Blocked):
        p.execute(e, github, clock=lambda: 200)


@pytest.mark.parametrize('confirmation', ['', 'CREATE_APPROVED_PRIMARY_RELATIVE_PARENT', 'true'])
def test_existing_permission_requires_distinct_workflow_confirmation(tmp_path, monkeypatch,
                                                                     confirmation):
    e = existing_environment(plan(), tmp_path)
    e['PRIMARY_RELATIVE_PARENT_EXISTING_CONFIRM'] = confirmation
    monkeypatch.setattr(p.base, 'HTTPS', lambda *a, **k: pytest.fail('private constructed'))
    with pytest.raises(Blocked):
        p.execute(e, github, clock=lambda: 200)


def test_existing_confirmation_without_exact_permission_refused(tmp_path, monkeypatch):
    e = env(plan(), tmp_path)
    e['PRIMARY_RELATIVE_PARENT_EXISTING_CONFIRM'] = 'USE_EXISTING_PRIMARY_FOR_EXACT_PACKAGE'
    monkeypatch.setattr(p.base, 'HTTPS', lambda *a, **k: pytest.fail('private constructed'))
    with pytest.raises(Blocked):
        p.execute(e, github, clock=lambda: 200)


def test_config_closed_and_permission_kind_distinct():
    c = config(plan())
    assert p.config(c) == c
    for change in ({'anchor': OWNER}, {'anchor': 'ZZ-invalid'}, {'extra': True},
                   {'existing_primary_permission': {'schema': 1,
                       'kind': 'existing-primary-exact-household-v1'}}):
        with pytest.raises(Blocked):
            p.config(dict(c, **change))


def test_workflow_gate_and_secret_are_separate():
    from pathlib import Path
    s = Path('.github/workflows/primary-relative-parent-addition.yml').read_text()
    for required in ['environment: primary-household-create', 'group: one-time-parent-pilot',
        'inputs.debug == true', 'github.run_attempt == 1', 'github.sha == inputs.executor_sha',
        'secrets.PRIMARY_RELATIVE_PARENT_ADDITION_JSON',
        'PYTHONPATH=src python3 -m geni_uploader.runners.primary_relative_parent_addition',
        'CREATE_APPROVED_PRIMARY_RELATIVE_PARENT', 'USE_EXISTING_PRIMARY_FOR_EXACT_PACKAGE',
        'if: always()', 'retention-days: 1', 'persist-credentials: false',
        'GENI_ACCESS_TOKEN: ${{ secrets.GENI_ACCESS_TOKEN }}']:
        assert required in s
    assert 'GENI_SECONDARY_ACCESS_TOKEN' not in s
    assert 'secrets.RELATIVE_PARENT_ADDITION_JSON' not in s.replace('PRIMARY_RELATIVE', 'ZZ')

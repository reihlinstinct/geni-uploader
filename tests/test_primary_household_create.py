"""Primary-only entrypoint synthetic integration. No real account or network."""
import base64
import copy
import json
from pathlib import Path

import pytest

from geni_uploader.core.people import Blocked
from geni_uploader.runners import primary_household_create as p
from tests import test_geni_protected_household as old
from tests.test_guarded_family_additions import Store


def bundle():
    return {'schema': 1, 'client_id': 'ZZclient', 'client_secret': 'ZZsecret',
            'redirect_uri': 'https://example.invalid/callback', 'refresh_token': 'ZZrefresh',
            'owner_attestation': {'owner_node': old.OWNER, 'merge_status': 'unknown',
                'observed_at': '2026-01-01T00:00:00+00:00',
                'policy_version': 'pinned-primary-upload-ready-v1',
                'credential_storage_only': False, 'upload_ready': True}}


def environment(c, tmp_path):
    original = old.env(c, tmp_path)
    e = {k.replace('HOUSEHOLD_CREATE_', 'PRIMARY_CREATE_'): v for k, v in original.items()
         if k != 'GENI_SECONDARY_ACCESS_TOKEN'}
    e.update(PRIMARY_CREATE_CONFIRM=p.CONFIRM, GENI_ACCESS_TOKEN='ZZ-primary-token',
             GENI_SECONDARY_ACCESS_TOKEN='ZZ-secondary-must-not-be-used',
             GENI_OAUTH_REFRESH_BUNDLE=json.dumps(bundle()))
    return e


def github(path):
    if path == 'actions/runs/991001':
        return {'head_sha': 'b' * 40, 'run_attempt': 1, 'path': p.WORKFLOW,
                'head_branch': 'master', 'event': 'workflow_dispatch',
                'actor': {'login': 'reihlinstinct'}, 'triggering_actor': {'login': 'reihlinstinct'}}
    if path == 'environments/primary-household-create':
        return {'can_admins_bypass': False,
                'deployment_branch_policy': {'protected_branches': False, 'custom_branch_policies': True},
                'protection_rules': [{'type': 'branch_policy'}, {'type': 'required_reviewers',
                    'prevent_self_review': True, 'reviewers': [{'reviewer': {'login': 'reihl'}}]}]}
    assert path == 'environments/primary-household-create/deployment-branch-policies'
    return {'total_count': 1, 'branch_policies': [{'name': 'master', 'type': 'branch'}]}


def prepare(monkeypatch, c):
    seen, sealed, vendors, stores = [], [], [], []
    raw = json.dumps(c).encode()
    class Git:
        def request(self, method, route, body=None):
            seen.append((method, route))
            if '/contents/' not in route:
                return {'private': True, 'full_name': 'ZZ-owner/ZZ-source'}
            return {'type': 'file', 'encoding': 'base64', 'content': base64.b64encode(raw).decode(),
                    'size': len(raw)}
    monkeypatch.setattr(p, 'HTTPS', lambda *_a, **_kw: Git())
    def factory(token, actual):
        assert token == 'ZZ-primary-token' and actual == c
        v, model, calls = old.wired(c)
        vendors.append((v, model, calls))
        return v
    monkeypatch.setattr(p, 'ScopedVendor', factory)
    monkeypatch.setattr(p, 'encrypt', lambda _, data: sealed.append(data) or b'ZZ-cipher')
    def store(_private):
        value = Store(); stores.append(value); return value
    monkeypatch.setattr(p, 'Store', store)
    monkeypatch.setattr(p.time, 'time', lambda: 200)
    monkeypatch.setattr(p.time, 'sleep', lambda _: None)
    return seen, sealed, vendors, stores


@pytest.mark.parametrize('mode', ['partner', 'child'])
def test_real_new_entrypoint_private_source_primary_transport_proofs(tmp_path, monkeypatch, mode):
    c = old.plan(mode); env = environment(c, tmp_path); before = copy.deepcopy(env)
    seen, sealed, vendors, stores = prepare(monkeypatch, c)
    assert p.execute(env, github, clock=lambda: 200)
    assert env == before and all(method == 'GET' for method, _ in seen)
    v, model, calls = vendors[0]
    assert len(model.posts) == len(c['entries']) and not v.pending
    assert stores[0].events == ['before', 'consume', 'ack', 'final'] * len(c['entries'])
    assert any(method == 'POST' for method, _ in calls)
    final = json.loads(sealed[-1])
    assert final['phase'] == 'VERIFIED' and final['custody_attestation'] == bundle()['owner_attestation']
    assert final['token_write_scope'] == 'UNPROVED' and not final['refresh']
    assert not final['credential_changes'] and final['config_sha256'] == env['PRIMARY_CREATE_CONFIG_SHA256']
    assert len(list((tmp_path / 'ZZ-out').glob('*.age'))) > 3


@pytest.mark.parametrize('mutate', [
    lambda b: b.update(pending_access_token='ZZpending'),
    lambda b: b.pop('owner_attestation'),
    lambda b: b['owner_attestation'].update(policy_version='pinned-primary-custody-v1',
        credential_storage_only=True, upload_ready=False),
    lambda b: b['owner_attestation'].update(policy_version='pinned-secondary-custody-v1'),
    lambda b: b['owner_attestation'].update(owner_node='profile-990004'),
    lambda b: b['owner_attestation'].update(upload_ready=False),
    lambda b: b['owner_attestation'].update(credential_storage_only=True),
    lambda b: b.update(schema=True),
    lambda b: b.update(refresh_token=''),
])
def test_bad_custody_stops_before_private_or_vendor(tmp_path, monkeypatch, mutate):
    e = environment(old.plan(), tmp_path); b = bundle(); mutate(b)
    e['GENI_OAUTH_REFRESH_BUNDLE'] = json.dumps(b)
    monkeypatch.setattr(p, 'HTTPS', lambda *_a, **_kw: pytest.fail('private constructed'))
    monkeypatch.setattr(p, 'ScopedVendor', lambda *_: pytest.fail('vendor constructed'))
    with pytest.raises(Blocked): p.execute(e, github, clock=lambda: 200)
    assert not (tmp_path / 'ZZ-out').exists()


@pytest.mark.parametrize('key,value', [
    ('PRIMARY_CREATE_CONFIRM', 'CREATE_APPROVED_HOUSEHOLD'), ('PRIMARY_CREATE_DEBUG', 'false'),
    ('PRIMARY_CREATE_EXECUTOR_SHA', 'c' * 40), ('PRIMARY_CREATE_CONFIG_SHA256', 'c' * 64),
    ('GITHUB_RUN_ATTEMPT', '2'), ('GITHUB_ACTOR', 'ZZother'), ('GITHUB_TRIGGERING_ACTOR', 'ZZother'),
    ('GITHUB_REF', 'refs/heads/ZZ-other'), ('GENI_ACCESS_TOKEN', ''),
])
def test_envelope_and_no_secondary_fallback(tmp_path, monkeypatch, key, value):
    e = environment(old.plan(), tmp_path); e[key] = value
    monkeypatch.setattr(p, 'HTTPS', lambda *_a, **_kw: pytest.fail('private constructed'))
    with pytest.raises(Blocked): p.execute(e, github, clock=lambda: 200)


@pytest.mark.parametrize('route,mutate', [
    ('actions/runs/991001', lambda x: x.update(path='wrong.yml')),
    ('actions/runs/991001', lambda x: x.update(head_sha='c' * 40)),
    ('actions/runs/991001', lambda x: x.update(run_attempt=2)),
    ('environments/primary-household-create', lambda x: x.update(can_admins_bypass=True)),
    ('environments/primary-household-create', lambda x: x.update(deployment_branch_policy=None)),
    ('environments/primary-household-create', lambda x: x['protection_rules'][1].update(prevent_self_review=False)),
    ('environments/primary-household-create', lambda x: x['protection_rules'][1]['reviewers'].append({'reviewer': {'login': 'ZZother'}})),
    ('environments/primary-household-create/deployment-branch-policies', lambda x: x.update(total_count=2)),
])
def test_live_guard_mismatch(tmp_path, route, mutate):
    def get(path):
        x = github(path)
        if path == route: mutate(x)
        return x
    with pytest.raises(Blocked): p.envelope(environment(old.plan(), tmp_path), get)


def test_wrong_live_owner_no_profile_post(tmp_path, monkeypatch):
    c = old.plan(); e = environment(c, tmp_path); _, _, vendors, stores = prepare(monkeypatch, c)
    original = p.ScopedVendor
    def factory(*args):
        v = original(*args); request = v.request
        def wrong(method, route, body=None):
            if route.startswith('/api/profile?'):
                return {'id': 'profile-990004', 'first_name': 'ZZ', 'last_name': 'Owner'}
            return request(method, route, body)
        v.request = wrong
        return v
    monkeypatch.setattr(p, 'ScopedVendor', factory)
    assert not p.execute(e, github, clock=lambda: 200)
    assert not vendors[0][1].posts and not stores[0].events


@pytest.mark.parametrize('seconds', [200, 3801])
def test_expired_or_excess_lifetime(tmp_path, monkeypatch, seconds):
    c = old.plan(); c['expires_at'] = seconds; e = environment(c, tmp_path)
    monkeypatch.setattr(p, 'HTTPS', lambda *_a, **_kw: pytest.fail('private constructed'))
    with pytest.raises(Blocked): p.execute(e, github, clock=lambda: 200)


def test_source_hash_mismatch_never_vendor(tmp_path, monkeypatch):
    c = old.plan(); e = environment(c, tmp_path); _, _, vendors, _ = prepare(monkeypatch, c)
    cfg = old.config(c); cfg['plan_sha256'] = 'f' * 64
    e['PRIMARY_CREATE_CONFIG_JSON'] = p.canonical(cfg).decode()
    e['PRIMARY_CREATE_CONFIG_SHA256'] = p.sha(p.canonical(cfg))
    assert not p.execute(e, github, clock=lambda: 200) and not vendors


def test_workflow_only_primary_and_distinct_environment():
    text = Path(p.WORKFLOW).read_text()
    for expected in ['environment: primary-household-create', 'GENI_OAUTH_REFRESH_BUNDLE',
        'secrets.GENI_ACCESS_TOKEN', 'secrets.PRIMARY_HOUSEHOLD_CREATE_JSON',
        'group: one-time-parent-pilot', 'inputs.debug == true', p.CONFIRM,
        'actions: read', 'contents: read', 'persist-credentials: false', 'if: always()']:
        assert expected in text
    assert 'GENI_SECONDARY' not in text and 'father-create' not in text


def test_github_wrapper_exact_read_routes(monkeypatch):
    requests = []
    class Response:
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def read(self, size):
            assert size == 1_000_001
            return b'{"can_admins_bypass":false}'
    class Opener:
        def open(self, request, timeout):
            requests.append((request.full_url, request.get_method(), timeout)); return Response()
    monkeypatch.setattr(p.urllib.request, 'build_opener', lambda *_: Opener())
    for path in ['actions/runs/991001', 'environments/primary-household-create',
                 'environments/primary-household-create/deployment-branch-policies']:
        assert p.github_get('ZZgithub', path) == {'can_admins_bypass': False}
    for path in ['actions/secrets', 'environments/father-create',
                 'environments/primary-household-create/secrets', 'https://evil.invalid']:
        with pytest.raises(Blocked): p.github_get('ZZgithub', path)
    assert all(method == 'GET' and timeout == 30 for _, method, timeout in requests)


def existing_environment(c, tmp_path):
    e = environment(c, tmp_path)
    cfg = json.loads(e['PRIMARY_CREATE_CONFIG_JSON'])
    cfg['existing_primary_permission'] = {
        'schema': 1, 'kind': 'existing-primary-exact-household-v1',
        'owner': cfg['owner'], 'plan_sha256': cfg['plan_sha256'],
        'executor_sha': e['GITHUB_SHA'], 'expires_at': cfg['expires_at'],
        'source_message_id': 'phonemsg-01AAAAAAAAAAAAAAAAAAAAAAAA'}
    e['PRIMARY_CREATE_CONFIG_JSON'] = p.canonical(cfg).decode()
    e['PRIMARY_CREATE_CONFIG_SHA256'] = p.sha(p.canonical(cfg))
    b = bundle()
    b['owner_attestation'].update(policy_version='pinned-primary-custody-v1',
        credential_storage_only=True, upload_ready=False)
    e['GENI_OAUTH_REFRESH_BUNDLE'] = json.dumps(b)
    e['PRIMARY_CREATE_EXISTING_CONFIRM'] = p.EXISTING_CONFIRM
    return e


@pytest.mark.parametrize('mode', ['partner', 'child'])
def test_exact_existing_permission_real_entrypoint_unchanged_custody(tmp_path, monkeypatch, mode):
    c = old.plan(mode); e = existing_environment(c, tmp_path); before = copy.deepcopy(e)
    _, sealed, vendors, stores = prepare(monkeypatch, c)
    assert p.execute(e, github, clock=lambda: 200)
    assert e == before and len(vendors[0][1].posts) == len(c['entries'])
    final = json.loads(sealed[-1])
    assert final['credential_admission'] == 'exact_existing_primary_permission'
    assert final['custody_attestation']['upload_ready'] is False
    assert final['custody_attestation']['credential_storage_only'] is True
    assert final['existing_primary_permission']['plan_sha256'] == p.sha(p.canonical(c))
    assert final['credential_changes'] is False and not final['refresh']
    assert stores[0].events == ['before', 'consume', 'ack', 'final'] * len(c['entries'])


@pytest.mark.parametrize('key,value', [
    ('owner', 'profile-990004'), ('plan_sha256', 'f' * 64),
    ('executor_sha', 'c' * 40), ('expires_at', 899), ('schema', True),
    ('kind', 'global-ready'), ('source_message_id', ''), ('extra', 'ZZ'),
])
def test_existing_permission_mismatch_never_private_or_vendor(tmp_path, monkeypatch, key, value):
    e = existing_environment(old.plan(), tmp_path)
    cfg = json.loads(e['PRIMARY_CREATE_CONFIG_JSON'])
    cfg['existing_primary_permission'][key] = value
    e['PRIMARY_CREATE_CONFIG_JSON'] = p.canonical(cfg).decode()
    e['PRIMARY_CREATE_CONFIG_SHA256'] = p.sha(p.canonical(cfg))
    monkeypatch.setattr(p, 'HTTPS', lambda *_a, **_kw: pytest.fail('private constructed'))
    monkeypatch.setattr(p, 'ScopedVendor', lambda *_: pytest.fail('vendor constructed'))
    with pytest.raises(Blocked): p.execute(e, github, clock=lambda: 200)


@pytest.mark.parametrize('confirmation', ['', 'CREATE_APPROVED_PRIMARY_HOUSEHOLD', 'true'])
def test_existing_permission_requires_distinct_workflow_confirmation(tmp_path, monkeypatch, confirmation):
    e = existing_environment(old.plan(), tmp_path)
    e['PRIMARY_CREATE_EXISTING_CONFIRM'] = confirmation
    monkeypatch.setattr(p, 'HTTPS', lambda *_a, **_kw: pytest.fail('private constructed'))
    with pytest.raises(Blocked): p.execute(e, github, clock=lambda: 200)


def test_existing_confirmation_without_exact_permission_refused(tmp_path, monkeypatch):
    e = environment(old.plan(), tmp_path)
    e['PRIMARY_CREATE_EXISTING_CONFIRM'] = p.EXISTING_CONFIRM
    monkeypatch.setattr(p, 'HTTPS', lambda *_a, **_kw: pytest.fail('private constructed'))
    with pytest.raises(Blocked): p.execute(e, github, clock=lambda: 200)


@pytest.mark.parametrize('mutation', [
    lambda b: b.update(pending_access_token='ZZpending'),
    lambda b: b['owner_attestation'].update(owner_node='profile-990004'),
    lambda b: b['owner_attestation'].update(policy_version='pinned-secondary-custody-v1'),
    lambda b: b['owner_attestation'].update(upload_ready=True),
])
def test_existing_permission_does_not_bypass_bundle_admission(tmp_path, monkeypatch, mutation):
    e = existing_environment(old.plan(), tmp_path); b = json.loads(e['GENI_OAUTH_REFRESH_BUNDLE'])
    mutation(b); e['GENI_OAUTH_REFRESH_BUNDLE'] = json.dumps(b)
    monkeypatch.setattr(p, 'HTTPS', lambda *_a, **_kw: pytest.fail('private constructed'))
    with pytest.raises(Blocked): p.execute(e, github, clock=lambda: 200)

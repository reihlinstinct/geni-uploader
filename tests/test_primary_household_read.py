"""Synthetic admission and workflow envelope; no external network."""
import copy
import json

import pytest

from geni_uploader.core.people import Blocked
from geni_uploader.runners import primary_household_read as p
from geni_uploader.runners.one_time_parent_pilot import canonical, sha


def config():
    return {'schema': 1, 'owner': 'profile-990001', 'expect_name': 'ZZ Owner',
                'recipient': 'age1' + 'a' * 58, 'expires_at': 900,
                'profiles': ['profile-990001', 'profile-990002'], 'unions': ['union-990003']}


def bundle():
    return {'schema': 1, 'client_id': 'ZZclient', 'client_secret': 'ZZsecret',
                'redirect_uri': 'https://example.invalid/callback', 'refresh_token': 'ZZrefresh',
                'owner_attestation': {'owner_node': 'profile-990001', 'merge_status': 'unknown',
                    'observed_at': '2026-01-01T00:00:00+00:00', 'policy_version': 'pinned-primary-custody-v1',
                    'credential_storage_only': True, 'upload_ready': False}}


def environment(tmp_path):
    raw = canonical(config())
    return {'GITHUB_REPOSITORY': 'reihlinstinct/geni-uploader', 'GITHUB_EVENT_NAME': 'workflow_dispatch',
                'GITHUB_REF': 'refs/heads/master', 'GITHUB_ACTOR': 'reihlinstinct',
                'GITHUB_TRIGGERING_ACTOR': 'reihlinstinct', 'GITHUB_RUN_ATTEMPT': '1',
                'GITHUB_SHA': 'a' * 40, 'GITHUB_RUN_ID': '990001', 'PRIMARY_READ_EXECUTOR_SHA': 'a' * 40,
                'PRIMARY_READ_CONFIRM': p.CONFIRM, 'PRIMARY_READ_CONFIG_JSON': raw.decode(),
                'PRIMARY_READ_CONFIG_SHA256': sha(raw), 'GENI_ACCESS_TOKEN': 'ZZ-token-123',
                'GENI_OAUTH_REFRESH_BUNDLE': json.dumps(bundle()),
                'PRIMARY_READ_OUTPUT_DIR': str(tmp_path / 'output')}


def github(path):
    if path == 'actions/runs/990001':
        return {'head_sha': 'a' * 40, 'run_attempt': 1, 'path': p.WORKFLOW, 'head_branch': 'master',
                    'event': 'workflow_dispatch', 'actor': {'login': 'reihlinstinct'},
                    'triggering_actor': {'login': 'reihlinstinct'}}
    if path == 'environments/father-create':
        return {'can_admins_bypass': False, 'protection_rules': [{'type': 'branch_policy'},
            {'type': 'required_reviewers', 'prevent_self_review': True,
                 'reviewers': [{'reviewer': {'login': 'reihl'}}]}]}
    assert path == 'environments/father-create/deployment-branch-policies'
    return {'total_count': 1, 'branch_policies': [{'name': 'master', 'type': 'branch'}]}


class Client:
    def __init__(self, token, c):
        assert token == 'ZZ-token-123'
        self.calls = []
    def request(self, method, route):
        assert method == 'GET'
        self.calls.append(route)
        target = route.split('/api/')[1].split('?')[0].split('/')[0]
        if '/immediate-family' in route:
            return {'focus': {'id': target}, 'nodes': {target: {'edges': {}}}}
        if target.startswith('union-'):
            return {'id': target, 'partners': ['profile-990001']}
        return {'id': 'profile-990001' if target == 'profile' else target,
                    'first_name': 'ZZ', 'last_name': 'Owner'}


def test_new_entrypoint_real_admission_and_custody_unchanged(tmp_path):
    env = environment(tmp_path); before = copy.deepcopy(env); clients = []; sealed = []
    def factory(*args):
        c = Client(*args); clients.append(c); return c
    def seal(recipient, raw):
        sealed.append(raw); return b'ZZ-cipher'
    assert p.execute(env, github, clock=lambda: 200, factory=factory, seal=seal)
    assert env == before and len(clients[0].calls) == 6
    assert len(list((tmp_path / 'output').glob('*.age'))) == 7
    r = json.loads(sealed[-1])
    assert r['token_read_scope'] == 'UNPROVED' and not r['refresh'] and not r['credential_changes']
    assert r['custody_attestation']['credential_storage_only'] is True
    assert r['unknown_union_fields'] and r['full_children_visibility'] == 'UNPROVED'


@pytest.mark.parametrize('mutate', [
    lambda b: b.update(pending_access_token='ZZpending'),
    lambda b: b.pop('owner_attestation'),
    lambda b: b.update(schema=True),
    lambda b: b['owner_attestation'].update(policy_version='pinned-secondary-custody-v1'),
    lambda b: b['owner_attestation'].update(owner_node='profile-990002'),
    lambda b: b['owner_attestation'].update(merge_status='false'),
    lambda b: b['owner_attestation'].update(observed_at='bad'),
    lambda b: b['owner_attestation'].update(upload_ready=True),
    lambda b: b['owner_attestation'].update(credential_storage_only=1),
    lambda b: b.update(refresh_token=''),
])
def test_bad_custody_no_factory(tmp_path, mutate):
    env = environment(tmp_path); b = bundle(); mutate(b)
    env['GENI_OAUTH_REFRESH_BUNDLE'] = json.dumps(b)
    with pytest.raises(Blocked):
        p.execute(env, github, clock=lambda: 200, factory=lambda *_: pytest.fail('vendor constructed'))


def test_ready_form_allowed_without_changes():
    b = bundle(); b['owner_attestation'].update(policy_version=p.custody.READY_POLICY,
                                               credential_storage_only=False, upload_ready=True)
    assert p.admission(json.dumps(b), 'ZZ-token-123', config()['owner']) == b['owner_attestation']


@pytest.mark.parametrize('key,value', [('GITHUB_RUN_ATTEMPT','2'), ('GITHUB_ACTOR','other'),
    ('PRIMARY_READ_CONFIRM','READ_ONLY'), ('PRIMARY_READ_EXECUTOR_SHA','b' * 40),
    ('PRIMARY_READ_CONFIG_SHA256','b' * 64), ('GENI_ACCESS_TOKEN','')])
def test_wrong_envelope_no_vendor(tmp_path, key, value):
    env = environment(tmp_path); env[key] = value
    with pytest.raises(Blocked):
        p.execute(env, github, clock=lambda: 200, factory=lambda *_: pytest.fail('vendor constructed'))


@pytest.mark.parametrize('route,mutate', [
    ('actions/runs/990001', lambda x: x.update(path='wrong.yml')),
    ('actions/runs/990001', lambda x: x.update(head_sha='b' * 40)),
    ('environments/father-create', lambda x: x.update(can_admins_bypass=True)),
    ('environments/father-create', lambda x: x['protection_rules'][1].update(prevent_self_review=False)),
    ('environments/father-create/deployment-branch-policies', lambda x: x.update(total_count=2)),
])
def test_live_envelope_mismatch(tmp_path, route, mutate):
    def get(path):
        x = github(path)
        if path == route: mutate(x)
        return x
    with pytest.raises(Blocked): p.envelope(environment(tmp_path), get)


def test_wrong_live_owner_stops_before_targets(tmp_path):
    clients = []
    class Wrong(Client):
        def request(self, method, route):
            super().request(method, route)
            return {'id': 'profile-990004', 'first_name': 'ZZ', 'last_name': 'Owner'}
    def factory(*args):
        c = Wrong(*args); clients.append(c); return c
    assert not p.execute(environment(tmp_path), github, clock=lambda: 200,
                         factory=factory, seal=lambda *_: b'ZZ-cipher')
    assert len(clients[0].calls) == 1


def test_no_write_or_secondary_workflow_wiring():
    from pathlib import Path
    s = Path(p.WORKFLOW).read_text()
    assert 'environment: father-create' in s and 'secrets.GENI_OAUTH_REFRESH_BUNDLE' in s
    assert 'secrets.PRIMARY_HOUSEHOLD_READ_JSON' in s and 'GENI_SECONDARY' not in s
    assert 'contents: read' in s and 'actions: read' in s and 'persist-credentials: false' in s
    assert 'primary_household_read' in s and 'custody_preflight' not in s

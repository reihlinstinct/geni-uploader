"""Primary-only entrypoint synthetic integration. No real account or network."""
import base64
import copy
import json
from pathlib import Path

import pytest

from geni_uploader.core.people import Blocked
from geni_uploader.runners import primary_union_child_create as p
from tests import test_geni_protected_household as household
from tests import test_geni_union_child as union


class old:
    OWNER = household.OWNER

    @staticmethod
    def plan():
        c = household.plan("child")
        c["declared_children"] = len(c["entries"])
        c["accept_omitted_union_fields"] = False
        return c

    config = staticmethod(household.config)
    env = staticmethod(household.env)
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
    e = {k.replace('HOUSEHOLD_CREATE_', 'PRIMARY_UNION_'): v for k, v in original.items()
         if k != 'GENI_SECONDARY_ACCESS_TOKEN'}
    e.update(PRIMARY_UNION_CONFIRM=p.CONFIRM, GENI_ACCESS_TOKEN='ZZ-primary-token',
             GENI_SECONDARY_ACCESS_TOKEN='ZZ-secondary-must-not-be-used',
             GENI_OAUTH_REFRESH_BUNDLE=json.dumps(bundle()))
    return e


def github(path):
    if path == 'actions/runs/991001':
        return {'head_sha': 'b' * 40, 'run_attempt': 1, 'path': p.WORKFLOW,
                'head_branch': 'master', 'event': 'workflow_dispatch',
                'actor': {'login': 'reihlinstinct'}, 'triggering_actor': {'login': 'reihlinstinct'}}
    if path == 'environments/primary-union-child-create':
        return {'can_admins_bypass': False,
                'deployment_branch_policy': {'protected_branches': False, 'custom_branch_policies': True},
                'protection_rules': [{'type': 'branch_policy'}, {'type': 'required_reviewers',
                    'prevent_self_review': True, 'reviewers': [{'reviewer': {'login': 'reihl'}}]}]}
    assert path == 'environments/primary-union-child-create/deployment-branch-policies'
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
        v, model, calls, _io = union.wired(c)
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


def test_real_new_entrypoint_private_source_primary_transport_proofs(tmp_path, monkeypatch):
    c = old.plan(); env = environment(c, tmp_path); before = copy.deepcopy(env)
    seen, sealed, vendors, stores = prepare(monkeypatch, c)
    assert p.execute(env, github, clock=lambda: 200)
    assert env == before and all(method == 'GET' for method, _ in seen)
    v, model, calls = vendors[0]
    assert len(model.posts) == len(c['entries']) and not v.pending
    assert stores[0].events == ['before', 'consume', 'ack', 'final'] * len(c['entries'])
    assert [route for method, route, _ in calls if method == 'POST'] == ['/api/' + c['target_union'] + '/add-child'] * len(c['entries'])
    final = json.loads(sealed[-1])
    assert final['phase'] == 'VERIFIED' and final['custody_attestation'] == bundle()['owner_attestation']
    assert final['token_write_scope'] == 'UNPROVED' and not final['refresh']
    assert not final['credential_changes'] and final['config_sha256'] == env['PRIMARY_UNION_CONFIG_SHA256']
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
    ('PRIMARY_UNION_CONFIRM', 'CREATE_APPROVED_HOUSEHOLD'), ('PRIMARY_UNION_DEBUG', 'false'),
    ('PRIMARY_UNION_EXECUTOR_SHA', 'c' * 40), ('PRIMARY_UNION_CONFIG_SHA256', 'c' * 64),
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
    ('environments/primary-union-child-create', lambda x: x.update(can_admins_bypass=True)),
    ('environments/primary-union-child-create', lambda x: x.update(deployment_branch_policy=None)),
    ('environments/primary-union-child-create', lambda x: x['protection_rules'][1].update(prevent_self_review=False)),
    ('environments/primary-union-child-create', lambda x: x['protection_rules'][1]['reviewers'].append({'reviewer': {'login': 'ZZother'}})),
    ('environments/primary-union-child-create/deployment-branch-policies', lambda x: x.update(total_count=2)),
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
    e['PRIMARY_UNION_CONFIG_JSON'] = p.canonical(cfg).decode()
    e['PRIMARY_UNION_CONFIG_SHA256'] = p.sha(p.canonical(cfg))
    assert not p.execute(e, github, clock=lambda: 200) and not vendors


def test_workflow_only_primary_and_distinct_environment():
    text = Path(p.WORKFLOW).read_text()
    for expected in ['environment: primary-union-child-create', 'GENI_OAUTH_REFRESH_BUNDLE',
        'secrets.GENI_ACCESS_TOKEN', 'secrets.PRIMARY_UNION_CHILD_CREATE_JSON',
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
    for path in ['actions/runs/991001', 'environments/primary-union-child-create',
                 'environments/primary-union-child-create/deployment-branch-policies']:
        assert p.github_get('ZZgithub', path) == {'can_admins_bypass': False}
    for path in ['actions/secrets', 'environments/father-create',
                 'environments/primary-union-child-create/secrets', 'https://evil.invalid']:
        with pytest.raises(Blocked): p.github_get('ZZgithub', path)
    assert all(method == 'GET' and timeout == 30 for _, method, timeout in requests)


def existing_environment(c, tmp_path):
    e = environment(c, tmp_path)
    cfg = json.loads(e['PRIMARY_UNION_CONFIG_JSON'])
    cfg['existing_primary_permission'] = {
        'schema': 1, 'kind': 'existing-primary-exact-household-v1',
        'owner': cfg['owner'], 'plan_sha256': cfg['plan_sha256'],
        'executor_sha': e['GITHUB_SHA'], 'expires_at': cfg['expires_at'],
        'source_message_id': 'phonemsg-01AAAAAAAAAAAAAAAAAAAAAAAA'}
    e['PRIMARY_UNION_CONFIG_JSON'] = p.canonical(cfg).decode()
    e['PRIMARY_UNION_CONFIG_SHA256'] = p.sha(p.canonical(cfg))
    b = bundle()
    b['owner_attestation'].update(policy_version='pinned-primary-custody-v1',
        credential_storage_only=True, upload_ready=False)
    e['GENI_OAUTH_REFRESH_BUNDLE'] = json.dumps(b)
    e['PRIMARY_UNION_EXISTING_CONFIRM'] = p.EXISTING_CONFIRM
    return e


def test_exact_existing_permission_real_entrypoint_unchanged_custody(tmp_path, monkeypatch):
    c = old.plan(); e = existing_environment(c, tmp_path); before = copy.deepcopy(e)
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
    cfg = json.loads(e['PRIMARY_UNION_CONFIG_JSON'])
    cfg['existing_primary_permission'][key] = value
    e['PRIMARY_UNION_CONFIG_JSON'] = p.canonical(cfg).decode()
    e['PRIMARY_UNION_CONFIG_SHA256'] = p.sha(p.canonical(cfg))
    monkeypatch.setattr(p, 'HTTPS', lambda *_a, **_kw: pytest.fail('private constructed'))
    monkeypatch.setattr(p, 'ScopedVendor', lambda *_: pytest.fail('vendor constructed'))
    with pytest.raises(Blocked): p.execute(e, github, clock=lambda: 200)


@pytest.mark.parametrize('confirmation', ['', 'CREATE_APPROVED_PRIMARY_UNION_CHILDREN', 'true'])
def test_existing_permission_requires_distinct_workflow_confirmation(tmp_path, monkeypatch, confirmation):
    e = existing_environment(old.plan(), tmp_path)
    e['PRIMARY_UNION_EXISTING_CONFIRM'] = confirmation
    monkeypatch.setattr(p, 'HTTPS', lambda *_a, **_kw: pytest.fail('private constructed'))
    with pytest.raises(Blocked): p.execute(e, github, clock=lambda: 200)


def test_existing_confirmation_without_exact_permission_refused(tmp_path, monkeypatch):
    e = environment(old.plan(), tmp_path)
    e['PRIMARY_UNION_EXISTING_CONFIRM'] = p.EXISTING_CONFIRM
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


@pytest.mark.parametrize('anomaly', ['privacy', 'description', 'claimed', 'extra_edge', 'wrong_union', 'lost_response'])
def test_failure_after_one_send_never_next_child(tmp_path, monkeypatch, anomaly):
    c = old.plan(); e = existing_environment(c, tmp_path)
    _, sealed, vendors, stores = prepare(monkeypatch, c)
    def factory(token, actual):
        assert token == 'ZZ-primary-token'
        v, model, calls, _io = union.wired(actual, anomaly)
        vendors.append((v, model, calls))
        return v
    monkeypatch.setattr(p, 'ScopedVendor', factory)
    assert not p.execute(e, github, clock=lambda: 200)
    assert len(vendors[0][1].posts) == 1 and vendors[0][0].pending
    assert stores[0].events.count('consume') == 1
    assert json.loads(sealed[-1])['retry_allowed'] is False


def test_ambiguous_union_ack_encrypted_before_terminal_stop(tmp_path, monkeypatch):
    c = old.plan(); e = existing_environment(c, tmp_path)
    _, sealed, vendors, stores = prepare(monkeypatch, c)
    def factory(token, actual):
        v, model, calls, _io = union.wired(actual, ack={'id': actual['target_union']})
        vendors.append((v, model, calls))
        return v
    monkeypatch.setattr(p, 'ScopedVendor', factory)
    assert not p.execute(e, github, clock=lambda: 200)
    reports = [json.loads(x) for x in sealed if x.startswith(b'{')]
    assert any(x.get('phase') == 'ACK_RAW_UNINTERPRETED' and x['value'] == {'id': c['target_union']} for x in reports)
    assert len(vendors[0][1].posts) == 1 and stores[0].events == ['before', 'consume']


@pytest.mark.parametrize('mutate', [lambda c: c.pop('declared_children'),
    lambda c: c.update(declared_children=True), lambda c: c.update(declared_children=1),
    lambda c: c.update(accept_omitted_union_fields=True), lambda c: c.update(mode='partner', target_union=None)])
def test_invalid_union_plan_before_vendor(tmp_path, monkeypatch, mutate):
    c = old.plan(); mutate(c); e = existing_environment(c, tmp_path)
    _, _, vendors, _ = prepare(monkeypatch, c)
    assert not p.execute(e, github, clock=lambda: 200) and not vendors


def test_prior_consume_stops_without_any_send(tmp_path, monkeypatch):
    c = old.plan(); e = existing_environment(c, tmp_path)
    _, _, vendors, _stores = prepare(monkeypatch, c)
    class Consumed(Store):
        def consume(self, marker):
            raise Blocked()
    monkeypatch.setattr(p, 'Store', lambda _: Consumed())
    assert not p.execute(e, github, clock=lambda: 200)
    assert not vendors[0][1].posts


def test_same_marker_across_old_and_primary_union_models():
    c = old.plan()
    assert p.core.shared_model.marker(c, c['entries'][0]) == household.m.marker(c, c['entries'][0])


def test_workflow_primary_only_isolated_and_legacy_untouched():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    text = (root / p.WORKFLOW).read_text()
    assert 'environment: primary-union-child-create' in text
    assert 'secrets.PRIMARY_UNION_CHILD_CREATE_JSON' in text
    assert 'secrets.GENI_ACCESS_TOKEN' in text and 'secrets.GENI_OAUTH_REFRESH_BUNDLE' in text
    assert 'SECONDARY' not in text and 'father-create' not in text
    assert 'geni_uploader.runners.primary_union_child_create' in text
    assert 'github.run_attempt == 1' in text and 'github.sha == inputs.executor_sha' in text
    assert 'cancel-in-progress: false' in text and 'retention-days: 1' in text


def test_exact_bilingual_surnames_are_sent_and_proved(tmp_path, monkeypatch):
    c = old.plan()
    for item in c['entries']:
        item['payload']['last_name'] = 'ZZ-Last'
        item['payload']['names']['en']['last_name'] = 'ZZ-Last'
        item['payload']['names']['he']['last_name'] = 'משפחה בדויה'
    e = existing_environment(c, tmp_path)
    _, _, vendors, _ = prepare(monkeypatch, c)
    assert p.execute(e, github, clock=lambda: 200)
    posts = [body for method, _, body in vendors[0][2] if method == 'POST']
    assert posts == [p.core.vendor_payload(item['payload']) for item in c['entries']]

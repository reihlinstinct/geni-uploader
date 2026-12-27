"""Primary profile edit + parent-pair synthetic integration. No real account or network."""
import base64
import copy
import json
from pathlib import Path

import pytest

from geni_uploader.core import primary_profile_edit_model as m
from geni_uploader.core.people import Blocked
from geni_uploader.runners import primary_profile_edit as p
from tests.test_bounded_parent_addition import family
from tests.test_guarded_family_additions import Store

_REAL_VENDOR = p.ScopedVendor  # captured before any monkeypatch

@pytest.fixture(autouse=True)
def clocks(monkeypatch):
    monkeypatch.setattr(p.time, 'time', lambda: 200)
    monkeypatch.setattr(p.time, 'sleep', lambda _: None)


OWNER = 'profile-99101'
ANCHOR = 'profile-99102'
PARTNER = 'profile-99103'
CHILD = 'profile-99104'
TARGET = 'profile-99110'
UNION1 = 'union-99101'
TOKEN = 'ZZ-token-123456'
ABOUT = ('דיווח משפחתי, לא אומת באופן עצמאי. ZZ family report, not independently verified.\n\n'
         'Second ZZ paragraph. פסקה בדויה שנייה.')


def parent_payload(name, gender):
    return {'names': {'en': {'first_name': name}, 'he': {'first_name': 'שם בדוי'}},
            'first_name': name, 'gender': gender, 'is_alive': False, 'public': False}


def plan():
    return {'schema': 1, 'owner': OWNER, 'expect_name': 'ZZ Owner',
            'profiles': {OWNER: {'first_name': 'ZZ', 'last_name': 'Owner', 'is_alive': True,
                                 'public': False, 'claimed': True},
                         ANCHOR: {'first_name': 'ZZ-Anchor', 'is_alive': True, 'public': False},
                         PARTNER: {'first_name': 'ZZ-Partner', 'is_alive': True, 'public': False},
                         CHILD: {'first_name': 'ZZ-Child', 'is_alive': True, 'public': False},
                         TARGET: {'first_name': 'ZZ-Target', 'is_alive': False, 'public': False,
                                  'claimed': False}},
            'family': {UNION1: {ANCHOR: 'partner', PARTNER: 'partner', CHILD: 'child'}},
            'external_edges': {},
            'entries': [
                {'key': 'zz-edit', 'op': 'update_basics', 'target': TARGET,
                 'payload': {'about_me': ABOUT,
                             'birth': {'date': {'year': 1900},
                                       'location': {'place_name': 'ZZ-Town'}},
                             'death': {'date': {'day': 7, 'month': 7, 'year': 1942},
                                       'location': {'place_name': 'ZZ-Town'}}}},
                {'key': 'zz-father', 'op': 'add_parent', 'anchor': ANCHOR, 'parent_union': None,
                 'payload': parent_payload('ZZ-Father', 'male')},
                {'key': 'zz-mother', 'op': 'add_parent', 'anchor': ANCHOR,
                 'parent_union': {'from_entry': 'zz-father'},
                 'payload': parent_payload('ZZ-Mother', 'female')}],
            'expires_at': 900, 'allow_unknown_merge': True,
            'accept_hidden_duplicate_risk': True, 'accept_private_create_risk': True,
            'accept_union_selection_risk': True}


class ModelIO:
    def __init__(self, c, anomaly=None):
        self.c, self.anomaly, self.posts = c, anomaly, []
        self.profiles = {k: dict(v, id=k) for k, v in c['profiles'].items()}
        self.graph = copy.deepcopy(c['family'])
        self.created = {}
        self.updated = {}

    def get_profile(self, node):
        key = OWNER if node == 'profile' else node
        if key in self.created:
            return copy.deepcopy(self.created[key])
        actual = copy.deepcopy(self.profiles[key])
        if key in self.updated:
            actual.update(copy.deepcopy(self.updated[key]))
        if self.anomaly == 'overwrite' and key == TARGET and not self.updated:
            actual['about_me'] = 'ZZ-existing text'
        if self.anomaly == 'wrong_readback' and key == TARGET and self.updated:
            actual['about_me'] = 'ZZ-wrong'
        return actual

    def get_family(self, node):
        spec = {u: members for u, members in self.graph.items() if node in members}
        result = family(node, spec)
        for profile in result['nodes']:
            if profile.startswith('profile-'):
                for u, members in self.graph.items():
                    if u not in spec and profile in members:
                        result['nodes'][profile]['edges'][u] = {'rel': members[profile]}
        for profile, edges in self.c.get('external_edges', {}).items():
            if profile in result['nodes']:
                result['nodes'][profile]['edges'].update(
                    {u: {'rel': role} for u, role in edges.items()})
        if self.anomaly == 'extra_edge' and node == ANCHOR and self.created:
            result['nodes'][ANCHOR]['edges']['union-99999'] = {'rel': 'partner'}
        return result

    def get_union(self, node):
        members = self.graph[node]
        result = {'id': node,
                  'partners': [x for x, role in members.items() if role == 'partner'],
                  'children': [x for x, role in members.items() if role == 'child']}
        if self.anomaly == 'wrong_union' and self.created:
            result['children'].append('profile-99999')
        return result

    def update_basics(self, target, body):
        self.posts.append(('update', target, body))
        if self.anomaly == 'ack_error':
            return {'error': {'type': 'ZZ'}}
        stored = copy.deepcopy(body)
        # Geni accepts string date parts on write and returns integers on read.
        for key in ('birth', 'death'):
            if key in stored and 'date' in stored[key]:
                stored[key]['date'] = {k: int(v) for k, v in stored[key]['date'].items()}
        self.updated[target] = stored
        return {'id': target}

    def add_parent(self, anchor, body):
        self.posts.append(('parent', anchor, body))
        if self.anomaly == 'ack_error':
            return {'error': {'type': 'ZZ'}}
        new = 'profile-9920' + str(len(self.created) + 1)
        self.created[new] = dict(copy.deepcopy(body), id=new, claimed=False)
        union = next((u for u, members in self.graph.items()
                      if members.get(anchor) == 'child'), 'union-99201')
        self.graph.setdefault(union, {})[anchor] = 'child'
        self.graph[union][new] = 'partner'
        return {'id': new}


def wired(c, anomaly=None, ack=None):
    v = _REAL_VENDOR(TOKEN, c)
    model = ModelIO(c, anomaly)
    calls = []

    def request(method, route, body=None):
        v.admit_vendor(method, route)
        calls.append((method, route, body))
        node = route.split('/api/')[1].split('?')[0].split('/')[0]
        if method == 'POST':
            if ack is not None and route.endswith('/add-parent'):
                return ack
            if route.endswith('/update-basics'):
                return model.update_basics(node, body)
            return model.add_parent(node, body)
        if '/immediate-family?' in route:
            return model.get_family(node)
        if '/union-' in route:
            return model.get_union(node)
        return model.get_profile(node)

    v.request = request
    return v, model, calls


def run(c=None, anomaly=None, ack=None, store=None):
    c = c or plan()
    saved = []
    v, model, calls = wired(c, anomaly, ack)
    io = p.IO(v, evidence=saved.append)
    result = m.execute(c, io, store or Store(), lambda x: b'ZZ-cipher', lambda: 200)
    return result, v, model, calls, saved


def test_three_ops_verified_with_exact_routes_and_proofs():
    r, v, model, calls, saved = run()
    assert r['phase'] == 'VERIFIED' and not v.pending
    assert [item['phase'] for item in r['items']] == ['VERIFIED'] * 3
    posts = [(method, route) for method, route, _ in calls if method == 'POST']
    assert posts == [('POST', '/api/' + TARGET + '/update-basics'),
                     ('POST', '/api/' + ANCHOR + '/add-parent'),
                     ('POST', '/api/' + ANCHOR + '/add-parent')]
    assert [kind for kind, *_ in model.posts] == ['update', 'parent', 'parent']
    assert len([x for x in calls if x[0] == 'GET']) == 20
    assert r['items'][1]['union_id'] == r['items'][2]['union_id'] == 'union-99201'
    assert next(x for x in saved if x.get('stage') == 'ack_raw')['value'] == {'id': TARGET}


def test_store_receipt_order_per_entry():
    store = Store()
    r, _, _, _, _ = run(store=store)
    assert r['phase'] == 'VERIFIED'
    assert store.events == ['before', 'consume', 'ack', 'final'] * 3


def test_marker_stable_across_expiry_and_distinct_per_entry():
    c = plan()
    first = [m.marker(c, entry) for entry in c['entries']]
    other = dict(c, expires_at=1800)
    assert [m.marker(other, entry) for entry in other['entries']] == first
    assert len(set(first)) == 3
    assert all(x.startswith('primary-profile-edit-consumed-v1-') for x in first)


@pytest.mark.parametrize('mutate', [
    lambda c: c['entries'][0].update(payload={}),
    lambda c: c['entries'][0].update(op='delete'),
    lambda c: c['entries'][0].update(target=OWNER),
    lambda c: c['entries'][0]['payload'].update(gender='male'),
    lambda c: c['entries'][0]['payload'].update(about_me='ZZ english only no hebrew'),
    lambda c: c['entries'][0]['payload'].update(about_me='טקסט בדוי בעברית בלבד'),
    lambda c: c['entries'][0]['payload']['birth'].update(date={'year': 1900, 'circa': True}),
    lambda c: c['entries'][0]['payload']['birth'].update(
        date={'day': 31, 'month': 2, 'year': 1900}),
    lambda c: c['entries'][0]['payload']['birth'].update(date={'year': '1900'}),
    lambda c: c['entries'][0]['payload']['birth']['location'].update(latitude='1.5'),
    lambda c: c['entries'][1].update(anchor='profile-99999'),
    lambda c: c['entries'][1].update(parent_union={'from_entry': 'zz-mother'}),
    lambda c: c['entries'][2].update(parent_union=None),
    lambda c: c['entries'][2]['payload'].update(gender='male'),
    lambda c: c['entries'][1]['payload'].update(is_alive=None),
    lambda c: c['entries'].append({'key': 'zz-third', 'op': 'add_parent', 'anchor': ANCHOR,
                                   'parent_union': {'from_entry': 'zz-mother'},
                                   'payload': parent_payload('ZZ-Third', 'male')}),
    lambda c: c.update(family={UNION1: {ANCHOR: 'partner', PARTNER: 'partner', CHILD: 'child'},
                               'union-99301': {ANCHOR: 'child', 'profile-99302': 'partner'}}),
    lambda c: c['profiles'].pop(TARGET),
    lambda c: c.update(external_edges={ANCHOR: {'union-99401': 'partner'}}),
    lambda c: c.update(accept_private_create_risk=False),
])
def test_plan_rejections(mutate):
    c = plan()
    mutate(c)
    with pytest.raises(Blocked):
        m.plan(c)


def test_overwrite_stops_before_any_consume_or_send():
    store = Store()
    r, _, model, _, _ = run(anomaly='overwrite', store=store)
    assert r['phase'] == 'STOPPED' and not model.posts and not store.events


@pytest.mark.parametrize('anomaly', ['wrong_readback', 'ack_error', 'extra_edge', 'wrong_union'])
def test_anomalies_stop_never_next_send(anomaly):
    store = Store()
    r, v, model, calls, _ = run(anomaly=anomaly, store=store)
    assert r['phase'] == 'STOPPED' and v.pending
    assert len(model.posts) == (1 if anomaly in ('wrong_readback', 'ack_error') else 2)
    assert store.events.count('consume') == len(model.posts)
    assert len([x for x in calls if x[0] == 'POST']) == len(model.posts)


def test_union_shaped_parent_ack_encrypted_then_stop():
    r, _, model, _, saved = run(ack={'id': UNION1})
    assert r['phase'] == 'STOPPED' and len(model.posts) == 1
    assert saved[-1]['stage'] == 'ack_raw' and saved[-1]['value'] == {'id': UNION1}


def test_prior_consume_stops_without_any_send():
    class Consumed(Store):
        def consume(self, marker):
            raise Blocked()
    r, _, model, _, _ = run(store=Consumed())
    assert r['phase'] == 'STOPPED' and not model.posts


def bundle():
    return {'schema': 1, 'client_id': 'ZZclient', 'client_secret': 'ZZsecret',
            'redirect_uri': 'https://example.invalid/callback', 'refresh_token': 'ZZrefresh',
            'owner_attestation': {'owner_node': OWNER, 'merge_status': 'unknown',
                'observed_at': '2026-01-01T00:00:00+00:00',
                'policy_version': 'pinned-primary-upload-ready-v1',
                'credential_storage_only': False, 'upload_ready': True}}


def config_of(c):
    return {'schema': 1, 'data_repo': 'ZZ-owner/ZZ-source', 'data_sha': 'a' * 40,
            'data_path': 'ZZ/plan.json', 'owner': c['owner'], 'expect_name': c['expect_name'],
            'recipient': 'age1' + 'q' * 58, 'allow_unknown_merge': c['allow_unknown_merge'],
            'accept_hidden_parent_risk': True, 'accept_private_create_risk': True,
            'expires_at': c['expires_at'], 'plan_sha256': p.sha(p.canonical(c))}


def environment(c, tmp_path):
    raw = json.dumps(config_of(c)).encode()
    return {'GITHUB_REPOSITORY': 'reihlinstinct/geni-uploader',
            'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_REF': 'refs/heads/master',
            'GITHUB_ACTOR': 'reihlinstinct', 'GITHUB_TRIGGERING_ACTOR': 'reihlinstinct',
            'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_SHA': 'b' * 40, 'GITHUB_RUN_ID': '991001',
            'PRIMARY_EDIT_DEBUG': '1', 'PRIMARY_EDIT_CONFIRM': p.CONFIRM,
            'PRIMARY_EDIT_EXECUTOR_SHA': 'b' * 40,
            'PRIMARY_EDIT_CONFIG_JSON': raw.decode(),
            'PRIMARY_EDIT_CONFIG_SHA256': p.sha(raw),
            'PRIMARY_EDIT_OUTPUT_DIR': str(tmp_path / 'ZZ-out'),
            'PRIMARY_EDIT_TREE_PAT': 'ZZ-tree-pat',
            'GENI_ACCESS_TOKEN': 'ZZ-primary-token',
            'GENI_OAUTH_REFRESH_BUNDLE': json.dumps(bundle())}


def github(path):
    if path == 'actions/runs/991001':
        return {'head_sha': 'b' * 40, 'run_attempt': 1, 'path': p.WORKFLOW,
                'head_branch': 'master', 'event': 'workflow_dispatch',
                'actor': {'login': 'reihlinstinct'}, 'triggering_actor': {'login': 'reihlinstinct'}}
    if path == 'environments/primary-union-child-create':
        return {'can_admins_bypass': False,
                'deployment_branch_policy': {'protected_branches': False,
                                             'custom_branch_policies': True},
                'protection_rules': [{'type': 'branch_policy'},
                                     {'type': 'required_reviewers', 'prevent_self_review': True,
                                      'reviewers': [{'reviewer': {'login': 'reihl'}}]}]}
    assert path == 'environments/primary-union-child-create/deployment-branch-policies'
    return {'total_count': 1, 'branch_policies': [{'name': 'master', 'type': 'branch'}]}


def prepare(monkeypatch, c, anomaly=None):
    seen, sealed, vendors, stores = [], [], [], []
    raw = json.dumps(c).encode()

    class Git:
        def request(self, method, route, body=None):
            seen.append((method, route))
            if '/contents/' not in route:
                return {'private': True, 'full_name': 'ZZ-owner/ZZ-source'}
            return {'type': 'file', 'encoding': 'base64',
                    'content': base64.b64encode(raw).decode(), 'size': len(raw)}

    monkeypatch.setattr(p, 'HTTPS', lambda *_a, **_kw: Git())

    def factory(token, actual):
        assert token == 'ZZ-primary-token' and actual == c
        v, model, calls = wired(actual, anomaly)
        vendors.append((v, model, calls))
        return v

    monkeypatch.setattr(p, 'ScopedVendor', factory)
    monkeypatch.setattr(p, 'encrypt', lambda _, data: sealed.append(data) or b'ZZ-cipher')

    def store(_private):
        value = Store()
        stores.append(value)
        return value

    monkeypatch.setattr(p, 'Store', store)
    monkeypatch.setattr(p.time, 'time', lambda: 200)
    monkeypatch.setattr(p.time, 'sleep', lambda _: None)
    return seen, sealed, vendors, stores


def test_runner_happy_path_private_source_primary_transport(tmp_path, monkeypatch):
    c = plan()
    env = environment(c, tmp_path)
    before = copy.deepcopy(env)
    seen, sealed, vendors, stores = prepare(monkeypatch, c)
    assert p.execute(env, github, clock=lambda: 200)
    assert env == before and all(method == 'GET' for method, _ in seen)
    v, model, _calls = vendors[0]
    assert not v.pending and [kind for kind, *_ in model.posts] == ['update', 'parent', 'parent']
    assert stores[0].events == ['before', 'consume', 'ack', 'final'] * 3
    final = json.loads(sealed[-1])
    assert final['phase'] == 'VERIFIED' and final['custody_attestation'] == bundle()['owner_attestation']
    assert final['token_write_scope'] == 'UNPROVED' and not final['refresh']
    assert not final['credential_changes'] and final['config_sha256'] == env['PRIMARY_EDIT_CONFIG_SHA256']
    assert final['credential_admission'] == 'primary_ready_attestation'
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
    e = environment(plan(), tmp_path)
    b = bundle()
    mutate(b)
    e['GENI_OAUTH_REFRESH_BUNDLE'] = json.dumps(b)
    monkeypatch.setattr(p, 'HTTPS', lambda *_a, **_kw: pytest.fail('private constructed'))
    monkeypatch.setattr(p, 'ScopedVendor', lambda *_: pytest.fail('vendor constructed'))
    with pytest.raises(Blocked):
        p.execute(e, github, clock=lambda: 200)
    assert not (tmp_path / 'ZZ-out').exists()


@pytest.mark.parametrize('key,value', [
    ('PRIMARY_EDIT_CONFIRM', 'CREATE_APPROVED_PRIMARY_UNION_CHILDREN'),
    ('PRIMARY_EDIT_DEBUG', 'false'), ('PRIMARY_EDIT_EXECUTOR_SHA', 'c' * 40),
    ('PRIMARY_EDIT_CONFIG_SHA256', 'c' * 64), ('GITHUB_RUN_ATTEMPT', '2'),
    ('GITHUB_ACTOR', 'ZZother'), ('GITHUB_TRIGGERING_ACTOR', 'ZZother'),
    ('GITHUB_REF', 'refs/heads/ZZ-other'), ('GENI_ACCESS_TOKEN', ''),
])
def test_envelope_and_no_secondary_fallback(tmp_path, monkeypatch, key, value):
    e = environment(plan(), tmp_path)
    e[key] = value
    monkeypatch.setattr(p, 'HTTPS', lambda *_a, **_kw: pytest.fail('private constructed'))
    with pytest.raises(Blocked):
        p.execute(e, github, clock=lambda: 200)


@pytest.mark.parametrize('route,mutate', [
    ('actions/runs/991001', lambda x: x.update(path='wrong.yml')),
    ('actions/runs/991001', lambda x: x.update(head_sha='c' * 40)),
    ('actions/runs/991001', lambda x: x.update(run_attempt=2)),
    ('environments/primary-union-child-create', lambda x: x.update(can_admins_bypass=True)),
    ('environments/primary-union-child-create',
     lambda x: x.update(deployment_branch_policy=None)),
    ('environments/primary-union-child-create',
     lambda x: x['protection_rules'][1].update(prevent_self_review=False)),
    ('environments/primary-union-child-create',
     lambda x: x['protection_rules'][1]['reviewers'].append({'reviewer': {'login': 'ZZother'}})),
    ('environments/primary-union-child-create/deployment-branch-policies',
     lambda x: x.update(total_count=2)),
])
def test_live_guard_mismatch(tmp_path, route, mutate):
    def get(path):
        x = github(path)
        if path == route:
            mutate(x)
        return x
    with pytest.raises(Blocked):
        p.envelope(environment(plan(), tmp_path), get)


def test_wrong_live_owner_no_post(tmp_path, monkeypatch):
    c = plan()
    e = environment(c, tmp_path)
    _, _, vendors, stores = prepare(monkeypatch, c)
    original = p.ScopedVendor

    def factory(*args):
        v = original(*args)
        request = v.request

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
    c = plan()
    c['expires_at'] = seconds
    e = environment(c, tmp_path)
    monkeypatch.setattr(p, 'HTTPS', lambda *_a, **_kw: pytest.fail('private constructed'))
    with pytest.raises(Blocked):
        p.execute(e, github, clock=lambda: 200)


def test_source_hash_mismatch_never_vendor(tmp_path, monkeypatch):
    c = plan()
    e = environment(c, tmp_path)
    _, _, vendors, _ = prepare(monkeypatch, c)
    cfg = config_of(c)
    cfg['plan_sha256'] = 'f' * 64
    e['PRIMARY_EDIT_CONFIG_JSON'] = p.canonical(cfg).decode()
    e['PRIMARY_EDIT_CONFIG_SHA256'] = p.sha(p.canonical(cfg))
    assert not p.execute(e, github, clock=lambda: 200) and not vendors


def test_runner_anomaly_stops_never_third_send(tmp_path, monkeypatch):
    c = plan()
    e = environment(c, tmp_path)
    _, sealed, vendors, stores = prepare(monkeypatch, c, anomaly='wrong_union')
    assert not p.execute(e, github, clock=lambda: 200)
    assert len(vendors[0][1].posts) == 2 and vendors[0][0].pending
    assert stores[0].events.count('consume') == 2
    assert json.loads(sealed[-1])['retry_allowed'] is False


def test_runner_prior_consume_stops_without_any_send(tmp_path, monkeypatch):
    c = plan()
    e = environment(c, tmp_path)
    _, _, vendors, _ = prepare(monkeypatch, c)

    class Consumed(Store):
        def consume(self, marker):
            raise Blocked()

    monkeypatch.setattr(p, 'Store', lambda _: Consumed())
    assert not p.execute(e, github, clock=lambda: 200)
    assert not vendors[0][1].posts


def test_workflow_only_primary_and_reused_protected_environment():
    text = Path(p.WORKFLOW).read_text()
    for expected in ['environment: primary-union-child-create', 'GENI_OAUTH_REFRESH_BUNDLE',
                     'secrets.GENI_ACCESS_TOKEN', 'secrets.PRIMARY_PROFILE_EDIT_JSON',
                     'group: one-time-parent-pilot', 'inputs.debug == true', p.CONFIRM,
                     'actions: read', 'contents: read', 'persist-credentials: false',
                     'if: always()', 'geni_uploader.runners.primary_profile_edit',
                     'github.run_attempt == 1', 'github.sha == inputs.executor_sha',
                     'cancel-in-progress: false', 'retention-days: 1']:
        assert expected in text
    assert 'GENI_SECONDARY' not in text and 'father-create' not in text


def test_github_wrapper_exact_read_routes(monkeypatch):
    requests = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self, size):
            assert size == 1_000_001
            return b'{"can_admins_bypass":false}'

    class Opener:
        def open(self, request, timeout):
            requests.append((request.full_url, request.get_method(), timeout))
            return Response()

    monkeypatch.setattr(p.urllib.request, 'build_opener', lambda *_: Opener())
    for path in ['actions/runs/991001', 'environments/primary-union-child-create',
                 'environments/primary-union-child-create/deployment-branch-policies']:
        assert p.github_get('ZZgithub', path) == {'can_admins_bypass': False}
    for path in ['actions/secrets', 'environments/father-create',
                 'environments/primary-union-child-create/secrets', 'https://evil.invalid']:
        with pytest.raises(Blocked):
            p.github_get('ZZgithub', path)
    assert all(method == 'GET' and timeout == 30 for _, method, timeout in requests)


def test_exact_wire_payload_shapes():
    c = plan()
    edit = c['entries'][0]
    body = m.vendor_edit_payload(edit['payload'])
    assert body['birth']['date'] == {'year': 1900}
    assert body['death']['date'] == {'day': 7, 'month': 7, 'year': 1942}
    parent = m.vendor_parent_payload(c['entries'][1]['payload'])
    assert set(parent['names']) == {'he', 'en-US'} and parent['is_alive'] is False

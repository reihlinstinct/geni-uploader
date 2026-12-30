import hashlib
import http.client
import urllib.error
from typing import ClassVar

import pytest

from tools.one_target_identity_read import (
    Stop,
    canonical,
    checked,
    collect,
    transport,
)

C = {'schema': 1, 'owner_id': 'profile-990001', 'target_guid': '990003',
         'target_name': 'ZZ Synthetic Person', 'source_sha256': 'f' * 64, 'recipient': 'age1'+'x'*58, 'expires_at': 500}
PROFILE = {'id': 'profile-990002', 'guid': C['target_guid'], 'first_name': 'ZZ', 'middle_name': 'Synthetic', 'last_name': 'Person', 'is_alive': False}


def test_checked():
    raw = canonical(C)
    assert checked(raw, hashlib.sha256(raw).hexdigest(), 100) == C
    for digest, now in (('e'*64,100), (hashlib.sha256(raw).hexdigest(),501)):
        with pytest.raises(Stop):
            checked(raw,digest,now)


@pytest.mark.parametrize('alive', [True, False])
def test_identity_receipt_exact_two_calls(alive):
    calls = []
    replies = iter([{'id': C['owner_id']}, dict(PROFILE, is_alive=alive)])
    def get(path):
        calls.append(path)
        return next(replies)
    assert collect(C, get) == {'served_id': 'profile-990002', 'guid': C['target_guid'],
                               'identity_match': True, 'is_alive': alive, 'documents_read': False,
                               'write_ready': False}
    assert len(calls) == 2 and '/documents' not in ''.join(calls)


@pytest.mark.parametrize('change', [{'guid':'990009'}, {'first_name':'ZZWrong'}, {'id':None},
                                   {'is_alive':None}, {'is_alive':0}, {'is_alive':'false'}])
def test_partial_or_mismatched_evidence_never_yields_receipt(change):
    replies = iter([{'id': C['owner_id']}, dict(PROFILE, **change)])
    with pytest.raises(Stop):
        collect(C, lambda _: next(replies))


@pytest.mark.parametrize(('status','label'),[(401,'access-denied'),(403,'access-denied'),(429,'rate-limited')])
def test_denial_is_not_retried(status,label):
    calls=[]
    class Opener:
        def open(self, request, timeout):
            calls.append(request.get_method())
            raise urllib.error.HTTPError(request.full_url,status,'ZZ',{},None)
    get=transport(C,'ZZsynthetictoken',wall=lambda:100,monotonic=lambda:10,sleep=lambda _:None,opener=Opener())
    with pytest.raises(Stop,match=label):
        collect(C,get)
    assert calls==['GET']
    with pytest.raises(Stop,match='request-gate'):
        get('/api/user/uploaded-documents')
    assert calls==['GET']


def test_native_envelope_and_sealed_minimal_output(monkeypatch, tmp_path):
    import json

    from tools import one_target_identity_read as p

    raw = canonical(C)
    sha = 'a' * 40
    digest = hashlib.sha256(raw).hexdigest()
    env = {
        'GITHUB_REPOSITORY': p.gate.REPO, 'GITHUB_EVENT_NAME': 'workflow_dispatch',
        'GITHUB_REF': 'refs/heads/master', 'GITHUB_ACTOR': 'reihlinstinct',
        'GITHUB_TRIGGERING_ACTOR': 'reihlinstinct', 'GITHUB_RUN_ATTEMPT': '1',
        'ONE_TARGET_READ_CONFIRM': p.CONFIRM, 'GITHUB_RUN_ID': '100',
        'ONE_TARGET_READ_EXECUTOR_SHA': sha, 'GITHUB_SHA': sha,
        'ONE_TARGET_READ_CONFIG_SHA256': digest, 'ONE_TARGET_READ_CONFIG_JSON': raw.decode(),
        'ONE_TARGET_READ_OUTPUT_DIR': str(tmp_path / 'evidence'), 'GENI_ACCESS_TOKEN': 'ZZsynthetic',
    }
    actor = {'login': 'reihlinstinct'}
    run = {'head_sha': sha, 'path': p.WORKFLOW, 'event': 'workflow_dispatch', 'actor': actor,
           'triggering_actor': actor, 'run_attempt': 1, 'head_branch': 'master',
           'display_title': 'one-target-identity-read:' + digest + ':' + sha}
    policy = {'can_admins_bypass': False,
              'deployment_branch_policy': {'protected_branches': False, 'custom_branch_policies': True},
              'protection_rules': [{'type': 'required_reviewers', 'prevent_self_review': True,
                                    'reviewers': [{'reviewer': {'login': 'reihl'}}]}, {'type': 'branch_policy'}]}
    data = {'actions/runs/100': run, 'environments/' + p.ENVIRONMENT: policy,
            'environments/' + p.ENVIRONMENT + '/deployment-branch-policies':
                {'total_count': 1, 'branch_policies': [{'name': 'master', 'type': 'branch'}]}}
    checked_owner = []
    monkeypatch.setattr(p.primary_household_read, 'admission', lambda raw, token, owner: checked_owner.append(owner))
    responses = iter([{'id': C['owner_id']}, PROFILE])
    clear = []

    def seal(recipient, blob):
        assert recipient == C['recipient']
        clear.append(json.loads(blob))
        return b'ZZsynthetic-ciphertext'

    for bad_run in (dict(run, trigger_actor={'login': 'ZZwrong'}, triggering_actor={'login': 'ZZwrong'}),
                    dict(run, display_title='ZZwrong'), dict(run, head_sha='b' * 40)):
        with pytest.raises(Stop, match='native-run'):
            p.execute(env, dict(data, **{'actions/runs/100': bad_run}).__getitem__, clock=lambda: 100, seal=seal)
    assert not clear and not checked_owner and not (tmp_path / 'evidence').exists()

    # A typo alone must not stand in for the canonical native-run field.
    misspelled_run = dict(run)
    misspelled_run['trigger_actor'] = misspelled_run.pop('triggering_actor')
    native_lookups = []

    def read_misspelled_run(path):
        native_lookups.append(path)
        assert path == 'actions/runs/100'
        return misspelled_run

    def unexpected_provider(*args, **kwargs):
        pytest.fail('Malformed native run reached provider transport')

    with pytest.raises((KeyError, Stop)):
        p.execute(env, read_misspelled_run, clock=lambda: 100,
                  factory=unexpected_provider, seal=seal)
    assert native_lookups == ['actions/runs/100']
    assert not clear and not checked_owner and not (tmp_path / 'evidence').exists()
    assert p.execute(env, data.__getitem__, clock=lambda: 100,
                     factory=lambda *args, **kwargs: lambda _: next(responses), seal=seal) == 'complete'
    assert checked_owner == [C['owner_id']]
    assert [r['phase'] for r in clear] == ['preflight-seal', 'READ_COMPLETE']
    assert clear[1]['served_id'] == PROFILE['id'] and clear[1]['write_ready'] is False
    assert clear[1]['is_alive'] is False and clear[1]['documents_read'] is False
    assert 'served_id' not in clear[0] and 'guid' not in clear[0]
    assert all(PROFILE['first_name'] not in json.dumps(r) for r in clear)
    assert sorted(x.name for x in (tmp_path / 'evidence').iterdir()) == ['preflight.age', 'result.age']


@pytest.mark.parametrize('receipt', [
    {'phase': 'READ_COMPLETE', 'status': 'complete', 'identity_match': True,
     'write_ready': False, 'duplicate_clearance': 'clear'},
    {'phase': 'READ_COMPLETE', 'status': 'complete', 'identity_match': True,
     'write_ready': True, 'duplicate_clearance': 'unproved'},
    {'phase': 'READ_COMPLETE', 'status': 'complete', 'identity_match': True, 'write_ready': False},
])
def test_a_receipt_that_claims_more_than_the_reader_writes_is_refused(receipt):
    # #1007 review: the clearance and the write flag are validated, not passed through.
    from tools import one_target_identity_read as p

    with pytest.raises(Stop):
        p.downstream_usable(receipt, profile_state='active')


@pytest.mark.parametrize('state', ['merged', 'pending', 'unknown'])
def test_only_an_active_profile_is_usable_downstream(state):
    # #979: an identity match is not proof that the profile is usable. Only an independently
    # established active state passes, and even then nothing becomes writable.
    from tools import one_target_identity_read as p

    receipt = {'phase': 'READ_COMPLETE', 'status': 'complete', 'identity_match': True,
               'write_ready': False, 'duplicate_clearance': 'unproved'}
    with pytest.raises(Stop, match='profile state unusable'):
        p.downstream_usable(receipt, profile_state=state)
    assert p.downstream_usable(receipt, profile_state='active') == {
        'usable': True, 'profile_state': 'active', 'write_ready': False,
        'duplicate_clearance': 'unproved'}
    with pytest.raises(Stop, match='profile state refused'):
        p.downstream_usable(receipt, profile_state='merged-elsewhere')


@pytest.mark.parametrize('receipt', [
    {'phase': 'STOPPED', 'status': 'transport', 'identity_match': None},
    {'phase': 'READ_COMPLETE', 'status': 'complete', 'identity_match': False},
    {'phase': 'READ_COMPLETE', 'status': 'complete'},
    'not-a-receipt',
])
def test_an_incomplete_or_unmatched_receipt_is_refused_downstream(receipt):
    from tools import one_target_identity_read as p

    with pytest.raises(Stop, match='completed identity receipt required'):
        p.downstream_usable(receipt, profile_state='active')


def test_receipt_schema_document_matches_the_code():
    # #978: the documented status vocabulary and receipt fields must be the ones the reader
    # actually produces, so a new status or field cannot land without the doc following.
    from pathlib import Path

    from tools import one_target_identity_read as p

    doc = (Path(__file__).resolve().parents[1] / 'docs/protected-source-approval.md').read_text()
    # Each assertion reads only its own section: bound every section at the next heading, so a
    # status named elsewhere in the document cannot satisfy a missing one here.
    def section_of(heading):
        body = doc.split(heading, 1)[1]
        return body.split('\n### ', 1)[0]

    section = section_of('### Fixed receipt schema')
    states = section_of('### Merged, pending and unknown profiles')
    for status in p.PUBLIC_STATUSES:
        assert f'`{status}`' in section, status
    for field in ('phase', 'config_sha256', 'run_id', 'executor_sha', 'source_sha256', 'writes',
                  'credential_changes', 'write_ready', 'duplicate_clearance', 'documents_read',
                  'identity_match', 'served_id', 'guid', 'is_alive', 'status'):
        assert f'`{field}`' in section, field
    assert 'not duplicate coverage' in section and 'not a write authorization' in section
    # #979: the downstream rule is its own section, and it must name the whole vocabulary.
    for state in ('active', 'merged', 'pending', 'unknown'):
        assert f'`{state}`' in states, state
    assert 'downstream_usable' in states
    for state in ('merged', 'pending', 'unknown'):
        assert state not in section, 'the receipt schema section should not carry the state rule'


def _status_fixture(monkeypatch, tmp_path, p):
    """Env, native responses, sealed captures and a seal stub for the status tests."""
    import json

    raw = canonical(C)
    sha = 'a' * 40
    digest = hashlib.sha256(raw).hexdigest()
    env = {
        'GITHUB_REPOSITORY': p.gate.REPO, 'GITHUB_EVENT_NAME': 'workflow_dispatch',
        'GITHUB_REF': 'refs/heads/master', 'GITHUB_ACTOR': 'reihlinstinct',
        'GITHUB_TRIGGERING_ACTOR': 'reihlinstinct', 'GITHUB_RUN_ATTEMPT': '1',
        'ONE_TARGET_READ_CONFIRM': p.CONFIRM, 'GITHUB_RUN_ID': '100',
        'ONE_TARGET_READ_EXECUTOR_SHA': sha, 'GITHUB_SHA': sha,
        'ONE_TARGET_READ_CONFIG_SHA256': digest, 'ONE_TARGET_READ_CONFIG_JSON': raw.decode(),
        'ONE_TARGET_READ_OUTPUT_DIR': str(tmp_path / 'evidence'), 'GENI_ACCESS_TOKEN': 'ZZsynthetic',
    }
    actor = {'login': 'reihlinstinct'}
    run = {'head_sha': sha, 'path': p.WORKFLOW, 'event': 'workflow_dispatch', 'actor': actor,
           'triggering_actor': actor, 'run_attempt': 1, 'head_branch': 'master',
           'display_title': 'one-target-identity-read:' + digest + ':' + sha}
    policy = {'can_admins_bypass': False,
              'deployment_branch_policy': {'protected_branches': False, 'custom_branch_policies': True},
              'protection_rules': [{'type': 'required_reviewers', 'prevent_self_review': True,
                                    'reviewers': [{'reviewer': {'login': 'reihl'}}]}, {'type': 'branch_policy'}]}
    data = {'actions/runs/100': run, 'environments/' + p.ENVIRONMENT: policy,
            'environments/' + p.ENVIRONMENT + '/deployment-branch-policies':
                {'total_count': 1, 'branch_policies': [{'name': 'master', 'type': 'branch'}]}}
    monkeypatch.setattr(p.primary_household_read, 'admission', lambda raw, token, owner: None)
    clear = []

    def seal(recipient, blob):
        assert recipient == C['recipient']
        clear.append(json.loads(blob))
        return b'ZZsynthetic-ciphertext'

    return env, data, clear, seal


@pytest.mark.parametrize(('failure', 'expected'), [
    ('protocol-open', 'transport'),
    ('protocol-read', 'transport'),
    ('json', 'transport-or-json'),
])
def test_transport_failure_keeps_a_fixed_value_free_status(monkeypatch, tmp_path, failure, expected):
    # #976: a protocol-layer failure used to land in the generic setup label. It now keeps a
    # fixed transport status, retains no exception text or response content, and never retries.
    import json

    from tools import one_target_identity_read as p

    env, data, clear, seal = _status_fixture(monkeypatch, tmp_path, p)
    secret = 'ZZtruncatedsecret'
    opened = []

    class Response:
        status = 200
        headers: ClassVar[dict] = {}

        def read(self, limit=-1):
            # #976 review: the realistic protocol failure happens after the response opened,
            # inside read(), not before open() returns.
            raise http.client.IncompleteRead(secret.encode())

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    class Garbage(Response):
        def read(self, limit=-1):
            return secret.encode()

    class Opener:
        def open(self, request, timeout):
            opened.append(request.full_url)
            if failure == 'protocol-open':
                raise http.client.IncompleteRead(secret.encode())
            if failure == 'protocol-read':
                return Response()
            return Garbage()

    def factory(c, token, **kwargs):
        return transport(c, token, wall=lambda: 100, monotonic=lambda: 10, sleep=lambda _: None,
                         opener=Opener())

    status = p.execute(env, data.__getitem__, clock=lambda: 100, factory=factory, seal=seal)
    assert status == expected
    assert status != 'complete' and status != 'setup-or-policy'
    assert len(opened) == 1, 'the single GET must not be retried'
    assert [r['phase'] for r in clear] == ['preflight-seal', 'STOPPED']
    assert clear[1]['status'] == expected and clear[1]['write_ready'] is False
    sealed = json.dumps(clear)
    for fragment in (secret, 'Traceback', 'IncompleteRead', 'Location', 'http://', 'https://'):
        assert fragment not in sealed
    assert sorted(x.name for x in (tmp_path / 'evidence').iterdir()) == ['preflight.age', 'result.age']


def test_workflow_entry_and_encrypted_output_are_fixed():
    from pathlib import Path

    import yaml

    from tools import one_target_identity_read as p

    flow = yaml.safe_load((Path(__file__).resolve().parents[1] / p.WORKFLOW).read_text())
    on = flow.get('on', flow.get(True))
    assert set(on) == {'workflow_dispatch'}
    assert set(on['workflow_dispatch']['inputs']) == {'executor_sha', 'config_sha256', 'confirm'}
    job, = flow['jobs'].values()
    assert job['environment'] == p.ENVIRONMENT
    assert flow['permissions'] == {'contents': 'read', 'actions': 'read'}
    reader = next(s for s in job['steps'] if 'ONE_TARGET_READ_CONFIG_JSON' in s.get('env', {}))
    assert reader['env']['ONE_TARGET_READ_CONFIG_JSON'] == '${{ secrets.ONE_TARGET_READ_CONFIG_JSON }}'
    assert not ({'FAMILY_TREE_PAT', 'SOURCE_RECONCILE_JSON', 'SOURCE_PLAN_PACKAGE_JSON'} & reader['env'].keys())
    assert job['steps'][-1]['with']['path'].endswith('/*.age')

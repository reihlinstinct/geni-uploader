"""Offline checks for the owner-only adapter and its proposed workflow."""
import json
from pathlib import Path

import pytest
import yaml

from geni_uploader.runners import custody_preflight as custody
from tools import primary_owner_binding_read as read

OWNER = 'profile-990001'
TOKEN = 'ZZTOKEN-12345678'
ROOT = Path(__file__).resolve().parents[1]


def base_bundle():
    return {'schema': 1, 'client_id': 'ZZCLIENT', 'client_secret': 'ZZSECRET',
            'redirect_uri': 'https://oauth.example.invalid/callback', 'refresh_token': 'ZZREFRESH'}


def attested():
    return dict(base_bundle(), owner_attestation={
        'owner_node': OWNER, 'merge_status': 'unknown', 'observed_at': '2026-11-24T09:00:00Z',
        'policy_version': custody.READY_POLICY, 'credential_storage_only': False, 'upload_ready': True,
    })


@pytest.mark.parametrize('kind', ['missing', 'empty', 'legacy', 'json', 'pending', 'custody',
                                  'secondary', 'bad_owner_shape', 'no_attestation', 'invalid_token'])
def test_no_network_on_nonattested_or_ineligible_input(kind):
    bundle = attested()
    token = TOKEN
    if kind == 'legacy':
        bundle = base_bundle()
    elif kind == 'pending':
        bundle['pending_access_token'] = TOKEN
    elif kind in ('custody', 'secondary'):
        bundle['owner_attestation'].update(
            policy_version=f'pinned-{kind if kind == "secondary" else "primary"}-custody-v1',
            credential_storage_only=True, upload_ready=False)
    elif kind == 'bad_owner_shape':
        bundle['owner_attestation']['owner_node'] = 'unexpected'
    elif kind == 'no_attestation':
        bundle['owner_attestation'] = None
    elif kind == 'invalid_token':
        token = 'short'
    raw = {'missing': None, 'empty': '', 'json': '{'}.get(kind, json.dumps(bundle))
    calls = []
    assert read.check(raw, token, owner_lookup=lambda token: calls.append(token)) == read.BLOCKED_BEFORE_GET
    assert calls == []


@pytest.mark.parametrize(('status', 'body', 'expected'), [
    (200, json.dumps({'id': OWNER}).encode(), read.BOUND),
    (200, b'{"id":"profile-990002"}', read.BLOCKED_AFTER_GET),
    (200, b'{"results":[{"id":"profile-990001"}]}', read.BLOCKED_AFTER_GET),
    (200, b'{"id":990001}', read.BLOCKED_AFTER_GET),
    (200, b'{' * (custody.MAX_BODY + 1), read.BLOCKED_AFTER_GET),
    (302, b'', read.BLOCKED_AFTER_GET),
    (401, b'', read.BLOCKED_AFTER_GET),
    (403, b'', read.BLOCKED_AFTER_GET),
    (429, b'', read.BLOCKED_AFTER_GET),
    (503, b'', read.BLOCKED_AFTER_GET),
    (None, b'', read.BLOCKED_AFTER_GET),
])
def test_exact_single_write_gate_get(monkeypatch, status, body, expected):
    calls = []

    class Response:
        def read(self, cap):
            assert cap == custody.MAX_BODY + 1
            return body[:cap]

    class Connection:
        def __init__(self, host, timeout):
            assert host == 'www.geni.com' and timeout == 10

        def request(self, method, path, headers):
            calls.append((method, path, headers))
            if status is None:
                raise OSError('synthetic transport failure')

        def getresponse(self):
            response = Response()
            response.status = status
            return response

        def close(self):
            pass

    monkeypatch.setattr(custody.http.client, 'HTTPSConnection', Connection)
    assert read.check(json.dumps(attested()), TOKEN) == expected
    assert calls == [('GET', '/api/profile?fields=id', {
        'Authorization': 'Bearer ' + TOKEN, 'Accept': 'application/json',
    })]


def test_unexpected_shared_gate_cannot_retry_or_print_inputs(monkeypatch, capsys):
    calls = []

    def unexpected(raw, access_token, owner_lookup):
        owner_lookup(access_token)
        with pytest.raises(ValueError):
            owner_lookup(access_token)
        return read.BOUND_VERDICT

    monkeypatch.setenv('GENI_ACCESS_TOKEN', TOKEN)
    monkeypatch.setenv('GENI_OAUTH_REFRESH_BUNDLE', json.dumps(attested()))
    monkeypatch.setattr(custody, 'verdict', unexpected)
    monkeypatch.setattr(custody, 'live_owner', lambda token: calls.append(token) or OWNER)
    assert read.main() == 1
    assert calls == [TOKEN]
    assert capsys.readouterr().out == read.BLOCKED_AFTER_GET + '\n'


def test_fixed_internal_error(monkeypatch, capsys):
    def unexpected(*args, **kwargs):
        raise RuntimeError(TOKEN + OWNER)

    monkeypatch.setattr(custody, 'verdict', unexpected)
    assert read.main() == 1
    capture = capsys.readouterr()
    assert capture.out == 'PRIMARY_OWNER_NOT_VERIFIED_INTERNAL_ERROR\n'
    assert capture.err == ''


def test_workflow_is_exact_scope():
    path = ROOT / '.github/workflows/primary-owner-binding-read.yml'
    workflow = yaml.safe_load(path.read_text())
    # PyYAML interprets the YAML 1.1 spelling "on" as a Boolean.
    assert set(workflow.get('on', workflow.get(True))) == {'workflow_dispatch'}
    assert workflow['permissions'] == {'contents': 'read'}
    assert workflow['concurrency'] == {'group': 'geni-upload', 'cancel-in-progress': False}
    assert set(workflow['jobs']) == {'verify'}
    job = workflow['jobs']['verify']
    assert job['environment'] == 'primary-readonly-checks'
    assert job['if'] == (
        "${{ github.repository == 'reihlinstinct/geni-uploader' && github.event_name == 'workflow_dispatch' && "
        "github.ref == 'refs/heads/master' && github.sha == inputs.executor_sha && "
        "github.actor == 'reihlinstinct' && github.triggering_actor == 'reihlinstinct' && "
        "github.run_attempt == 1 && inputs.confirm == 'VERIFY_PRIMARY_OWNER_ONLY' }}"
    )
    checkout, check = job['steps']
    assert checkout['uses'] == 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1'
    assert checkout['with'] == {'ref': '${{ github.sha }}', 'persist-credentials': False}
    assert check['env'] == {
        'GENI_ACCESS_TOKEN': '${{ secrets.GENI_ACCESS_TOKEN }}',
        'GENI_OAUTH_REFRESH_BUNDLE': '${{ secrets.GENI_OAUTH_REFRESH_BUNDLE }}',
    }
    assert check['run'] == 'set +x\nPYTHONPATH=src python3 tools/primary_owner_binding_read.py\n'

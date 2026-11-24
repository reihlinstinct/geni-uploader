"""Private-source preflight regression cases, synthetic values only."""
import json
from pathlib import Path

import pytest
import yaml

from tools import private_source_preflight as p


def env():
    return {'PRIVATE_REPO_URL': 'https://github.com/ZZ-owner/ZZ-data.git',
            'PRIVATE_REF': 'ZZ-source', 'PRIVATE_EXPECT_SHA': 'a' * 40,
            'MANIFEST_PATH': 'ZZ/manifest.yaml', 'FAMILY_TREE_PAT': 'ZZ-fake-token'}


def response(endpoint, token):
    assert token == 'ZZ-fake-token'
    if endpoint == 'user':
        return {'login': 'ZZ-owner'}
    if endpoint == 'repos/ZZ-owner/ZZ-data':
        return {'full_name': 'ZZ-owner/ZZ-data', 'private': True}
    if '/git/ref/' in endpoint:
        return {'object': {'sha': 'a' * 40}}
    return {'type': 'file', 'path': 'ZZ/manifest.yaml'}


def test_all_checks_pass():
    assert all(p.diagnose(env(), response).values())


@pytest.mark.parametrize(('key', 'value'), [
    ('PRIVATE_REPO_URL', 'https://evil.invalid/ZZ.git'),
    ('PRIVATE_REPO_URL', 'https://u:ZZ@github.com/ZZ-owner/ZZ-data.git'),
    ('PRIVATE_REF', '../ZZ'), ('PRIVATE_REF', '-ZZ'), ('PRIVATE_REF', 'ZZ\nZZ'),
    ('PRIVATE_REF', 'ZZ?x=ZZ'), ('PRIVATE_REF', 'ZZ//ZZ'),
    ('PRIVATE_EXPECT_SHA', 'bad'), ('MANIFEST_PATH', '../ZZ'),
    ('MANIFEST_PATH', '/ZZ'), ('MANIFEST_PATH', 'ZZ?x=ZZ'),
    ('FAMILY_TREE_PAT', ''), ('FAMILY_TREE_PAT', 'ZZ\nsecret')])
def test_bad_configuration_never_uses_credential(key, value):
    e = env()
    e[key] = value
    calls = []
    result = p.diagnose(e, lambda *args: calls.append(args))
    assert not any(result.values())
    assert not calls


@pytest.mark.parametrize('failure', range(4))
def test_failures_are_value_free_and_stop(failure):
    calls = []

    def get(endpoint, token):
        calls.append(endpoint)
        if len(calls) - 1 == failure:
            raise RuntimeError('ZZ-private-server-response-token')
        return response(endpoint, token)

    result = p.diagnose(env(), get)
    assert not all(result.values())
    assert len(calls) == failure + 1
    assert all(type(v) is bool for v in result.values())
    assert 'ZZ' not in json.dumps(result)


def test_wrong_sha_stops_before_manifest():
    calls = []

    def get(endpoint, token):
        calls.append(endpoint)
        return {'object': {'sha': 'b' * 40}} if '/git/ref/' in endpoint else response(endpoint, token)

    result = p.diagnose(env(), get)
    assert result['ref'] and not result['expected_sha']
    assert len(calls) == 3


def test_redirects_refused():
    assert p.NoRedirect().redirect_request(None, None, 302, '', {}, 'https://evil.invalid') is None


def test_workflow_has_no_inputs_and_no_geni_credentials():
    data = yaml.load((Path(__file__).parents[1] / '.github/workflows/private-source-preflight.yml').read_text(),
                     Loader=yaml.BaseLoader)
    assert data['on'] == {'workflow_dispatch': ''}
    job = data['jobs']['check']
    assert job['if'] == "${{ github.repository == 'reihlinstinct/geni-uploader' && github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/master' && github.actor == 'reihlinstinct' && github.triggering_actor == 'reihlinstinct' && github.run_attempt == 1 }}"
    assert set(job['steps'][1]['env']) == set(env())
    assert job['steps'][1]['run'] == 'python3 tools/private_source_preflight.py'


def test_main_has_fixed_output_even_on_exception(monkeypatch, capsys):
    monkeypatch.setattr(p.os, 'environ', env())
    def fail(*args):
        raise RuntimeError('ZZ-sensitive-error')
    monkeypatch.setattr(p, 'get', fail)
    assert p.main() == 1
    captured = capsys.readouterr()
    assert not captured.err
    assert 'ZZ' not in captured.out
    assert json.loads(captured.out) == {
        'configuration': True, 'credential': False, 'repository': False,
        'ref': False, 'expected_sha': False, 'manifest': False}


def test_ref_slash_encoded_and_manifest_exact():
    e = env()
    e['PRIVATE_REF'] = 'ZZ/branch'
    endpoints = []
    def get(endpoint, token):
        endpoints.append(endpoint)
        if '/contents/' in endpoint:
            return {'type': 'file', 'path': 'ZZ/wrong.yaml'}
        return response(endpoint, token)
    result = p.diagnose(e, get)
    assert 'ZZ%2Fbranch' in endpoints[2]
    assert result['expected_sha'] and not result['manifest']

"""Synthetic category-only current-state inspection; no secret output/network."""
import ast
import json
from pathlib import Path

import pytest

from geni_uploader.runners import connection_state_inspection as p


def env(policy=p.READY, storage=False, ready=True):
    return {'PRIMARY_SOURCE_TOKEN': 'ZZ-token-123', 'PRIMARY_SOURCE_BUNDLE': json.dumps({
        'schema': 1, 'client_id': 'ZZ-client', 'client_secret': 'ZZ-secret',
        'refresh_token': 'ZZ-refresh', 'redirect_uri': 'https://ZZ.invalid',
        'owner_attestation': {'policy_version': policy,
                              'credential_storage_only': storage, 'upload_ready': ready}})}


@pytest.mark.parametrize('policy,expected', [(p.READY, 'policy-known-ready'),
    (p.CUSTODY, 'policy-known-primary-custody'), ('ZZ-secret-policy', 'policy-absent-or-other')])
def test_policy_only_finite_categories(capsys, policy, expected):
    p.inspect(env(policy))
    out = capsys.readouterr().out
    assert expected in out and 'ZZ' not in out
    assert 'no-owner-or-pair-transaction-binding-verified' in out


@pytest.mark.parametrize('raw', ['ZZ-private-json', 'null', '[]', '{}',
    '{"schema":1,"pending_access_token":"ZZ-secret"}'])
def test_partial_malformed_never_claims_ready(capsys, raw):
    e = env(); e['PRIMARY_SOURCE_BUNDLE'] = raw
    p.inspect(e)
    out = capsys.readouterr().out
    assert 'policy-known-ready' not in out and 'ZZ' not in out


def test_current_observation_changes_on_overwrite_without_transaction_claim(capsys):
    p.inspect(env())
    assert 'policy-known-ready' in capsys.readouterr().out
    p.inspect(env(p.CUSTODY, True, False))
    out = capsys.readouterr().out
    assert 'policy-known-primary-custody' in out and 'flags-storage-shaped' in out
    assert 'no-owner-or-pair-transaction-binding-verified' in out


def test_inspector_no_network_files_or_nonliteral_output():
    tree = ast.parse(Path(p.__file__).read_text())
    imports = {n.names[0].name for n in ast.walk(tree) if isinstance(n, ast.Import)}
    assert imports <= {'json', 'os', 're'}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in ('open', 'eval', 'exec', 'compile')
            if node.func.id == 'print':
                assert len(node.args) == 1 and isinstance(node.args[0], ast.Constant)
                assert not node.keywords


def test_inspection_workflow_bounded_no_environment_or_new_secret_scope():
    root = Path(__file__).resolve().parents[1]
    s = (root / '.github/workflows/connection-state-inspection.yml').read_text()
    assert 'environment:' not in s and 'workflow_dispatch:' in s
    assert 'github.ref == \'refs/heads/master\'' in s and "github.run_attempt == 1" in s
    assert 'secrets.GENI_ACCESS_TOKEN' in s and 'secrets.GENI_OAUTH_REFRESH_BUNDLE' in s
    assert 'FAMILY_TREE_PAT' not in s and 'docker' not in s and 'upload --' not in s

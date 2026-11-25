"""Isolated nonwriting envelope and real shared-reader regression."""
import copy
import json

import pytest

from geni_uploader.core.people import Blocked
from geni_uploader.runners import primary_readonly_checks as p
from tests import test_primary_household_read as old


def github(path):
    if path == 'actions/runs/990001':
        return dict(old.github(path), path=p.WORKFLOW)
    if path == 'environments/' + p.ENVIRONMENT:
        return {'can_admins_bypass': False,
                'deployment_branch_policy': {'protected_branches': False, 'custom_branch_policies': True},
                'protection_rules': [{'type': 'branch_policy'}]}
    assert path == 'environments/' + p.ENVIRONMENT + '/deployment-branch-policies'
    return {'total_count': 1, 'branch_policies': [{'name': 'master', 'type': 'branch'}]}


def test_actual_shared_reader_isolated_environment_no_write(tmp_path):
    e = old.environment(tmp_path); before = copy.deepcopy(e); sealed = []; clients = []
    def factory(*args):
        c = old.Client(*args); clients.append(c); return c
    def seal(_, raw):
        sealed.append(raw); return b'ZZ-cipher'
    assert p.execute(e, github, factory=factory, seal=seal, clock=lambda: 200)
    assert e == before and len(clients[0].calls) == 6
    r = json.loads(sealed[-1]); assert not r['profile_mutations'] and not r['refresh']
    assert r['custody_attestation']['credential_storage_only'] is True


@pytest.mark.parametrize('path,change', [
    ('actions/runs/990001', lambda x: x.update(path=old.p.WORKFLOW)),
    ('actions/runs/990001', lambda x: x.update(run_attempt=2)),
    ('environments/' + p.ENVIRONMENT, lambda x: x.update(can_admins_bypass=True)),
    ('environments/' + p.ENVIRONMENT, lambda x: x.update(protection_rules=[])),
    ('environments/' + p.ENVIRONMENT, lambda x: x['protection_rules'].append({'type':'required_reviewers'})),
    ('environments/' + p.ENVIRONMENT + '/deployment-branch-policies', lambda x: x['branch_policies'][0].update(type='tag')),
    ('environments/' + p.ENVIRONMENT + '/deployment-branch-policies', lambda x: x['branch_policies'][0].update(name='other')),
])
def test_bad_envelope_stops_before_vendor(tmp_path, path, change):
    def get(route):
        x = github(route)
        if route == path: change(x)
        return x
    with pytest.raises(Blocked):
        p.execute(old.environment(tmp_path), get, factory=lambda *_: pytest.fail('vendor reached'))


def test_protected_default_still_rejects_new_envelope(tmp_path):
    with pytest.raises((Blocked, AssertionError)):
        old.p.execute(old.environment(tmp_path), github, factory=lambda *_: pytest.fail('vendor reached'))


def test_closed_real_transport_rejects_post_and_other_route():
    c = old.config(); v = old.p.household.Vendor('ZZ-token-123', c)
    with pytest.raises(Blocked): v.admit_vendor('POST', '/api/profile-990001/add-child')
    with pytest.raises(Blocked): v.admit_vendor('GET', '/api/profile-990002?fields=id&only_ids=true')


def test_workflow_isolated_surface():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    text = (root / '.github/workflows/primary-readonly-checks.yml').read_text()
    assert 'environment: primary-readonly-checks' in text
    assert 'secrets.PRIMARY_READONLY_CHECKS_JSON' in text
    assert 'secrets.GENI_ACCESS_TOKEN' in text and 'secrets.GENI_OAUTH_REFRESH_BUNDLE' in text
    assert 'PILOT_PRIVATE_EVIDENCE_WRITER' not in text and 'CREATE_JSON' not in text
    assert 'primary_readonly_checks' in text

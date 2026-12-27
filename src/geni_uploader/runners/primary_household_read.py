"""Separately approved primary GET evidence. Custody alone grants nothing."""
import os
import re
import time
import urllib.request
from pathlib import Path

from geni_uploader.core.people import require
from geni_uploader.runners import custody_preflight as custody
from geni_uploader.runners import household_precreate_read as household
from geni_uploader.runners import protected_source_approval as gate
from geni_uploader.runners.one_time_parent_pilot import FIELDS, HTTPS, canonical, decode, sha

WORKFLOW = '.github/workflows/primary-household-read.yml'
CONFIRM = 'READ_ONLY_PRIMARY_HOUSEHOLD'


def admission(raw, token, owner):
    """Validate final primary custody without upgrading its policy or flags."""
    b = decode(raw.encode())
    require(type(b) is dict and set(b) == custody.FINAL_BUNDLE_KEYS | {'owner_attestation'})
    require(type(b.get('schema')) is int and b['schema'] == 1)
    require(all(custody._non_empty(b.get(k)) for k in custody.FINAL_BUNDLE_KEYS - {'schema'}))
    a = b['owner_attestation']
    require(type(a) is dict and set(a) == custody.ATTESTATION_KEYS)
    require(a['owner_node'] == owner and custody.OWNER_SHAPE.fullmatch(owner))
    require(a['merge_status'] in custody.MERGE_STATUSES and custody._observed_at_valid(a['observed_at']))
    require(type(a['credential_storage_only']) is bool and type(a['upload_ready']) is bool)
    require((a['policy_version'], a['credential_storage_only'], a['upload_ready']) in (
        ('pinned-primary-custody-v1', True, False), (custody.READY_POLICY, False, True)))
    require(type(token) is str and custody.TOKEN_SHAPE.fullmatch(token))
    return a.copy()


def envelope(env, get):
    for k, v in (('GITHUB_REPOSITORY', gate.REPO), ('GITHUB_EVENT_NAME', 'workflow_dispatch'),
                 ('GITHUB_REF', 'refs/heads/master'), ('GITHUB_ACTOR', 'reihlinstinct'),
                 ('GITHUB_TRIGGERING_ACTOR', 'reihlinstinct'), ('GITHUB_RUN_ATTEMPT', '1'),
                 ('PRIMARY_READ_CONFIRM', CONFIRM)):
        require(env.get(k) == v)
    executor = env.get('PRIMARY_READ_EXECUTOR_SHA', '')
    run_id = env.get('GITHUB_RUN_ID', '')
    require(re.fullmatch(r'[a-f0-9]{40}', executor) and executor == env.get('GITHUB_SHA'))
    require(re.fullmatch(r'[1-9][0-9]{0,19}', run_id))
    r = get('actions/runs/' + run_id)
    require(r['head_sha'] == executor and r['run_attempt'] == 1 and r['path'] == WORKFLOW
            and r['head_branch'] == 'master' and r['event'] == 'workflow_dispatch'
            and r['actor']['login'] == r['triggering_actor']['login'] == 'reihlinstinct')
    p = get('environments/secondary-readonly-evidence')
    require(p['can_admins_bypass'] is False
            and p['deployment_branch_policy'] == {'protected_branches': False, 'custom_branch_policies': True}
            and len(p['protection_rules']) == 2
            and {x['type'] for x in p['protection_rules']} == {'required_reviewers', 'branch_policy'})
    reviewer = next(x for x in p['protection_rules'] if x['type'] == 'required_reviewers')
    require(reviewer['prevent_self_review'] is True and len(reviewer['reviewers']) == 1
            and reviewer['reviewers'][0]['reviewer']['login'] == 'reihl')
    branches = get('environments/secondary-readonly-evidence/deployment-branch-policies')
    require(branches['total_count'] == 1 and len(branches['branch_policies']) == 1
            and branches['branch_policies'][0] == dict(branches['branch_policies'][0],
                                                       name='master', type='branch'))


def configuration(raw):
    c = decode(raw)
    if type(c) is dict and c.get('schema') == 3:
        require(set(c) == {'schema', 'owner', 'expect_name', 'recipient', 'expires_at',
                           'target_guid', 'target_name'})
        require(type(c['schema']) is int)
        household.snapshot.config(dict(schema=1, **{k: c[k] for k in
            ('owner', 'expect_name', 'recipient', 'expires_at')},
            limits=household.snapshot.LIMITS.copy()))
        require(type(c['target_guid']) is str and re.fullmatch(r'[1-9][0-9]{0,29}', c['target_guid']))
        require(type(c['target_name']) is str and 2 <= len(c['target_name'].split()) <= 8)
        return c
    return household.config(c)


class GuidVendor(HTTPS):
    """Four reads maximum, no retries or caller-supplied arbitrary paths."""
    def __init__(self, token, c):
        super().__init__('www.geni.com', token, capture_failure=True)
        self.c = c
        self.sequence = ['/api/profile?fields=' + FIELDS + '&only_ids=true',
            '/api/' + c['owner'] + '?fields=' + FIELDS + '&only_ids=true',
            '/api/profile-g' + c['target_guid'] + '?fields=' + FIELDS + '&only_ids=true']

    def admit_vendor(self, method, route):
        require(method == 'GET' and self.calls < len(self.sequence) and self.calls < 4
                and route == self.sequence[self.calls] and time.time() < self.c['expires_at'])
        self.calls += 1
        if self.last is not None:
            time.sleep(max(0, 15 - (time.monotonic() - self.last)))
        require(time.time() < self.c['expires_at'])
        self.last = time.monotonic()

    def admit_family(self, target):
        require(self.calls == 3 and len(self.sequence) == 3)
        require(household.snapshot.node(target, 'profile') == target)
        self.sequence.append('/api/' + target + '/immediate-family?only_ids=true')


def observe_guid(c, client, save, clock):
    report = {'phase': 'STOPPED', 'read_only': True, 'responses': [], 'requests': [],
                  'full_children_visibility': 'UNPROVED', 'profile_mutations': False, 'retry_allowed': False}
    def read(route):
        require(clock() < c['expires_at'])
        report['requests'].append({'method': 'GET', 'route': route})
        value = client.request('GET', route)
        report['responses'].append({'value': value})
        save(report)
        return household.snapshot.body(value)
    try:
        for route in client.sequence[:2]:
            household.snapshot.identity(read(route), c)
        target = read(client.sequence[2])
        target_id = household.snapshot.node(target.get('id'), 'profile')
        require(str(target.get('guid')) == c['target_guid'])
        identity_config = dict(c, owner=target_id, expect_name=c['target_name'])
        household.snapshot.identity(target, identity_config)
        client.admit_family(target_id)
        family = read(client.sequence[3])
        require(type(family.get('focus')) is dict and family['focus'].get('id') == target_id
                and type(family.get('nodes')) is dict and target_id in family['nodes']
                and 1 <= len(family['nodes']) <= 500)
        for key, item in family['nodes'].items():
            require(household.snapshot.node(key) == key and type(item) is dict)
            require(type(item.get('edges')) is dict and len(item['edges']) <= 500)
            for edge, relation in item['edges'].items():
                household.snapshot.node(edge)
                require(type(relation) is dict and relation.get('rel') in ('partner', 'child'))
        require(clock() < c['expires_at'])
        report.update(phase='HOUSEHOLD_BASELINE_COLLECTED', resolved_target=target_id,
                      coverage='one_visible_immediate_family_not_complete_tree')
    except Exception:  # noqa: BLE001 - encrypted fixed outcome, no raw exception
        report.update(phase='STOPPED', failure='transport_schema_storage_or_expiry')
    save(report)
    return report


def execute(env, get, *, clock=time.time, factory=None, seal=household.encrypt, envelope_check=None):
    (envelope_check or envelope)(env, get)
    raw = env.get('PRIMARY_READ_CONFIG_JSON', '').encode()
    require(env.get('PRIMARY_READ_CONFIG_SHA256') == sha(raw))
    c = configuration(raw)
    require(clock() < c['expires_at'] <= clock() + 3600)
    token = env.get('GENI_ACCESS_TOKEN', '')
    attestation = admission(env.get('GENI_OAUTH_REFRESH_BUNDLE', ''), token, c['owner'])
    out = Path(env['PRIMARY_READ_OUTPUT_DIR'])
    require(out.is_absolute() and not out.exists())
    preflight = seal(c['recipient'], b'primary household read encryption preflight')
    out.mkdir(mode=0o700)
    count = 0

    def save(value):
        nonlocal count
        report = dict(value, executor_sha=env['GITHUB_SHA'], run_id=env['GITHUB_RUN_ID'],
                      config_sha256=sha(raw), recorded_at=int(clock()),
                      custody_attestation=attestation, token_read_scope='UNPROVED',
                      refresh=False, credential_changes=False)
        cipher = seal(c['recipient'], canonical(report))
        with os.fdopen(os.open(out / ('evidence-' + str(count).zfill(3) + '.age'),
                               os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
            f.write(cipher)
            f.flush()
            os.fsync(f.fileno())
        count += 1

    require(type(preflight) is bytes and len(preflight) > 0)
    # The inherited closed transport validates two owner responses before any
    # target, admits only its exact GET sequence, and has no refresh capability.
    resolver = c['schema'] == 3
    client = (factory or (GuidVendor if resolver else household.Vendor))(token, c)
    observe = observe_guid if resolver else household.observe
    return observe(c, client, save, clock)['phase'] == 'HOUSEHOLD_BASELINE_COLLECTED'


def github_get(token, path):
    require(re.fullmatch(r'actions/runs/[1-9][0-9]{0,19}', path)
            or path in ('environments/secondary-readonly-evidence',
                        'environments/secondary-readonly-evidence/deployment-branch-policies'))
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *_args):
            raise gate.Blocked()
    request = urllib.request.Request('https://api.github.com/repos/' + gate.REPO + '/' + path,
        headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json'})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as response:
        return decode(response.read(1_000_001))


def main():
    try:
        env = os.environ
        ok = execute(env, lambda path: github_get(env['GITHUB_TOKEN'], path))
    except Exception:  # noqa: BLE001 - fixed output only
        ok = False
    print('primary household read complete; inspect encrypted evidence and visibility limits' if ok else
          'primary household read stopped; outcome unknown; no retry or credential changes')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())

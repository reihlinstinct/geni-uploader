"""Separately approved primary GET evidence. Custody alone grants nothing."""
import os
import re
import time
from pathlib import Path

from geni_uploader.core.people import require
from geni_uploader.runners import custody_preflight as custody
from geni_uploader.runners import household_precreate_read as household
from geni_uploader.runners import protected_source_approval as gate
from geni_uploader.runners.one_time_parent_pilot import canonical, decode, sha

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
    p = get('environments/father-create')
    require(p['can_admins_bypass'] is False and len(p['protection_rules']) == 2
            and {x['type'] for x in p['protection_rules']} == {'required_reviewers', 'branch_policy'})
    reviewer = next(x for x in p['protection_rules'] if x['type'] == 'required_reviewers')
    require(reviewer['prevent_self_review'] is True and len(reviewer['reviewers']) == 1
            and reviewer['reviewers'][0]['reviewer']['login'] == 'reihl')
    branches = get('environments/father-create/deployment-branch-policies')
    require(branches['total_count'] == 1 and len(branches['branch_policies']) == 1
            and branches['branch_policies'][0] == dict(branches['branch_policies'][0],
                                                       name='master', type='branch'))


def execute(env, get, *, clock=time.time, factory=household.Vendor, seal=household.encrypt):
    envelope(env, get)
    raw = env.get('PRIMARY_READ_CONFIG_JSON', '').encode()
    require(env.get('PRIMARY_READ_CONFIG_SHA256') == sha(raw))
    c = household.config(decode(raw))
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
    return household.observe(c, factory(token, c), save, clock)['phase'] == 'HOUSEHOLD_BASELINE_COLLECTED'


def main():
    try:
        env = os.environ
        ok = execute(env, lambda path: gate.github_get(env['GITHUB_TOKEN'], path))
    except Exception:  # noqa: BLE001 - fixed output only
        ok = False
    print('primary household read complete; inspect encrypted evidence and visibility limits' if ok else
          'primary household read stopped; outcome unknown; no retry or credential changes')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())

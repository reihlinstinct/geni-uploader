"""Separate primary-only relative parent addition consumer. No dispatch or custody promotion."""
import copy
import os
import re
import time
from pathlib import Path

from geni_uploader.core.people import require
from geni_uploader.runners import protected_relative_parent_addition as base
from geni_uploader.runners import protected_source_approval as gate
from geni_uploader.runners.primary_household_create import admission, github_get

WORKFLOW = '.github/workflows/primary-relative-parent-addition.yml'
CONFIRM = 'CREATE_APPROVED_PRIMARY_RELATIVE_PARENT'
PERMISSION_KIND = 'existing-primary-exact-relative-parent-v1'


def config(value):
    """Separate optional permission, never rewrite historical credential custody."""
    require(type(value) is dict)
    core_config = {k: v for k, v in value.items() if k != 'existing_primary_permission'}
    base.config(core_config)
    if 'existing_primary_permission' in value:
        grant = value['existing_primary_permission']
        require(type(grant) is dict and set(grant) == {
            'schema', 'kind', 'owner', 'plan_sha256', 'executor_sha',
            'expires_at', 'source_message_id'})
        require(type(grant['schema']) is int and grant['schema'] == 1)
        require(grant['kind'] == PERMISSION_KIND
                and grant['owner'] == value['owner']
                and grant['plan_sha256'] == value['plan_sha256']
                and type(grant['expires_at']) is int
                and grant['expires_at'] == value['expires_at'])
        require(type(grant['executor_sha']) is str
                and re.fullmatch(r'[a-f0-9]{40}', grant['executor_sha']))
        require(type(grant['source_message_id']) is str
                and re.fullmatch(r'phonemsg-[0-9A-HJKMNP-TV-Z]{26}', grant['source_message_id']))
    return value


def envelope(env, get):
    for k, v in (('GITHUB_REPOSITORY', gate.REPO), ('GITHUB_EVENT_NAME', 'workflow_dispatch'),
                 ('GITHUB_REF', 'refs/heads/master'), ('GITHUB_ACTOR', 'reihlinstinct'),
                 ('GITHUB_TRIGGERING_ACTOR', 'reihlinstinct'), ('GITHUB_RUN_ATTEMPT', '1'),
                 ('PRIMARY_RELATIVE_PARENT_CONFIRM', CONFIRM)):
        require(env.get(k) == v)
    executor = env.get('PRIMARY_RELATIVE_PARENT_EXECUTOR_SHA', '')
    run_id = env.get('GITHUB_RUN_ID', '')
    require(re.fullmatch(r'[a-f0-9]{40}', executor) and executor == env.get('GITHUB_SHA'))
    require(re.fullmatch(r'[1-9][0-9]{0,19}', run_id))
    r = get('actions/runs/' + run_id)
    require(r['head_sha'] == executor and r['run_attempt'] == 1 and r['path'] == WORKFLOW
            and r['head_branch'] == 'master' and r['event'] == 'workflow_dispatch'
            and r['actor']['login'] == r['triggering_actor']['login'] == 'reihlinstinct')
    p = get('environments/primary-household-create')
    require(p['can_admins_bypass'] is False
            and p['deployment_branch_policy'] == {'protected_branches': False,
                                                  'custom_branch_policies': True}
            and len(p['protection_rules']) == 2
            and {x['type'] for x in p['protection_rules']} == {'required_reviewers', 'branch_policy'})
    reviewer = next(x for x in p['protection_rules'] if x['type'] == 'required_reviewers')
    require(reviewer['prevent_self_review'] is True and len(reviewer['reviewers']) == 1
            and reviewer['reviewers'][0]['reviewer']['login'] == 'reihl')
    branches = get('environments/primary-household-create/deployment-branch-policies')
    require(branches['total_count'] == 1 and len(branches['branch_policies']) == 1
            and branches['branch_policies'][0] == dict(branches['branch_policies'][0],
                                                       name='master', type='branch'))


def execute(env, get, *, clock=time.time):
    envelope(env, get)
    debug = env.get('PRIMARY_RELATIVE_PARENT_DEBUG')
    require(debug in ('1', 'true'))
    raw = env.get('PRIMARY_RELATIVE_PARENT_CONFIG_JSON', '').encode()
    c = config(base.decode(raw))
    require(env.get('PRIMARY_RELATIVE_PARENT_CONFIG_SHA256') == base.sha(raw))
    require(clock() < c['expires_at'] <= clock() + 3600)
    attestation = admission(env.get('GENI_OAUTH_REFRESH_BUNDLE', ''),
                            env.get('GENI_ACCESS_TOKEN', ''), c['owner'],
                            c.get('existing_primary_permission'),
                            confirmation=env.get('PRIMARY_RELATIVE_PARENT_EXISTING_CONFIRM', ''),
                            executor=env['GITHUB_SHA'])
    base.encrypt(c['recipient'], b'relative parent encryption preflight')
    out = Path(env['PRIMARY_RELATIVE_PARENT_OUTPUT_DIR'])
    require(out.is_absolute() and not out.exists())
    out.mkdir(mode=0o700)
    snapshots = 0

    def save(report):
        nonlocal snapshots
        report = dict(copy.deepcopy(report), mode='primary_relative_parent', production_enabled=True,
                      executor_sha=env['GITHUB_SHA'],
                      run_id=env['GITHUB_RUN_ID'], recorded_at=int(clock()),
                      config_sha256=base.sha(raw), custody_attestation=attestation,
                      token_write_scope='UNPROVED', refresh=False, credential_changes=False,
                      existing_primary_permission=copy.deepcopy(c.get('existing_primary_permission')),
                      credential_admission=('exact_existing_primary_permission'
                          if 'existing_primary_permission' in c else 'primary_ready_attestation'))
        cipher = base.encrypt(c['recipient'], base.canonical(report))
        fd = os.open(out / ('evidence-' + str(snapshots) + '.age'),
                     os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        snapshots += 1
        with os.fdopen(fd, 'wb') as f:
            f.write(cipher)
            f.flush()
            os.fsync(f.fileno())
        return cipher

    stage = 'github_credential'
    try:
        github = base.HTTPS('api.github.com', env.get('PRIMARY_RELATIVE_PARENT_TREE_PAT', ''),
                            github=True, capture_failure=True)
        stage = 'private_source'
        private = base.PrivateGit(github, c['data_repo'], c['data_sha'], c['owner'])
        approved = private.load(c['data_path'])
        stage = 'plan_hash'
        require(base.sha(base.canonical(approved)) == c['plan_sha256'])
        stage = 'plan_schema'
        approved = base.core.plan(approved)
        stage = 'plan_config_consistency'
        require(all(approved[key] == c[key] for key in
                    ('owner', 'anchor', 'expect_name', 'allow_unknown_merge', 'expires_at')))
        stage = 'vendor_credential'
        vendor = base.ScopedVendor(env.get('GENI_ACCESS_TOKEN', ''), approved)
        stage = 'execute_or_storage'
        report = base.core.execute(approved, base.IO(vendor, debug=debug in ('1', 'true')),
                                   base.Store(private), save, clock)
        return report['phase'] == 'VERIFIED'
    except Exception as exc:  # noqa: BLE001 - terminal boundary, no external text
        save({'phase': 'STOPPED', 'retry_allowed': False, 'stage': 'setup_or_storage',
              'failure': base.setup_failure(stage, exc)})
        return False


def main():
    try:
        env = os.environ
        ok = execute(env, lambda path: github_get(env['GITHUB_TOKEN'], path))
    except Exception:  # noqa: BLE001 - fixed output only
        ok = False
    print('primary relative parent addition verified; inspect encrypted evidence; no retry' if ok else
          'primary relative parent addition stopped; inspect encrypted evidence; '
          'no retry or credential changes')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())

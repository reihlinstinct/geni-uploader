"""Separate primary-only household create consumer. No dispatch or custody promotion."""
import copy
import os
import re
import time
import urllib.request
from pathlib import Path

from geni_uploader.core import primary_partner_birth_model as core
from geni_uploader.core.people import require
from geni_uploader.runners import custody_preflight as custody
from geni_uploader.runners import primary_household_read as reader
from geni_uploader.runners import protected_source_approval as gate
from geni_uploader.runners.geni_protected_household_create import (
    FIELDS,
    HTTPS,
    IO,
    PrivateGit,
    Store,
    canonical,
    decode,
    encrypt,
    setup_failure,
    sha,
)
from geni_uploader.runners.geni_protected_household_create import (
    ScopedVendor as BaseScopedVendor,
)
from geni_uploader.runners.geni_protected_household_create import (
    config as base_config,
)


def ScopedVendor(token, value):
    fields = FIELDS + (',birth' if any('birth' in e['payload'] for e in value['entries']) else '')
    fields += ',death' if any('death' in e['payload'] for e in value['entries']) else ''
    return BaseScopedVendor(token, value, model=core, fields=fields)


WORKFLOW = '.github/workflows/primary-household-create.yml'
CONFIRM = 'CREATE_APPROVED_PRIMARY_HOUSEHOLD'


EXISTING_CONFIRM = 'USE_EXISTING_PRIMARY_FOR_EXACT_PACKAGE'


def config(value):
    """Separate optional permission, never rewrite historical credential custody."""
    require(type(value) is dict)
    core_config = {k: v for k, v in value.items() if k != 'existing_primary_permission'}
    base_config(core_config)
    if 'existing_primary_permission' in value:
        grant = value['existing_primary_permission']
        require(type(grant) is dict and set(grant) == {
            'schema', 'kind', 'owner', 'plan_sha256', 'executor_sha',
            'expires_at', 'source_message_id'})
        require(type(grant['schema']) is int and grant['schema'] == 1)
        require(grant['kind'] == 'existing-primary-exact-household-v1')
        require(grant['owner'] == value['owner']
                and grant['plan_sha256'] == value['plan_sha256']
                and type(grant['expires_at']) is int
                and grant['expires_at'] == value['expires_at'])
        require(type(grant['executor_sha']) is str
                and re.fullmatch(r'[a-f0-9]{40}', grant['executor_sha']))
        require(type(grant['source_message_id']) is str
                and re.fullmatch(r'phonemsg-[0-9A-HJKMNP-TV-Z]{26}', grant['source_message_id']))
    return value


def admission(raw, token, owner, permission=None, *, confirmation='', executor=''):
    attestation = reader.admission(raw, token, owner)
    if permission is None:
        require(confirmation == '')
        require(attestation['policy_version'] == custody.READY_POLICY
                and attestation['credential_storage_only'] is False
                and attestation['upload_ready'] is True)
    else:
        require(confirmation == EXISTING_CONFIRM and permission['executor_sha'] == executor)
        # This branch admits an existing finalized primary only for this exact
        # independently approved package. It makes no global readiness claim.
        require(attestation['policy_version'] in ('pinned-primary-custody-v1', custody.READY_POLICY))
    return attestation


def envelope(env, get):
    for k, v in (('GITHUB_REPOSITORY', gate.REPO), ('GITHUB_EVENT_NAME', 'workflow_dispatch'),
                 ('GITHUB_REF', 'refs/heads/master'), ('GITHUB_ACTOR', 'reihlinstinct'),
                 ('GITHUB_TRIGGERING_ACTOR', 'reihlinstinct'), ('GITHUB_RUN_ATTEMPT', '1'),
                 ('PRIMARY_CREATE_CONFIRM', CONFIRM)):
        require(env.get(k) == v)
    executor = env.get('PRIMARY_CREATE_EXECUTOR_SHA', '')
    run_id = env.get('GITHUB_RUN_ID', '')
    require(re.fullmatch(r'[a-f0-9]{40}', executor) and executor == env.get('GITHUB_SHA'))
    require(re.fullmatch(r'[1-9][0-9]{0,19}', run_id))
    r = get('actions/runs/' + run_id)
    require(r['head_sha'] == executor and r['run_attempt'] == 1 and r['path'] == WORKFLOW
            and r['head_branch'] == 'master' and r['event'] == 'workflow_dispatch'
            and r['actor']['login'] == r['triggering_actor']['login'] == 'reihlinstinct')
    p = get('environments/primary-household-create')
    require(p['can_admins_bypass'] is False
            and p['deployment_branch_policy'] == {'protected_branches': False, 'custom_branch_policies': True}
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
    debug = env.get('PRIMARY_CREATE_DEBUG')
    require(debug in ('1', 'true'))
    raw = env.get('PRIMARY_CREATE_CONFIG_JSON', '').encode()
    c = config(decode(raw))
    require(env.get('PRIMARY_CREATE_CONFIG_SHA256') == sha(raw))
    require(clock() < c['expires_at'] <= clock() + 3600)
    attestation = admission(env.get('GENI_OAUTH_REFRESH_BUNDLE', ''),
                            env.get('GENI_ACCESS_TOKEN', ''), c['owner'], c.get('existing_primary_permission'),
                            confirmation=env.get('PRIMARY_CREATE_EXISTING_CONFIRM', ''),
                            executor=env['GITHUB_SHA'])
    encrypt(c['recipient'], b'household create encryption preflight')
    out = Path(env['PRIMARY_CREATE_OUTPUT_DIR'])
    require(out.is_absolute() and not out.exists())
    out.mkdir(mode=0o700)
    snapshots = 0

    def save(report):
        nonlocal snapshots
        report = dict(copy.deepcopy(report), mode='geni_protected_household', production_enabled=True,
                      executor_sha=env['GITHUB_SHA'],
                      run_id=env['GITHUB_RUN_ID'], recorded_at=int(clock()),
                      config_sha256=sha(raw), custody_attestation=attestation,
                      token_write_scope='UNPROVED', refresh=False, credential_changes=False,
                      existing_primary_permission=copy.deepcopy(c.get('existing_primary_permission')),
                      credential_admission=('exact_existing_primary_permission'
                          if 'existing_primary_permission' in c else 'primary_ready_attestation'))
        cipher = encrypt(c['recipient'], canonical(report))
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
        github = HTTPS('api.github.com', env.get('PRIMARY_CREATE_TREE_PAT', ''), github=True,
                       capture_failure=True)
        stage = 'private_source'
        private = PrivateGit(github, c['data_repo'], c['data_sha'], c['owner'])
        approved = private.load(c['data_path'])
        stage = 'plan_hash'
        require(sha(canonical(approved)) == c['plan_sha256'])
        stage = 'plan_schema'
        approved = core.plan(approved)
        stage = 'plan_config_consistency'
        require(all(approved[key] == c[key] for key in
                    ('owner', 'anchor', 'target_union', 'expect_name', 'allow_unknown_merge', 'expires_at')))
        stage = 'vendor_credential'
        vendor = ScopedVendor(env.get('GENI_ACCESS_TOKEN', ''), approved)
        stage = 'execute_or_storage'
        report = core.execute(approved, IO(vendor, debug=debug in ('1', 'true'), evidence=save), Store(private), save, clock)
        return report['phase'] == 'VERIFIED'
    except Exception as exc:  # noqa: BLE001 - terminal boundary, no external text
        save({'phase': 'STOPPED', 'retry_allowed': False, 'stage': 'setup_or_storage',
              'failure': setup_failure(stage, exc)})
        return False



def github_get(token, path):
    require(re.fullmatch(r'actions/runs/[1-9][0-9]{0,19}', path)
            or path in ('environments/primary-household-create',
                        'environments/primary-household-create/deployment-branch-policies'))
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
    print('primary household creates verified; inspect encrypted evidence; no retry' if ok else
          'primary household creates stopped; inspect encrypted evidence; no retry or credential changes')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())

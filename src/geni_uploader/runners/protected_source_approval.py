"""Protected source container envelope. No Geni client and no dispatch capability."""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from geni_uploader.presentation import plan_report
from geni_uploader.runners import custody_preflight as custody
from geni_uploader.runners import source_plan_ssh

IMAGE = 'ghcr.io/reihlinstinct/geni-uploader@sha256:4f01df330a07165c44c205fba0d27b1de4ad0a1c72d337cb44cc02da3c9a6f68'
REPO = 'reihlinstinct/geni-uploader'
WORKFLOW = '.github/workflows/protected-source-approval.yml'

# This reviewed wrapper is fixed runner code, not part of the source package.
# It leaves the pinned client's routing, adaptive longer waits and immediate
# 429 stop intact. It exists only in the prepared read-only SSH PLAN argv.
SSH_PLAN_PACER = """\
import re
import runpy
import sys

if (len(sys.argv) != 6 or sys.argv[1:5] != [
        '--token-file', '/run/geni-token', 'plan', '--manifest']
        or not re.fullmatch(r'/run/source-package/[A-Za-z0-9_][A-Za-z0-9_.-]*[.]ya?ml', sys.argv[5])):
    raise SystemExit('fixed read-only PLAN arguments required')
client_path = '/opt/geni_upload.py'
client = runpy.run_path(client_path, run_name='geni_paced_plan')['main']
state = client.__globals__
original_pace = state['_pace']
rate = state['_RATE']


def paced():
    rate['min_interval'] = max(35.0, rate['min_interval'])
    original_pace()


state['_pace'] = paced
sys.argv[0] = client_path
raise SystemExit(client())
"""
PLAN_OWNER_SETTLE_SECONDS = 60


class Blocked(Exception):
    """Fixed boundary failure, never include external values in public output."""


def require(value):
    if not value:
        raise Blocked()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


def configuration(raw, digest):
    c = json.loads(raw)
    require(type(c) is dict and set(c) == {'schema', 'private_repo_url', 'private_ref',
            'private_expect_sha', 'manifest_path', 'recipient'})
    require(type(c['schema']) is int and c['schema'] == 1)
    require(hashlib.sha256(canonical(c)).hexdigest() == digest)
    for key in set(c) - {'schema'}:
        require(type(c[key]) is str)
    require(re.fullmatch(r'https://github\.com/[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+\.git', c['private_repo_url']))
    require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_./-]{0,160}', c['private_ref'])
            and '..' not in c['private_ref'] and not c['private_ref'].endswith('/'))
    require(re.fullmatch(r'[a-f0-9]{40}', c['private_expect_sha']))
    require(re.fullmatch(r'(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_.-]+\.ya?ml', c['manifest_path'])
            and '..' not in c['manifest_path'])
    require(re.fullmatch(r'age1[0-9a-z]{58}', c['recipient']))
    return c


def title(mode, digest, executor, prior_id=''):
    return 'protected-sources:' + mode + ':' + digest + ':' + executor + ':' + prior_id


def validate(env, get, clock):
    for key, value in (('GITHUB_REPOSITORY', REPO), ('GITHUB_EVENT_NAME', 'workflow_dispatch'),
                       ('GITHUB_REF', 'refs/heads/master'), ('GITHUB_ACTOR', 'reihlinstinct'),
                       ('GITHUB_TRIGGERING_ACTOR', 'reihlinstinct'), ('GITHUB_RUN_ATTEMPT', '1')):
        require(env.get(key) == value)
    executor = env.get('SOURCE_EXECUTOR_SHA', '')
    digest = env.get('SOURCE_CONFIG_SHA256', '')
    require(re.fullmatch(r'[a-f0-9]{40}', executor) and executor == env.get('GITHUB_SHA'))
    require(re.fullmatch(r'[a-f0-9]{64}', digest))
    mode = env.get('SOURCE_MODE')
    require(mode in ('plan', 'run'))
    require(env.get('SOURCE_CONFIRM') == ('PLAN_SOURCES' if mode == 'plan' else 'UPLOAD_SOURCES'))
    c = configuration(env.get('SOURCE_PACKAGE_JSON', ''), digest)
    run_id = env.get('GITHUB_RUN_ID', '')
    require(re.fullmatch(r'[1-9][0-9]{0,19}', run_id))
    print('source-gate: current-run-metadata:start')
    current = get('actions/runs/' + run_id)
    require(current['head_sha'] == executor and current['event'] == 'workflow_dispatch'
            and current['run_attempt'] == 1 and current['actor']['login'] == 'reihlinstinct'
            and current['triggering_actor']['login'] == 'reihlinstinct'
            and current['path'] == WORKFLOW and current['head_branch'] == 'master'
            and current['display_title'] == title(mode, digest, executor, env.get('SOURCE_PLAN_RUN_ID', '')))
    print('source-gate: current-run-metadata:pass')
    print('source-gate: environment-protection:start')
    protection = get('environments/father-create')
    require(protection['can_admins_bypass'] is False
            and protection['deployment_branch_policy'] == {'protected_branches': False, 'custom_branch_policies': True})
    rule = next(x for x in protection['protection_rules'] if x['type'] == 'required_reviewers')
    require(rule['prevent_self_review'] is True and len(rule['reviewers']) == 1
            and rule['reviewers'][0]['reviewer']['login'] == 'reihl')
    print('source-gate: environment-protection:pass')
    print('source-gate: environment-branch-policy:start')
    branches = get('environments/father-create/deployment-branch-policies')
    require(branches['total_count'] == 1 and branches['branch_policies'][0]['name'] == 'master'
            and branches['branch_policies'][0]['type'] == 'branch')
    print('source-gate: environment-branch-policy:pass')
    prior_id = env.get('SOURCE_PLAN_RUN_ID', '')
    if mode == 'plan':
        require(not prior_id)
    else:
        require(re.fullmatch(r'[1-9][0-9]{0,19}', prior_id) and prior_id != run_id)
        prior = get('actions/runs/' + prior_id)
        require(prior['status'] == 'completed' and prior['conclusion'] == 'success'
                and prior['event'] == 'workflow_dispatch' and prior['run_attempt'] == 1
                and prior['actor']['login'] == 'reihlinstinct'
                and prior['triggering_actor']['login'] == 'reihlinstinct'
                and prior['head_sha'] == executor and prior['head_branch'] == 'master'
                and prior['path'] == WORKFLOW and prior['workflow_id'] == current['workflow_id']
                and prior['display_title'] == title('plan', digest, executor))
        jobs = get('actions/runs/' + prior_id + '/jobs?per_page=100')
        require(type(jobs['total_count']) is int and 0 < jobs['total_count'] < 100
                and len(jobs['jobs']) == jobs['total_count'])
        prepared = [j for j in jobs['jobs'] if j['name'] == 'plan / prepare']
        require(len(prepared) == 1 and prepared[0]['status'] == 'completed'
                and prepared[0]['conclusion'] == 'success')
        steps = [step for step in prepared[0]['steps']
                 if step['name'] == 'Fixed read-only source preparation']
        require(len(steps) == 1 and steps[0]['status'] == 'completed'
                and steps[0]['conclusion'] == 'success')
        at = datetime.datetime.fromisoformat(prior['updated_at']).timestamp()
        require(0 <= clock() - at <= 86400)
        # The shared non-cancelling source concurrency serializes this check
        # before any container access. Even a failed/rejected upload consumes
        # its plan; no ambiguous replay or later retry is admitted.
        history = get('actions/workflows/protected-source-approval.yml/runs?event=workflow_dispatch&per_page=100&created=%3E%3D' + prior['created_at'])
        require(type(history['total_count']) is int and history['total_count'] < 100
                and len(history['workflow_runs']) == history['total_count'])
        for previous in history['workflow_runs']:
            require(str(previous['id']) == run_id
                    or previous['display_title'] != title('run', digest, executor, prior_id))
    return c, mode


def github_get(token, path):
    require(re.fullmatch(r'actions/runs/[1-9][0-9]{0,19}', path)
            or re.fullmatch(r'actions/runs/[1-9][0-9]{0,19}/jobs\?per_page=100', path)
            or path in ('environments/father-create',
                        'environments/father-create/deployment-branch-policies')
            or re.fullmatch(r'actions/workflows/protected-source-approval\.yml/runs\?event=workflow_dispatch&per_page=100&created=%3E%3D[0-9TZ:.-]+', path))
    request = urllib.request.Request('https://api.github.com/repos/' + REPO + '/' + path,
        headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json'})
    # Fixed GitHub host/path; no redirect forwarding of credentials.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *_args):
            raise Blocked()
    with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as response:
        return json.loads(response.read(2_000_000))


def command(c, mode, temp):
    args = ['docker', 'run', '--rm', '--user', '0:0', '--tmpfs', '/work',
            '-v', str(temp / 'tree-token') + ':/run/gh-token:ro',
            '-v', str(temp / 'geni-token') + ':/run/geni-token:ro',
            '-e', 'GH_TOKEN_FILE=/run/gh-token',
            '-e', 'GENI_UPLOAD_REPO=' + c['private_repo_url'],
            '-e', 'GENI_UPLOAD_REF=' + c['private_ref'],
            '-e', 'GENI_UPLOAD_EXPECT_SHA=' + c['private_expect_sha']]
    if mode == 'plan':
        args += ['-v', str(temp / 'plan') + ':/run/plan-report',
                 '-e', 'GENI_PLAN_REPORT=/run/plan-report/report.json']
    args += [IMAGE, '--token-file', '/run/geni-token', mode, '--manifest', c['manifest_path']]
    if mode == 'run':
        args += ['--confirm', 'YES']
    return args


def ssh_plan_command(temp, manifest):
    # The SSH checkout already checked the ref pin. The existing image runs
    # the same pinned client with no Git credential, repo checkout, or write argv.
    return ['docker', 'run', '--rm', '--user', '0:0', '--tmpfs', '/work',
            '-v', str(temp / 'source-package') + ':/run/source-package:ro',
            '-v', str(temp / 'geni-token') + ':/run/geni-token:ro',
            '-v', str(temp / 'plan') + ':/run/plan-report',
            '-e', 'GENI_PLAN_REPORT=/run/plan-report/report.json',
            '--workdir', '/work', '--entrypoint', '/usr/local/bin/python',
            IMAGE, '-c', SSH_PLAN_PACER, '--token-file', '/run/geni-token',
            'plan', '--manifest', '/run/source-package/' + manifest]


def settle_plan_owner_lookup():
    # The separate owner GET is not seen by the image's process-local limiter.
    print('source-gate: plan-owner-cooldown:start')
    time.sleep(PLAN_OWNER_SETTLE_SECONDS)
    print('source-gate: plan-owner-cooldown:pass')


def ready_primary_pair(env):
    """No legacy/missing bundle fallback; preserve the supplied pair unchanged.

    The operator checks environment alias absence immediately before dispatch.
    This function establishes readiness/owner binding, not atomic pair issuance.
    """
    print('source-gate: primary-pair-shape:start')
    token = env.get('PRIMARY_SOURCE_TOKEN', '')
    raw = env.get('PRIMARY_SOURCE_BUNDLE', '')
    require(type(token) is str and custody.TOKEN_SHAPE.fullmatch(token) is not None)
    require(type(raw) is str and 0 < len(raw) <= 65536)
    bundle = json.loads(raw)
    require(type(bundle) is dict)
    print('source-gate: primary-pair-shape:pass')
    print('source-gate: primary-readiness-attestation:start')
    attestation = bundle.get('owner_attestation')
    print('source-gate: readiness-object:start')
    require(type(attestation) is dict)
    print('source-gate: readiness-object:pass')
    print('source-gate: readiness-policy:start')
    require(attestation.get('policy_version') == custody.READY_POLICY)
    print('source-gate: readiness-policy:pass')
    print('source-gate: readiness-not-storage-only:start')
    require(attestation.get('credential_storage_only') is False)
    print('source-gate: readiness-not-storage-only:pass')
    print('source-gate: readiness-enabled:start')
    require(attestation.get('upload_ready') is True)
    print('source-gate: readiness-enabled:pass')
    print('source-gate: primary-readiness-attestation:pass')
    print('source-gate: primary-final-custody-owner-binding:start')
    code, _ = custody.verdict(raw, token)
    require(code == 0)
    print('source-gate: primary-final-custody-owner-binding:pass')
    return token


def execute(env, get, clock, call=subprocess.run):
    c, mode = validate(env, get, clock)
    return operate(env, c, mode, call)


def operate(env, c, mode, call, plan_only=False):
    ssh_key = env.get('SOURCE_PLAN_SSH_KEY', '')
    require(plan_only or not ssh_key)
    token = ready_primary_pair(env)
    temp = Path(env['SOURCE_TEMP'])
    require(temp.is_absolute() and not temp.exists())
    temp.mkdir(mode=0o700)
    (temp / 'plan').mkdir(mode=0o700)
    (temp / 'encrypted').mkdir(mode=0o700)
    mounts = [('geni-token', 'PRIMARY_SOURCE_TOKEN')]
    if not ssh_key:
        mounts.insert(0, ('tree-token', 'SOURCE_TREE_PAT'))
    for name, key in mounts:
        require(bool(env.get(key)))
        value = token if name == 'geni-token' else env[key]
        (temp / name).write_text(value); (temp / name).chmod(0o600)
    # Encryption preflight before any source access; also guarantees age exists.
    call(['age', '-r', c['recipient'], '-o', str(temp / 'encrypted/preflight.age')],
         input=b'protected source encryption preflight', check=True, capture_output=True)
    status = 1
    try:
        with (temp / 'raw.log').open('wb') as log:
            if ssh_key:
                print('source-gate: plan-ssh-checkout:start')
                name = source_plan_ssh.materialize(c, ssh_key, temp, log, call)
                print('source-gate: plan-ssh-checkout:pass')
                argv = ssh_plan_command(temp, name)
            else:
                argv = command(c, 'plan', temp) if plan_only else command(c, mode, temp)
            if plan_only:
                settle_plan_owner_lookup()
            print('source-gate: container:start')
            status = call(argv, stdout=log, stderr=subprocess.STDOUT,
                          check=False).returncode
    finally:
        # Encryption failures are fatal, never leak captured output to public logs.
        for source, dest in ((temp / 'raw.log', 'source-output.age'),
                             (temp / 'plan/report.json', 'source-plan.age')):
            if source.is_file():
                call(['age', '-r', c['recipient'], '-o', str(temp / 'encrypted' / dest), str(source)],
                     check=True, capture_output=True)
        if ssh_key and (temp / 'source-package').exists():
            shutil.rmtree(temp / 'source-package')
    require(status == 0)
    print('source-gate: container:pass')
    if plan_only:
        report = plan_report.validate(json.loads((temp / 'plan/report.json').read_text()))
        require(report['mode'] == 'plan' and report['complete'] is True
                and all(x in ('pass', 'not_required') for x in report['checks'].values()))
    return True


def execute_plan(env, get, clock, call=subprocess.run):
    # No caller-controlled mode, confirmation, prior proof or ambient action.
    for key, value in (('SOURCE_MODE', 'plan'), ('SOURCE_CONFIRM', 'PLAN_SOURCES'),
                       ('SOURCE_PLAN_RUN_ID', '')):
        require(key not in env or env[key] == value)
    require(not any(key.startswith('GENI_UPLOAD_') for key in env))
    fixed = dict(env, SOURCE_MODE='plan', SOURCE_CONFIRM='PLAN_SOURCES', SOURCE_PLAN_RUN_ID='')
    c, mode = validate(fixed, get, clock)
    require(mode == 'plan')
    return operate(fixed, c, 'plan', call, plan_only=True)


def main():
    try:
        env = os.environ
        require(sys.argv[1:] in ([], ['--plan-only']))
        runner = execute_plan if sys.argv[1:] == ['--plan-only'] else execute
        runner(env, lambda path: github_get(env['GITHUB_TOKEN'], path), time.time)
        print('source operation complete; inspect encrypted evidence before any further approval')
        return 0
    except Exception:  # noqa: BLE001 - external content never reaches public output
        print('source operation stopped; inspect encrypted evidence; no retry')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

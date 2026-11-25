"""Isolated primary GET-only checks. Existing write approval gates unchanged."""
import re
import urllib.request

from geni_uploader.core.people import require
from geni_uploader.runners import primary_household_read as base

WORKFLOW = '.github/workflows/primary-readonly-checks.yml'
ENVIRONMENT = 'primary-readonly-checks'


def envelope(env, get):
    for k, v in (('GITHUB_REPOSITORY', base.gate.REPO), ('GITHUB_EVENT_NAME', 'workflow_dispatch'),
                 ('GITHUB_REF', 'refs/heads/master'), ('GITHUB_ACTOR', 'reihlinstinct'),
                 ('GITHUB_TRIGGERING_ACTOR', 'reihlinstinct'), ('GITHUB_RUN_ATTEMPT', '1'),
                 ('PRIMARY_READ_CONFIRM', base.CONFIRM)):
        require(env.get(k) == v)
    executor = env.get('PRIMARY_READ_EXECUTOR_SHA', '')
    run = env.get('GITHUB_RUN_ID', '')
    require(re.fullmatch(r'[a-f0-9]{40}', executor) and executor == env.get('GITHUB_SHA'))
    require(re.fullmatch(r'[1-9][0-9]{0,19}', run))
    r = get('actions/runs/' + run)
    require(r['head_sha'] == executor and r['run_attempt'] == 1 and r['path'] == WORKFLOW
            and r['head_branch'] == 'master' and r['event'] == 'workflow_dispatch'
            and r['actor']['login'] == r['triggering_actor']['login'] == 'reihlinstinct')
    p = get('environments/' + ENVIRONMENT)
    require(p['can_admins_bypass'] is False
            and p['deployment_branch_policy'] == {'protected_branches': False, 'custom_branch_policies': True}
            and len(p['protection_rules']) == 1 and p['protection_rules'][0]['type'] == 'branch_policy')
    branches = get('environments/' + ENVIRONMENT + '/deployment-branch-policies')
    require(branches['total_count'] == 1 and len(branches['branch_policies']) == 1
            and branches['branch_policies'][0] == dict(branches['branch_policies'][0], name='master', type='branch'))


def execute(env, get, **kwargs):
    return base.execute(env, get, envelope_check=envelope, **kwargs)


def github_get(token, path):
    require(re.fullmatch(r'actions/runs/[1-9][0-9]{0,19}', path) or path in (
        'environments/' + ENVIRONMENT, 'environments/' + ENVIRONMENT + '/deployment-branch-policies'))
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *_args):
            raise base.gate.Blocked()
    request = urllib.request.Request('https://api.github.com/repos/' + base.gate.REPO + '/' + path,
        headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json'})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as response:
        return base.decode(response.read(1_000_001))


def main():
    try:
        env = base.os.environ
        ok = execute(env, lambda path: github_get(env['GITHUB_TOKEN'], path))
    except Exception:  # noqa: BLE001 - fixed public output only
        ok = False
    print('primary GET-only checks complete; inspect encrypted evidence' if ok else
          'primary GET-only checks stopped; inspect encrypted evidence; no retry or credential changes')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())

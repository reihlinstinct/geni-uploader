"""Protected, bounded, single-target GET-only identity evidence."""
import hashlib
import http.client
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from geni_uploader.runners import household_precreate_read, primary_household_read
from geni_uploader.runners import protected_source_approval as gate

ORIGIN = 'https://www.geni.com'
FIELDS = 'id,guid,first_name,middle_name,last_name,is_alive'
MAX_BYTES = 262_144


class Stop(Exception):
    """Use fixed labels only; no response or request details in output."""


def require(value, label):
    if not value:
        raise Stop(label)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def checked(raw, digest, now):
    require(type(raw) is bytes and 0 < len(raw) <= 8192, 'config-format')
    def unique(rows):
        obj = dict(rows)
        require(len(rows) == len(obj), 'config-duplicate-key')
        return obj
    try:
        c = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, UnicodeError):
        raise Stop('config-format') from None
    keys = {'schema','owner_id','target_guid','target_name','source_sha256','recipient','expires_at'}
    require(type(c) is dict and set(c) == keys and type(c['schema']) is int and c['schema'] == 1, 'config-shape')
    require(hashlib.sha256(canonical(c)).hexdigest() == digest, 'config-digest')
    formats = {'owner_id': r'profile-[1-9][0-9]{0,29}',
               'target_guid': r'[1-9][0-9]{0,29}', 'target_name': r'[^\x00-\x1f\x7f]{2,200}',
               'source_sha256': r'[a-f0-9]{64}', 'recipient': r'age1[0-9a-z]{58}'}
    for key, pattern in formats.items():
        require(type(c[key]) is str and re.fullmatch(pattern, c[key]), 'config-field')
    require(2 <= len(c['target_name'].split()) <= 8, 'config-name')
    require(type(c['expires_at']) is int and now < c['expires_at'] <= now + 3600, 'config-expiry')
    return c


def one(value):
    require(type(value) is dict and 'error' not in value, 'profile-response')
    if 'results' in value:
        rows = value['results']
        require(type(rows) is list and len(rows) == 1, 'profile-result')
        return one(rows[0])
    return value


def collect(c, get):
    owner = one(get('/api/profile?fields=id'))
    require(owner.get('id') == c['owner_id'], 'owner-mismatch')
    target = one(get('/api/profile-g' + c['target_guid'] + '?fields=' + FIELDS))
    parts = [target.get(k) for k in ('first_name','middle_name','last_name')]
    require(all(x is None or type(x) is str for x in parts), 'target-name-shape')
    name = ' '.join(' '.join(x for x in parts if x).split())
    served = target.get('id')
    require(str(target.get('guid')) == c['target_guid'] and name == ' '.join(c['target_name'].split())
            and type(served) is str and re.fullmatch(r'profile-[1-9][0-9]{0,29}', served), 'target-mismatch')
    require(type(target.get('is_alive')) is bool, 'deceased-unproved')
    return {'identity_match': True, 'served_id': served, 'guid': c['target_guid'],
            'is_alive': target['is_alive'], 'documents_read': False, 'write_ready': False}


def transport(c, token, *, wall, monotonic, sleep, opener=None):
    require(type(token) is str and re.fullmatch(r'[A-Za-z0-9._~-]{8,4096}', token), 'credential-shape')
    sequence = ('/api/profile?fields=id', '/api/profile-g' + c['target_guid'] + '?fields=' + FIELDS)
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            raise Stop('redirect')
    open_ = opener or urllib.request.build_opener(NoRedirect())
    calls = 0
    last = None
    def get(route):
        nonlocal last, calls
        require(calls < len(sequence) and route == sequence[calls] and wall() < c['expires_at'], 'request-gate')
        if last is not None:
            sleep(max(0, 30 - (monotonic() - last)))
        require(wall() < c['expires_at'], 'request-expiry')
        last = monotonic()
        calls += 1
        try:
            req = urllib.request.Request(ORIGIN + route, method='GET', headers={'Authorization': 'Bearer ' + token})
            with open_.open(req, timeout=25) as response:
                require(response.status == 200 and not response.headers.get('Location'), 'response-status')
                raw = response.read(MAX_BYTES + 1)
                require(len(raw) <= MAX_BYTES, 'response-size')
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            raise Stop({401:'access-denied',403:'access-denied',429:'rate-limited'}.get(exc.code, 'http-failure')) from None
        except (OSError, http.client.HTTPException):
            # A socket or protocol failure - a truncated reply, a bad chunk header - is a
            # transport failure with a fixed, value-free status. The exception text is never
            # retained, and the single GET is not retried.
            raise Stop('transport') from None
        except (ValueError, UnicodeError):
            raise Stop('transport-or-json') from None
    return get


# The public status vocabulary, fixed and value-free. 'complete' and 'setup-or-policy' are the
# two ends; the rest are the failures that are safe to name. The receipt schema documentation
# lists exactly these, and a test keeps the two in step.
STOP_STATUSES = ('access-denied', 'rate-limited', 'transport', 'transport-or-json')
PUBLIC_STATUSES = ('complete', 'setup-or-policy') + STOP_STATUSES

WORKFLOW = '.github/workflows/one-target-identity-read.yml'
ENVIRONMENT = 'secondary-readonly-evidence'
CONFIRM = 'READ_ONLY_ONE_TARGET_IDENTITY'


def envelope(env, get):
    for key, expected in (('GITHUB_REPOSITORY', gate.REPO), ('GITHUB_EVENT_NAME', 'workflow_dispatch'),
                          ('GITHUB_REF', 'refs/heads/master'), ('GITHUB_ACTOR', 'reihlinstinct'),
                          ('GITHUB_TRIGGERING_ACTOR', 'reihlinstinct'), ('GITHUB_RUN_ATTEMPT', '1'),
                          ('ONE_TARGET_READ_CONFIRM', CONFIRM)):
        require(env.get(key) == expected, 'dispatch-envelope')
    run_id = env.get('GITHUB_RUN_ID', '')
    digest = env.get('ONE_TARGET_READ_CONFIG_SHA256', '')
    sha = env.get('ONE_TARGET_READ_EXECUTOR_SHA', '')
    require(re.fullmatch('[1-9][0-9]{0,19}', run_id) and re.fullmatch('[a-f0-9]{64}', digest)
            and re.fullmatch('[a-f0-9]{40}', sha) and env.get('GITHUB_SHA') == sha, 'dispatch-bindings')
    run = get('actions/runs/' + run_id)
    require(run['head_sha'] == sha and run['run_attempt'] == 1 and run['path'] == WORKFLOW
            and run['head_branch'] == 'master' and run['event'] == 'workflow_dispatch'
            and run['actor']['login'] == run['triggering_actor']['login'] == 'reihlinstinct'
            and run['display_title'] == 'one-target-identity-read:' + digest + ':' + sha, 'native-run')
    policies = get('environments/' + ENVIRONMENT)
    rules = policies['protection_rules']
    require(policies['can_admins_bypass'] is False
            and policies['deployment_branch_policy'] == {'protected_branches': False, 'custom_branch_policies': True}
            and len(rules) == 2 and {r['type'] for r in rules} == {'required_reviewers', 'branch_policy'}, 'native-policy')
    rule = next(r for r in rules if r['type'] == 'required_reviewers')
    require(rule['prevent_self_review'] is True and len(rule['reviewers']) == 1
            and rule['reviewers'][0]['reviewer']['login'] == 'reihl', 'native-reviewer')
    branches = get('environments/' + ENVIRONMENT + '/deployment-branch-policies')
    require(branches['total_count'] == 1 and len(branches['branch_policies']) == 1
            and branches['branch_policies'][0] == dict(branches['branch_policies'][0], name='master', type='branch'),
            'native-branch-policy')


def execute(env, get, *, clock=time.time, factory=transport, seal=household_precreate_read.encrypt):
    envelope(env, get)
    digest = env['ONE_TARGET_READ_CONFIG_SHA256']
    c = checked(env.get('ONE_TARGET_READ_CONFIG_JSON', '').encode(), digest, clock())
    token = env.get('GENI_ACCESS_TOKEN', '')
    primary_household_read.admission(env.get('GENI_OAUTH_REFRESH_BUNDLE', ''), token, c['owner_id'])
    out = Path(env['ONE_TARGET_READ_OUTPUT_DIR'])
    require(out.is_absolute() and not out.exists(), 'evidence-dir')
    out.mkdir(mode=0o700)

    def save(name, value):
        data = seal(c['recipient'], canonical(value))
        require(type(data) is bytes and bool(data), 'evidence-seal')
        with os.fdopen(os.open(out / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())

    binding = {'config_sha256': digest, 'run_id': env['GITHUB_RUN_ID'], 'executor_sha': env['GITHUB_SHA'],
               'source_sha256': c['source_sha256'], 'writes': 0, 'credential_changes': False}
    save('preflight.age', dict(binding, phase='preflight-seal'))
    outcome = dict(binding, phase='STOPPED', write_ready=False, duplicate_clearance='unproved')
    status = 'setup-or-policy'
    try:
        result = collect(c, factory(c, token, wall=clock, monotonic=time.monotonic, sleep=time.sleep))
        require(clock() < c['expires_at'], 'request-expiry')
        outcome.update(result, phase='READ_COMPLETE')
        status = 'complete'
    except Stop as exc:
        # Expose fixed, value-free statuses only; every other failure holds without details.
        if exc.args in tuple((label,) for label in STOP_STATUSES):
            status = exc.args[0]
    finally:
        save('result.age', dict(outcome, status=status))
    return status


# A receipt proves an identity match for this one read and nothing else. A downstream consumer
# that wants to act on it must bring the profile state it established independently, and only an
# explicitly active profile is usable: a merged, pending or unknown state is refused rather than
# inferred from the match. Write readiness and duplicate clearance stay separate and stay false.
PROFILE_STATES = ('active', 'merged', 'pending', 'unknown')


def downstream_usable(receipt, *, profile_state):
    require(type(receipt) is dict and receipt.get('phase') == 'READ_COMPLETE'
            and receipt.get('status') == 'complete' and receipt.get('identity_match') is True,
            'completed identity receipt required')
    require(profile_state in PROFILE_STATES, 'profile state refused')
    require(profile_state == 'active', 'profile state unusable')
    # The clearance is validated rather than passed through: the reader only ever writes
    # 'unproved', so anything else means the receipt is not the one this reader produced.
    require(receipt.get('duplicate_clearance') == 'unproved', 'duplicate clearance refused')
    require(receipt.get('write_ready') is False, 'write readiness refused')
    return {'usable': True, 'profile_state': profile_state,
            'write_ready': False, 'duplicate_clearance': 'unproved'}


def main():
    try:
        env = os.environ
        status = execute(env, lambda path: primary_household_read.github_get(env['GITHUB_TOKEN'], path))
    except Exception:  # noqa: BLE001 - no untrusted value in public logs
        status = 'setup-or-policy'
    print('one-target-identity-read:', status)
    return 0 if status == 'complete' else 1


if __name__ == '__main__':
    raise SystemExit(main())

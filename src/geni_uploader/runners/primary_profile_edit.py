"""Separate primary profile edit + parent-pair consumer. No custody promotion."""
import copy
import os
import re
import time
import urllib.request
from pathlib import Path

from geni_uploader.core import primary_profile_edit_model as core
from geni_uploader.core.people import require
from geni_uploader.runners import custody_preflight as custody
from geni_uploader.runners import primary_household_read as reader
from geni_uploader.runners import protected_source_approval as gate
from geni_uploader.runners.geni_union_child_create import (
    FIELDS,
    HTTPS,
    PrivateGit,
    canonical,
    decode,
    encrypt,
    sha,
)
from geni_uploader.runners.protected_family_additions import (
    IO as BaseIO,
)
from geni_uploader.runners.protected_family_additions import (
    Store,
    setup_failure,
)
from geni_uploader.runners.protected_family_additions import config as base_config

EDIT_FIELDS = FIELDS + ',birth,death'


class ScopedVendor(HTTPS):
    """Exact fixed routes. One consumed send per entry, proof latch before next."""
    def __init__(self, token, value):
        super().__init__('www.geni.com', token, capture_failure=True)
        self.plan = core.plan(value)
        self.fields = EDIT_FIELDS
        self.profiles = {'profile', *value['profiles']}
        self.families = {entry['anchor'] for entry in value['entries']
                         if entry['op'] == 'add_parent'}
        self.unions = set(value['family'])
        self.post_count = 0
        self.pending = False
        self.created = []
        # Initial identity/profiles/families/unions, then per entry one recheck,
        # one send, one readback and up to four parent proofs.
        self.budget = (2 + len(value['profiles']) + len(self.families) + len(value['family'])
                       + 8 * len(value['entries']))

    def admit_vendor(self, method, route):
        c = self.plan
        require(self.calls < self.budget and time.time() < c['expires_at'])
        if method == 'GET':
            allowed = {'/api/' + x + '?fields=' + self.fields + '&only_ids=true'
                       for x in self.profiles}
            allowed |= {'/api/' + x + '?fields=id,partners,children,status&only_ids=true'
                        for x in self.unions}
            allowed |= {'/api/' + x + '/immediate-family?only_ids=true' for x in self.families}
            require(route in allowed)
        else:
            require(method == 'POST' and not self.pending
                    and self.post_count < len(c['entries']))
            entry = c['entries'][self.post_count]
            if entry['op'] == 'update_basics':
                require(route == '/api/' + entry['target'] + '/update-basics')
            else:
                require(route == '/api/' + entry['anchor'] + '/add-parent')
            self.pending = True
            self.post_count += 1
        self.calls += 1  # consume admission before possible timeout/wait/transport
        if self.last is not None:
            time.sleep(max(0, 15 - (time.monotonic() - self.last)))
        require(time.time() < c['expires_at'])
        self.last = time.monotonic()


class IO(BaseIO):
    def __init__(self, client, *, debug=False, evidence=None):
        super().__init__(client, debug=debug)
        self.evidence = evidence

    def get_profile(self, target):
        return self.request('GET', '/api/' + target + '?fields=' + self.client.fields
                            + '&only_ids=true')

    def get_union(self, target):
        return self.request('GET', '/api/' + target
                            + '?fields=id,partners,children,status&only_ids=true')

    def get_family(self, target):
        actual = self.request('GET', '/api/' + target + '/immediate-family?only_ids=true')
        # A parent pair creates a new union; it becomes readable only after it shows
        # inside an admitted immediate-family read of an in-scope profile.
        nodes = actual.get('nodes') if type(actual) is dict else None
        require(type(nodes) is dict)
        self.client.unions |= {k for k in nodes if k.startswith('union-')}
        return actual

    def update_basics(self, target, body):
        c = self.client
        entry = c.plan['entries'][c.post_count]
        require(not c.pending and entry['op'] == 'update_basics' and target == entry['target']
                and body == core.vendor_edit_payload(entry['payload']))
        wire = copy.deepcopy(body)
        for key in ('birth', 'death'):
            if key in wire and 'date' in wire[key]:
                wire[key]['date'] = {k: str(v) for k, v in wire[key]['date'].items()}
        # Consume transport latch before send; save decoded ACK before any interpretation.
        require(self.evidence is not None)
        actual = self.request('POST', '/api/' + target + '/update-basics', wire)
        self.evidence({'phase': 'ACK_RAW_UNINTERPRETED', 'stage': 'ack_raw',
                       'value': copy.deepcopy(actual), 'retry_allowed': False})
        require(type(actual) is dict and 'error' not in actual)
        if 'id' in actual:
            require(actual['id'] == target)
        c.created.append(target)
        return actual

    def add_parent(self, anchor, body):
        c = self.client
        entry = c.plan['entries'][c.post_count]
        require(not c.pending and entry['op'] == 'add_parent' and anchor == entry['anchor']
                and body == core.vendor_parent_payload(entry['payload']))
        require(self.evidence is not None)
        actual = self.request('POST', '/api/' + anchor + '/add-parent', body)
        self.evidence({'phase': 'ACK_RAW_UNINTERPRETED', 'stage': 'ack_raw',
                       'value': copy.deepcopy(actual), 'retry_allowed': False})
        require(type(actual) is dict and 'error' not in actual)
        target = actual.get('id')
        core.shared.profile_id(target)
        require(target not in c.profiles)
        c.created.append(target)
        c.profiles.add(target)
        c.families.add(target)
        return actual

    def verified(self, entry, affected):
        c = self.client
        require(c.pending and c.created and c.created[-1] == affected
                and c.plan['entries'][c.post_count - 1]['key'] == entry['key'])
        c.pending = False


WORKFLOW = '.github/workflows/primary-profile-edit.yml'
CONFIRM = 'EDIT_APPROVED_PRIMARY_PROFILE_EDITS'


def config(value):
    """Same exact permission schema, no global custody or scope changes."""
    return base_config(value)


def admission(raw, token, owner):
    attestation = reader.admission(raw, token, owner)
    require(attestation['policy_version'] == custody.READY_POLICY
            and attestation['credential_storage_only'] is False
            and attestation['upload_ready'] is True)
    return attestation


def envelope(env, get):
    for k, v in (('GITHUB_REPOSITORY', gate.REPO), ('GITHUB_EVENT_NAME', 'workflow_dispatch'),
                 ('GITHUB_REF', 'refs/heads/master'), ('GITHUB_ACTOR', 'reihlinstinct'),
                 ('GITHUB_TRIGGERING_ACTOR', 'reihlinstinct'), ('GITHUB_RUN_ATTEMPT', '1'),
                 ('PRIMARY_EDIT_CONFIRM', CONFIRM)):
        require(env.get(k) == v)
    executor = env.get('PRIMARY_EDIT_EXECUTOR_SHA', '')
    run_id = env.get('GITHUB_RUN_ID', '')
    require(re.fullmatch(r'[a-f0-9]{40}', executor) and executor == env.get('GITHUB_SHA'))
    require(re.fullmatch(r'[1-9][0-9]{0,19}', run_id))
    r = get('actions/runs/' + run_id)
    require(r['head_sha'] == executor and r['run_attempt'] == 1 and r['path'] == WORKFLOW
            and r['head_branch'] == 'master' and r['event'] == 'workflow_dispatch'
            and r['actor']['login'] == r['triggering_actor']['login'] == 'reihlinstinct')
    p = get('environments/primary-union-child-create')
    require(p['can_admins_bypass'] is False
            and p['deployment_branch_policy'] == {'protected_branches': False,
                                                  'custom_branch_policies': True}
            and len(p['protection_rules']) == 2
            and {x['type'] for x in p['protection_rules']} == {'required_reviewers',
                                                               'branch_policy'})
    reviewer = next(x for x in p['protection_rules'] if x['type'] == 'required_reviewers')
    require(reviewer['prevent_self_review'] is True and len(reviewer['reviewers']) == 1
            and reviewer['reviewers'][0]['reviewer']['login'] == 'reihl')
    branches = get('environments/primary-union-child-create/deployment-branch-policies')
    require(branches['total_count'] == 1 and len(branches['branch_policies']) == 1
            and branches['branch_policies'][0] == dict(branches['branch_policies'][0],
                                                       name='master', type='branch'))



def execute(env, get, *, clock=time.time):
    envelope(env, get)
    debug = env.get('PRIMARY_EDIT_DEBUG')
    require(debug in ('1', 'true'))
    raw = env.get('PRIMARY_EDIT_CONFIG_JSON', '').encode()
    c = config(decode(raw))
    require(env.get('PRIMARY_EDIT_CONFIG_SHA256') == sha(raw))
    require(clock() < c['expires_at'] <= clock() + 3600)
    attestation = admission(env.get('GENI_OAUTH_REFRESH_BUNDLE', ''),
                            env.get('GENI_ACCESS_TOKEN', ''), c['owner'])
    encrypt(c['recipient'], b'primary profile edit encryption preflight')
    out = Path(env['PRIMARY_EDIT_OUTPUT_DIR'])
    require(out.is_absolute() and not out.exists())
    out.mkdir(mode=0o700)
    snapshots = 0

    def save(report):
        nonlocal snapshots
        report = dict(copy.deepcopy(report), mode='primary_profile_edit', production_enabled=True,
                      executor_sha=env['GITHUB_SHA'],
                      run_id=env['GITHUB_RUN_ID'], recorded_at=int(clock()),
                      config_sha256=sha(raw), custody_attestation=attestation,
                      token_write_scope='UNPROVED', refresh=False, credential_changes=False,
                      credential_admission='primary_ready_attestation')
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
        github = HTTPS('api.github.com', env.get('PRIMARY_EDIT_TREE_PAT', ''), github=True,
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
                    ('owner', 'expect_name', 'allow_unknown_merge', 'expires_at')))
        stage = 'vendor_credential'
        vendor = ScopedVendor(env.get('GENI_ACCESS_TOKEN', ''), approved)
        stage = 'execute_or_storage'
        report = core.execute(approved, IO(vendor, debug=debug in ('1', 'true'), evidence=save),
                              Store(private), save, clock)
        return report['phase'] == 'VERIFIED'
    except Exception as exc:  # noqa: BLE001 - terminal boundary, no external text
        save({'phase': 'STOPPED', 'retry_allowed': False, 'stage': 'setup_or_storage',
              'failure': setup_failure(stage, exc)})
        return False



def github_get(token, path):
    require(re.fullmatch(r'actions/runs/[1-9][0-9]{0,19}', path)
            or path in ('environments/primary-union-child-create',
                        'environments/primary-union-child-create/deployment-branch-policies'))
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
    print('primary profile edits verified; inspect encrypted evidence; no retry' if ok else
          'primary profile edits stopped; inspect encrypted evidence; no retry or credential changes')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())

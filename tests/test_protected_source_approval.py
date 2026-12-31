"""Synthetic protected source approval contract and mutation-sensitive gates."""
import copy
import hashlib
import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import geni_uploader.runners.protected_source_approval as p


def ready_bundle():
    return json.dumps({'schema': 1, 'client_id': 'ZZ-client', 'client_secret': 'ZZ-secret',
        'redirect_uri': 'https://ZZ.invalid', 'refresh_token': 'ZZ-refresh',
        'owner_attestation': {'owner_node': 'profile-' + '99101', 'merge_status': 'unknown',
            'observed_at': '2026-01-01T00:00:00Z', 'policy_version': p.custody.READY_POLICY,
            'credential_storage_only': False, 'upload_ready': True}})


@pytest.fixture(autouse=True)
def synthetic_owner(monkeypatch):
    monkeypatch.setattr(p.custody, 'live_owner', lambda _: 'profile-' + '99101')


@pytest.fixture(autouse=True)
def skip_real_owner_pause(monkeypatch):
    settle = p.settle_plan_owner_lookup
    monkeypatch.setattr(p, 'settle_plan_owner_lookup', lambda: None)
    return settle


def fixture(mode='plan'):
    c = {'schema': 1, 'private_repo_url': 'https://github.com/ZZ-owner/ZZ-data.git',
         'private_ref': 'ZZ-source', 'private_expect_sha': 'a' * 40,
         'manifest_path': 'ZZ/ZZ-manifest.yaml', 'recipient': 'age1' + 'a' * 58}
    digest = hashlib.sha256(p.canonical(c)).hexdigest()
    e = {'GITHUB_REPOSITORY': p.REPO, 'GITHUB_EVENT_NAME': 'workflow_dispatch',
         'GITHUB_REF': 'refs/heads/master', 'GITHUB_ACTOR': 'reihlinstinct',
         'GITHUB_TRIGGERING_ACTOR': 'reihlinstinct', 'GITHUB_RUN_ATTEMPT': '1',
         'GITHUB_SHA': 'b' * 40, 'GITHUB_RUN_ID': '99002', 'SOURCE_EXECUTOR_SHA': 'b' * 40,
         'SOURCE_CONFIG_SHA256': digest, 'SOURCE_PACKAGE_JSON': p.canonical(c).decode(),
         'SOURCE_MODE': mode, 'SOURCE_CONFIRM': 'PLAN_SOURCES' if mode == 'plan' else 'UPLOAD_SOURCES',
         'SOURCE_PLAN_RUN_ID': '' if mode == 'plan' else '99001',
         'SOURCE_TREE_PAT': 'ZZ-tree-secret', 'PRIMARY_SOURCE_TOKEN': 'ZZ-geni-secret', 'PRIMARY_SOURCE_BUNDLE': ready_bundle()}
    run = {'head_sha': 'b' * 40, 'event': 'workflow_dispatch', 'run_attempt': 1,
           'actor': {'login': 'reihlinstinct'}, 'triggering_actor': {'login': 'reihlinstinct'},
           'path': p.WORKFLOW, 'head_branch': 'master', 'workflow_id': 999,
           'display_title': p.title(mode, digest, 'b' * 40, e['SOURCE_PLAN_RUN_ID'])}
    prior = dict(copy.deepcopy(run), status='completed', conclusion='success',
                 created_at='1970-01-01T00:01:00Z', updated_at='1970-01-01T00:01:40Z', display_title=p.title('plan', digest, 'b' * 40))
    data = {'actions/runs/99002': run, 'actions/runs/99001': prior,
            'environments/father-create': {'can_admins_bypass': False,
                'deployment_branch_policy': {'protected_branches': False, 'custom_branch_policies': True},
                'protection_rules': [{'type': 'required_reviewers', 'prevent_self_review': True,
                                     'reviewers': [{'reviewer': {'login': 'reihl'}}]}]},
            'environments/father-create/deployment-branch-policies': {
                'total_count': 1, 'branch_policies': [{'name': 'master', 'type': 'branch'}]}}
    data['actions/runs/99001/jobs?per_page=100'] = {'total_count': 2, 'jobs': [
        {'name': 'plan / prepare', 'status': 'completed', 'conclusion': 'success', 'steps': [
            {'name': 'Fixed read-only source preparation', 'status': 'completed', 'conclusion': 'success'}]},
        {'name': 'upload / source', 'status': 'completed', 'conclusion': 'skipped', 'steps': []}]}
    data['actions/workflows/protected-source-approval.yml/runs?event=workflow_dispatch&per_page=100&created=%3E%3D1970-01-01T00:01:00Z'] = {'total_count': 1, 'workflow_runs': [dict(run, id=99002)]}
    return c, e, data


@pytest.mark.parametrize('mode', ['plan', 'run'])
def test_valid_separate_plan_or_run(mode):
    c, e, data = fixture(mode)
    assert p.validate(e, data.__getitem__, lambda: 200) == (c, mode)


@pytest.mark.parametrize('key,value', [('GITHUB_ACTOR', 'ZZ-other'),
    ('GITHUB_TRIGGERING_ACTOR', 'ZZ-other'), ('GITHUB_REF', 'refs/heads/ZZ-other'),
    ('GITHUB_RUN_ATTEMPT', '2'), ('GITHUB_EVENT_NAME', 'push'), ('GITHUB_REPOSITORY', 'ZZ/ZZ'),
    ('GITHUB_SHA', 'c' * 40), ('SOURCE_EXECUTOR_SHA', 'bad'), ('SOURCE_CONFIG_SHA256', 'c' * 64),
    ('SOURCE_MODE', 'details-repair'), ('SOURCE_CONFIRM', 'UPLOAD_SOURCES'),
    ('SOURCE_PLAN_RUN_ID', '99001'), ('GITHUB_RUN_ID', '../ZZ')])
def test_dispatch_envelope_gates(key, value):
    _, e, data = fixture(); e[key] = value
    with pytest.raises((p.Blocked, KeyError)): p.validate(e, data.__getitem__, lambda: 200)


@pytest.mark.parametrize('key,value', [('schema', True), ('private_repo_url', 'https://ZZ.invalid/ZZ.git'),
    ('private_ref', '../ZZ'), ('private_ref', '-ZZ'), ('private_expect_sha', 'bad'),
    ('manifest_path', '../ZZ.yaml'), ('manifest_path', 'ZZ;ZZ.yaml'), ('recipient', 'ZZ')])
def test_package_values_rejected_even_with_correct_hash(key, value):
    c, _, _ = fixture(); c[key] = value; raw = p.canonical(c)
    with pytest.raises(p.Blocked): p.configuration(raw, hashlib.sha256(raw).hexdigest())


@pytest.mark.parametrize('key,value', [('status', 'in_progress'), ('conclusion', 'failure'),
    ('event', 'push'), ('run_attempt', 2), ('actor', {'login': 'ZZ-other'}),
    ('triggering_actor', {'login': 'ZZ-other'}), ('head_sha', 'c' * 40), ('head_branch', 'ZZ-other'),
    ('path', '.github/workflows/ZZ-other.yml'), ('workflow_id', 123),
    ('display_title', 'ZZ-wrong-package'), ('updated_at', '1970-01-03T00:00:00Z')])
def test_prior_plan_bound_to_exact_successful_package(key, value):
    _, e, data = fixture('run'); data['actions/runs/99001'][key] = value
    with pytest.raises(p.Blocked): p.validate(e, data.__getitem__, lambda: 200)


@pytest.mark.parametrize('clock', [99, 86501])
def test_prior_plan_not_future_or_expired(clock):
    _, e, data = fixture('run')
    with pytest.raises(p.Blocked): p.validate(e, data.__getitem__, lambda: clock)


@pytest.mark.parametrize('prior_id', ['', '99002', '../ZZ'])
def test_run_requires_distinct_plan_id(prior_id):
    _, e, data = fixture('run'); e['SOURCE_PLAN_RUN_ID'] = prior_id
    with pytest.raises(p.Blocked): p.validate(e, data.__getitem__, lambda: 200)


@pytest.mark.parametrize('key,value', [('head_sha', 'c' * 40), ('event', 'push'), ('run_attempt', 2),
    ('actor', {'login': 'ZZ-other'}), ('triggering_actor', {'login': 'ZZ-other'}),
    ('path', 'ZZ-other'), ('head_branch', 'ZZ-other'), ('display_title', 'ZZ-other')])
def test_current_run_independently_bound(key, value):
    _, e, data = fixture(); data['actions/runs/99002'][key] = value
    with pytest.raises(p.Blocked): p.validate(e, data.__getitem__, lambda: 200)


@pytest.mark.parametrize('change', ['bypass', 'self', 'reviewer', 'branch', 'branchcount', 'policy'])
def test_human_environment_protection_required(change):
    _, e, data = fixture(); env = data['environments/father-create']; branches = data['environments/father-create/deployment-branch-policies']
    if change == 'bypass': env['can_admins_bypass'] = True
    if change == 'self': env['protection_rules'][0]['prevent_self_review'] = False
    if change == 'reviewer': env['protection_rules'][0]['reviewers'][0]['reviewer']['login'] = 'ZZ-other'
    if change == 'branch': branches['branch_policies'][0]['name'] = 'ZZ-other'
    if change == 'branchcount': branches['total_count'] = 2
    if change == 'policy': env['deployment_branch_policy']['protected_branches'] = True
    with pytest.raises(p.Blocked): p.validate(e, data.__getitem__, lambda: 200)


@pytest.mark.parametrize('mode,status', [('plan', 0), ('run', 0), ('run', 1)])
def test_real_envelope_to_container_boundary_encrypted_output(tmp_path, mode, status):
    c, e, data = fixture(mode); e['SOURCE_TEMP'] = str(tmp_path / 'ZZ-out'); calls = []
    def call(args, **kwargs):
        calls.append((args, kwargs))
        if args[0] == 'docker':
            kwargs['stdout'].write(b'ZZ-private output')
            if mode == 'plan': (tmp_path / 'ZZ-out/plan/report.json').write_text('{"ZZ":true}')
        return SimpleNamespace(returncode=status if args[0] == 'docker' else 0)
    if status:
        with pytest.raises(p.Blocked): p.execute(e, data.__getitem__, lambda: 200, call)
    else: assert p.execute(e, data.__getitem__, lambda: 200, call)
    assert calls[0][0][0] == 'age'
    docker = next(args for args, _ in calls if args[0] == 'docker')
    assert p.IMAGE in docker and '--token-file' in docker and '--manifest' in docker
    assert c['private_expect_sha'] in ' '.join(docker)
    assert not any('ZZ-tree-secret' in x or 'ZZ-geni-secret' in x for x in docker)
    assert ('YES' in docker) == (mode == 'run')
    assert any(args[0] == 'age' and 'source-output.age' in ' '.join(args) for args, _ in calls)
    assert any('source-plan.age' in ' '.join(args) for args, _ in calls) == (mode == 'plan')


def test_failed_encryption_preflight_prevents_container(tmp_path):
    _, e, data = fixture(); e['SOURCE_TEMP'] = str(tmp_path / 'ZZ-out'); calls = []
    def call(args, **kwargs):
        calls.append(args); raise subprocess.CalledProcessError(1, args)
    with pytest.raises(subprocess.CalledProcessError): p.execute(e, data.__getitem__, lambda: 200, call)
    assert len(calls) == 1 and calls[0][0] == 'age'


def test_main_never_prints_external_exception(monkeypatch, capsys):
    monkeypatch.setattr(p, 'execute', lambda *_: (_ for _ in ()).throw(ValueError('ZZ-secret-data')))
    assert p.main() == 1
    assert 'ZZ-secret-data' not in capsys.readouterr().out


def test_workflow_gate_and_original_route_unchanged():
    root = Path(__file__).resolve().parents[1]
    # 2026-11-24 (one-click wrappers): geni-upload.yml gains workflow_call (hash bumped); gate unchanged.
    # 2026-12-02: hash bumped after 93dc6bc changed the gate: run mode now
    # deploys to the geni-upload-write environment (required reviewer: reihl).
    # 2026-11-24 (#846, manager repair): hash bumped again; the custody-preflight
    # step now also receives GENI_ACCESS_TOKEN for the live owner binding on the
    # upload-ready path. #872 updates only the qualified image pin; gate/routes unchanged.
    # Dec 22: pin the reviewed one-shot input to the existing protected RUN; wrappers unchanged.
    # Dec 30: hash bumped for the qualified image pin only (release commit on #999);
    # gate, routes and wrappers unchanged.
    # Dec 31: the pin now hashes the workflow with the qualified IMAGE line
    # normalised, so a release that changes only that digest no longer bumps it.
    # Gate, routes and wrappers are still pinned exactly, which is what this
    # test exists to protect; the image digest is checked against the
    # descriptor by the release tests instead.
    workflow = (root / '.github/workflows/geni-upload.yml').read_text()
    normalised = re.sub(r'(?m)^(\s*IMAGE:\s*ghcr\.io/reihlinstinct/geni-uploader@sha256:)[0-9a-f]{64}\s*$',
                        r'\1<PIN>', workflow)
    assert '<PIN>' in normalised
    assert hashlib.sha256(normalised.encode()).hexdigest() == 'f8e3c9c70dce6246766f4186d81263ea8d9537adb4639dcbdd696a1319d6a243'
    s = (root / '.github/workflows/protected-source-executor.yml').read_text()
    for gate in ['environment: father-create', 'github.sha == inputs.executor_sha',
                 'github.run_attempt == 1', "github.actor == 'reihlinstinct'",
                 "github.triggering_actor == 'reihlinstinct'", 'UPLOAD_SOURCES',
                 'PROTECTED_SOURCE_PACKAGE_JSON_V2', 'persist-credentials: false',
                 'retention-days: 1', 'if: always()']:
        assert gate in s
    assert 'workflow_dispatch:' not in s and 'workflow_call:' in s
    assert 'GENI_ACCESS_TOKEN' not in s and 'GENI_OAUTH_REFRESH_BUNDLE' not in s
    caller = (root / p.WORKFLOW).read_text()
    assert 'group: geni-upload' in caller and 'cancel-in-progress: false' in caller
    assert 'environment:' not in caller and 'steps:' not in caller
    assert 'uses: ./.github/workflows/protected-source-executor.yml' in caller
    assert 'PRIMARY_SOURCE_TOKEN: ${{ secrets.GENI_ACCESS_TOKEN }}' in caller
    assert 'PRIMARY_SOURCE_BUNDLE: ${{ secrets.GENI_OAUTH_REFRESH_BUNDLE }}' in caller
    g = (root / '.github/workflows/geni-upload.yml').read_text()
    assert g.index('custody_preflight') < g.index('Run the pinned container')


@pytest.mark.parametrize('state', ['queued', 'in_progress', 'completed', 'waiting'])
def test_one_upload_per_plan_even_failed_or_rejected(state):
    _, e, data = fixture('run')
    history = next(v for k, v in data.items() if '/runs?' in k)
    history['workflow_runs'].append(dict(data['actions/runs/99002'], id=99003, status=state))
    history['total_count'] += 1
    with pytest.raises(p.Blocked): p.validate(e, data.__getitem__, lambda: 200)


@pytest.mark.parametrize('count', [99, 100])
def test_history_truncation_or_limit_blocks(count):
    _, e, data = fixture('run'); history = next(v for k, v in data.items() if '/runs?' in k)
    history['total_count'] = count
    with pytest.raises(p.Blocked): p.validate(e, data.__getitem__, lambda: 200)


@pytest.mark.parametrize('path', ['environments/father-create-x', 'environments/father-create/secrets',
                                  'actions/runs/1/other', 'actions/runs/../ZZ', 'ZZ'])
def test_github_path_allowlist_exact(path):
    with pytest.raises(p.Blocked): p.github_get('ZZ-token', path)


RUN_GATE = """${{ github.repository == 'reihlinstinct/geni-uploader' && github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/master' && github.sha == inputs.executor_sha && github.actor == 'reihlinstinct' && github.triggering_actor == 'reihlinstinct' && github.run_attempt == 1 && inputs.mode == 'run' && inputs.confirm == 'UPLOAD_SOURCES' && inputs.plan_run_id != '' }}"""

EXPECTED_GATE = """${{ github.repository == 'reihlinstinct/geni-uploader' && github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/master' && github.sha == inputs.executor_sha && github.actor == 'reihlinstinct' && github.triggering_actor == 'reihlinstinct' && github.run_attempt == 1 && ((inputs.mode == 'plan' && inputs.confirm == 'PLAN_SOURCES' && inputs.plan_run_id == '') || (inputs.mode == 'run' && inputs.confirm == 'UPLOAD_SOURCES' && inputs.plan_run_id != '')) }}"""


def normalize_expression(value):
    # GitHub single-quoted strings escape a quote by doubling it. Tokenize
    # strings intact, then discard whitespace only between those tokens.
    tokens = re.findall(r"'(?:[^']|'')*'|[^']+", value)
    return ''.join(token if token.startswith("'") else re.sub(r'\s+', '', token)
                   for token in tokens)


def check_workflow_contract(workflow):
    job = workflow['jobs']['source']
    # Exact token expression, allowing whitespace only. A redundant true OR,
    # weakened operator, changed operand or grouping cannot keep this contract.
    assert normalize_expression(job['if']) == normalize_expression(RUN_GATE)
    assert job['environment'] == 'father-create'
    artifacts = [step for candidate in workflow['jobs'].values()
                 for step in candidate['steps']
                 if step.get('uses', '').lower().startswith('actions/upload-artifact@')]
    assert len(artifacts) == 1
    assert [step['with']['path'] for step in artifacts] == [
        '${{ runner.temp }}/protected-source/encrypted/*.age']
    for name, value in workflow['jobs'].items():
        if re.search(r'secrets[.\[]', json.dumps(value)):
            assert name == 'source' and value['environment'] == 'father-create'
    step = next(x for x in job['steps'] if 'SOURCE_PACKAGE_JSON' in x.get('env', {}))
    assert step['env']['SOURCE_PACKAGE_JSON'] == (
        "${{ secrets[inputs.separate_package && 'SEPARATE_SOURCE_RUN_PACKAGE_JSON' || 'PROTECTED_SOURCE_PACKAGE_JSON_V2'] }}"
    )
    assert step['env']['SOURCE_TREE_PAT'] == "${{ secrets[inputs.separate_package && 'SEPARATE_SOURCE_RUN_TREE_PAT' || 'FAMILY_TREE_PAT'] }}"
    assert step['env']['PRIMARY_SOURCE_TOKEN'] == '${{ secrets.PRIMARY_SOURCE_TOKEN }}'
    assert step['env']['PRIMARY_SOURCE_BUNDLE'] == '${{ secrets.PRIMARY_SOURCE_BUNDLE }}'


def workflow_fixture():
    import yaml
    return yaml.safe_load((Path(__file__).resolve().parents[1] / '.github/workflows/protected-source-executor.yml').read_text())


def test_parsed_workflow_exact_dispatch_expression_and_all_artifacts():
    check_workflow_contract(workflow_fixture())


@pytest.mark.parametrize('mutation', ['true_or', 'and_to_or',
    'repository', 'event', 'ref', 'executor', 'actor', 'triggering_actor', 'attempt',
    'run_mode', 'run_confirm', 'required_plan_id'])
def test_workflow_gate_negative_mutations_killed(mutation):
    workflow = workflow_fixture(); gate = workflow['jobs']['source']['if']
    replacements = {
        'true_or': ('${{', '${{ true ||'), 'and_to_or': (' && ', ' || '),
        'or_to_and': (' || ', ' && '), 'ungroup': ("&& ((inputs.mode", "&& (inputs.mode"),
        'repository': ("github.repository == 'reihlinstinct/geni-uploader'", 'true'),
        'event': ("github.event_name == 'workflow_dispatch'", 'true'),
        'ref': ("github.ref == 'refs/heads/master'", 'true'),
        'executor': ('github.sha == inputs.executor_sha', 'true'),
        'actor': ("github.actor == 'reihlinstinct'", 'true'),
        'triggering_actor': ("github.triggering_actor == 'reihlinstinct'", 'true'),
        'attempt': ('github.run_attempt == 1', 'true'),
        'plan_mode': ("inputs.mode == 'plan'", 'true'),
        'plan_confirm': ("inputs.confirm == 'PLAN_SOURCES'", 'true'),
        'empty_plan_id': ("inputs.plan_run_id == ''", 'true'),
        'run_mode': ("inputs.mode == 'run'", 'true'),
        'run_confirm': ("inputs.confirm == 'UPLOAD_SOURCES'", 'true'),
        'required_plan_id': ("inputs.plan_run_id != ''", 'true')}
    before, after = replacements[mutation]; assert before in gate
    workflow['jobs']['source']['if'] = gate.replace(before, after, 1)
    with pytest.raises(AssertionError): check_workflow_contract(workflow)


@pytest.mark.parametrize('mutation', ['second_plaintext', 'second_encrypted', 'plaintext_path',
                                     'extra_plaintext_path', 'other_job_plaintext'])
def test_all_artifact_negative_mutations_killed(mutation):
    workflow = workflow_fixture(); steps = workflow['jobs']['source']['steps']
    artifact = next(step for step in steps if step.get('uses', '').lower().startswith('actions/upload-artifact@'))
    if mutation in ('second_plaintext', 'second_encrypted', 'other_job_plaintext'):
        extra = copy.deepcopy(artifact)
        if mutation != 'second_encrypted': extra['with']['path'] = '${{ runner.temp }}/protected-source/raw.log'
        if mutation == 'other_job_plaintext': workflow['jobs']['ZZ-other'] = {'steps': [extra]}
        else: steps.append(extra)
    elif mutation == 'plaintext_path': artifact['with']['path'] = '${{ runner.temp }}/protected-source/raw.log'
    else: artifact['with']['path'] += '\n${{ runner.temp }}/protected-source/raw.log'
    with pytest.raises(AssertionError): check_workflow_contract(workflow)


def test_full_history_page_blocks_even_when_length_matches():
    _, e, data = fixture('run'); history = next(v for k, v in data.items() if '/runs?' in k)
    history['total_count'] = 100
    history['workflow_runs'] = [{'id': n, 'display_title': 'ZZ-other-plan'} for n in range(100)]
    with pytest.raises(p.Blocked): p.validate(e, data.__getitem__, lambda: 200)


@pytest.mark.parametrize('before,after', [("'PLAN_SOURCES'", "' PLAN_SOURCES'"),
    ("'PLAN_SOURCES'", "'PLAN_SOURCES '"), ("''", "' '"),
    ("'refs/heads/master'", "'refs/heads/ master'"),
    ("'reihlinstinct/geni-uploader'", "'reihlinstinct/ geni-uploader'")])
def test_literal_whitespace_mutations_killed(before, after):
    workflow = workflow_fixture(); gate = workflow['jobs']['source']['if']
    if before not in gate:
        return
    workflow['jobs']['source']['if'] = gate.replace(before, after, 1)
    with pytest.raises(AssertionError): check_workflow_contract(workflow)


def test_normalizer_preserves_escaped_quote_and_literal_spaces():
    assert normalize_expression("  x == ' ZZ it''s  here '  ") == "x==' ZZ it''s  here '"
    assert normalize_expression("x == 'a b'") != normalize_expression("x == 'ab'")
    workflow = workflow_fixture(); workflow['jobs']['source']['if'] = RUN_GATE.replace(' && ', '  &&  \n')
    check_workflow_contract(workflow)


@pytest.mark.parametrize('action', ['Actions/Upload-Artifact@ZZ', 'ACTIONS/UPLOAD-ARTIFACT@ZZ',
                                   'actions/Upload-Artifact@ZZ'])
def test_mixed_case_second_plaintext_artifact_killed(action):
    workflow = workflow_fixture()
    workflow['jobs']['source']['steps'].append({'uses': action,
        'with': {'path': '${{ runner.temp }}/protected-source/raw.log'}})
    with pytest.raises(AssertionError): check_workflow_contract(workflow)


@pytest.mark.parametrize('kind', ['empty_token', 'empty_bundle', 'legacy', 'null_attestation',
    'custody', 'pending', 'wrong_owner', 'malformed', 'contradiction', 'oversize'])
def test_ready_pair_fails_closed_before_any_effect(kind, tmp_path, monkeypatch):
    _, e, data = fixture(); e['SOURCE_TEMP'] = str(tmp_path / 'ZZ-output')
    bundle = json.loads(e['PRIMARY_SOURCE_BUNDLE'])
    if kind == 'empty_token': e['PRIMARY_SOURCE_TOKEN'] = ''
    if kind == 'empty_bundle': e['PRIMARY_SOURCE_BUNDLE'] = ''
    if kind == 'legacy': bundle.pop('owner_attestation')
    if kind == 'null_attestation': bundle['owner_attestation'] = None
    if kind == 'custody': bundle['owner_attestation'].update(policy_version='pinned-primary-custody-v1', upload_ready=False, credential_storage_only=True)
    if kind == 'pending': bundle['pending_access_token'] = 'ZZ-pending'
    if kind == 'wrong_owner': monkeypatch.setattr(p.custody, 'live_owner', lambda _: 'profile-' + '99102')
    if kind == 'contradiction': bundle['owner_attestation']['credential_storage_only'] = True
    if kind not in ('empty_bundle',): e['PRIMARY_SOURCE_BUNDLE'] = json.dumps(bundle)
    if kind == 'malformed': e['PRIMARY_SOURCE_BUNDLE'] = '{'
    if kind == 'oversize': e['PRIMARY_SOURCE_BUNDLE'] = 'Z' * 65537
    # A valid old environment token/bundle must never rescue missing aliases.
    e['GENI_ACCESS_TOKEN'] = 'ZZ-old-secret'; e['GENI_OAUTH_REFRESH_BUNDLE'] = ready_bundle()
    calls = []
    with pytest.raises((p.Blocked, ValueError)):
        p.execute(e, data.__getitem__, lambda: 200, lambda *a, **k: calls.append(a))
    assert calls == [] and not Path(e['SOURCE_TEMP']).exists()


def test_same_unchanged_alias_token_checked_and_mounted(tmp_path, monkeypatch):
    _, e, data = fixture(); e['SOURCE_TEMP'] = str(tmp_path / 'ZZ-out'); seen = []
    monkeypatch.setattr(p.custody, 'live_owner', lambda token: seen.append(token) or 'profile-' + '99101')
    def call(args, **kwargs):
        if args[0] == 'docker':
            assert (Path(e['SOURCE_TEMP']) / 'geni-token').read_text() == e['PRIMARY_SOURCE_TOKEN']
        return SimpleNamespace(returncode=0)
    assert p.execute(e, data.__getitem__, lambda: 200, call)
    assert seen == [e['PRIMARY_SOURCE_TOKEN']]


def test_reusable_exact_contract_and_no_other_caller():
    import yaml
    root = Path(__file__).resolve().parents[1]
    caller = yaml.safe_load((root / p.WORKFLOW).read_text()); job = caller['jobs']['upload']
    assert set(caller['jobs']) == {'upload', 'plan'}
    assert set(job) == {'if', 'uses', 'with', 'secrets'}
    assert job['uses'] == './.github/workflows/protected-source-executor.yml'
    assert normalize_expression(job['if']) == normalize_expression(
        RUN_GATE.replace("inputs.mode == 'run' &&", "inputs.mode == 'run' && !inputs.isolated_plan &&"))
    assert job['secrets'] == {'PRIMARY_SOURCE_TOKEN': '${{ secrets.GENI_ACCESS_TOKEN }}',
        'PRIMARY_SOURCE_BUNDLE': '${{ secrets.GENI_OAUTH_REFRESH_BUNDLE }}',
        'PROTECTED_SOURCE_PACKAGE_JSON_V2': '${{ secrets.PROTECTED_SOURCE_PACKAGE_JSON_V2 }}',
        'FAMILY_TREE_PAT': '${{ secrets.FAMILY_TREE_PAT }}'}
    flow = workflow_fixture(); on = flow.get('on', flow.get(True))
    assert set(on) == {'workflow_call'}
    assert set(on['workflow_call']['secrets']) == set(job['secrets'])
    assert all(x == {'required': True} for x in on['workflow_call']['secrets'].values())
    for f in (root / '.github/workflows').glob('*.yml'):
        if f.name != Path(p.WORKFLOW).name:
            assert 'uses: ./.github/workflows/protected-source-executor.yml' not in f.read_text()


@pytest.mark.parametrize('state', ['skipped', 'failure', 'cancelled', None])
@pytest.mark.parametrize('scope', ['job', 'step'])
def test_prior_success_without_completed_preparation_refused(state, scope):
    _, e, data = fixture('run')
    job = data['actions/runs/99001/jobs?per_page=100']['jobs'][0]
    target = job if scope == 'job' else job['steps'][0]
    target['conclusion'] = state
    with pytest.raises(p.Blocked): p.validate(e, data.__getitem__, lambda: 200)


@pytest.mark.parametrize('kind', ['empty', 'duplicate', 'missing_step', 'over_limit', 'truncated'])
def test_prior_job_proof_failclosed(kind):
    _, e, data = fixture('run'); jobs = data['actions/runs/99001/jobs?per_page=100']
    if kind == 'empty': jobs.update(total_count=0, jobs=[])
    if kind == 'duplicate': jobs['jobs'].append(copy.deepcopy(jobs['jobs'][0])); jobs['total_count'] += 1
    if kind == 'missing_step': jobs['jobs'][0]['steps'] = []
    if kind == 'over_limit': jobs['total_count'] = 100
    if kind == 'truncated': jobs['total_count'] = 3
    with pytest.raises(p.Blocked): p.validate(e, data.__getitem__, lambda: 200)


@pytest.mark.parametrize('key,value', [('SOURCE_MODE', 'run'), ('SOURCE_CONFIRM', 'UPLOAD_SOURCES'),
    ('SOURCE_PLAN_RUN_ID', '99001'), ('GENI_UPLOAD_E2E', '1'), ('GENI_UPLOAD_ACTION', 'run')])
def test_plan_entrypoint_refuses_ambient_write_overrides(key, value):
    _, e, data = fixture(); e[key] = value
    with pytest.raises(p.Blocked): p.execute_plan(e, data.__getitem__, lambda: 200)


def test_fixed_plan_end_to_end_no_deployment_or_upload_command(tmp_path):
    _, e, data = fixture(); e['SOURCE_TEMP'] = str(tmp_path / 'ZZ-plan'); calls = []
    for key in ('SOURCE_MODE', 'SOURCE_CONFIRM', 'SOURCE_PLAN_RUN_ID'): e.pop(key)
    def call(args, **kwargs):
        calls.append(args)
        if args[0] == 'docker':
            assert args[-3:] == ['plan', '--manifest', 'ZZ/ZZ-manifest.yaml']
            assert '--confirm' not in args and 'YES' not in args and 'run' not in args[2:]
            report = p.plan_report.report('plan'); report['complete'] = True
            report['checks'] = dict.fromkeys(p.plan_report.CHECKS, 'pass')
            (Path(e['SOURCE_TEMP']) / 'plan/report.json').write_text(json.dumps(report))
        return SimpleNamespace(returncode=0)
    assert p.execute_plan(e, data.__getitem__, lambda: 200, call)
    assert sum(args[0] == 'docker' for args in calls) == 1
    assert all(args[0] in ('docker', 'age') for args in calls)


def test_plan_only_workflow_contract():
    import yaml
    root = Path(__file__).resolve().parents[1]
    flow = yaml.safe_load((root / '.github/workflows/source-plan-executor.yml').read_text())
    on = flow.get('on', flow.get(True)); assert set(on) == {'workflow_call'}
    assert set(on['workflow_call']['inputs']) == {'executor_sha', 'config_sha256', 'isolated_plan', 'separate_package'}
    assert on['workflow_call']['secrets'] == {
        'PRIMARY_SOURCE_TOKEN': {'required': True},
        'PRIMARY_SOURCE_BUNDLE': {'required': True},
        'SOURCE_PLAN_PACKAGE_JSON': {'required': True},
        'FAMILY_TREE_PAT': {'required': False},
        'FAMILY_TREE_PLAN_SSH_KEY': {'required': False},
    }
    job = flow['jobs']['prepare']; assert 'environment' not in job
    text = json.dumps(flow)
    assert 'UPLOAD_SOURCES' not in text and 'GENI_ACCESS_TOKEN' not in text
    step = next(x for x in job['steps'] if x.get('name') == 'Fixed read-only source preparation')
    assert step['run'].endswith('protected_source_approval --plan-only\n')
    assert 'SOURCE_MODE' not in step['env'] and 'SOURCE_CONFIRM' not in step['env']
    assert step['env']['SOURCE_PACKAGE_JSON'] == '${{ secrets.SOURCE_PLAN_PACKAGE_JSON }}'
    caller = yaml.safe_load((root / p.WORKFLOW).read_text())
    assert "inputs.mode == 'plan'" in caller['jobs']['plan']['if']
    assert "inputs.mode == 'run'" in caller['jobs']['upload']['if']
    assert 'mode' not in caller['jobs']['plan']['with']


@pytest.mark.parametrize('kind', ['missing', 'incomplete', 'failed', 'wrong_mode'])
def test_plan_semantic_report_required_not_just_process_zero(kind, tmp_path):
    _, e, data = fixture(); e['SOURCE_TEMP'] = str(tmp_path / 'ZZ-plan')
    def call(args, **kwargs):
        if args[0] == 'docker' and kind != 'missing':
            report = p.plan_report.report('plan'); report['complete'] = kind != 'incomplete'
            report['checks'] = dict.fromkeys(p.plan_report.CHECKS, 'pass')
            if kind == 'failed': report['checks']['identity'] = 'fail'
            if kind == 'wrong_mode': report['mode'] = 'details-plan'
            (Path(e['SOURCE_TEMP']) / 'plan/report.json').write_text(json.dumps(report))
        return SimpleNamespace(returncode=0)
    with pytest.raises((p.Blocked, FileNotFoundError)):
        p.execute_plan(e, data.__getitem__, lambda: 200, call)


def test_plan_caller_predicate_exact_and_secrets_no_inherit():
    import yaml
    root = Path(__file__).resolve().parents[1]
    flow = yaml.safe_load((root / p.WORKFLOW).read_text()); job = flow['jobs']['plan']
    expected = RUN_GATE.replace("inputs.mode == 'run'", "inputs.mode == 'plan'").replace("'UPLOAD_SOURCES'", "'PLAN_SOURCES'").replace("inputs.plan_run_id != ''", "inputs.plan_run_id == ''").replace("inputs.mode == 'plan' &&", "inputs.mode == 'plan' && !(inputs.separate_package && inputs.isolated_plan) &&")
    assert normalize_expression(job['if']) == normalize_expression(expected)
    assert job['uses'] == './.github/workflows/source-plan-executor.yml'
    expect = {'PRIMARY_SOURCE_TOKEN': '${{ secrets.GENI_ACCESS_TOKEN }}',
              'PRIMARY_SOURCE_BUNDLE': '${{ secrets.GENI_OAUTH_REFRESH_BUNDLE }}'}
    for old, isolated, separate in (
        ('SOURCE_PLAN_PACKAGE_JSON', 'ISOLATED_SOURCE_PLAN_PACKAGE_JSON', 'SEPARATE_SOURCE_PLAN_PACKAGE_JSON'),
        ('FAMILY_TREE_PAT', 'ISOLATED_SOURCE_PLAN_TREE_PAT', 'SEPARATE_SOURCE_PLAN_TREE_PAT'),
    ):
        expect[old] = f"${{{{ secrets[inputs.separate_package && '{separate}' || inputs.isolated_plan && '{isolated}' || '{old}'] }}}}"
    expect['FAMILY_TREE_PLAN_SSH_KEY'] = (
        "${{ !inputs.separate_package && secrets[inputs.isolated_plan && 'ISOLATED_SOURCE_PLAN_SSH_KEY' || 'FAMILY_TREE_PLAN_SSH_KEY'] || '' }}"
    )
    assert job['secrets'] == expect
    assert job['with']['isolated_plan'] == '${{ inputs.isolated_plan }}'
    assert not any('ISOLATED_SOURCE_PLAN' in v for v in flow['jobs']['upload']['secrets'].values())
    assert 'FAMILY_TREE_PLAN_SSH_KEY' not in flow['jobs']['upload']['secrets']
    assert 'environment' not in job


@pytest.mark.parametrize(('isolated', 'package', 'pat', 'ssh', 'allowed'), [
    ('true', '', 'ZZ-private-read', '', False),
    ('true', 'ZZ-package', '', '', False),
    ('true', 'ZZ-package', 'ZZ-private-read', '', True),
    ('true', 'ZZ-package', '', 'ZZ-private-read', True),
    ('false', '', '', '', True),
])
def test_isolated_plan_preflight_before_executor(isolated, package, pat, ssh, allowed):
    import yaml
    root = Path(__file__).resolve().parents[1]
    flow = yaml.safe_load((root / '.github/workflows/source-plan-executor.yml').read_text())
    step = next(x for x in flow['jobs']['prepare']['steps'] if x.get('name') == 'Fixed read-only source preparation')
    before, _ = step['run'].split('PYTHONPATH=src ', 1)
    result = subprocess.run(['bash', '-s'], input=before, text=True, capture_output=True, check=False,
                            env={'SOURCE_ISOLATED_PLAN': isolated, 'SOURCE_PACKAGE_JSON': package,
                                 'SOURCE_TREE_PAT': pat, 'SOURCE_PLAN_SSH_KEY': ssh})
    assert (result.returncode == 0) is allowed
    if not allowed:
        assert result.stdout.strip() == 'isolated source plan setup missing'


@pytest.mark.parametrize('failed_path,last_stage', [
    ('actions/runs/99002', 'current-run-metadata:start'),
    ('environments/father-create', 'environment-protection:start'),
    ('environments/father-create/deployment-branch-policies', 'environment-branch-policy:start'),
])
def test_fixed_metadata_checkpoints_stop_before_credential_access(
        tmp_path, monkeypatch, capsys, failed_path, last_stage):
    _, env, data = fixture()
    env['SOURCE_TEMP'] = str(tmp_path / 'ZZ-out')
    def get(path):
        if path == failed_path:
            raise RuntimeError('ZZ-private-exception-body-token')
        return data[path]
    monkeypatch.setattr(p, 'ready_primary_pair', lambda _: pytest.fail('credential gate reached'))
    with pytest.raises(RuntimeError):
        p.execute_plan(env, get, lambda: 200,
                       lambda *_a, **_k: pytest.fail('container or encryption reached'))
    output = capsys.readouterr().out
    assert output.splitlines()[-1] == 'source-gate: ' + last_stage
    assert 'ZZ-private' not in output
    assert not (tmp_path / 'ZZ-out').exists()


@pytest.mark.parametrize('failure,last_stage', [
    ('shape', 'primary-pair-shape:start'),
    ('attestation', 'readiness-enabled:start'),
    ('binding', 'primary-final-custody-owner-binding:refuse:unclassified_refusal'),
])
def test_fixed_primary_checkpoints_preserve_fail_closed_boundaries(
        tmp_path, monkeypatch, capsys, failure, last_stage):
    _, env, data = fixture()
    env['SOURCE_TEMP'] = str(tmp_path / 'ZZ-out')
    if failure == 'shape':
        env['PRIMARY_SOURCE_BUNDLE'] = 'ZZ-private-malformed'
    elif failure == 'attestation':
        bundle = json.loads(env['PRIMARY_SOURCE_BUNDLE'])
        bundle['owner_attestation']['upload_ready'] = False
        env['PRIMARY_SOURCE_BUNDLE'] = json.dumps(bundle)
    else:
        monkeypatch.setattr(p.custody, 'verdict', lambda *_a: (3, 'ZZ-private-verdict'))
    with pytest.raises((p.Blocked, ValueError)):
        p.execute_plan(env, data.__getitem__, lambda: 200,
                       lambda *_a, **_k: pytest.fail('container or encryption reached'))
    output = capsys.readouterr().out
    assert output.splitlines()[-1] == 'source-gate: ' + last_stage
    assert 'ZZ-private' not in output
    assert 'container:start' not in output
    assert not (tmp_path / 'ZZ-out').exists()


def test_main_never_prints_hostile_exception_or_verdict(monkeypatch, capsys):
    monkeypatch.setattr(p.sys, 'argv', ['ZZ-runner', '--plan-only'])
    def fail(*_args, **_kwargs):
        print('source-gate: environment-protection:start')
        raise RuntimeError('ZZ-private-exception-secret-url-body')
    monkeypatch.setattr(p, 'execute_plan', fail)
    assert p.main() == 1
    assert capsys.readouterr().out.splitlines() == [
        'source-gate: environment-protection:start',
        'source operation stopped; inspect encrypted evidence; no retry']


def test_checkpoint_output_is_literal_only():
    import ast
    tree = ast.parse(Path(p.__file__).read_text())
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Name) and node.func.id == 'print']
    assert calls
    for call in calls:
        assert len(call.args) == 1 and not call.keywords
        assert isinstance(call.args[0], ast.Constant)
        assert type(call.args[0].value) is str


@pytest.mark.parametrize('change,last_stage', [
    ('missing', 'readiness-object:start'),
    ('policy', 'readiness-policy:start'),
    ('storage', 'readiness-not-storage-only:start'),
    ('enabled', 'readiness-enabled:start'),
])
def test_readiness_subgates_are_value_free_and_fail_closed(monkeypatch, capsys, change, last_stage):
    _, env, _ = fixture()
    bundle = json.loads(env['PRIMARY_SOURCE_BUNDLE'])
    if change == 'missing':
        del bundle['owner_attestation']
    elif change == 'policy':
        bundle['owner_attestation']['policy_version'] = 'ZZ-private-policy'
    elif change == 'storage':
        bundle['owner_attestation']['credential_storage_only'] = True
    else:
        bundle['owner_attestation']['upload_ready'] = 'ZZ-private-flag'
    env['PRIMARY_SOURCE_BUNDLE'] = json.dumps(bundle)
    monkeypatch.setattr(p.custody, 'verdict', lambda *_a: pytest.fail('owner binding reached'))
    with pytest.raises(p.Blocked):
        p.ready_primary_pair(env)
    output = capsys.readouterr().out
    assert output.splitlines()[-1] == 'source-gate: ' + last_stage
    assert 'ZZ-private' not in output
    assert 'primary-readiness-attestation:pass' not in output


@pytest.mark.parametrize('mode', ['plan', 'run'])
@pytest.mark.parametrize('diagnostic,reason', [
    ('custody-preflight: refuse (owner binding lookup failed)', 'owner_lookup_failed'),
    ('custody-preflight: refuse (access token owner does not match attested owner)', 'owner_mismatch'),
    ('custody-preflight: refuse (bundle write transaction is not final)', 'bundle_not_final'),
    ('custody-preflight: refuse (bundle fields are not the exact final form)', 'bundle_fields_invalid'),
    ('custody-preflight: refuse (attestation shape is not the reviewed form)', 'attestation_shape_invalid'),
    ('custody-preflight: refuse (attestation owner node is malformed)', 'attestation_owner_invalid'),
    ('custody-preflight: refuse (attestation merge status is not a known value)', 'attestation_merge_status_invalid'),
    ('custody-preflight: refuse (attestation observation time is not a valid past timestamp)', 'attestation_time_invalid'),
    ('ZZ-private-verdict token owner secret', 'unclassified_refusal'),
    ('custody-preflight: refuse (owner binding lookup failed)\nZZ-private-injection', 'unclassified_refusal'),
    (None, 'unclassified_refusal'),
    ({'ZZ-private-secret': True}, 'unclassified_refusal'),
])
def test_custody_refusal_exact_allowlist_no_effects(tmp_path, monkeypatch, capsys, mode, diagnostic, reason):
    _, env, data = fixture(mode)
    env['SOURCE_TEMP'] = str(tmp_path / 'ZZ-out')
    monkeypatch.setattr(p.custody, 'verdict', lambda *_a: (3, diagnostic))
    entry = p.execute_plan if mode == 'plan' else p.execute
    with pytest.raises(p.Blocked):
        entry(env, data.__getitem__, lambda: 200,
              lambda *_a, **_k: pytest.fail('encryption/container reached'))
    output = capsys.readouterr().out
    assert output.splitlines()[-1] == 'source-gate: primary-final-custody-owner-binding:refuse:' + reason
    assert 'ZZ-private' not in output
    assert 'ZZ-geni-secret' not in output and 'ZZ-refresh' not in output
    assert 'container:start' not in output
    assert not (tmp_path / 'ZZ-out').exists()


@pytest.mark.parametrize('mode', ['plan', 'run'])
def test_custody_success_emits_no_refusal_and_preserves_pair(monkeypatch, capsys, mode):
    _, env, _ = fixture(mode)
    seen = []
    monkeypatch.setattr(p.custody, 'verdict', lambda raw, token: seen.append((raw, token)) or (0, 'ZZ-private-success'))
    assert p.ready_primary_pair(env) == env['PRIMARY_SOURCE_TOKEN']
    assert seen == [(env['PRIMARY_SOURCE_BUNDLE'], env['PRIMARY_SOURCE_TOKEN'])]
    output = capsys.readouterr().out
    assert 'primary-final-custody-owner-binding:pass' in output
    assert ':refuse:' not in output and 'ZZ-private' not in output
def test_ssh_plan_uses_only_readonly_package_mount(tmp_path, monkeypatch):
    c, e, data = fixture()
    e['SOURCE_TEMP'] = str(tmp_path / 'temp')
    e['SOURCE_PLAN_SSH_KEY'] = 'synthetic-key'
    e.pop('SOURCE_TREE_PAT')
    temp = Path(e['SOURCE_TEMP'])
    def materialize(config, key, work, log, call):
        assert config == c and key == 'synthetic-key'
        assert calls[-1][0] == 'age' and work == temp and not (work / 'tree-token').exists()
        (work / 'source-package').mkdir()
        return 'ZZ-manifest.yaml'
    monkeypatch.setattr(p.source_plan_ssh, 'materialize', materialize)
    calls = []
    def call(args, **kwargs):
        calls.append(args)
        if args[0] == 'docker':
            assert args[-3:] == ['plan', '--manifest', '/run/source-package/ZZ-manifest.yaml']
            assert str(temp / 'source-package') + ':/run/source-package:ro' in args
            assert not any(s in ' '.join(args) for s in ('gh-token', 'plan-ssh-key', '--confirm', 'GENI_UPLOAD_'))
            assert not (temp / 'plan-ssh-key').exists()
            report = p.plan_report.report('plan')
            report['complete'] = True
            report['checks'] = dict.fromkeys(p.plan_report.CHECKS, 'pass')
            (temp / 'plan/report.json').write_text(json.dumps(report))
        return SimpleNamespace(returncode=0)
    assert p.execute_plan(e, data.__getitem__, lambda: 200, call)
    assert not (temp / 'source-package').exists() and [x[0] for x in calls].count('docker') == 1


def test_run_refuses_plan_ssh_key_without_side_effect(tmp_path):
    c, e, _ = fixture('run')
    temp = tmp_path / 'temp'
    e['SOURCE_TEMP'] = str(temp)
    e['SOURCE_PLAN_SSH_KEY'] = 'synthetic-key'
    with pytest.raises(p.Blocked):
        p.operate(e, c, 'run', lambda *a, **k: pytest.fail('must not run'))
    assert not (temp / 'tree-token').exists() and not (temp / 'geni-token').exists()


def test_ssh_plan_pacer_preserves_adaptation_and_fixed_argv(monkeypatch, tmp_path):
    import runpy
    import sys
    wrapper = tmp_path / 'wrapper.py'
    wrapper.write_text(p.SSH_PLAN_PACER)
    client = tmp_path / 'synthetic.py'
    client.write_text("""
RATE_EVENTS = []
_RATE = {'min_interval': 10.0, 'last': 0.0, 'retry_after': 91.0}

def _pace():
    RATE_EVENTS.append((_RATE['min_interval'], _RATE['retry_after']))

def main():
    _pace()
    _RATE['min_interval'] = 5.0
    _pace()
    _RATE['min_interval'] = 61.0
    _pace()
    return 19
""")
    run = runpy.run_path
    calls, scopes = [], []
    def local_client(path, run_name):
        calls.append((path, run_name))
        scope = run(str(client), run_name=run_name)
        scopes.append(scope)
        return scope
    monkeypatch.setattr(runpy, 'run_path', local_client)
    manifest = '/run/source-package/ZZ.yaml'
    argv = ['-c', '--token-file', '/run/geni-token', 'plan', '--manifest', manifest]
    with monkeypatch.context() as m:
        m.setattr(sys, 'argv', argv.copy())
        with pytest.raises(SystemExit) as err:
            run(str(wrapper))
        assert err.value.code == 19
    assert calls == [('/opt/geni_upload.py', 'geni_paced_plan')]
    assert scopes[0]['RATE_EVENTS'] == [(35.0, 91.0), (35.0, 91.0), (61.0, 91.0)]
    for changed in (['run', '--manifest', manifest], ['plan', '--manifest', '/tmp/ZZ.yaml'],
                    ['plan', '--manifest', manifest, '--confirm', 'YES']):
        with monkeypatch.context() as m:
            m.setattr(sys, 'argv', argv[:3] + changed)
            with pytest.raises(SystemExit, match='fixed read-only PLAN arguments required'):
                run(str(wrapper))
    assert len(calls) == 1


@pytest.mark.parametrize('mode,plan_only', [('plan', True), ('run', False)])
def test_plan_owner_delay_after_binding_before_client_only(monkeypatch, tmp_path, mode, plan_only):
    c, e, _ = fixture(mode)
    temp = tmp_path / mode
    e['SOURCE_TEMP'] = str(temp)
    order = []
    def owner(_env):
        order.append('owner')
        return e['PRIMARY_SOURCE_TOKEN']
    def call(args, **kwargs):
        if args[0] == 'docker':
            order.append('docker')
            if mode == 'plan':
                report = p.plan_report.report('plan')
                report['complete'] = True
                report['checks'] = dict.fromkeys(p.plan_report.CHECKS, 'pass')
                (temp / 'plan/report.json').write_text(json.dumps(report))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(p, 'ready_primary_pair', owner)
    monkeypatch.setattr(p, 'settle_plan_owner_lookup', lambda: order.append(('sleep', p.PLAN_OWNER_SETTLE_SECONDS)))
    assert p.operate(e, c, mode, call, plan_only=plan_only)
    assert order == (['owner', ('sleep', 60), 'docker'] if mode == 'plan' else ['owner', 'docker'])
    if mode == 'run':
        assert p.SSH_PLAN_PACER not in p.command(c, mode, temp)


def test_real_plan_settle_sleeps_literal_sixty(monkeypatch, capsys, skip_real_owner_pause):
    slept = []
    monkeypatch.setattr(p.time, 'sleep', slept.append)
    skip_real_owner_pause()
    assert slept == [60]
    assert capsys.readouterr().out.splitlines() == [
        'source-gate: plan-owner-cooldown:start', 'source-gate: plan-owner-cooldown:pass']


def test_ssh_plan_pacer_is_python_argv_not_docker_option(tmp_path):
    argv = p.ssh_plan_command(tmp_path, 'ZZ-manifest.yaml')
    i = argv.index(p.IMAGE)
    assert argv[i - 2:i] == ['--entrypoint', '/usr/local/bin/python']
    assert argv[i + 1:] == ['-c', p.SSH_PLAN_PACER, '--token-file', '/run/geni-token',
                            'plan', '--manifest', '/run/source-package/ZZ-manifest.yaml']
    assert '--confirm' not in argv


@pytest.mark.parametrize('operation', ['run', 'ssh_plan'])
@pytest.mark.parametrize('strict_lane', [False, True])
def test_fixed_executor_lanes_keep_image_and_existing_gates(tmp_path, monkeypatch, operation, strict_lane):
    mode = 'run' if operation == 'run' else 'plan'
    c, env, data = fixture(mode)
    temp = tmp_path / 'ZZ-lane'
    env['SOURCE_TEMP'] = str(temp)
    digest = 'sha256:' + 'f' * 64
    image = 'ghcr.io/reihlinstinct/geni-uploader@' + digest
    monkeypatch.setattr(p, 'STRICT_SOURCE_IMAGE', image if strict_lane else None)
    kwargs = {}
    if strict_lane:
        kwargs['expected_schema'] = p.STRICT_SCHEMA
        c.update(schema=p.STRICT_SCHEMA, preflight={'pin': {'commit': c['private_expect_sha'],
            'image_digest': digest}, 'targets': {}, 'sources': {}})
        env['SOURCE_PACKAGE_JSON'] = p.canonical(c).decode()
        config_digest = hashlib.sha256(p.canonical(c)).hexdigest()
        env['SOURCE_CONFIG_SHA256'] = config_digest
        executor = env['GITHUB_SHA']
        data['actions/runs/99002']['display_title'] = p.title(mode, config_digest, executor,
                                                              env['SOURCE_PLAN_RUN_ID'])
        data['actions/runs/99001']['display_title'] = p.title('plan', config_digest, executor)
    if operation == 'ssh_plan':
        env['SOURCE_PLAN_SSH_KEY'] = 'ZZ-synthetic-ssh-key'
        monkeypatch.setattr(p.source_plan_ssh, 'materialize', lambda *_args: 'ZZ-manifest.yaml')
    invoke = p.execute if mode == 'run' else p.execute_plan
    calls = []

    def call(argv, **_kwargs):
        calls.append(argv)
        if argv[0] == 'docker' and mode == 'plan':
            report = p.plan_report.report('plan')
            report['complete'] = True
            report['checks'] = dict.fromkeys(p.plan_report.CHECKS, 'pass')
            (temp / 'plan/report.json').write_text(json.dumps(report))
        return SimpleNamespace(returncode=0)

    with pytest.raises(p.Blocked):
        invoke(env, lambda _: pytest.fail('metadata reached for wrong lane'), lambda: 200, call,
               expected_schema=p.LEGACY_SCHEMA if strict_lane else p.STRICT_SCHEMA)
    assert not calls and not temp.exists()
    data['environments/father-create']['can_admins_bypass'] = True
    with pytest.raises(p.Blocked):
        invoke(env, data.__getitem__, lambda: 200, call, **kwargs)
    assert not calls and not temp.exists()
    data['environments/father-create']['can_admins_bypass'] = False
    assert invoke(env, data.__getitem__, lambda: 200, call, **kwargs)
    docker, = [argv for argv in calls if argv[0] == 'docker']
    assert (image in docker) == strict_lane and (p.IMAGE in docker) == (not strict_lane)
    assert ('--protected-source' in docker) == strict_lane
    assert ('--confirm' in docker) == (mode == 'run')
    assert (p.SSH_PLAN_PACER in docker) == (operation == 'ssh_plan')
    assert (f'{temp}/source-preflight.json:/run/source-preflight.json:ro' in docker) == strict_lane
    assert not (temp / 'source-preflight.json').exists()


@pytest.mark.parametrize('operation', ['run', 'ssh_plan'])
def test_strict_entrypoints_block_legacy_image_even_with_matching_package(tmp_path, monkeypatch, operation):
    mode = 'run' if operation == 'run' else 'plan'
    c, env, _ = fixture(mode)
    temp = tmp_path / 'ZZ-block-before-credentials'
    env['SOURCE_TEMP'] = str(temp)
    if operation == 'ssh_plan':
        env['SOURCE_PLAN_SSH_KEY'] = 'ZZ-synthetic-ssh-key'
    # Both the caller and the package use a valid digest. Only lane separation should reject it.
    legacy_image = 'ghcr.io/reihlinstinct/geni-uploader@sha256:' + '9' * 64
    monkeypatch.setattr(p, 'IMAGE', legacy_image)
    monkeypatch.setattr(p, 'STRICT_SOURCE_IMAGE', legacy_image)
    c.update(schema=p.STRICT_SCHEMA, preflight={'pin': {'commit': c['private_expect_sha'],
        'image_digest': legacy_image.split('@', 1)[1]}, 'targets': {}, 'sources': {}})
    raw = p.canonical(c)
    env['SOURCE_PACKAGE_JSON'] = raw.decode()
    env['SOURCE_CONFIG_SHA256'] = hashlib.sha256(raw).hexdigest()
    invoke = p.execute if mode == 'run' else p.execute_plan
    monkeypatch.setattr(p, 'ready_primary_pair', lambda _: pytest.fail('credentials reached'))
    with pytest.raises(p.Blocked):
        invoke(env, lambda _: pytest.fail('metadata reached'), lambda: 200,
               lambda *_args, **_kwargs: pytest.fail('runtime reached'), expected_schema=p.STRICT_SCHEMA)
    assert not temp.exists()
    # Check the same guard at argv construction if called independently of package validation.
    with pytest.raises(p.Blocked):
        if mode == 'run':
            p.command(c, 'run', temp, expected_schema=p.STRICT_SCHEMA)
        else:
            p.ssh_plan_command(temp, 'ZZ-manifest.yaml', c, expected_schema=p.STRICT_SCHEMA)


def test_separate_package_same_plan_and_run_binding(monkeypatch):
    c, env, data = fixture('run')
    image_digest = 'sha256:' + 'f' * 64
    monkeypatch.setattr(p, 'STRICT_SOURCE_IMAGE', 'ghcr.io/reihlinstinct/geni-uploader@' + image_digest)
    c.update(schema=p.STRICT_SCHEMA, preflight={'pin': {'commit': c['private_expect_sha'],
        'image_digest': image_digest}, 'targets': {}, 'sources': {}})
    raw = p.canonical(c)
    digest = hashlib.sha256(raw).hexdigest()
    env.update(SOURCE_PACKAGE_JSON=raw.decode(), SOURCE_CONFIG_SHA256=digest, SOURCE_SEPARATE_PACKAGE='true')
    executor = env['GITHUB_SHA']
    data['actions/runs/99002']['display_title'] = p.title('run', digest, executor, '99001', separate=True)
    prior = data['actions/runs/99001']
    for wrong in (p.title('plan', digest, executor), p.title('plan', 'c' * 64, executor, separate=True)):
        prior['display_title'] = wrong
        with pytest.raises(p.Blocked):
            p.validate(env, data.__getitem__, lambda: 200, expected_schema=p.STRICT_SCHEMA)
    prior['display_title'] = p.title('plan', digest, executor, separate=True)
    assert p.validate(env, data.__getitem__, lambda: 200, expected_schema=p.STRICT_SCHEMA) == (c, 'run')
    plan = dict(env, SOURCE_MODE='plan', SOURCE_CONFIRM='PLAN_SOURCES', SOURCE_PLAN_RUN_ID='')
    plan_data = dict(data, **{'actions/runs/99002': prior})
    assert p.validate(plan, plan_data.__getitem__, lambda: 200, expected_schema=p.STRICT_SCHEMA) == (c, 'plan')
    history = next(v for k, v in data.items() if 'created=' in k)
    replay = {'id': 99003, 'display_title': data['actions/runs/99002']['display_title']}
    history['workflow_runs'].append(replay)
    history['total_count'] += 1
    with pytest.raises(p.Blocked):
        p.validate(env, data.__getitem__, lambda: 200, expected_schema=p.STRICT_SCHEMA)
    history['workflow_runs'].pop()
    history['total_count'] -= 1
    for broken in ({'SOURCE_PACKAGE_JSON': ''}, {'SOURCE_TREE_PAT': ''}, {'SOURCE_PLAN_SSH_KEY': 'ZZ-ssh'},
                   {'SOURCE_SEPARATE_PACKAGE': 'unknown'}):
        with pytest.raises((p.Blocked, ValueError)):
            p.validate(dict(env, **broken), lambda _: pytest.fail('reached metadata'), lambda: 200,
                       expected_schema=p.STRICT_SCHEMA)
    with pytest.raises(p.Blocked):
        p.validate(env, lambda _: pytest.fail('reached metadata'), lambda: 200, expected_schema=p.LEGACY_SCHEMA)
    monkeypatch.setattr(p, 'STRICT_SOURCE_IMAGE', None)
    with pytest.raises(p.Blocked):
        p.validate(env, lambda _: pytest.fail('reached metadata'), lambda: 200, expected_schema=p.STRICT_SCHEMA)


def test_separate_run_slots_are_not_passed_from_repository():
    import yaml
    root = Path(__file__).resolve().parents[1]
    flow = workflow_fixture()
    caller = yaml.safe_load((root / p.WORKFLOW).read_text())
    assert caller['run-name'].endswith("${{ inputs.separate_package && ':separate' || '' }}")
    for mode in ('plan', 'upload'):
        assert caller['jobs'][mode]['with']['separate_package'] == '${{ inputs.separate_package }}'
    assert 'SEPARATE_SOURCE_RUN_' not in json.dumps(caller)
    assert flow['jobs']['source']['environment'] == 'father-create'
    step = next(s for s in flow['jobs']['source']['steps'] if s.get('name') == 'Exact reviewed protected source operation')
    assert step['env']['SOURCE_PACKAGE_JSON'] == "${{ secrets[inputs.separate_package && 'SEPARATE_SOURCE_RUN_PACKAGE_JSON' || 'PROTECTED_SOURCE_PACKAGE_JSON_V2'] }}"
    assert step['env']['SOURCE_TREE_PAT'] == "${{ secrets[inputs.separate_package && 'SEPARATE_SOURCE_RUN_TREE_PAT' || 'FAMILY_TREE_PAT'] }}"


@pytest.mark.parametrize('mode', ['plan', 'run'])
@pytest.mark.parametrize('pin', ['', 'ZZ-bad-pin', 'ghcr.io/reihlinstinct/geni-uploader@sha256:' + 'f' * 64])
def test_strict_activation_stops_legacy_before_any_effect(mode, pin, monkeypatch, tmp_path):
    c, env, data = fixture(mode)
    monkeypatch.setattr(p, 'STRICT_SOURCE_IMAGE', None)
    assert p.validate(env, data.__getitem__, lambda: 200) == (c, mode)
    monkeypatch.setattr(p, 'STRICT_SOURCE_IMAGE', pin)
    env['SOURCE_TEMP'] = str(tmp_path / 'not-created')
    invoke = p.execute_plan if mode == 'plan' else p.execute
    monkeypatch.setattr(p, 'ready_primary_pair', lambda _: pytest.fail('credential reached'))
    with pytest.raises(p.Blocked):
        invoke(env, lambda _: pytest.fail('metadata reached'), lambda: 200,
               lambda *args, **kwargs: pytest.fail('process reached'))
    with pytest.raises(p.Blocked):
        p.command(c, mode, tmp_path)
    assert not (tmp_path / 'not-created').exists()

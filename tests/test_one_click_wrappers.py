"""One-click wrappers: semantic contract plus negative mutations (#852).

The contract is checked on the workflow text by `violations()`. Each mutation
test removes or alters one control and asserts the contract reports it, so a
weakened gate cannot pass by keeping a checksum green.
"""
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / '.github' / 'workflows'
CALLEE = 'geni-upload.yml'
WRAPPERS = {'geni-upload-plan-approved.yml': ('plan', ''),
            'geni-upload-run-approved.yml': ('run', 'YES')}
SECRETS = ['GENI_ACCESS_TOKEN', 'GENI_OAUTH_REFRESH_BUNDLE', 'FAMILY_TREE_PAT',
           'PRIVATE_REPO_URL', 'PRIVATE_REF', 'PRIVATE_EXPECT_SHA', 'MANIFEST_PATH']
GATE_PARTS = ["github.repository == 'reihlinstinct/geni-uploader'",
              "github.event_name == 'workflow_dispatch'",
              "github.actor == 'reihl'",
              "github.triggering_actor == 'reihl'",
              "github.ref == 'refs/heads/master'",
              'github.run_attempt == 1']
MODES = ['plan', 'run', 'details-plan', 'details-repair', 'selftest', 'whoami',
         'contrast', 'guidmap', 'pguid', 'listing-shape']

EXPECTED_PLAN = "github.repository == 'reihlinstinct/geni-uploader' && github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/master' && github.run_attempt == 1 && ((github.actor == 'reihl' && github.triggering_actor == 'reihl') || (github.actor == 'reihlinstinct' && github.triggering_actor == 'reihlinstinct'))"
EXPECTED_CALLEE = "github.repository == 'reihlinstinct/geni-uploader' && github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/master' && github.run_attempt == 1 && ((github.actor == 'reihl' && github.triggering_actor == 'reihl') || (github.actor == 'reihlinstinct' && github.triggering_actor == 'reihlinstinct' && ((inputs.mode == 'plan' && inputs.confirm == '' && inputs.visual_review == false) || (inputs.mode == 'run' && inputs.confirm == 'YES'))))"


def load():
    return {n: (WF / n).read_text(encoding='utf-8') for n in [CALLEE, *WRAPPERS]}


def gate_line(text):
    m = re.search(r'^\s+if: \$\{\{ (github\.repository.*) \}\}$', text, re.MULTILINE)
    return m.group(1) if m else ''


def violations(files):
    out = []
    callee = files[CALLEE]
    if gate_line(callee) != EXPECTED_CALLEE:
        out.append('callee gate incomplete')
    if 'Validate mode and confirm' not in callee:
        out.append('callee mode validation missing')
    for mode in MODES:
        if mode not in callee.split('Validate mode and confirm', 1)[-1].split('- name:', 2)[0]:
            out.append(f'callee allowlist lacks {mode}')
    call_block = callee.split('workflow_call:', 1)[1].split('permissions:', 1)[0]
    for name in SECRETS:
        if not re.search(rf'^      {name}: \{{required: true\}}$', call_block, re.MULTILINE):
            out.append(f'callee secret {name} not declared')
    for wname, (mode, confirm) in WRAPPERS.items():
        w = files[wname]
        on = w.split('on:', 1)[1].split('permissions:', 1)[0]
        if on.strip() != 'workflow_dispatch:':
            out.append(f'{wname}: has inputs or extra triggers')
        expected = EXPECTED_PLAN if mode == 'plan' else ' && '.join(GATE_PARTS)
        if gate_line(w) != expected:
            out.append(f'{wname}: gate incomplete')
        if f'      mode: {mode}\n' not in w:
            out.append(f'{wname}: mode not fixed to {mode}')
        if f'      confirm: "{confirm}"\n' not in w:
            out.append(f'{wname}: confirm not fixed')
        if 'secrets: inherit' in w:
            out.append(f'{wname}: broad secrets inherit')
        for name in SECRETS:
            if f'{name}: ${{{{ secrets.{name} }}}}' not in w:
                out.append(f'{wname}: secret {name} not passed explicitly')
        if 'contents: none' not in w:
            out.append(f'{wname}: permissions not minimal')
    return out


def test_contract_holds_on_the_tree():
    assert violations(load()) == []


def mutated(name, old, new):
    files = load()
    assert old in files[name], old
    files[name] = files[name].replace(old, new, 1)
    return violations(files)


def test_dropping_actor_clause_from_callee_is_caught():
    assert mutated(CALLEE, "github.actor == 'reihl' && ", '')


def test_dropping_ref_clause_from_each_file_is_caught():
    for name in (CALLEE, *WRAPPERS):
        assert mutated(name, " && github.ref == 'refs/heads/master'", ''), name


def test_dropping_attempt_clause_from_each_file_is_caught():
    for name in (CALLEE, *WRAPPERS):
        assert mutated(name, ' && github.run_attempt == 1', ''), name


def test_dropping_event_clause_from_a_wrapper_is_caught():
    for name in WRAPPERS:
        assert mutated(name, " && github.event_name == 'workflow_dispatch'", ''), name


def test_wrapper_input_or_extra_trigger_is_caught():
    for name in WRAPPERS:
        assert mutated(name, '  workflow_dispatch:\n',
                       '  workflow_dispatch:\n    inputs:\n      mode:\n        default: plan\n')
        assert mutated(name, '  workflow_dispatch:\n', '  workflow_dispatch:\n  push:\n')


def test_changed_fixed_values_are_caught():
    assert mutated('geni-upload-plan-approved.yml', '      mode: plan\n', '      mode: run\n')
    assert mutated('geni-upload-run-approved.yml', '      confirm: "YES"\n', '      confirm: ""\n')


def test_broad_inherit_is_caught():
    name = 'geni-upload-run-approved.yml'
    files = load()
    files[name] = re.sub(r'    secrets:\n(?:      .*\n)+', '    secrets: inherit\n', files[name])
    assert violations(files)


def test_removing_mode_validation_or_a_secret_declaration_is_caught():
    assert mutated(CALLEE, 'Validate mode and confirm', 'Something else')
    assert mutated(CALLEE, '      MANIFEST_PATH: {required: true}\n', '')


def test_extra_or_true_in_each_gate_is_caught():
    for name in (CALLEE, *WRAPPERS):
        assert mutated(name, ' }}', ' || true }}')


def validation_script():
    workflow = yaml.load(load()[CALLEE], Loader=yaml.BaseLoader)
    return workflow['jobs']['upload']['steps'][0]['run']


@pytest.mark.parametrize('mode', MODES)
@pytest.mark.parametrize('confirm', ['', 'YES'])
def test_allowlist_accepts_only_supported_inputs(mode, confirm):
    result = subprocess.run(['bash', '-c', validation_script()],
                            env={**os.environ, 'MODE': mode, 'CONFIRM': confirm},
                            capture_output=True, check=False)
    assert result.returncode == 0


@pytest.mark.parametrize(('mode', 'confirm'), [('', ''), ('unknown', 'YES'),
    ('plan; true', ''), ('PLAN', ''), ('run', 'yes'), ('run', 'YES; true'),
    ('plan', 'NO'), ('plan', 'YES\n')])
def test_executed_allowlist_rejects_invalid_inputs(mode, confirm):
    result = subprocess.run(['bash', '-c', validation_script()],
                            env={**os.environ, 'MODE': mode, 'CONFIRM': confirm},
                            capture_output=True, check=False)
    assert result.returncode != 0


def verdict(expression, actor='reihlinstinct', triggering_actor='reihlinstinct',
            mode='plan', confirm='', visual=False, ref='refs/heads/master',
            attempt=1, event='workflow_dispatch', repository='reihlinstinct/geni-uploader'):
    values = {'github.repository': repository, 'github.event_name': event,
              'github.actor': actor, 'github.triggering_actor': triggering_actor,
              'github.ref': ref, 'github.run_attempt': attempt,
              'inputs.mode': mode, 'inputs.confirm': confirm, 'inputs.visual_review': visual}
    for name in sorted(values, key=len, reverse=True):
        expression = expression.replace(name, repr(values[name]))
    expression = expression.replace('&&', ' and ').replace('||', ' or ').replace('false', 'False')
    return eval(expression, {'__builtins__': {}}, {})


@pytest.mark.parametrize('mode', MODES)
@pytest.mark.parametrize('actor', ['reihl', 'reihlinstinct', 'ZZ-other'])
def test_actual_callee_actor_mode_matrix(mode, actor):
    allowed = actor == 'reihl' or (actor == 'reihlinstinct' and mode == 'plan')
    assert verdict(gate_line(load()[CALLEE]), actor=actor, triggering_actor=actor,
                   mode=mode) is allowed


@pytest.mark.parametrize('change', [{'confirm': 'YES'}, {'visual': True},
    {'triggering_actor': 'reihl'}, {'ref': 'refs/heads/ZZ'}, {'attempt': 2},
    {'event': 'push'}, {'repository': 'ZZ/ZZ'}])
def test_assistant_plan_refuses_any_changed_envelope(change):
    assert not verdict(gate_line(load()[CALLEE]), **change)


def test_assistant_never_passes_run_wrapper():
    assert not verdict(gate_line(load()['geni-upload-run-approved.yml']))
    assert verdict(gate_line(load()['geni-upload-plan-approved.yml']))


@pytest.mark.parametrize(("mode", "confirm", "digest", "ok"), [
    ("run", "YES", "a" * 64, True),
    ("plan", "YES", "a" * 64, False),
    ("run", "", "a" * 64, False),
    ("run", "YES", "a" * 63, False),
    ("run", "YES", "A" * 64, False),
    ("run", "YES", "a" * 64 + "\n", False),
])
def test_executed_override_allowlist(mode, confirm, digest, ok):
    result = subprocess.run(['bash', '-c', validation_script()],
                            env={**os.environ, 'MODE': mode, 'CONFIRM': confirm,
                                 'INTENT_OVERRIDE_SHA256': digest},
                            capture_output=True, check=False)
    assert (result.returncode == 0) is ok

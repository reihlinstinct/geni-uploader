"""Pin the hosted approval-only job to a no-effect route."""
import subprocess
import unittest
from pathlib import Path

import yaml


WORKFLOWS = Path(__file__).resolve().parents[1] / '.github' / 'workflows'


def load(name):
    return yaml.load((WORKFLOWS / name).read_text(), Loader=yaml.BaseLoader)


class ApprovalOnlyCheck(unittest.TestCase):
    def setUp(self):
        self.workflow = load('protected-source-approval.yml')
        self.caller = self.workflow['jobs']['gate-check']
        self.reusable = load('source-approval-gate-check.yml')

    def test_approval_check_has_its_own_strict_dispatch_envelope(self):
        inputs = self.workflow['on']['workflow_dispatch']['inputs']
        self.assertEqual(inputs['mode']['options'], ['plan', 'run', 'gate-check'])
        conditions = self.caller['if'].removeprefix('${{').removesuffix('}}')
        self.assertEqual({clause.strip() for clause in conditions.split('&&')}, {
            "github.repository == 'reihlinstinct/geni-uploader'",
            "github.event_name == 'workflow_dispatch'",
            "github.ref == 'refs/heads/master'",
            'github.sha == inputs.executor_sha',
            "github.actor == 'reihlinstinct'",
            "github.triggering_actor == 'reihlinstinct'",
            'github.run_attempt == 1',
            "inputs.mode == 'gate-check'",
            '!inputs.isolated_plan',
            "inputs.config_sha256 == 'NO_PACKAGE'",
            "inputs.plan_run_id == ''",
            "inputs.confirm == 'CHECK_GATE_ONLY'",
        })
        self.assertEqual(set(self.caller), {'if', 'permissions', 'uses'})
        self.assertEqual(self.caller['permissions'], {})
        self.assertEqual(self.caller['uses'], './.github/workflows/source-approval-gate-check.yml')
        self.assertEqual(self.workflow['concurrency'], {
            'group': 'geni-upload', 'cancel-in-progress': 'false',
        })
        for job, mode in [('plan', 'plan'), ('upload', 'run')]:
            self.assertIn(f"inputs.mode == '{mode}'", self.workflow['jobs'][job]['if'])
            self.assertNotIn('gate-check', self.workflow['jobs'][job]['if'])

    def test_reusable_job_uses_same_review_gate_without_secrets_or_network(self):
        live = load('protected-source-executor.yml')['jobs']
        self.assertEqual(len(live), 1)
        gate = next(iter(live.values()))['environment']
        self.assertEqual(gate, 'father-create')
        self.assertEqual(self.reusable['on'], {'workflow_call': ''})
        self.assertEqual(self.reusable['permissions'], {})
        self.assertEqual(set(self.reusable), {'name', 'on', 'permissions', 'jobs'})
        self.assertEqual(set(self.reusable['jobs']), {'verify-gate'})
        job = self.reusable['jobs']['verify-gate']
        self.assertEqual(job, {
            'name': 'Approval check only (no upload)',
            'environment': gate,
            'runs-on': 'ubuntu-24.04',
            'timeout-minutes': '2',
            'steps': [{
                'name': 'Confirm the approval allowed this no-effect job',
                'run': "printf '%s\\n' 'Approval check complete. No package was read "
                       "and no upload was attempted.'",
            }],
        })
        result = subprocess.run(
            ['/bin/sh', '-eu', '-c', job['steps'][0]['run']],
            env={'PATH': '/nonexistent'}, capture_output=True, text=True, check=True, timeout=2,
        )
        self.assertEqual(result.stdout,
                         'Approval check complete. No package was read and no upload was attempted.\n')
        self.assertEqual(result.stderr, '')


if __name__ == '__main__':
    unittest.main()

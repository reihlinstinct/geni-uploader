"""Pin the isolated approval flow probe to a no-effect route."""
import subprocess
import unittest
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / '.github' / 'workflows'


def load(name):
    return yaml.load((WORKFLOWS / name).read_text(), Loader=yaml.BaseLoader)


class ApprovalOnlyCheck(unittest.TestCase):
    def setUp(self):
        self.probe = load('source-approval-gate-check.yml')
        self.job = self.probe['jobs']['verify-gate']

    def test_probe_has_a_separate_queue_and_strict_dispatch_envelope(self):
        self.assertEqual(set(self.probe['on']), {'workflow_dispatch'})
        inputs = self.probe['on']['workflow_dispatch']['inputs']
        self.assertEqual(set(inputs), {'executor_sha', 'confirm'})
        for name in inputs:
            self.assertEqual(inputs[name]['required'], 'true')
            self.assertEqual(inputs[name]['type'], 'string')
        conditions = self.job['if'].removeprefix('${{').removesuffix('}}').split('&&')
        expected = {
            "github.repository == 'reihlinstinct/geni-uploader'",
            "github.event_name == 'workflow_dispatch'",
            "github.ref == 'refs/heads/master'",
            'github.sha == inputs.executor_sha',
            "github.actor == 'reihlinstinct'",
            "github.triggering_actor == 'reihlinstinct'",
            'github.run_attempt == 1',
            'vars.SOURCE_APPROVAL_PROBE_READY_SHA == github.sha',
            "inputs.confirm == 'CHECK_GATE_ONLY'",
        }
        self.assertEqual(len(conditions), len(expected))
        self.assertEqual({clause.strip() for clause in conditions}, expected)
        self.assertEqual(self.probe['concurrency'], {
            'group': 'source-approval-probe-only', 'cancel-in-progress': 'false',
        })
        for name in ('protected-source-approval.yml', 'geni-upload.yml'):
            uploader = load(name)
            self.assertEqual(uploader['concurrency']['group'], 'geni-upload')
            self.assertNotIn('source-approval-probe', (WORKFLOWS / name).read_text())
        self.assertEqual(set(load('protected-source-approval.yml')['jobs']), {'plan', 'upload'})

    def test_probe_is_fixed_and_uses_only_the_dedicated_environment(self):
        live = load('protected-source-executor.yml')['jobs']
        self.assertEqual(len(live), 1)
        self.assertEqual(next(iter(live.values()))['environment'], 'father-create')
        self.assertEqual(self.probe['permissions'], {})
        self.assertEqual(set(self.probe), {'name', 'run-name', 'on', 'permissions', 'concurrency', 'jobs'})
        self.assertEqual(set(self.probe['jobs']), {'verify-gate'})
        self.assertEqual(set(self.job), {'name', 'if', 'environment', 'runs-on', 'timeout-minutes', 'steps'})
        self.assertEqual(self.job['environment'], 'source-approval-probe')
        self.assertEqual(self.job['runs-on'], 'ubuntu-24.04')
        self.assertEqual(self.job['timeout-minutes'], '2')
        self.assertEqual(self.job['steps'], [{
            'name': 'Confirm the approval allowed this no-effect job',
            'run': "printf '%s\\n' 'Approval check complete. No package was read "
                   "and no upload was attempted.'",
        }])
        result = subprocess.run(
            ['/bin/sh', '-eu', '-c', self.job['steps'][0]['run']],
            env={'PATH': '/nonexistent'}, capture_output=True, text=True, check=True, timeout=2,
        )
        self.assertEqual(result.stdout,
                         'Approval check complete. No package was read and no upload was attempted.\n')
        self.assertEqual(result.stderr, '')


if __name__ == '__main__':
    unittest.main()

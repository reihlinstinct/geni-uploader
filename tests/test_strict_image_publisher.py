import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import sys
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "strict_image"))
import strict_release as r


def raw(data):
    return json.dumps(data, separators=(',', ':')).encode()


class SourceTests(unittest.TestCase):
    def test_inventory_is_exact(self):
        self.assertEqual(len(r.inventory()['destinations']), 17)
        self.assertTrue(r.TAG.endswith(':strict-' + r.HEAD))

    def test_receipt_rejects_changed_legacy_entrypoint(self):
        original = r.doc
        def edit(data):
            result = original(data)
            if 'engine_revision' in result:
                result['files'][r.ENTRYPOINT] = 'f' * 64
            return result
        with patch.object(r, 'doc', side_effect=edit):
            with self.assertRaisesRegex(ValueError, 'reviewed receipt commitment changed'):
                r.inventory()

    def test_worktree_not_used(self):
        repo = os.environ.get('GENI_EXACT_SOURCE_REPO')
        if not repo:
            self.skipTest('opt-in exact source Git fixture')
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'context'
            count = r.stage(repo, p)
            paths = {x.relative_to(p).as_posix() for x in p.rglob('*') if x.is_file()}
            self.assertEqual(paths, {'Dockerfile', *[x['source'] for x in r.inventory()['destinations'].values()]})
            self.assertEqual(count, len(paths))
            self.assertEqual(count, 13)
            with self.assertRaises(FileExistsError):
                r.stage(repo, p)

    def test_wrong_tree_refuses_before_creating_directory(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(r, 'git', return_value=b'wrong tree'):
            p = Path(tmp) / 'context'
            with self.assertRaisesRegex(ValueError, 'exact source tree'):
                r.stage(tmp, p)
            self.assertFalse(p.exists())

    def test_changed_dockerfile_fails(self):
        repo = os.environ.get('GENI_EXACT_SOURCE_REPO')
        if not repo:
            self.skipTest('opt-in exact source Git fixture')
        real_git = r.git
        def changed(*args):
            b = real_git(*args)
            return b + b'\nADD . /unexpected' if args[-1].endswith(':Dockerfile') else b
        with patch.object(r, 'git', side_effect=changed):
            with self.assertRaisesRegex(ValueError, 'source digest mismatch: Dockerfile'):
                r.reviewed_context(repo)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cfg = {'os': 'linux', 'architecture': 'amd64',
                    'rootfs': {'type': 'layers', 'diff_ids': ['sha256:' + '1' * 64]},
                    'config': {'Entrypoint': [r.ENTRYPOINT], 'Cmd': [], 'Labels': {
                        'org.opencontainers.image.source': r.SOURCE_URL,
                        'org.opencontainers.image.revision': r.HEAD}}}
        self.layer = self.blob(b'synthetic compressed bytes', 'application/vnd.oci.image.layer.v1.tar+gzip')
        self.manifest = {'schemaVersion': 2, 'mediaType': 'application/vnd.oci.image.manifest.v1+json',
                         'config': self.blob(raw(self.cfg), 'application/vnd.oci.image.config.v1+json'),
                         'layers': [self.layer]}
        self.baked = {k: v['sha256'] for k, v in r.inventory()['destinations'].items()}

    def blob(self, data, mediatype):
        digest = r.sha(data)
        (self.root / digest).write_bytes(data)
        return {'mediaType': mediatype, 'digest': f'sha256:{digest}', 'size': len(data)}

    def verify(self, ref=None, serialized=None):
        serialized = serialized if serialized is not None else raw(self.manifest)
        ref = ref if ref is not None else r.PACKAGE + '@sha256:' + r.sha(serialized)
        return r.registry_receipt(ref, serialized, self.root, self.baked)

    def test_digest_and_inventory_receipt(self):
        result = self.verify()
        self.assertEqual(result['source_head'], r.HEAD)
        self.assertEqual(result['files'], self.baked)
        self.assertEqual(result['layers'], [self.layer['digest']])

    def test_wrong_name_tag_and_wrong_digest(self):
        for ref in (r.TAG, 'ghcr.io/other/other@sha256:' + r.sha(raw(self.manifest)),
                    r.PACKAGE + '@sha256:' + '0' * 64):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                self.verify(ref=ref)

    def test_updated_blob_bytes_do_not_match(self):
        (self.root / self.layer['digest'][7:]).write_bytes(b'z' * self.layer['size'])
        with self.assertRaisesRegex(ValueError, 'blob bytes differ'):
            self.verify()

    def test_external_layer_url_rejected(self):
        self.layer['urls'] = ['https://example.invalid/not-a-blob']
        with self.assertRaisesRegex(ValueError, 'unsupported descriptor'):
            self.verify()

    def test_manifest_index_and_duplicate_keys_rejected(self):
        for content in (b'{"schemaVersion":2,"schemaVersion":2}',
                        raw({'schemaVersion': 2, 'mediaType': 'application/vnd.oci.image.index.v1+json', 'manifests': []})):
            with self.subTest(content=content), self.assertRaises(ValueError):
                self.verify(serialized=content)

    def test_assertions_are_not_satisfied_by_mutated_config(self):
        for k, v in (('Entrypoint', ['/unexpected']), ('Cmd', ['/unexpected']), ('Labels', {})):
            original = self.cfg['config'][k]
            self.cfg['config'][k] = v
            self.manifest['config'] = self.blob(raw(self.cfg), 'application/vnd.oci.image.config.v1+json')
            with self.subTest(k=k), self.assertRaisesRegex(ValueError, 'strict image identity'):
                self.verify()
            self.cfg['config'][k] = original

    def test_baked_file_mutation_and_extra_file_refused(self):
        saved = self.baked.copy()
        k = next(iter(saved))
        for change in ({k: 'f' * 64}, {'/opt/unexpected': 'f' * 64}):
            self.baked = saved | change
            with self.assertRaisesRegex(ValueError, 'pulled baked bytes differ'):
                self.verify()




class WorkflowTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.text = (root / '.github/workflows/publish-strict-image.yml').read_text()
        self.workflow = yaml.load(self.text, Loader=yaml.BaseLoader)

    def test_manual_and_exact_gates(self):
        only, = self.workflow['on']
        self.assertEqual(only, 'workflow_dispatch')
        self.assertEqual(set(self.workflow['on'][only]['inputs']), {'executor_sha', 'confirm'})
        self.assertEqual(self.workflow['permissions'], {})
        self.assertEqual(self.workflow['concurrency']['cancel-in-progress'], 'false')
        for job in self.workflow['jobs'].values():
            self.assertIn("github.ref == 'refs/heads/master'", job['if'])
            self.assertIn("github.repository == 'reihlinstinct/geni-uploader'", job['if'])
            self.assertIn("github.triggering_actor == 'reihlinstinct'", job['if'])
            self.assertIn("github.actor == 'reihlinstinct'", job['if'])
            self.assertIn('github.sha == inputs.executor_sha', job['if'])
            self.assertIn('github.run_attempt == 1', job['if'])
            self.assertIn("inputs.confirm == 'PUBLISH_STRICT_UPLOADER_IMAGE'", job['if'])
            self.assertNotIn('environment', job)
            for step in job['steps']:
                if step.get('uses'):
                    self.assertRegex(step['uses'], r'@\w{40}$')
                if step.get('uses', '').startswith('actions/checkout@'):
                    self.assertEqual(step['with']['persist-credentials'], 'false')

    def test_isolation_and_fixed_push(self):
        build, publish = (self.workflow['jobs'][key] for key in ('build', 'publish'))
        self.assertEqual(build['permissions'], {'contents': 'read'})
        self.assertEqual(publish['permissions'], {'contents': 'read', 'packages': 'write'})
        self.assertEqual(publish['needs'], 'build')
        scripts = lambda job: '\n'.join(step.get('run', '') for step in job['steps'])
        self.assertNotRegex(scripts(build), r'docker\s+(?:login|push)')
        self.assertNotRegex(scripts(publish), r'docker\s+(?:build|run)')
        self.assertEqual(scripts(publish).count('docker push "$tag"'), 1)
        self.assertRegex(scripts(publish), r'(?s)registry-before\s+docker push "\$tag"\s+ref=.*registry-after')
        for disallowed in ('secrets.', 'latest', '--all-tags', 'protected-source'):
            self.assertNotIn(disallowed, scripts(publish))
        self.assertNotIn('secrets.', self.text)
        self.assertNotIn('GENI_ACCESS_TOKEN', self.text)
        self.assertIn('--network none', scripts(build))


class PublishGateTests(unittest.TestCase):
    def setUp(self):
        self.target = r.TAG.split(':', 1)[1]
        self.digest = 'sha256:' + '2' * 64
        self.local = 'sha256:' + '4' * 64
        self.raw = (self.digest, {'config': {'digest': self.local}})
        self.rows = {r.LEGACY_TAG: (r.LEGACY_DIGEST, {}), r.LEGACY_DIGEST: (r.LEGACY_DIGEST, {})}

    def test_preflight_and_replay(self):
        r.registry_before(self.rows.get)
        self.rows[self.target] = self.raw
        with self.assertRaisesRegex(ValueError, 'already exists'):
            r.registry_before(self.rows.get)

    def test_registry_and_local_config_binding(self):
        self.rows[self.target] = self.rows[self.digest] = self.raw
        self.assertEqual(r.registry_after(self.rows.get, self.local), r.PACKAGE + '@' + self.digest)
        with self.assertRaisesRegex(ValueError, 'does not bind'):
            r.registry_after(self.rows.get, 'sha256:' + '3' * 64)
        self.rows[self.digest] = None
        with self.assertRaisesRegex(ValueError, 'does not bind'):
            r.registry_after(self.rows.get, self.local)

    def test_legacy_drift_blocks_publish(self):
        for key in (r.LEGACY_DIGEST, r.LEGACY_TAG):
            changed = self.rows | {key: self.raw}
            with self.assertRaisesRegex(ValueError, 'legacy tag or digest changed'):
                r.registry_before(changed.get)

    def test_build_audit_and_secret_history_refusal(self):
        image = {'Os': 'linux', 'Architecture': 'amd64', 'Id': self.local, 'Config': {
            'Entrypoint': [r.ENTRYPOINT], 'Env': ['PATH=/usr/bin'], 'Labels': {
                'org.opencontainers.image.source': r.SOURCE_URL, 'org.opencontainers.image.revision': r.HEAD}}}
        baked = '\n'.join(f"{v['sha256']}  {path}" for path, v in r.inventory()['destinations'].items())
        r.check_build(raw([image]), baked, raw({'CreatedBy': 'COPY reviewed blobs'}))
        with self.assertRaisesRegex(ValueError, 'history material'):
            r.check_build(raw([image]), baked, raw({'CreatedBy': 'RUN --mount=type=secret synthetic'}))
        image['Config']['Env'] += ['UNEXPECTED_ENV=placeholder']
        with self.assertRaisesRegex(ValueError, 'environment key'):
            r.check_build(raw([image]), baked, raw({'CreatedBy': 'COPY reviewed blobs'}))


if __name__ == '__main__':
    unittest.main()

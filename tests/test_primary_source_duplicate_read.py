import copy
import hashlib
import http.client
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import yaml

from geni_uploader.runners import primary_source_duplicate_read as r


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


TARGET, OWNER, GUID = 'profile-990001', 'profile-990002', '12'
OWNER_PATH = '/api/profile?fields=id'
TARGET_PATH = '/api/profile-g12?fields=' + r.FIELDS
PROFILE_LIST = '/api/'+TARGET+'/documents'
KNOWN = 'https://example.invalid/source-1'
UNRELATED_URL = 'https://example.invalid/not-in-the-package'


class Fake:
    def __init__(self, routes):
        self.routes = routes
        self.calls = 0
        self.paths = []
        self.admitted = set()

    def request(self, method, path):
        assert method == 'GET' and path not in self.paths
        self.paths.append(path)
        self.calls += 1
        if path.startswith('/api/document-'):
            assert path.split('?')[0].removeprefix('/api/') in self.admitted
        return self.routes[path]

    def admit_document(self, oid):
        self.admitted.add(oid)


def config_data():
    return {'schema': 2, 'owner_id': OWNER, 'target_guid': GUID, 'target_id': TARGET, 'expect_name': 'Fixture Target',
                'sources': [{'source_url': f'https://example.invalid/source-{i}', 'title': f'Source {i}',
                              'description_sha256': digest(f'Description {i}')} for i in range(1, 6)],
                'recipient': 'age1'+'a'*58, 'expires_at': 300}


def full_routes():
    return {OWNER_PATH: {'id': OWNER}, TARGET_PATH: {'id': TARGET, 'guid': GUID,
                'first_name': 'Fixture', 'last_name': 'Target'},
            r.page_route(PROFILE_LIST, 1): {'results': []},
            r.page_route(r.ACCOUNT_LIST, 1): {'page': 1, 'next_page': r.page_route(r.ACCOUNT_LIST, 2),
                'total_count': 3, 'results': [{'id': 'document-1', 'title': 'Unrelated marker',
                                              'source_url': UNRELATED_URL, 'irrelevant': 'Other personal data'}]},
            r.page_route(r.ACCOUNT_LIST, 2): {'page': 2, 'total_count': 3,
                'results': [{'id': 'document-9', 'source_url': KNOWN, 'title': 'Source 1'},
                            {'id': 'document-2', 'source_url': UNRELATED_URL, 'title': 'Source 3'}]},
            '/api/document-9?fields='+r.DOC_FIELDS: {'id': 'document-9', 'source_url': KNOWN,
                'title': 'Source 1', 'description': 'Description 1', 'tags': ['profile-990003']}}


class PrimaryDuplicates(unittest.TestCase):
    def test_two_complete_lists_and_untagged_duplicate_only_visible_to_account(self):
        reader = Fake(full_routes())
        result = r.reconcile(config_data(), reader)
        self.assertEqual(result['phase'], 'READ_ONLY_COMPLETE')
        self.assertEqual(result['target'], {'pages': 1, 'rows': 0})
        self.assertEqual(result['account'], {'pages': 2, 'rows': 3})
        self.assertEqual(reader.paths[3], '/api/user/uploaded-documents?page=1&per_page=50')
        self.assertEqual(reader.admitted, {'document-9'})
        self.assertEqual([o['state'] for o in result['outcomes']], ['EXACT_UNTAGGED']+
                         ['NOT_OBSERVED_IN_COMPLETE_VISIBLE_LISTS']*4)
        self.assertTrue(result['outcomes'][2]['title_only_collision'])
        text = json.dumps(result)
        for phrase in (UNRELATED_URL, KNOWN, 'Unrelated marker', 'Other personal data',
                       'document-1', 'document-2', 'profile-990003', 'Description 1', 'Fixture'):
            self.assertNotIn(phrase, text)

    def test_exact_tagged_duplicate_deduplicates_same_id_across_lists(self):
        routes = full_routes()
        routes[r.page_route(PROFILE_LIST, 1)] = {'results': [routes[r.page_route(r.ACCOUNT_LIST, 2)]['results'][0]],
                                            'total_count': 1}
        routes['/api/document-9?fields='+r.DOC_FIELDS]['tags'] = ['https://www.geni.com/api/'+TARGET]
        reader = Fake(routes)
        result = r.reconcile(config_data(), reader)
        self.assertEqual(result['outcomes'][0]['state'], 'EXACT_TAGGED')
        self.assertEqual(len(result['outcomes'][0]['matches']), 1)

    def test_owner_and_target_both_fail_before_document_reads(self):
        for route, name, value, expected in ((OWNER_PATH, 'id', 'profile-990004', 1),
                                            (TARGET_PATH, 'guid', '43', 2),
                                            (TARGET_PATH, 'last_name', 'Wrong', 2)):
            with self.subTest(name=name):
                routes = full_routes()
                routes[route][name] = value
                reader = Fake(routes)
                with self.assertRaises(r.gate.Blocked):
                    r.reconcile(config_data(), reader)
                self.assertEqual(reader.calls, expected)

    def test_page_gap_count_change_repeat_next_host_and_unmodeled_shapes_fail_closed(self):
        first, second = (r.page_route(r.ACCOUNT_LIST, i) for i in (1, 2))
        changes = [(first, 'next_page', 'https://evil.invalid/api/user/uploaded-documents?page=2'),
                   (first, 'next_page', r.page_route(r.ACCOUNT_LIST, 3)),
                   (first, 'next_page', r.page_route(r.ACCOUNT_LIST, 2)+'&unexpected=1'),
                   (first, 'next_page', None), (second, 'total_count', 4), (second, 'page', 3),
                   (second, 'results', [{'id': 'document-1', 'title': 'Repeat', 'source_url': ''}]),
                   (second, 'unrecognized_pagination', True)]
        for route, key, value in changes:
            with self.subTest(route=route, key=key, value=value):
                routes = full_routes(); routes[route][key] = value
                reader = Fake(routes)
                with self.assertRaises(r.gate.Blocked):
                    r.reconcile(config_data(), reader)
                self.assertFalse(reader.admitted)

    def test_account_previous_page_is_never_followed_or_retained(self):
        case = full_routes()
        marker = 'https://example.invalid/do-not-use?data=synthetic'
        case[r.page_route(r.ACCOUNT_LIST, 1)]['previous_page'] = marker
        case[r.page_route(r.ACCOUNT_LIST, 2)]['previous_page'] = ''
        reader = Fake(case)
        actual = r.reconcile(config_data(), reader)
        baseline = Fake(full_routes())
        self.assertEqual(actual, r.reconcile(config_data(), baseline))
        self.assertEqual(reader.paths, baseline.paths)
        self.assertNotIn(marker, json.dumps(actual))

    def test_previous_page_does_not_weaken_shape_origin_or_completeness(self):
        first, second = (r.page_route(r.ACCOUNT_LIST, i) for i in (1, 2))
        profile = r.page_route(PROFILE_LIST, 1)
        for route, fields, rule in (
            (first, {'previous_page': None}, 'PREVIOUS_PAGE_SHAPE'),
            (first, {'previous_page': {'key': 'value'}}, 'PREVIOUS_PAGE_SHAPE'),
            (first, {'previous_page': 'x' * 2049}, 'PREVIOUS_PAGE_SHAPE'),
            (first, {'previous_page': 'x\ny'}, 'PREVIOUS_PAGE_SHAPE'),
            (profile, {'previous_page': ''}, 'ENVELOPE_KEYS'),
            (first, {'previous_page': '', 'random_key': 'not admitted'}, 'ENVELOPE_KEYS'),
            (first, {'previous_page': '', 'error': None}, 'ENVELOPE_ERROR_KEY'),
            (first, {'previous_page': '', 'next_page': 'https://example.invalid/?page=2'}, 'NEXT_ORIGIN'),
            (first, {'previous_page': '', 'results': 'not a list'}, 'ENVELOPE_RESULTS_LIST'),
            (second, {'previous_page': '', 'total_count': 4}, 'TOTAL_VALUE'),
        ):
            with self.subTest(rule=rule, route=route):
                case = full_routes()
                case[route].update(fields)
                reader = Fake(case)
                with self.assertRaises(r.ListingBlocked) as failure:
                    r.reconcile(config_data(), reader)
                self.assertEqual(failure.exception.rule, rule)
                self.assertFalse(reader.admitted)
        for field_page in (first, second):
            with self.subTest(field_page=field_page):
                case = full_routes()
                for page in (first, second):
                    del case[page]['total_count']
                case[field_page]['previous_page'] = 'opaque'
                reader = Fake(case)
                with self.assertRaises(r.ListingBlocked) as failure:
                    r.reconcile(config_data(), reader)
                self.assertEqual(failure.exception.rule, 'END_COUNT')
                self.assertFalse(reader.admitted)

    def test_fixed_account_validation_label_requires_opt_in_and_preserves_redaction(self):
        raw = r.gate.canonical(config_data()).decode()
        account1, account2 = (r.page_route(r.ACCOUNT_LIST, i) for i in (1, 2))
        target = r.page_route(PROFILE_LIST, 1)
        for route, replacement, rule in (
            (account2, {**full_routes()[account2], "total_count": 4}, "TOTAL_VALUE"),
            (account2, {**full_routes()[account2], "page": 7}, "PAGE_NUMBER"),
            (account2, ["raw-response-marker"], "ENVELOPE_OBJECT"),
            (account2, {"error": "raw-response-marker", "unexpected": True}, "ENVELOPE_ERROR_KEY"),
            (account2, {"results": [], "synthetic_sensitive": "raw-response-marker"}, "ENVELOPE_KEYS"),
            (account2, {"pagination": {"internal": "raw-response-marker"}, "count": 7, "results": []}, "ENVELOPE_KEYS"),
            (account2, {"has_more": True, "results": []}, "ENVELOPE_KEYS"),
            (account2, {"per_page": 50.0, "results": []}, "ENVELOPE_KEYS"),
            (account2, {"links": ["raw-response-marker"], "results": []}, "ENVELOPE_KEYS"),
            (account2, {"status": None, "results": []}, "ENVELOPE_KEYS"),
            # Unknown keys take precedence even if results is missing or is not a list.
            (account2, {"synthetic_sensitive": "raw-response-marker"}, "ENVELOPE_KEYS"),
            (account2, {"synthetic_sensitive": "raw-response-marker", "results": False}, "ENVELOPE_KEYS"),
            # #950: an unrecognized key first, a known technical name after it. The report must
            # describe the first key ('other' and its coarse type), not the known one behind it.
            (account2, {"synthetic_sensitive": "raw-response-marker",
                        "pagination": {"internal": "raw-response-marker"}, "results": []}, "ENVELOPE_KEYS"),
            (account2, {"synthetic_sensitive": {"nested": "raw-response-marker"},
                        "status": None, "results": []}, "ENVELOPE_KEYS"),
            (account2, {"synthetic_sensitive": True, "has_more": False, "results": []}, "ENVELOPE_KEYS"),
            (account2, {}, "ENVELOPE_RESULTS_LIST"),
            (account2, {"results": "raw-response-marker"}, "ENVELOPE_RESULTS_LIST"),
            (account2, {**full_routes()[account2], "results": [{"id": "invalid-external-id", "title": "private-title"}]}, "ROW_FIELDS"),
            (account1, {**full_routes()[account1], "next_page": "?invalid-query-syntax"}, "NEXT_SYNTAX"),
            (target, {"results": [], "synthetic_sensitive": "raw-response-marker"}, None),
        ):
            for detail, label in ((False, False), (True, False), (True, True)):
                with self.subTest(route=route, rule=rule, detail=detail, label=label), tempfile.TemporaryDirectory() as folder:
                    routes = full_routes()
                    routes[route] = replacement
                    sealed = {}

                    class DiagnosticFake(Fake):
                        def request(self, method, path):
                            value = super().request(method, path)
                            if getattr(self, "account_diagnostics_enabled", False) and path.startswith(r.ACCOUNT_LIST + "?"):
                                self.account_diagnostic = ("LIST_VALIDATION", 200, self.calls)
                            return value

                    reader = DiagnosticFake(routes)
                    env = {"RECONCILE_CONFIG_JSON": raw, "RECONCILE_CONFIG_SHA256": digest(raw),
                           "RECONCILE_OUTPUT_DIR": str(Path(folder)/"out"), "GITHUB_RUN_ID": "42", "GITHUB_SHA": "b"*40}
                    with patch.object(r, "envelope"), patch.object(r.primary, "admission"), self.assertRaises(r.gate.Blocked) as raised:
                        r.execute(env, None, clock=lambda: 0, factory=lambda *_, reader=reader: reader,
                                  include_failure_stage=True, include_account_failure_detail=detail,
                                  include_validation_rule=label,
                                  seal=lambda _, value, path, sealed=sealed: sealed.update({path.name: copy.deepcopy(value)}))
                    self.assertEqual(str(raised.exception), "")
                    report = sealed["source-duplicates.age"]
                    self.assertEqual(report["phase"], "UNKNOWN")
                    self.assertEqual(report["writes"], 0)
                    self.assertEqual(report["calls"], reader.calls)
                    fields = report.get("account_failure_detail")
                    if detail and rule:
                        expected = {"response_class": "LIST_VALIDATION", "http_status": 200,
                                    "get_attempt": reader.calls}
                        if label:
                            expected["validation_rule"] = rule
                            if rule == "ENVELOPE_KEYS":
                                # #950: the shape reported is the FIRST unexpected key in
                                # response order, so a known technical name later in the same
                                # envelope must not be the one that gets reported. The expected
                                # value is computed from that first key rather than hand-mapped.
                                first_key = next(k for k in replacement if k != "results")
                                names = {"pagination": "pagination", "has_more": "has_more",
                                         "per_page": "per_page", "links": "links",
                                         "status": "status"}
                                kinds = {str: "string", int: "number", float: "number",
                                         bool: "boolean", dict: "object", list: "array",
                                         type(None): "null"}
                                expected["envelope_key"] = {
                                    "name": names.get(first_key, "other"),
                                    "type": kinds[type(replacement[first_key])]}
                        self.assertEqual(fields, expected)
                        if not label:
                            # #944: the detail-enabled, validation-rule-disabled case is the
                            # contract of its own. Pin the three existing fields and the absence
                            # of the opt-in field explicitly instead of leaning on dict equality.
                            self.assertEqual(set(fields), {'response_class', 'http_status', 'get_attempt'})
                            self.assertEqual(fields['response_class'], 'LIST_VALIDATION')
                            self.assertEqual(fields['http_status'], 200)
                            # type() rather than isinstance(): bool subclasses int, and a True
                            # would pass isinstance while not being a call count.
                            self.assertIs(type(fields['get_attempt']), int)
                            self.assertNotIn('validation_rule', fields)
                            self.assertNotIn('envelope_key', fields)
                    else:
                        self.assertIsNone(fields)
                    for fragment in ("raw-response-marker", "invalid-external-id", "private-title", "synthetic_sensitive", UNRELATED_URL):
                        self.assertNotIn(fragment, json.dumps(report))
                    self.assertFalse(reader.admitted)

    def test_rule_label_cannot_be_requested_without_existing_detail_opt_in(self):
        with patch.object(r, "envelope") as envelope, self.assertRaisesRegex(
            r.gate.Blocked, "^include_validation_rule requires include_account_failure_detail$"
        ):
            r.execute({}, None, include_validation_rule=True)
        envelope.assert_not_called()

    def test_identical_repeat_is_unknown_instead_of_claiming_absence(self):
        routes = full_routes()
        first, second = (r.page_route(r.ACCOUNT_LIST, i) for i in (1, 2))
        routes[second]['results'].append(copy.deepcopy(routes[first]['results'][0]))
        with self.assertRaises(r.gate.Blocked):
            r.reconcile(config_data(), Fake(routes))

    def test_minimal_next_page_link_uses_fixed_page_size(self):
        routes = full_routes()
        routes[r.page_route(r.ACCOUNT_LIST, 1)]['next_page'] = '?page=2'
        result = r.reconcile(config_data(), Fake(routes))
        self.assertEqual(result['outcomes'][0]['state'], 'EXACT_UNTAGGED')

    def test_uncertain_count_full_page_and_page_cap_have_no_absence_result(self):
        rows = [{'id': f'document-{i+100}', 'title': 'Irrelevant'} for i in range(50)]
        route = r.page_route(PROFILE_LIST, 1)
        for first, cap in (({'page': 1, 'results': rows}, 15),
                           ({'page': 1, 'next_page': r.page_route(PROFILE_LIST, 2), 'results': rows}, 1)):
            with patch.object(r, 'MAX_PAGES', cap), self.assertRaises(r.gate.Blocked):
                r.scan_listing(Fake({route: first}), PROFILE_LIST, config_data()['sources'])

    def test_matching_metadata_and_tag_shape_do_not_overclaim(self):
        routes = full_routes(); routes['/api/document-9?fields='+r.DOC_FIELDS]['tags'] = ['odd']
        hit = r.reconcile(config_data(), Fake(routes))['outcomes'][0]
        self.assertEqual(hit['state'], 'AMBIGUOUS_OR_METADATA_MISMATCH')
        self.assertEqual(hit['matches'], [])
        self.assertEqual(hit['candidate_count'], 1)
        self.assertNotIn('document-9', json.dumps(hit))

    def test_failed_run_seals_only_unknown_binding_and_counts(self):
        c = config_data(); raw = r.gate.canonical(c).decode(); sealed = {}
        routes = full_routes(); routes[r.page_route(r.ACCOUNT_LIST, 2)]['total_count'] = 4
        with tempfile.TemporaryDirectory() as root:
            env = {'RECONCILE_CONFIG_JSON': raw, 'RECONCILE_CONFIG_SHA256': digest(raw),
                       'RECONCILE_OUTPUT_DIR': str(Path(root)/'out'), 'GITHUB_RUN_ID': '42', 'GITHUB_SHA': 'b'*40}
            with patch.object(r, 'envelope'), patch.object(r.primary, 'admission'), self.assertRaises(r.gate.Blocked):
                r.execute(env, None, clock=lambda: 0, factory=lambda *_: Fake(routes),
                          seal=lambda _, val, path: sealed.update({path.name: copy.deepcopy(val)}))
        report = sealed['source-duplicates.age']
        self.assertEqual(report['phase'], 'UNKNOWN')
        self.assertEqual(set(report), {'phase', 'calls', 'run_id', 'run_attempt', 'executor_sha',
                                       'config_sha256', 'writes', 'recreate_allowed'})
        self.assertFalse(report['recreate_allowed'])

    def test_serialized_ambiguous_evidence_retains_counts_only(self):
        raw = r.gate.canonical(config_data()).decode(); sealed = {}
        routes = full_routes()
        routes['/api/document-9?fields='+r.DOC_FIELDS]['description'] = 'Different private metadata'
        with tempfile.TemporaryDirectory() as root:
            env = {'RECONCILE_CONFIG_JSON': raw, 'RECONCILE_CONFIG_SHA256': digest(raw),
                   'RECONCILE_OUTPUT_DIR': str(Path(root)/'out'), 'GITHUB_RUN_ID': '42', 'GITHUB_SHA': 'b'*40}
            with patch.object(r, 'envelope'), patch.object(r.primary, 'admission'):
                self.assertTrue(r.execute(env, None, clock=lambda: 0, factory=lambda *_: Fake(routes),
                                          seal=lambda _, val, path: sealed.update({path.name: r.gate.canonical(val)})))
        report = sealed['source-duplicates.age']
        self.assertNotIn(b'document-9', report)
        self.assertNotIn(b'Different private metadata', report)
        self.assertEqual(json.loads(report)['outcomes'][0]['candidate_count'], 1)
        self.assertEqual(json.loads(report)['outcomes'][0]['matches'], [])

    def test_five_calls_cannot_distinguish_profile_account_or_match_failure(self):
        raw = r.gate.canonical(config_data()).decode()

        def p(page):
            return r.page_route(PROFILE_LIST, page)

        def a(page):
            return r.page_route(r.ACCOUNT_LIST, page)

        def row(index):
            return {'id': f'document-{index}', 'title': 'Fixture unrelated'}

        fixture = full_routes
        secret_error = 'synthetic sensitive response, never log or seal'
        details = '/api/document-9?fields=' + r.DOC_FIELDS
        cases = [
            ('PROFILE_LIST', {p(1): {'page': 1, 'total_count': 3, 'next_page': '?page=2', 'results': [row(1)]},
                              p(2): {'page': 2, 'total_count': 3, 'next_page': '?page=3', 'results': [row(2)]}}, p(3)),
            ('ACCOUNT_LIST', {}, a(2)),
            ('MATCH_VALIDATION', {a(1): {'results': [fixture()[a(2)]['results'][0]], 'total_count': 1}}, details),
        ]
        for stage, updates, failure in cases:
            for enable in (False, True):
                with self.subTest(stage=stage, enable=enable), tempfile.TemporaryDirectory() as root:
                    routes = fixture() | updates
                    routes.pop(failure, None)
                    sealed = {}

                    class Failure(Fake):
                        def __init__(self, routes, failing_path):
                            super().__init__(routes)
                            self.failing_path = failing_path

                        def request(self, method, path):
                            if path == self.failing_path:
                                self.calls += 1
                                raise RuntimeError(secret_error)
                            return super().request(method, path)

                    env = {'RECONCILE_CONFIG_JSON': raw, 'RECONCILE_CONFIG_SHA256': digest(raw),
                           'RECONCILE_OUTPUT_DIR': str(Path(root)/'out'), 'GITHUB_RUN_ID': '42', 'GITHUB_SHA': 'b'*40}
                    with patch.object(r, 'envelope'), patch.object(r.primary, 'admission'), self.assertRaises(RuntimeError):
                        r.execute(env, None, clock=lambda: 0, factory=lambda *_, fixture_routes=routes, failing_path=failure: Failure(fixture_routes, failing_path),
                                  seal=lambda _, value, path, sink=sealed: sink.update({path.name: r.gate.canonical(value)}),
                                  include_failure_stage=enable)
                    evidence = sealed['source-duplicates.age']
                    self.assertNotIn(secret_error.encode(), evidence)
                    result = json.loads(evidence)
                    self.assertEqual((result['phase'], result['calls'], result['writes']), ('UNKNOWN', 5, 0))
                    self.assertNotIn('outcomes', result)
                    if enable:
                        self.assertEqual(result['failure_stage'], stage)
                    else:
                        self.assertNotIn('failure_stage', result)

    def test_setup_and_finalization_stages_are_labelled_through_the_validator(self):
        # #940: SETUP and FINALIZATION are stage labels too, and FINALIZATION now goes through
        # the same validator as the transitions inside reconcile().
        secret_error = 'synthetic setup error, not for evidence'
        raw = r.gate.canonical(config_data()).decode()
        for stage, enable in (('SETUP', False), ('SETUP', True), ('FINALIZATION', False),
                              ('FINALIZATION', True)):
            with self.subTest(stage=stage, enable=enable), tempfile.TemporaryDirectory() as root:
                sealed = {}
                env = {'RECONCILE_CONFIG_JSON': raw, 'RECONCILE_CONFIG_SHA256': digest(raw),
                       'RECONCILE_OUTPUT_DIR': str(Path(root)/'out'), 'GITHUB_RUN_ID': '42',
                       'GITHUB_SHA': 'b'*40}
                ticks = iter([0, 0] + [400] * 20)

                def clock_after_setup(ticks=ticks):
                    return next(ticks)

                def failing_factory(*_):
                    raise RuntimeError(secret_error)

                expected_error = RuntimeError if stage == 'SETUP' else r.gate.Blocked
                with patch.object(r, 'envelope'), patch.object(r.primary, 'admission'), \
                        self.assertRaises(expected_error):
                    r.execute(env, None, clock=clock_after_setup if stage == 'FINALIZATION' else (lambda: 0),
                              factory=failing_factory if stage == 'SETUP' else (lambda c, t: Fake(full_routes())),
                              seal=lambda _, value, path, sink=sealed: sink.update({path.name: r.gate.canonical(value)}),
                              include_failure_stage=enable)
                evidence = sealed['source-duplicates.age']
                self.assertNotIn(secret_error.encode(), evidence)
                result = json.loads(evidence)
                self.assertEqual(result['phase'], 'UNKNOWN')
                if enable:
                    self.assertEqual(result['failure_stage'], stage)
                else:
                    self.assertNotIn('failure_stage', result)
                if stage == 'SETUP':
                    self.assertEqual(result['calls'], 0)

    def test_diagnostic_runs_are_marked_in_the_actions_list_without_evidence(self):
        # #940: a fixed indicator distinguishes a diagnostic run from a default run, and the
        # display name still carries no stage, source identifier or config content.
        root = Path(__file__).resolve().parents[1]
        flow = yaml.safe_load((root / r.WORKFLOW).read_text())
        run_name = flow['run-name']
        self.assertIn('include_failure_stage', run_name)
        self.assertIn('[diagnostics]', run_name)
        for forbidden in ('failure_stage }}', 'outcome', 'source_url', 'description'):
            self.assertNotIn(forbidden, run_name)

    def test_account_failure_diagnostics_are_opt_in_bounded_and_sealed_only(self):
        secret = 'synthetic private error, not for evidence'
        last = r.page_route(r.ACCOUNT_LIST, 2)
        raw = r.gate.canonical(config_data()).decode()

        class Response(io.BytesIO):
            status = 200

            def __init__(self, value):
                super().__init__(value)
                self.headers = {}

        for variant, expected in (("http", ('HTTP_ERROR', 403, 5)),
                                  ("transport", ('TRANSPORT', None, 5)),
                                  # #942: a protocol-level failure is a transport failure.
                                  ("truncated", ('TRANSPORT', None, 5)),
                                  ("redirect", ('REDIRECT_BLOCKED', 302, 5)),
                                  ("json", ('INVALID_JSON', 200, 5)),
                                  ("listing", ('LIST_VALIDATION', 200, 5)),
                                  ("good", None), ("profile", None)):
            for detailed in (False, True):
                with self.subTest(variant=variant, detailed=detailed), tempfile.TemporaryDirectory() as td:
                    routes = full_routes(); paths = []; sealed = {}

                    class Opener:
                        def open(self, req, timeout, variant=variant, routes=routes, paths=paths):
                            assert timeout == 30 and req.get_method() == 'GET'
                            route = req.full_url.removeprefix('https://www.geni.com')
                            paths.append(route)
                            if route == r.page_route(PROFILE_LIST, 1) and variant == 'profile':
                                raise urllib.error.HTTPError(req.full_url, 403, secret, {}, None)
                            if route == last:
                                if variant == 'http':
                                    raise urllib.error.HTTPError(req.full_url, 403, secret, {}, io.BytesIO(secret.encode()))
                                if variant == 'redirect':
                                    raise r.RedirectBlocked(302)
                                if variant == 'transport':
                                    raise urllib.error.URLError(secret)
                                if variant == 'truncated':
                                    raise http.client.IncompleteRead(secret.encode())
                                if variant == 'json':
                                    return Response(secret.encode())
                                if variant == 'listing':
                                    return Response(r.gate.canonical({'results': [], 'unexpected': secret}))
                            return Response(r.gate.canonical(routes[route]))

                    env = {'RECONCILE_CONFIG_JSON': raw, 'RECONCILE_CONFIG_SHA256': digest(raw),
                           'RECONCILE_OUTPUT_DIR': str(Path(td)/'out'), 'GITHUB_RUN_ID': '42', 'GITHUB_SHA': 'b'*40}
                    with patch.object(r, 'envelope'), patch.object(r.primary, 'admission'):
                        def execute_case(opener, env=env, sealed=sealed, detailed=detailed):
                            return r.execute(env, None, clock=lambda: 0, include_failure_stage=True,
                                include_account_failure_detail=detailed,
                                factory=lambda c, t: r.Reader(c, t, opener=opener, sleep=lambda _: None, wallclock=lambda: 0),
                                seal=lambda _, value, path: sealed.update({path.name: r.gate.canonical(value)}))
                        if variant == 'good':
                            self.assertTrue(execute_case(Opener()))
                        else:
                            with self.assertRaises((r.gate.Blocked, urllib.error.URLError,
                                                    http.client.HTTPException, json.JSONDecodeError)):
                                execute_case(Opener())
                    self.assertEqual(sealed['preflight.age'], b'{"preflight":true}')
                    evidence = sealed['source-duplicates.age']; report = json.loads(evidence)
                    self.assertNotIn(secret.encode(), evidence)
                    self.assertNotIn(r.ACCOUNT_LIST.encode(), evidence)
                    if variant != 'good':
                        self.assertEqual(report['phase'], 'UNKNOWN')
                        self.assertNotIn('outcomes', report)
                    self.assertEqual(report['calls'], len(paths))
                    self.assertEqual(len(paths), {'profile': 3, 'good': 6}.get(variant, 5))
                    self.assertEqual(report['writes'], 0)
                    if detailed and expected is not None:
                        self.assertEqual(report['account_failure_detail'], dict(zip(
                            ('response_class', 'http_status', 'get_attempt'), expected, strict=True)))
                    else:
                        self.assertNotIn('account_failure_detail', report)

    def test_expiry_between_account_pages_reports_the_attempt_that_did_not_happen(self):
        # #942: the deadline passing between two account-list pages must report the GET that was
        # never attempted - null status and null ordinal from the pre-request reset - and must
        # not send that GET.
        raw = r.gate.canonical(config_data()).decode()
        sealed = {}
        opened = []
        state = {'expired': False}
        routes = full_routes()

        class Response:
            status = 200

            def __init__(self, value):
                self.value = value
                self.headers = {}

            def read(self, limit=-1):
                return self.value

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        class Opener:
            def open(self, req, timeout):
                route = req.full_url.removeprefix('https://www.geni.com')
                opened.append(route)
                if route == r.page_route(r.ACCOUNT_LIST, 1):
                    state['expired'] = True
                return Response(r.gate.canonical(routes[route]))

        env = {'RECONCILE_CONFIG_JSON': raw, 'RECONCILE_CONFIG_SHA256': digest(raw),
               'RECONCILE_OUTPUT_DIR': str(Path(tempfile.mkdtemp())/'out'),
               'GITHUB_RUN_ID': '42', 'GITHUB_SHA': 'b'*40}
        with patch.object(r, 'envelope'), patch.object(r.primary, 'admission'), \
                self.assertRaises(r.gate.Blocked):
            r.execute(env, None, clock=lambda: 0, include_failure_stage=True,
                      include_account_failure_detail=True,
                      factory=lambda c, t: r.Reader(c, t, opener=Opener(), sleep=lambda _: None,
                                                    wallclock=lambda: 400 if state['expired'] else 0),
                      seal=lambda _, value, path: sealed.update({path.name: r.gate.canonical(value)}))
        report = json.loads(sealed['source-duplicates.age'])
        self.assertEqual(report['failure_stage'], 'ACCOUNT_LIST')
        self.assertEqual(report['account_failure_detail'],
                         {'response_class': 'NOT_ATTEMPTED', 'http_status': None, 'get_attempt': None})
        self.assertEqual(report['calls'], len(opened))
        self.assertIn(r.page_route(r.ACCOUNT_LIST, 1), opened)
        self.assertNotIn(r.page_route(r.ACCOUNT_LIST, 2), opened)

    def test_account_detail_requires_explicit_stage_opt_in_before_any_read(self):
        with patch.object(r, 'envelope') as envelope, self.assertRaisesRegex(
            r.gate.Blocked, '^include_account_failure_detail requires include_failure_stage$'
        ):
            r.execute({}, None, include_account_failure_detail=True)
        envelope.assert_not_called()

    def test_protected_workflow_exposes_single_default_off_validation_rule_input(self):
        root = Path(__file__).resolve().parents[1]
        flow = yaml.safe_load((root / r.WORKFLOW).read_text())
        assert set(flow[True]) == {'workflow_dispatch'}
        inputs = flow[True]['workflow_dispatch']['inputs']
        assert set(inputs) == {'executor_sha', 'config_sha256', 'confirm', 'include_failure_stage',
                               'include_account_failure_detail', 'include_validation_rule'}
        for flag in ('include_failure_stage', 'include_account_failure_detail', 'include_validation_rule'):
            assert inputs[flag]['type'] == 'boolean' and inputs[flag]['default'] is False
            assert inputs[flag]['required'] is False
        assert set(flow['jobs']) == {'source'}
        job = flow['jobs']['source']
        assert job['environment'] == 'secondary-readonly-evidence'
        assert flow['permissions'] == {'contents': 'read', 'actions': 'read'}
        steps = job['steps']
        runner = next(step for step in steps if step.get('name') == 'GET-only source reconciliation')
        assert runner['env']['RECONCILE_INCLUDE_VALIDATION_RULE'] == '${{ inputs.include_validation_rule }}'
        assert 'RECONCILE_INCLUDE_VALIDATION_RULE' not in runner['run']
        assert next(step for step in steps if step.get('name') == 'Preserve encrypted source evidence')['with']['retention-days'] == 1

    def test_production_entry_point_keeps_label_default_off_and_prints_fixed_text(self):
        for value in (None, 'false', 'true', 'True', '1'):
            env = {'RECONCILE_INCLUDE_FAILURE_STAGE': 'true', 'RECONCILE_INCLUDE_ACCOUNT_FAILURE_DETAIL': 'true'}
            if value is not None:
                env['RECONCILE_INCLUDE_VALIDATION_RULE'] = value
            with (self.subTest(value=value), patch.dict(r.os.environ, env, clear=True),
                  patch.object(r, 'execute', side_effect=RuntimeError('private fixture error')) as execute,
                  patch('builtins.print') as log):
                self.assertEqual(r.main(), 1)
            self.assertEqual(execute.call_args.kwargs, {'include_failure_stage': True,
                'include_account_failure_detail': True, 'include_validation_rule': value == 'true'})
            # #944: with the input unset, the production entry point must hand execute a plain
            # False, never a None it would have to interpret, and never True.
            received = execute.call_args.kwargs['include_validation_rule']
            if value is None:
                self.assertIs(received, False)
            log.assert_called_once_with('primary source duplicate read stopped; outcome unknown; no writes')

    def test_production_entry_point_maps_each_diagnostic_flag_independently(self):
        flags = ('RECONCILE_INCLUDE_FAILURE_STAGE', 'RECONCILE_INCLUDE_ACCOUNT_FAILURE_DETAIL')
        for flag in flags:
            for value in (None, 'false', 'True', '1', 'true'):
                env = {} if value is None else {flag: value}
                with (self.subTest(flag=flag, value=value), patch.object(r.os, 'environ', env),
                      patch.object(r, 'execute', side_effect=RuntimeError('private fixture error')) as execute,
                      patch('builtins.print') as log):
                    self.assertEqual(r.main(), 1)
                kwargs = execute.call_args.kwargs
                expected = {'include_failure_stage': flag == 'RECONCILE_INCLUDE_FAILURE_STAGE',
                            'include_account_failure_detail': flag == 'RECONCILE_INCLUDE_ACCOUNT_FAILURE_DETAIL',
                            'include_validation_rule': False}
                for name, enabled in expected.items():
                    self.assertIs(kwargs[name], enabled and value == 'true')
                log.assert_called_once_with('primary source duplicate read stopped; outcome unknown; no writes')

    def test_factory_failure_seals_unknown_and_zero_calls(self):
        raw = r.gate.canonical(config_data()).decode(); sealed = {}

        def failing_factory(*_):
            raise r.gate.Blocked()

        with tempfile.TemporaryDirectory() as root:
            env = {'RECONCILE_CONFIG_JSON': raw, 'RECONCILE_CONFIG_SHA256': digest(raw),
                   'RECONCILE_OUTPUT_DIR': str(Path(root)/'out'), 'GITHUB_RUN_ID': '42', 'GITHUB_SHA': 'b'*40}
            with patch.object(r, 'envelope'), patch.object(r.primary, 'admission'), self.assertRaises(r.gate.Blocked):
                r.execute(env, None, clock=lambda: 0, factory=failing_factory,
                          seal=lambda _, val, path: sealed.update({path.name: copy.deepcopy(val)}))
        self.assertEqual(sealed['source-duplicates.age']['phase'], 'UNKNOWN')
        self.assertEqual(sealed['source-duplicates.age']['calls'], 0)
        self.assertNotIn('outcomes', sealed['source-duplicates.age'])

    def test_unbound_or_wrong_sized_config_never_admits(self):
        c = config_data(); raw = r.gate.canonical(c).decode()
        self.assertEqual(r.config(raw, digest(raw), lambda: 0), c)
        for changes in ({'sources': c['sources'][:4]}, {'expires_at': -1}, {'schema': 1}):
            data = r.gate.canonical(c | changes).decode()
            with self.assertRaises(r.gate.Blocked):
                r.config(data, digest(data), lambda: 0)
        with self.assertRaises(r.gate.Blocked):
            r.config(raw, 'f'*64, lambda: 0)

    def test_closed_get_language_rejects_write_unbound_detail_and_wrong_scope_before_transport(self):
        reader = r.Reader(config_data(), 'fixture', opener=None, wallclock=lambda: 0)
        for method, route in [('POST', OWNER_PATH), ('GET','/api/document-1?fields='+r.DOC_FIELDS),
                              ('GET','/api/profile-990003/documents?page=1&per_page=50'),
                              ('GET','/api/user/uploaded-documents?page=1&per_page=50&fields=id')]:
            with self.assertRaises(r.gate.Blocked):
                reader.request(method, route)
        self.assertEqual(reader.calls, 0)

    def test_exact_protected_environment_and_live_branch_policy_as_fixtures(self):
        e = {'GITHUB_REPOSITORY': r.gate.REPO, 'GITHUB_EVENT_NAME': 'workflow_dispatch',
             'GITHUB_REF': 'refs/heads/master', 'GITHUB_ACTOR': 'reihlinstinct',
             'GITHUB_TRIGGERING_ACTOR': 'reihlinstinct', 'GITHUB_RUN_ATTEMPT': '1',
             'RECONCILE_CONFIRM': r.CONFIRM, 'GITHUB_SHA': 'a'*40,
             'RECONCILE_EXECUTOR_SHA': 'a'*40, 'RECONCILE_CONFIG_SHA256': 'b'*64,
             'GITHUB_RUN_ID': '22'}
        paths = {'actions/runs/22': {'head_sha': 'a'*40, 'run_attempt': 1, 'path': r.WORKFLOW,
                  'head_branch': 'master', 'event': 'workflow_dispatch',
                  'display_title': 'primary-duplicates:'+'b'*64+':'+'a'*40,
                  'actor': {'login': 'reihlinstinct'}, 'triggering_actor': {'login': 'reihlinstinct'}},
                'environments/secondary-readonly-evidence': {'can_admins_bypass': False,
                  'deployment_branch_policy': {'protected_branches': False, 'custom_branch_policies': True},
                  'protection_rules': [{'type': 'required_reviewers', 'prevent_self_review': True,
                     'reviewers': [{'reviewer': {'login': 'reihl'}}]}, {'type': 'branch_policy'}]},
                'environments/secondary-readonly-evidence/deployment-branch-policies':
                  {'total_count': 1, 'branch_policies': [{'name': 'master', 'type': 'branch'}]}}
        r.envelope(e, lambda p: paths[p])
        # #940: the diagnostic run title carries the workflow's marker, and envelope() has to
        # accept exactly that title for a diagnostic run and refuse it for a default one.
        marked = 'primary-duplicates [diagnostics]:' + 'b'*64 + ':' + 'a'*40
        with self.assertRaises(r.gate.Blocked):
            r.envelope(e, lambda p: (paths[p] | {'display_title': marked})
                       if p == 'actions/runs/22' else paths[p])
        diagnostic = paths['actions/runs/22'] | {'display_title': marked}
        r.envelope(e, lambda p: diagnostic if p == 'actions/runs/22' else paths[p], diagnostics=True)
        for title in ('primary-duplicates:' + 'b'*64 + ':' + 'a'*40,
                      'primary-duplicates [diagnostics]:' + 'b'*64 + ':' + 'c'*40):
            with self.subTest(title=title), self.assertRaises(r.gate.Blocked):
                r.envelope(e, lambda p, title=title: (paths[p] | {'display_title': title})
                           if p == 'actions/runs/22' else paths[p], diagnostics=True)
        for key, value in [('GITHUB_RUN_ATTEMPT','2'), ('GITHUB_REF','refs/heads/other'),
                           ('RECONCILE_CONFIG_SHA256','c'*64), ('GITHUB_TRIGGERING_ACTOR','someone')]:
            with self.subTest(key=key), self.assertRaises(r.gate.Blocked):
                r.envelope(e | {key: value}, lambda p: paths[p])
        paths['environments/secondary-readonly-evidence']['can_admins_bypass'] = True
        with self.assertRaises(r.gate.Blocked):
            r.envelope(e, lambda p: paths[p])

    def test_transport_budget_and_expiry_refuse_before_any_network(self):
        reader = r.Reader(config_data(), 'fixture', wallclock=lambda: 300)
        with self.assertRaises(r.gate.Blocked):
            reader.request('GET', OWNER_PATH)
        reader = r.Reader(config_data(), 'fixture', wallclock=lambda: 0)
        reader.seen.update(f'fake-{n}' for n in range(r.MAX_CALLS))
        with self.assertRaises(r.gate.Blocked):
            reader.request('GET', OWNER_PATH)
        self.assertEqual(reader.calls, 0)

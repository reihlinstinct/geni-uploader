"""Invented fixtures, no network or identifying records."""
import copy
from unittest.mock import patch

import pytest

import geni_uploader.runners.tree_crawl as t
from geni_uploader.core.people import Blocked


def pid(n):
    return f'profile-{n}'


def cfg(**kw):
    c = {'schema': 1, 'owner': pid(101), 'expect_name': 'ZZ Owner', 'recipient': 'age1' + 'a' * 58,
         'expires_at': 900, 'max_family_reads': 3, 'seeds': [], 'done_z': ''}
    c.update(kw)
    return copy.deepcopy(c)


class Client:
    """Synthetic chain: profile-N has neighbours N-1 and N+1."""
    def __init__(self):
        self.calls = []
        self.allowed = set()

    def allow(self, route):
        self.allowed.add(route)

    def request(self, method, route):
        assert method == 'GET' and route in self.allowed
        self.calls.append(route)
        if '/immediate-family' in route:
            n = int(route.split('profile-')[1].split('/')[0])
            nodes = {pid(k): {'id': pid(k)} for k in (n - 1, n, n + 1) if k > 0}
            return {'focus': {'id': pid(n)}, 'nodes': nodes}
        return {'id': pid(101), 'first_name': 'ZZ', 'last_name': 'Owner'}


def test_pack_roundtrip():
    ids = [pid(6000000228851379870), pid(5), pid(6000000228851088789)]
    assert t.unpack_ids(t.pack_ids(ids)) == set(ids)
    assert t.unpack_ids('') == set()


def test_budget_stops_and_frontier_resumes():
    c, saved = Client(), []
    r = t.crawl(cfg(), c, saved.append, lambda: 200)
    assert r['phase'] == 'CRAWL_BUDGET_REACHED' and r['family_reads'] == 3
    assert r['expanded'] == [pid(101), pid(100), pid(102)]
    assert sorted(r['frontier']) == [pid(103), pid(99)]
    assert saved[-1]['record'] == 'final' and r['read_only'] is True and r['complete_tree'] is False
    # resume: frontier as seeds, expanded + frontier recorded as known so nothing is read twice
    c2 = Client()
    r2 = t.crawl(cfg(seeds=r['frontier'], done_z=r['state_done_z']), c2, lambda _: None, lambda: 200)
    reads = [x.split('/')[2] for x in c2.calls if 'immediate-family' in x]
    assert reads == [pid(99), pid(103), pid(98)][:len(reads)] or pid(101) not in reads
    assert pid(101) not in reads and pid(100) not in reads and pid(102) not in reads
    assert r2['family_reads'] == 3


def test_rate_headers_are_saved_numeric_only():
    c, saved = Client(), []
    c.rate = {'limit': 40, 'remaining': 39, 'window': 10}
    t.crawl(cfg(max_family_reads=1), c, saved.append, lambda: 200)
    rates = [x['rate'] for x in saved if x['record'] == 'response']
    assert rates and all(r == {'limit': 40, 'remaining': 39, 'window': 10} for r in rates)


def test_queue_empty():
    c = Client(); old = c.request
    def request(method, route):
        if '/immediate-family' in route:
            n = int(route.split('profile-')[1].split('/')[0])
            return {'focus': {'id': pid(n)}, 'nodes': {pid(n): {}}}
        return old(method, route)
    c.request = request
    r = t.crawl(cfg(), c, lambda _: None, lambda: 200)
    assert r['phase'] == 'CRAWL_QUEUE_EMPTY' and r['family_reads'] == 1


def test_transport_failure_stops_without_retry():
    c = Client()
    def fail(*_): raise OSError()
    c.request = fail
    r = t.crawl(cfg(), c, lambda _: None, lambda: 200)
    assert r['phase'] == 'STOPPED' and r['requests'] == 1


def test_wrong_owner_stops():
    c = Client(); c.request = lambda *_: {'id': pid(999), 'first_name': 'ZZ', 'last_name': 'Owner'}
    assert t.crawl(cfg(), c, lambda _: None, lambda: 200)['phase'] == 'STOPPED'


def test_expiry_stops_before_any_call():
    c = Client()
    r = t.crawl(cfg(), c, lambda _: None, lambda: 901)
    assert r['phase'] == 'STOPPED' and not c.calls


@pytest.mark.parametrize('change', ['error', 'next_page', 'foreign_edge', 'wrong_focus'])
def test_malformed_family_terminal(change):
    c = Client(); old = c.request
    def request(method, route):
        if '/immediate-family' not in route: return old(method, route)
        f = old(method, route)
        if change in ('error', 'next_page'): f[change] = 'ZZ'
        if change == 'foreign_edge': f['nodes']['https://evil.invalid'] = {}
        if change == 'wrong_focus': f['focus']['id'] = pid(999)
        return f
    c.request = request
    assert t.crawl(cfg(), c, lambda _: None, lambda: 200)['phase'] == 'STOPPED'


@pytest.mark.parametrize('field,value', [('schema', True), ('max_family_reads', 0), ('max_family_reads', 1401),
                                        ('seeds', ['evil']), ('done_z', '!!'), ('expires_at', True)])
def test_closed_config(field, value):
    with pytest.raises(Blocked): t.config(cfg(**{field: value}))


def test_get_only_pacing_and_no_repeat():
    with patch.object(t.time, 'time', lambda: 200), patch.object(t.time, 'sleep') as sleep:
        v = t.Vendor('ZZ-token-123', cfg()); route = '/api/' + pid(101) + '/immediate-family?fields=' + t.FAMILY_FIELDS
        v.allow(route)
        with pytest.raises(Blocked): v.admit_vendor('POST', route)
        v.admit_vendor('GET', route)
        with pytest.raises(Blocked): v.admit_vendor('GET', route)
        with pytest.raises(Blocked): v.admit_vendor('GET', '/api/' + pid(999) + '/immediate-family?fields=id')
        route2 = '/api/' + pid(102) + '/immediate-family?fields=' + t.FAMILY_FIELDS
        v.allow(route2); v.admit_vendor('GET', route2)
        assert sleep.called


def test_entrypoint_rejects_attempt_before_encryption():
    with pytest.raises(Blocked): t.run({'CRAWL_CONFIRM': 'READ_ONLY_TREE_CRAWL'})


def test_real_entrypoint(tmp_path, monkeypatch):
    raw = t.canonical(cfg()); saved = []
    env = {'CRAWL_CONFIRM': 'READ_ONLY_TREE_CRAWL', 'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_EVENT_NAME': 'workflow_dispatch',
           'GITHUB_REPOSITORY': 'reihlinstinct/geni-uploader', 'GITHUB_REF': 'refs/heads/master',
           'GITHUB_ACTOR': 'reihlinstinct', 'GITHUB_TRIGGERING_ACTOR': 'reihlinstinct',
           'CRAWL_CONFIG_JSON': raw.decode(), 'CRAWL_CONFIG_SHA256': t.sha(raw), 'CRAWL_EXECUTOR_SHA': 'a' * 40,
           'GITHUB_SHA': 'a' * 40, 'GITHUB_RUN_ID': '990001', 'CRAWL_OUTPUT_DIR': str(tmp_path / 'out'),
           'GENI_ACCESS_TOKEN': 'ZZ-token-123'}
    monkeypatch.setattr(t.time, 'time', lambda: 200)
    monkeypatch.setattr(t, 'encrypt', lambda _, raw: saved.append(raw) or b'ZZ-cipher')
    monkeypatch.setattr(t, 'Vendor', lambda *_: Client())
    assert t.run(env)
    assert len(list((tmp_path / 'out').glob('*.age'))) == 6  # 2 owner, 3 family, 1 final
    assert t.decode(saved[-1])['phase'] == 'CRAWL_BUDGET_REACHED'


def test_transport_stop_evidence_is_recorded_in_final_record():
    saved = []

    class C:
        def allow(self, route):
            pass

        def request(self, method, route):
            raise t.TransportStop('response_status', evidence={'http_status': 401})
    r = t.crawl(cfg(), C(), saved.append, lambda: 0)
    assert r['transport_code'] == 'response_status'
    assert r['transport_evidence'] == {'http_status': 401}
    assert saved[-1]['record'] == 'final' and saved[-1]['transport_evidence']['http_status'] == 401


def test_unpack_ids_fails_closed_on_truncated_trailing_or_oversize_stream():
    import base64
    import zlib
    ids = [pid(5), pid(9), pid(40), pid(1000)]
    good = base64.b64decode(t.pack_ids(ids))
    assert t.unpack_ids(base64.b64encode(good).decode()) == set(ids)
    for bad in (good[:-3], good[:-1], good + b'x', good + good):
        with pytest.raises(Blocked):
            t.unpack_ids(base64.b64encode(bad).decode())
    huge = zlib.compress(b'1 ' * (3 * 1024 * 1024), 9)
    with pytest.raises(Blocked):
        t.unpack_ids(base64.b64encode(huge).decode())


def test_safe_evidence_is_a_strict_allowlist_and_drops_vendor_text():
    raw = {'http_status': 429, 'geni_rate_remaining': 3, 'geni_rate_remaining_state': 'numeric',
           'body_parse': 'json', 'error_shape': 'object', 'request_id_present': True,
           'geni_error_message': 'ZZ-vendor-text', 'geni_error_type': 'ZZ-type',
           'body_media': 'ZZ-unlisted', 'retry_after_seconds': '30', 'extra': {'a': 1},
           'http_status_flag': True}
    assert t.safe_evidence(raw) == {'http_status': 429, 'geni_rate_remaining': 3,
                                    'geni_rate_remaining_state': 'numeric', 'body_parse': 'json',
                                    'error_shape': 'object', 'request_id_present': True}
    assert t.safe_evidence(None) == {}
    assert t.safe_evidence({'http_status': True, 'body_over_cap': 1}) == {}


def test_final_record_never_carries_vendor_text():
    saved = []

    class C:
        def allow(self, route):
            pass

        def request(self, method, route):
            raise t.TransportStop('response_status', evidence={
                'http_status': 401, 'geni_error_message': 'ZZ-vendor-text', 'geni_error_type': 'ZZ'})
    t.crawl(cfg(), C(), saved.append, lambda: 0)
    assert 'ZZ' not in repr(saved[-1]).replace('ZZ Owner', '')
    assert saved[-1]['transport_evidence'] == {'http_status': 401}

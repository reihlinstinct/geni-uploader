"""Protected GET-only breadth-first tree crawl. No vendor write, retry or identity substitution."""
import base64
import copy
import os
import re
import time
import zlib
from collections import deque
from pathlib import Path

from geni_uploader.client.probe import encrypt
from geni_uploader.core.people import Blocked, exact, require
from geni_uploader.runners.bounded_tree_snapshot import body, identity, node
from geni_uploader.runners.one_time_parent_pilot import (
    FIELDS,
    HTTPS,
    TransportStop,
    canonical,
    decode,
    sha,
)

PACING = 15
MAX_READS = 1400
FAMILY_FIELDS = ('id,guid,first_name,middle_name,last_name,maiden_name,display_name,names,gender,'
                 'is_alive,birth,death,burial,deleted,merged_into')
FAMILY_ROUTE = re.compile(r'/api/profile-[1-9][0-9]{0,29}/immediate-family\?fields=[A-Za-z_,]+')
OWNER_ROUTE = re.compile(r'/api/(?:profile|profile-[1-9][0-9]{0,29})\?fields=[A-Za-z_,]+&only_ids=true')
CONFIG_KEYS = ('schema', 'owner', 'expect_name', 'recipient', 'expires_at', 'max_family_reads',
               'seeds', 'done_z')
RESPONSE_CAP = 512 * 1024
TOTAL_CAP = 96 * 1024 * 1024


EVIDENCE_INTS = ('http_status', 'geni_rate_limit', 'geni_rate_remaining', 'geni_rate_window',
                 'retry_after_seconds', 'body_bytes_observed')
EVIDENCE_ENUMS = {
    'body_media': ('application/json', 'text/html', 'text/plain', 'other', 'absent'),
    'geni_rate_limit_state': ('absent', 'numeric', 'invalid'),
    'geni_rate_remaining_state': ('absent', 'numeric', 'invalid'),
    'geni_rate_window_state': ('absent', 'numeric', 'invalid'),
    'retry_after_state': ('absent', 'numeric', 'other'),
    'body_parse': ('read_error', 'over_cap', 'empty', 'invalid_json', 'json'),
    'error_shape': ('object', 'other', 'absent', 'non_object'),
}
EVIDENCE_BOOLS = ('request_id_present', 'body_over_cap')


def safe_evidence(raw):
    """Strict allowlist: small integers, booleans and fixed enumerations only. Vendor-supplied free
    text (error type/message) is never copied, even redacted."""
    out = {}
    if type(raw) is not dict:
        return out
    for key, value in raw.items():
        allowed = (
            (key in EVIDENCE_INTS and type(value) is int and 0 <= value <= 10**10)
            or (key in EVIDENCE_BOOLS and type(value) is bool)
            or (key in EVIDENCE_ENUMS and type(value) is str and value in EVIDENCE_ENUMS[key])
        )
        if allowed:
            out[key] = value
    return out


def pack_ids(ids):
    """Compact private resume list: sorted numeric ids, delta encoded, zlib, base64."""
    nums = sorted({int(node(i, 'profile').split('-')[1]) for i in ids})
    deltas, prev = [], 0
    for n in nums:
        deltas.append(str(n - prev))
        prev = n
    return base64.b64encode(zlib.compress(' '.join(deltas).encode(), 9)).decode()


def unpack_ids(text):
    require(type(text) is str and len(text) <= 40000 and re.fullmatch(r'[A-Za-z0-9+/=]*', text))
    if not text:
        return set()
    stream = zlib.decompressobj()
    raw = stream.decompress(base64.b64decode(text, validate=True), 4 * 1024 * 1024)
    # Fail closed: a truncated stream, trailing bytes or an over-cap output must never yield a partial list.
    require(stream.eof and not stream.unused_data and not stream.unconsumed_tail)
    result, total = set(), 0
    for part in raw.decode().split():
        require(re.fullmatch(r'[0-9]{1,30}', part))
        total += int(part)
        require(total >= 1)
        result.add('profile-' + str(total))
        require(len(result) <= 100000)
    return result


def config(value):
    exact(value, CONFIG_KEYS)
    require(type(value['schema']) is int and value['schema'] == 1)
    require(node(value['owner'], 'profile') == value['owner'])
    require(type(value['expect_name']) is str and 2 <= len(value['expect_name'].split()) <= 8)
    require(type(value['recipient']) is str and re.fullmatch(r'age1[0-9a-z]{58}', value['recipient']))
    require(type(value['expires_at']) is int and 0 < value['expires_at'] < 2**40)
    require(type(value['max_family_reads']) is int and 1 <= value['max_family_reads'] <= MAX_READS)
    require(type(value['seeds']) is list and len(value['seeds']) <= 3000
            and all(node(s, 'profile') == s for s in value['seeds'])
            and len(set(value['seeds'])) == len(value['seeds']))
    unpack_ids(value['done_z'])
    return copy.deepcopy(value)


class Vendor(HTTPS):
    """Explicit one-use GET routes, fixed pacing, no token refresh or retry."""
    def __init__(self, token, c):
        super().__init__('www.geni.com', token, capture_failure=True)
        self.c = config(c)
        self.allowed = set()
        self.seen = set()

    def allow(self, route):
        require(route not in self.seen)
        self.allowed.add(route)

    def admit_vendor(self, method, route):
        require(method == 'GET' and route in self.allowed and route not in self.seen
                and self.calls < self.c['max_family_reads'] + 2 and time.time() < self.c['expires_at'])
        require(FAMILY_ROUTE.fullmatch(route) or OWNER_ROUTE.fullmatch(route))
        self.seen.add(route)
        if self.last is not None:
            time.sleep(max(0, PACING - (time.monotonic() - self.last)))
        require(time.time() < self.c['expires_at'])
        self.calls += 1
        self.last = time.monotonic()


def crawl(value, client, save, clock):
    """Reads at most max_family_reads immediate-family responses; every response is saved."""
    c = config(value)
    report = {'schema': 1, 'phase': 'STOPPED', 'stage': 'identity', 'read_only': True,
              'retry_allowed': False, 'complete_tree': False, 'pacing_seconds': PACING,
              'max_family_reads': c['max_family_reads'], 'requests': 0}
    known = unpack_ids(c['done_z']) | set(c['seeds']) | {c['owner']}
    queue = deque(c['seeds'] or [c['owner']])
    expanded, reads, total = [], 0, 0

    def read(kind, target, route):
        nonlocal total
        require(clock() < c['expires_at'])
        report['stage'] = kind
        report['requests'] += 1
        client.allow(route)
        actual = client.request('GET', route)
        body(actual)
        size = len(canonical(actual))
        require(size <= RESPONSE_CAP)
        total += size
        require(total <= TOTAL_CAP)
        save({'schema': 1, 'record': 'response', 'kind': kind, 'target': target, 'value': actual,
              'rate': dict(getattr(client, 'rate', None) or {})})
        return actual

    try:
        for target in ('profile', c['owner']):
            identity(read('owner', target, '/api/' + target + '?fields=' + FIELDS + '&only_ids=true'), c)
        report['stage'] = 'family'
        while queue and reads < c['max_family_reads']:
            target = queue.popleft()
            family = read('family', target,
                          '/api/' + target + '/immediate-family?fields=' + FAMILY_FIELDS)
            reads += 1
            require(type(family.get('focus')) is dict and family['focus'].get('id') == target
                    and type(family.get('nodes')) is dict and target in family['nodes']
                    and 1 <= len(family['nodes']) <= 1000)
            expanded.append(target)
            for key in sorted(family['nodes']):
                current = node(key)
                if current.startswith('profile-') and current not in known:
                    require(len(known) < 100000)
                    known.add(current)
                    queue.append(current)
        require(clock() < c['expires_at'])
        report.update(phase='CRAWL_BUDGET_REACHED' if queue else 'CRAWL_QUEUE_EMPTY', stage='complete')
    except Exception as exc:  # noqa: BLE001 - fixed diagnostic only; never retry
        report.update(phase='STOPPED', failure='transport_schema_storage_or_expiry',
                      exception_type=type(exc).__name__ if type(exc) in (Blocked, OSError, ValueError,
                                      TypeError, KeyError, AttributeError) else 'other')
        if isinstance(exc, TransportStop):
            # Sanitised structural diagnostics from the vendor client; encrypted record only.
            report.update(transport_code=exc.code, transport_evidence=safe_evidence(exc.evidence))
    # Resume state is private: encrypted record only, never printed.
    report.update(family_reads=reads, frontier=list(queue), expanded=expanded, state_done_z=pack_ids(
        known - set(queue)) if known - set(queue) else '')
    save(dict(report, record='final'))
    return report


def run(env):
    require(env.get('CRAWL_CONFIRM') == 'READ_ONLY_TREE_CRAWL')
    for key, expected in (('GITHUB_RUN_ATTEMPT', '1'), ('GITHUB_EVENT_NAME', 'workflow_dispatch'),
                          ('GITHUB_REPOSITORY', 'reihlinstinct/geni-uploader'),
                          ('GITHUB_REF', 'refs/heads/master'), ('GITHUB_ACTOR', 'reihlinstinct'),
                          ('GITHUB_TRIGGERING_ACTOR', 'reihlinstinct')):
        require(env.get(key) == expected)
    raw = env.get('CRAWL_CONFIG_JSON', '').encode()
    c = config(decode(raw))
    require(env.get('CRAWL_CONFIG_SHA256') == sha(raw)
            and env.get('CRAWL_EXECUTOR_SHA') == env.get('GITHUB_SHA')
            and re.fullmatch(r'[a-f0-9]{40}', env.get('GITHUB_SHA', ''))
            and time.time() < c['expires_at'])
    encrypt(c['recipient'], b'tree crawl encryption preflight')
    out = Path(env['CRAWL_OUTPUT_DIR'])
    require(out.is_absolute() and not out.exists())
    out.mkdir(mode=0o700)
    count = 0

    def save(value):
        nonlocal count
        report = dict(value, executor_sha=env['GITHUB_SHA'], run_id=env['GITHUB_RUN_ID'],
                      recorded_at=int(time.time()))
        cipher = encrypt(c['recipient'], canonical(report))
        with os.fdopen(os.open(out / ('crawl-' + str(count).zfill(5) + '.age'),
                               os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
            f.write(cipher)
            f.flush()
            os.fsync(f.fileno())
        count += 1
    return crawl(c, Vendor(env.get('GENI_ACCESS_TOKEN', ''), c), save,
                 time.time)['phase'] in ('CRAWL_BUDGET_REACHED', 'CRAWL_QUEUE_EMPTY')


def main():
    try:
        ok = run(os.environ)
    except Exception:  # noqa: BLE001 - no identifying console output
        ok = False
    print('tree crawl read complete; inspect the encrypted frontier' if ok else
          'tree crawl stopped; encrypted evidence retained when available; no retry')
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())

"""Protected primary GET-only duplicate evidence, with no raw-page retention."""
import hashlib
import http.client
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import geni_uploader.runners.protected_source_approval as gate
from geni_uploader.runners import bounded_tree_snapshot as snapshot
from geni_uploader.runners import primary_household_read as primary

WORKFLOW = '.github/workflows/primary-source-duplicate-read.yml'
FIELDS = 'id,guid,first_name,middle_name,last_name'
ACCOUNT_LIST = '/api/user/uploaded-documents'
CONFIRM = 'READ_ONLY_PRIMARY_SOURCE_DUPLICATES'
DOC_FIELDS = 'id,title,source_url,description,tags'
MAX_PAGES = 15
MAX_CANDIDATES = 10
MAX_CALLS = 25
MIN_CALL_INTERVAL_SECONDS = 30
FAILURE_STAGES = frozenset({"SETUP", "IDENTITY", "PROFILE_LIST", "ACCOUNT_LIST", "MATCH_VALIDATION", "FINALIZATION"})


def config(raw, digest, clock):
    c = json.loads(raw)
    gate.require(type(c) is dict and set(c) == {'schema', 'owner_id', 'target_guid',
        'target_id', 'expect_name', 'sources', 'recipient', 'expires_at'})
    gate.require(hashlib.sha256(gate.canonical(c)).hexdigest() == digest)
    gate.require(type(c['schema']) is int and c['schema'] == 2)
    for key in ('owner_id', 'target_id'):
        gate.require(type(c[key]) is str and re.fullmatch(r'profile-[1-9][0-9]{0,29}', c[key]))
    gate.require(type(c['target_guid']) is str and re.fullmatch(r'[1-9][0-9]{0,29}', c['target_guid']))
    gate.require(type(c['expect_name']) is str and 2 <= len(c['expect_name'].split()) <= 8)
    gate.require(type(c['recipient']) is str and re.fullmatch(r'age1[0-9a-z]{58}', c['recipient']))
    gate.require(type(c['expires_at']) is int and clock() < c['expires_at'] <= clock() + 86400)
    gate.require(type(c['sources']) is list and len(c['sources']) == 5)
    urls = set()
    for s in c['sources']:
        gate.require(type(s) is dict and set(s) == {'source_url', 'title', 'description_sha256'})
        gate.require(type(s['source_url']) is str and 0 < len(s['source_url']) <= 2048)
        u = urllib.parse.urlsplit(s['source_url'])
        gate.require(u.scheme == 'https' and u.hostname and not u.username and not u.password
                     and not u.fragment and not any(ord(x) < 32 for x in s['source_url']))
        gate.require(s['source_url'] not in urls); urls.add(s['source_url'])
        gate.require(type(s['title']) is str and 0 < len(s['title']) <= 512)
        gate.require(type(s['description_sha256']) is str and re.fullmatch(r'[a-f0-9]{64}', s['description_sha256']))
    return c


def envelope(env, get, *, diagnostics=False):
    # The run title carries the workflow's ' [diagnostics]' marker exactly when the failure-stage
    # input is on, so the expected title has to follow the same flag: accepting the unmarked title
    # for a diagnostic run would let a run whose title does not match its inputs through, and
    # accepting the marked one for a default run would do the same in the other direction.
    for key, value in (('GITHUB_REPOSITORY', gate.REPO), ('GITHUB_EVENT_NAME', 'workflow_dispatch'),
                       ('GITHUB_REF', 'refs/heads/master'), ('GITHUB_ACTOR', 'reihlinstinct'),
                       ('GITHUB_TRIGGERING_ACTOR', 'reihlinstinct'), ('GITHUB_RUN_ATTEMPT', '1'),
                       ('RECONCILE_CONFIRM', CONFIRM)):
        gate.require(env.get(key) == value)
    sha = env.get('RECONCILE_EXECUTOR_SHA', '')
    gate.require(re.fullmatch(r'[a-f0-9]{40}', sha) and env.get('GITHUB_SHA') == sha)
    run = env.get('GITHUB_RUN_ID', '')
    gate.require(re.fullmatch(r'[1-9][0-9]{0,19}', run))
    r = get('actions/runs/' + run)
    gate.require(r['head_sha'] == sha and r['run_attempt'] == 1 and r['path'] == WORKFLOW
        and r['head_branch'] == 'master' and r['event'] == 'workflow_dispatch'
        and r['display_title'] == ('primary-duplicates' + (' [diagnostics]' if diagnostics else '')
                                   + ':' + env['RECONCILE_CONFIG_SHA256'] + ':' + sha)
        and r['actor']['login'] == r['triggering_actor']['login'] == 'reihlinstinct')
    p = get('environments/secondary-readonly-evidence')
    gate.require(p['can_admins_bypass'] is False
                 and p['deployment_branch_policy'] == {'protected_branches': False, 'custom_branch_policies': True}
                 and len(p['protection_rules']) == 2
                 and {x['type'] for x in p['protection_rules']} == {'required_reviewers', 'branch_policy'})
    r = next(x for x in p['protection_rules'] if x['type'] == 'required_reviewers')
    gate.require(r['prevent_self_review'] is True and len(r['reviewers']) == 1
                 and r['reviewers'][0]['reviewer']['login'] == 'reihl')
    b = get('environments/secondary-readonly-evidence/deployment-branch-policies')
    gate.require(b['total_count'] == 1 and len(b['branch_policies']) == 1
                 and b['branch_policies'][0] == dict(b['branch_policies'][0], name='master', type='branch'))


def http_status(value):
    return value if type(value) is int and 100 <= value <= 599 else None


class RedirectBlocked(gate.Blocked):
    def __init__(self, status):
        self.status = http_status(status)


class Reader:
    """Closed request language, one use per path, bounded paced GETs only."""
    def __init__(self, c, token, *, opener=None, clock=time.monotonic, sleep=time.sleep, wallclock=time.time):
        self.c, self.token = c, token
        self.clock, self.sleep, self.wallclock = clock, sleep, wallclock
        self.seen = set(); self.candidates = set(); self.last = None; self.calls = 0
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, _req, _fp, code, _msg, _headers, _newurl):
                raise RedirectBlocked(code) from None
        self.opener = opener or urllib.request.build_opener(NoRedirect())
        self.account_diagnostics_enabled = False
        self.account_diagnostic = None

    def request(self, method, path, body=None):
        fixed = {'/api/profile?fields=id', '/api/profile-g' + self.c['target_guid'] + '?fields=' + FIELDS}
        lists = {'/api/' + self.c['target_id'] + '/documents', ACCOUNT_LIST}
        allowed = set(fixed)
        for prefix in lists:
            for page in range(1, MAX_PAGES + 1):
                allowed.add(page_route(prefix, page))
        for oid in self.candidates:
            allowed.add('/api/' + oid + '?fields=' + DOC_FIELDS)
        diagnose = self.account_diagnostics_enabled and path.startswith(ACCOUNT_LIST + '?')
        if diagnose:
            # Reset before anything can refuse this GET, so a failure between pages reports the
            # attempt that did not happen instead of the previous page's outcome.
            self.account_diagnostic = ('NOT_ATTEMPTED', None, None)
        gate.require(method == 'GET' and body is None and path in allowed
                     and path not in self.seen and len(self.seen) < MAX_CALLS
                     and self.wallclock() < self.c['expires_at'])
        self.seen.add(path)
        if self.last is not None:
            self.sleep(max(0, MIN_CALL_INTERVAL_SECONDS - (self.clock() - self.last)))
        gate.require(self.wallclock() < self.c['expires_at'])
        self.last = self.clock()
        request = urllib.request.Request('https://www.geni.com' + path,
                                        headers={'Authorization': 'Bearer ' + self.token}, method='GET')
        # The ordinal in every account diagnostic is this run-wide GET counter, not an
        # account-page number: it counts every GET the reader has made, so the same page number
        # can carry a different ordinal in a different run.
        self.calls += 1
        status = None
        if diagnose:
            self.account_diagnostic = ('OTHER', None, self.calls)
        try:
            with self.opener.open(request, timeout=30) as r:
                if diagnose:
                    status = http_status(getattr(r, 'status', None))
                    self.account_diagnostic = ('RESPONSE_POLICY', status, self.calls)
                raw = r.read(2_000_001)
                gate.require(len(raw) <= 2_000_000)
                gate.require(getattr(r, 'status', None) == 200 and not r.headers.get('Location') and not r.headers.get('Link'))
                parsed = json.loads(raw)
                if diagnose:
                    # An admitted JSON response may still fail the strict listing checks.
                    self.account_diagnostic = ('LIST_VALIDATION', status, self.calls)
                return parsed
        except RedirectBlocked as exc:
            if diagnose:
                self.account_diagnostic = ('REDIRECT_BLOCKED', exc.status, self.calls)
            raise gate.Blocked() from None
        except urllib.error.HTTPError as exc:
            if diagnose:
                self.account_diagnostic = ('HTTP_ERROR', http_status(exc.code), self.calls)
            raise gate.Blocked() from None
        except (OSError, http.client.HTTPException):
            # A protocol-level failure (a truncated reply, a bad chunk header) is a transport
            # failure like a socket error: same class, same bounded retained status, and the
            # exception itself is never logged or retained.
            if diagnose:
                self.account_diagnostic = ('TRANSPORT', status, self.calls)
            raise
        except (json.JSONDecodeError, UnicodeError):
            if diagnose:
                self.account_diagnostic = ('INVALID_JSON', status, self.calls)
            raise

    def admit_document(self, oid):
        gate.require(type(oid) is str and re.fullmatch(r'document-[1-9][0-9]{0,29}', oid)
                     and len(self.candidates | {oid}) <= MAX_CANDIDATES)
        self.candidates.add(oid)


def single(value):
    gate.require(type(value) is dict and 'error' not in value)
    if 'results' in value:
        gate.require(type(value['results']) is list and len(value['results']) == 1)
        value = value['results'][0]
    gate.require(type(value) is dict and 'error' not in value)
    return value



def page_route(prefix, page):
    # Both list endpoints use their recorded pagination contract, not an
    # unverified field projection. Only id, source_url and title are inspected.
    return f'{prefix}?page={page}&per_page=50'


LISTING_RULES = frozenset({
    "ENVELOPE_OBJECT", "ENVELOPE_ERROR_KEY", "ENVELOPE_KEYS", "ENVELOPE_RESULTS_LIST",
    "PAGE_SIZE", "TOTAL_VALUE", "PAGE_NUMBER", "ROW_ENVELOPE", "ROW_FIELDS",
    "ROW_REPEAT", "CANDIDATE_LIMIT", "TOTAL_OVERFLOW", "NEXT_ALIAS", "END_COUNT",
    "NEXT_PRESENCE", "NEXT_ORIGIN", "NEXT_QUERY_KEYS", "NEXT_QUERY_VALUE", "PAGE_LIMIT",
    "NEXT_SYNTAX", "PREVIOUS_PAGE_SHAPE",
})


ACCOUNT_PREVIOUS_PAGE_MAX_CHARS = 2048
LISTING_ENVELOPE_FIELDS = frozenset({'results', 'page', 'total_count', 'next_page', 'prev_page', 'next'})
# Fixed diagnostic vocabulary only. Matching a name never makes it admissible.
ENVELOPE_KEY_NAMES = ('count', 'per_page', 'page_size', 'total', 'total_pages', 'pages',
                      'previous_page', 'previous', 'has_next', 'has_more', 'pagination', 'meta',
                      'links', 'offset', 'limit', 'status', 'success')
JSON_VALUE_TYPES = {str: 'string', int: 'number', float: 'number', dict: 'object',
                    list: 'array', bool: 'boolean', type(None): 'null'}


class ListingBlocked(gate.Blocked):
    def __init__(self, rule, *, key_shape=None):
        self.rule = rule
        self.key_shape = key_shape
        super().__init__()


def listing_require(rule, condition):
    if not condition:
        raise ListingBlocked(rule)


def scan_listing(reader, prefix, sources):
    # Retain unrelated IDs only in memory to detect page drift. Never retain or
    # log unrelated rows or metadata. The page itself is released each iteration.
    seen, matches, collision_slots = set(), {}, set()
    urls = {s['source_url'] for s in sources}
    titles = {}
    for ix, source in enumerate(sources, 1):
        titles.setdefault(source['title'], set()).add(ix)
    total = None
    saw_previous_page = False
    for page in range(1, MAX_PAGES + 1):
        route = page_route(prefix, page)
        value = reader.request('GET', route)
        listing_require("ENVELOPE_OBJECT", type(value) is dict)
        listing_require("ENVELOPE_ERROR_KEY", 'error' not in value)
        unknown = set(value) - LISTING_ENVELOPE_FIELDS
        if prefix == ACCOUNT_LIST:
            unknown.discard('previous_page')
        if unknown:
            shape = None
            if prefix == ACCOUNT_LIST:
                first = next(key for key in value if key in unknown)
                # Do not retain keys supplied by the response; even names can contain private data.
                name = next((known for known in ENVELOPE_KEY_NAMES if known == first), 'other')
                shape = (name, JSON_VALUE_TYPES.get(type(value[first]), 'other'))
            raise ListingBlocked("ENVELOPE_KEYS", key_shape=shape)
        if prefix == ACCOUNT_LIST and 'previous_page' in value:
            previous = value['previous_page']
            listing_require("PREVIOUS_PAGE_SHAPE", type(previous) is str
                            and len(previous) <= ACCOUNT_PREVIOUS_PAGE_MAX_CHARS
                            and all(' ' <= c <= '~' for c in previous))
            # Compatibility metadata only. Never parse, retain, compare or fetch this value.
            del previous
            saw_previous_page = True
        listing_require("ENVELOPE_RESULTS_LIST", type(value.get('results')) is list)
        rows = value['results']
        listing_require("PAGE_SIZE", len(rows) <= 50)
        if 'total_count' in value:
            n = value['total_count']
            listing_require("TOTAL_VALUE", type(n) is int and n >= 0 and (total is None or n == total))
            total = n
        single_page = (page == 1 and 'page' not in value
                       and (total == len(rows) < 50 or value == {'results': []}))
        listing_require("PAGE_NUMBER", single_page or (type(value.get('page')) is int and value['page'] == page))
        for row in rows:
            listing_require("ROW_ENVELOPE", type(row) is dict and 'error' not in row)
            oid, url, title = row.get('id'), row.get('source_url', ''), row.get('title')
            listing_require("ROW_FIELDS", type(oid) is str and re.fullmatch(r'document-[1-9][0-9]{0,29}', oid)
                         and type(url) is str and type(title) is str)
            # Even an identical repeat means paging shifted: another row
            # may have been lost. Return UNKNOWN, never claim absence.
            listing_require("ROW_REPEAT", oid not in seen)
            seen.add(oid)
            if url in urls:
                matches[oid] = (url, title)
                listing_require("CANDIDATE_LIMIT", len(matches) <= MAX_CANDIDATES)
            elif title in titles:
                collision_slots.update(titles[title])
        listing_require("TOTAL_OVERFLOW", total is None or len(seen) <= total)
        nxt = value.get('next_page'); other = value.get('next')
        listing_require("NEXT_ALIAS", other is None or other == nxt)
        if nxt is None or nxt == '':
            listing_require("END_COUNT", (not saw_previous_page and total is None and len(rows) < 50)
                            or total == len(seen))
            return matches, collision_slots, {'pages': page, 'rows': len(seen)}
        listing_require("NEXT_PRESENCE", type(nxt) is str and len(rows) > 0 and (total is None or len(seen) < total))
        try:
            parsed = urllib.parse.urlsplit(urllib.parse.urljoin('https://www.geni.com' + route, nxt))
        except ValueError:
            raise ListingBlocked("NEXT_SYNTAX") from None
        listing_require("NEXT_ORIGIN", parsed.scheme == 'https' and parsed.netloc == 'www.geni.com'
                     and parsed.path == prefix and not parsed.fragment)
        try:
            pairs = urllib.parse.parse_qsl(parsed.query, strict_parsing=True)
        except ValueError:
            raise ListingBlocked("NEXT_SYNTAX") from None
        listing_require("NEXT_QUERY_KEYS", len(pairs) == len(dict(pairs)))
        query = dict(pairs)
        listing_require("NEXT_QUERY_VALUE", query in ({'page': str(page + 1)}, {'page': str(page + 1), 'per_page': '50'}))
    raise ListingBlocked("PAGE_LIMIT")


def reconcile(c, reader, *, mark_stage=lambda _: None):
    mark_stage("IDENTITY")
    owner = single(reader.request('GET', '/api/profile?fields=id'))
    gate.require(owner.get('id') == c['owner_id'])
    target = single(reader.request('GET', '/api/profile-g' + c['target_guid'] + '?fields=' + FIELDS))
    gate.require(str(target.get('guid')) == c['target_guid'])
    try:
        snapshot.identity(target, {'owner': c['target_id'], 'expect_name': c['expect_name']})
    except snapshot.Blocked:
        raise gate.Blocked() from None
    mark_stage("PROFILE_LIST")
    target_hits, target_titles, target_counts = scan_listing(reader, '/api/'+c['target_id']+'/documents', c['sources'])
    mark_stage("ACCOUNT_LIST")
    owner_hits, owner_titles, owner_counts = scan_listing(reader, ACCOUNT_LIST, c['sources'])
    mark_stage("MATCH_VALIDATION")
    gate.require(all(owner_hits[oid] == target_hits[oid] for oid in owner_hits.keys() & target_hits.keys()))
    hits = target_hits | owner_hits
    gate.require(len(hits) <= MAX_CANDIDATES)
    by_slot = {ix: [] for ix in range(1, len(c['sources'])+1)}
    by_url = {x['source_url']: (ix, x) for ix, x in enumerate(c['sources'], 1)}
    for oid, (url, listed_title) in sorted(hits.items()):
        reader.admit_document(oid)
        obj = single(reader.request('GET', '/api/'+oid+'?fields='+DOC_FIELDS))
        gate.require(obj.get('id') == oid and obj.get('source_url') == url and obj.get('title') == listed_title)
        ix, ref = by_url[url]
        desc, tags = obj.get('description'), obj.get('tags')
        tag_known = type(tags) is list and all(type(t) is str and re.fullmatch(
            r'(?:https://www\.geni\.com/api/)?profile-[1-9][0-9]{0,29}', t) for t in tags)
        matching_title = obj.get('title') == ref['title']
        matching_description = type(desc) is str and hashlib.sha256(desc.encode()).hexdigest() == ref['description_sha256']
        tagged = (any(t.removeprefix('https://www.geni.com/api/') == c['target_id']
                      for t in tags) if tag_known else None)
        # The tagged-documents listing and matched detail must agree.
        if tagged != (oid in target_hits):
            tagged = None
        by_slot[ix].append({'id': oid, 'title_matches': matching_title,
                            'description_matches': matching_description, 'target_tagged': tagged})
    outcomes = []
    for ix, found in by_slot.items():
        state = 'NOT_OBSERVED_IN_COMPLETE_VISIBLE_LISTS' if not found else 'AMBIGUOUS_OR_METADATA_MISMATCH'
        if (len(found) == 1 and found[0]['title_matches'] and found[0]['description_matches']
                and found[0]['target_tagged'] is not None):
            state = 'EXACT_TAGGED' if found[0]['target_tagged'] else 'EXACT_UNTAGGED'
        exact = state in {'EXACT_TAGGED', 'EXACT_UNTAGGED'}
        outcomes.append({'slot': ix, 'state': state, 'matches': found if exact else [],
                         'candidate_count': len(found),
                         'title_only_collision': ix in (target_titles | owner_titles)})
    return {'phase': 'READ_ONLY_COMPLETE', 'identity': 'pass', 'target': target_counts,
            'account': owner_counts, 'outcomes': outcomes}


def encrypt(recipient, value, path):
    subprocess.run(['age', '-r', recipient, '-o', str(path)], input=gate.canonical(value),
                   check=True, capture_output=True, env={'PATH': os.environ.get('PATH', '/usr/bin:/bin')})


def execute(env, get, *, clock=time.time, factory=Reader, seal=encrypt, include_failure_stage=False,
            include_account_failure_detail=False, include_validation_rule=False):
    if include_account_failure_detail and not include_failure_stage:
        raise gate.Blocked("include_account_failure_detail requires include_failure_stage")
    if include_validation_rule and not include_account_failure_detail:
        raise gate.Blocked("include_validation_rule requires include_account_failure_detail")
    envelope(env, get, diagnostics=include_failure_stage)
    c = config(env['RECONCILE_CONFIG_JSON'], env['RECONCILE_CONFIG_SHA256'], clock)
    token = env.get('GENI_ACCESS_TOKEN', '')
    primary.admission(env.get('GENI_OAUTH_REFRESH_BUNDLE', ''), token, c['owner_id'])
    temp = Path(env['RECONCILE_OUTPUT_DIR'])
    gate.require(temp.is_absolute() and not temp.exists())
    temp.mkdir(mode=0o700)
    seal(c['recipient'], {'preflight': True}, temp / 'preflight.age')
    bindings = {'run_id': env['GITHUB_RUN_ID'], 'run_attempt': 1, 'executor_sha': env['GITHUB_SHA'],
                'config_sha256': env['RECONCILE_CONFIG_SHA256'], 'writes': 0, 'recreate_allowed': False}
    reader = None
    stage = "SETUP"

    def mark_stage(value):
        nonlocal stage
        gate.require(value in FAILURE_STAGES)
        stage = value

    try:
        reader = factory(c, token)
        if include_account_failure_detail:
            reader.account_diagnostics_enabled = True
        outcome = reconcile(c, reader, mark_stage=mark_stage)
        # The last transition goes through the same validator as the others, so a typo here
        # cannot produce a stage label that FAILURE_STAGES does not allow.
        mark_stage("FINALIZATION")
        gate.require(clock() < c['expires_at'])
    except Exception as exc:
        # Never preserve partial raw matches or claim absence on incomplete work.
        failure = {'phase': 'UNKNOWN', 'calls': reader.calls if reader is not None else 0}
        # Write only opted-in, bounded fields to encrypted failure evidence.
        if include_failure_stage:
            failure['failure_stage'] = stage
        if include_account_failure_detail and stage == 'ACCOUNT_LIST':
            detail = getattr(reader, 'account_diagnostic', None)
            if detail is not None:
                response_class, status, ordinal = detail
                failure['account_failure_detail'] = {'response_class': response_class,
                                                     'http_status': status, 'get_attempt': ordinal}
                if (include_validation_rule and response_class == 'LIST_VALIDATION'
                        and isinstance(exc, ListingBlocked)
                        and exc.rule in LISTING_RULES):
                    failure['account_failure_detail']['validation_rule'] = exc.rule
                    if exc.rule == 'ENVELOPE_KEYS' and exc.key_shape is not None:
                        key, kind = exc.key_shape
                        if (key in (*ENVELOPE_KEY_NAMES, 'other')
                                and kind in (*JSON_VALUE_TYPES.values(), 'other')):
                            failure['account_failure_detail']['envelope_key'] = {'name': key, 'type': kind}
        seal(c['recipient'], bindings | failure, temp / 'source-duplicates.age')
        raise
    else:
        seal(c['recipient'], bindings | outcome | {'calls': reader.calls}, temp / 'source-duplicates.age')
    return True


def main():
    try:
        env = os.environ
        execute(env, lambda path: primary.github_get(env['GITHUB_TOKEN'], path),
                include_failure_stage=env.get('RECONCILE_INCLUDE_FAILURE_STAGE') == 'true',
                include_account_failure_detail=env.get('RECONCILE_INCLUDE_ACCOUNT_FAILURE_DETAIL') == 'true',
                include_validation_rule=env.get('RECONCILE_INCLUDE_VALIDATION_RULE') == 'true')
    except Exception:  # noqa: BLE001 - fixed diagnostic, never print raw responses or errors
        print('primary source duplicate read stopped; outcome unknown; no writes')
        return 1
    print('primary source duplicate read complete; inspect encrypted evidence; no writes')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

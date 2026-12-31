#!/usr/bin/env python3
"""User-run Geni source upload tool. See DESIGN.md and CONTRACTS.md.

Safety model:
- Every network call passes through execute(), which hard-enforces ALLOWLIST
  on (method, kind) pairs, whatever GENI_API_BASE points at.
- GETs retry on transient errors. POSTs are never blindly retried.
- A write-ahead journal is fsynced and pushed BEFORE every mutation. The
  acknowledged object ID and each tag result are checkpointed BEFORE readback.
  Push failure stops. An unresolved create only permits a separate one-shot,
  explicitly approved override; no automatic replay.
- Acknowledged tags resume through GET only; only not-yet-attempted tags are
  sent. Each target identity is verified. Interrupted tags/identities and429
  block further work until explicit reviewed reconciliation.
- Readback allows twelve30-second intervals, paced by the same rate limiter.
  A pending journal survives lag; an absent listing NEVER triggers recreation.
- Legacy status entries keep their fail-closed/manual reconciliation semantics.
- State file writes are atomic (temp + rename); a flock on the state dir
  refuses concurrent runs (exit 6).
- Logs never contain tokens, headers, payloads, or personal names/titles
  (items use process-local keyed diagnostic labels).
"""
import argparse
import base64
import fcntl
import hashlib
import hmac
import http.client
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid

from geni_uploader.client import cli_spec, source_admission
from geni_uploader.core import source_preflight
from geni_uploader.presentation import (
    plan_report,
    visual_plan,
)

# GENI_API_BASE overrides the API root for end-to-end tests against a local
# fake server ONLY: it requires GENI_UPLOAD_E2E=1 and a loopback URL, so an
# untrusted repo or env can never redirect real calls or a real token.
_PROD_API = "https://www.geni.com/api"
API_BASE = os.environ.get("GENI_API_BASE", _PROD_API)
if API_BASE != _PROD_API:
    import urllib.parse as _up
    _h = _up.urlparse(API_BASE).hostname or ""
    if os.environ.get("GENI_UPLOAD_E2E") != "1" or \
            _h not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("refused: GENI_API_BASE may only point at a loopback "
                         "test server with GENI_UPLOAD_E2E=1")
elif os.environ.get("GENI_UPLOAD_E2E") == "1":
    raise SystemExit("refused: GENI_UPLOAD_E2E=1 with the production API base")
ALLOWLIST = {
    ("GET", "user"),  # whoami diagnostic: token-context probe (geni-uploader#11)
    ("GET", "user_managed_profiles"),  # contrast diagnostic: served-id probe (geni-uploader#11)
    ("GET", "profile"), ("GET", "profile_documents"), ("GET", "profile_photos"),
    ("GET", "strict_source_preflight"),
    ("POST", "document_add"), ("POST", "photo_add"),
    ("POST", "document_tag"), ("POST", "photo_tag"),
}
STATE_DEFAULT = "geni-upload-state.json"


def _sleep(seconds):
    # E2E mode (loopback fake server only) compresses backoff sleeps.
    time.sleep(0.01 if os.environ.get("GENI_UPLOAD_E2E") == "1" else seconds)
STATUS_NAME = "upload-status.yaml"
OVERRIDE_NAME = "resolve-intent-override.json"
OVERRIDE_EVIDENCE_NAME = "resolve-intent-approval.age"


class ApiError(Exception):
    pass


class ThrottledError(ApiError):
    """HTTP 429. Distinct type so no retry/continue path can swallow it:
    the standing rule is STOP on throttle; any retry is a fresh,
    explicitly authorized decision by the operator."""


class UncertainWrite(ApiError):
    """A mutating POST was sent but its outcome is unknown. Exit code 3."""


class VerificationError(ApiError):
    """POST was acknowledged but the GET readback did not confirm the
    object linked to the profile. Exit code 4."""


class RateBudgetExhausted(ApiError):
    """Refused before any request: the persisted Geni rate window has less
    budget left than this run needs. Distinct type so it can never be read as
    a Geni refusal, a throttle or a write failure. Exit code 7."""


_LABEL_KEY = os.urandom(32)


def label(item):
    """Run-local keyed label; titles cannot be checked with an offline dictionary."""
    return "item#" + hmac.new(
        _LABEL_KEY, item["title"].encode("utf-8"), hashlib.sha256
    ).hexdigest()[:16]


class RunLog:
    """Privacy-safe diagnostic log: timestamps, steps, ids, HTTP statuses,
    exit codes. NEVER logs tokens, Authorization headers, file contents or
    API response payloads. Default file sits next to the state file so it
    survives on the same durable mount; share it when reporting a problem."""
    def __init__(self, path=None):
        # Held open for the whole run and closed in close(): a context
        # manager cannot span the run loop.
        self.f = open(path, "a", encoding="utf-8") if path else None  # noqa: SIM115

    def log(self, msg):
        line = f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {msg}"
        print(line)
        if self.f:
            self.f.write(line + "\n")
            self.f.flush()

    def close(self):
        if self.f:
            self.f.close()


def render_description(item):
    """Require an author-declared English section; do not guess its language.

    Mechanical checks reject missing prose, URL-only and non-Latin-only text.
    They are not language detection: the author/reviewer owns the translation.
    Legacy description text is an optional supplementary section, never a
    substitute for description_en. Only the rendered description is sent.
    """
    english = item.get("description_en")
    if not isinstance(english, str) or not english.strip():
        raise ApiError("description_en is required for every source")
    english = english.strip()
    prose = re.sub(r"https?://\S+", "", english)
    if len(re.findall(r"\b[A-Za-z]{2,}\b", prose)) < 3:
        raise ApiError("description_en must contain English prose, not only a URL or name")
    extra = item.get("description")
    if extra is not None and (not isinstance(extra, str) or not extra.strip()):
        raise ApiError("supplementary description must be nonempty text")
    return english + ("\n\n" + extra.strip() if extra else "")


def load_manifest(path):
    import yaml  # PyYAML, already a repo dependency
    try:
        with open(path, encoding="utf-8") as f:
            m = yaml.safe_load(f)
    except FileNotFoundError:
        raise ApiError(
            f"manifest not found: {path} - check the path, and that "
            "GENI_UPLOAD_REF points at the branch containing the package "
            "(the default branch may not carry it)")
    if not isinstance(m, dict) or not isinstance(m.get("targets"), list) or not m["targets"]:
        raise ApiError("manifest must define a non-empty 'targets' list")
    pids = {str(t.get("profile_id")) for t in m["targets"]}
    for i, t in enumerate(m["targets"]):
        if not t.get("profile_id") or not t.get("expect_name"):
            raise ApiError(f"target #{i}: profile_id and expect_name are required")
        if len(str(t["expect_name"]).split()) < 2:
            raise ApiError(f"target #{i}: expect_name must be a distinctive full name, "
                           "not a bare first name")
        for kind in ("documents", "photos"):
            for j, item in enumerate(t.get(kind) or []):
                if not item.get("title"):
                    raise ApiError(f"target #{i} {kind}[{j}]: title is required")
                if kind == "documents" and not item.get("source_url") and not item.get("file"):
                    raise ApiError(f"target #{i} documents[{j}]: source_url or file required "
                                   "(idempotency anchor)")
                if kind == "photos" and not item.get("file"):
                    raise ApiError(f"target #{i} photos[{j}]: file is required")
                if item.get("file"):
                    # Containment: the repo is untrusted DATA; a manifest must
                    # never exfiltrate files outside its own tree (tokens,
                    # /run mounts, symlink targets).
                    base_dir = os.path.realpath(os.path.dirname(
                        os.path.abspath(path)))
                    real = os.path.realpath(item["file"]
                                            if os.path.isabs(item["file"])
                                            else os.path.join(os.path.dirname(
                                                os.path.abspath(path)),
                                                item["file"]))
                    if not (real == base_dir or
                            real.startswith(base_dir + os.sep)):
                        raise ApiError(f"target #{i} {kind}[{j}]: file escapes "
                                       f"the manifest directory: {item['file']}")
                    if not os.path.isfile(real):
                        raise ApiError(f"target #{i} {kind}[{j}]: file not found: "
                                       f"{item['file']}")
                    item["file"] = real
                render_description(item)  # fail before any network request
                extra = item.get("also_tag")
                if extra is not None:
                    if not isinstance(extra, list) or not extra or \
                            any(not isinstance(x, (str, int)) for x in extra):
                        raise ApiError(f"target #{i} {kind}[{j}]: also_tag must be a "
                                       "non-empty list of profile ids from this manifest")
                    if len({str(x) for x in extra}) != len(extra):
                        raise ApiError(f"target #{i} {kind}[{j}]: also_tag contains "
                                       "duplicates")
                    for x in extra:
                        xs = str(x)
                        if xs == str(t["profile_id"]):
                            raise ApiError(f"target #{i} {kind}[{j}]: also_tag must not "
                                           "repeat the item's own profile_id")
                        if xs not in pids:
                            raise ApiError(f"target #{i} {kind}[{j}]: also_tag id {xs} is "
                                           "not a target in this manifest (the identity "
                                           "guard needs its expect_name)")
    return m


def name_matches(display_name, expect_name):
    """Every token of the expected distinctive name must appear as a substring
    of the display name (case-insensitive). Stronger than one bare first name."""
    dn = (display_name or "").lower()
    return all(tok.lower() in dn for tok in str(expect_name).split())


# Client-side pacing. Geni paces via X-API-Rate-Limit / X-API-Rate-Remaining /
# X-API-Rate-Window response headers (public client evidence; defaults are a
# conservative assumption, not a documented guarantee). Before headers are
# seen, assume 1 request per 10 seconds. A 429 sets retry_after from the
# window; short fixed backoffs inside the window only re-trip the limit.
_RATE = {"min_interval": 10.0, "last": 0.0, "retry_after": 0.0,
         "limit": None, "window": None, "remaining": None, "reset_at": None}
# Fraction of the interval added as jitter so retries and parallel jobs do not
# line up on the same second. Injectable for tests.
_JITTER = {"frac": 0.2}
# Targets whose identity was already verified in this process, keyed by
# (profile id, expected name). One identity GET per target per run is the gate;
# repeating it for a tag target only spends the rate window.
_VERIFIED = {}


def _jitter_frac():
    try:
        return random.uniform(0.0, max(0.0, float(_JITTER["frac"])))
    except (TypeError, ValueError):
        return 0.0


def _pace():
    now = time.time()
    interval = _RATE["min_interval"] * (1.0 + _jitter_frac())
    wait = max(interval - (now - _RATE["last"]),
               _RATE["retry_after"] - now, 0.0)
    if wait > 0:
        _sleep(wait)
    _RATE["last"] = time.time()


def _update_rate(headers):
    """Adapt pacing from Geni's rate headers, when present."""
    if headers is None:
        return
    try:
        lim = headers.get("X-API-Rate-Limit")
        win = headers.get("X-API-Rate-Window")
        rem = headers.get("X-API-Rate-Remaining")
        if lim and win and float(lim) > 0:
            _RATE["min_interval"] = max(float(win) / float(lim), 1.0)
            _RATE["limit"] = int(float(lim))
            _RATE["window"] = float(win)
        if rem is not None:
            # The remaining count is worth recording on its own: a response can
            # carry it without the window header.
            _RATE["remaining"] = int(float(rem))
            if int(float(rem)) <= 0 and win:
                _RATE["retry_after"] = time.time() + float(win)
        if win:
            # The window cannot end later than now + window, so this is a safe
            # upper bound even when we joined it part-way through. Without it a
            # partly spent window was never checked and the next run walked
            # straight into the 429 this one was told about.
            _RATE["reset_at"] = max(_RATE.get("reset_at") or 0.0,
                                    time.time() + float(win))
    except (TypeError, ValueError):
        pass  # malformed headers: keep the conservative defaults


def rate_snapshot():
    """The window facts worth carrying to the next run. Numbers only."""
    return {k: _RATE.get(k) for k in ("limit", "window", "remaining", "reset_at")}


def rate_restore(status):
    """Load the window recorded by an earlier run (plan or upload)."""
    snap = status.get("rate") if isinstance(status, dict) else None
    if not isinstance(snap, dict):
        return
    for k in ("limit", "window", "remaining", "reset_at"):
        v = snap.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
            _RATE[k] = float(v)
        else:
            _RATE[k] = None
    # Use the window's own rate as the pacing interval instead of the default.
    # The first call still goes out at once (`last` starts at 0.0); the interval
    # applies before every call after it.
    if _RATE["limit"] and _RATE["window"] and _RATE["limit"] > 0:
        _RATE["min_interval"] = max(_RATE["window"] / _RATE["limit"], 1.0)
    if _RATE["remaining"] is not None and _RATE["remaining"] <= 0 and _RATE["reset_at"]:
        _RATE["retry_after"] = max(_RATE["retry_after"], float(_RATE["reset_at"]))


def rate_record(manifest_path, status):
    """Persist the observed window in the repo-backed status file.

    A plan run and the upload that follows it share one Geni rate window, so
    the budget a plan spends has to be visible to the upload. Recording it in
    upload-status.yaml (which repo_sync commits) is what makes that possible:
    without it each container starts from an empty guess and the second run
    walks into a 429 the first run caused."""
    snap = rate_snapshot()
    if snap["limit"] is None and snap["remaining"] is None:
        return
    status["rate"] = dict(snap)
    status["rate"]["observed_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    try:
        save_status(manifest_path, status)
    except OSError:
        pass  # a budget note must never fail a run


def estimate_calls(m):
    """Conservative count of Geni requests this manifest can spend."""
    calls = 0
    for t in m.get("targets") or []:
        # One identity GET per target per run (verify_profile_cached), plus a
        # guid fallback that a cached verification usually does not need. The
        # count stays at two so the estimate errs high.
        calls += 2
        for kind in ("documents", "photos"):
            items = t.get(kind) or []
            if items:
                calls += 1  # one listing per non-empty kind
            calls += 3 * len(items)  # add, tag, tag readback
            for it in items:
                calls += 2 * len(it.get("also_tag") or [])
    return calls


def ensure_rate_budget(m, status):
    """Refuse to start when the window cannot cover this run.

    Called before the first request. A refused run costs nothing and says when
    the window resets, instead of spending the run's first call on a 429."""
    rate_restore(status)
    # The decision comes from the record an earlier run wrote, never from
    # whatever this process happened to see: the budget belongs to the shared
    # window, not to the container that last touched it.
    snap = status.get("rate") if isinstance(status, dict) else None
    if not isinstance(snap, dict):
        return
    needed = estimate_calls(m)
    reset = snap.get("reset_at")
    rem = snap.get("remaining")
    if not isinstance(reset, (int, float)) or not isinstance(rem, (int, float)):
        return
    if float(reset) > time.time() and float(rem) < needed:
        when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(reset)))
        raise RateBudgetExhausted(
            f"rate budget exhausted: {int(rem)} request(s) left in the current "
            f"Geni window and this run needs about {needed}; the window resets "
            f"at {when}. Stopped before any request - re-run after that time "
            "and do not spend the window on a plan first")


def _token_fingerprint(token):
    """Short digest so a cached identity result can never be reused across
    credentials. Not reversible and never logged."""
    return hashlib.sha256((token or "").encode()).hexdigest()[:12]


def verify_profile_cached(token, pid, expect_name):
    """verify_profile, once per target per credential per run.

    The cache is cleared at the start of every plan and run, and the key carries
    a fingerprint of the token, so a second credential in the same process
    cannot inherit the first one's identity result."""
    key = (_token_fingerprint(token), str(pid), str(expect_name))
    if key not in _VERIFIED:
        _VERIFIED[key] = verify_profile(token, pid, expect_name)
    return _VERIFIED[key]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never forward authentication or replay writes through a redirect."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def transport_open(req, data=None, timeout=60):
    # NoRedirect refuses every redirect; ProxyHandler({}) pins the empty proxy map so an
    # environment proxy cannot silently reroute an allowlisted call. Both match the other
    # reviewed transports (client/probe.py, workflow/merge_http.py).
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect).open(
        req, data=data, timeout=timeout)


def _require_same_url(method, url, answered_url):
    """The answer must come from the exact allowlisted URL, never another origin.

    A handler that rewrites the URL would defeat both the redirect refusal and the
    origin pin, so the identity is checked on every answer. For a POST a changed URL
    is also an uncertain write: the request may have been applied somewhere else.
    """
    if answered_url == url:
        return
    if method == "POST":
        raise UncertainWrite(f"POST {url}: answer came from {answered_url!r} instead of "
                             "the allowlisted URL; object may or may not exist")
    raise ApiError(f"{method} {url}: answer came from {answered_url!r} instead of the "
                   "allowlisted URL")


def execute(method, kind, url, token=None, data=None):
    """Single allowlisted call. GET: retries with backoff.
    POST: no blind retry — uncertain outcomes raise UncertainWrite."""
    if (method, kind) not in ALLOWLIST:
        raise ApiError(f"non-allowlisted call refused: {method} {kind}")
    req = urllib.request.Request(url, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode()
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    attempts = 3 if method == "GET" and kind != "strict_source_preflight" else 1
    for attempt in range(attempts):
        _pace()
        try:
            with transport_open(req, data=body, timeout=60) as r:
                _update_rate(getattr(r, "headers", None))
                _require_same_url(method, url, getattr(r, "geturl", lambda: url)())
                try:
                    return json.loads(r.read().decode())
                except (json.JSONDecodeError, UnicodeDecodeError) as e:
                    if method == "POST":
                        raise UncertainWrite(f"POST {url}: response not parseable "
                                             "after send; object may or may not exist")
                    raise ApiError(f"{method} {url}: invalid JSON response: {e}")
        except urllib.error.HTTPError as e:
            if e.headers:
                _update_rate(e.headers)
            if e.code == 429:
                # Throttled: record the server-declared cooldown for any
                # future authorized call, but STOP now - never auto-retry.
                # The user's standing rule is stop-on-throttle; a retry is
                # a fresh, explicitly authorized decision.
                win = 15.0
                for hdr in ("Retry-After", "X-API-Rate-Window"):
                    v = e.headers.get(hdr) if e.headers else None
                    if not v:
                        continue
                    try:
                        win = float(v)
                        break
                    except (TypeError, ValueError):
                        continue
                _RATE["retry_after"] = max(_RATE["retry_after"],
                                           time.time() + win)
                # The refusal is the strongest evidence of the window: carry it
                # to the next run even when no rate header accompanied it.
                _RATE["remaining"] = 0
                _RATE["reset_at"] = max(_RATE.get("reset_at") or 0.0,
                                        time.time() + win)
                raise ThrottledError(
                    f"{method} {url} -> HTTP 429 rate limit exceeded; "
                    "STOPPING (no automatic retry). Wait for the rate "
                    "window and re-run only as a fresh, deliberate attempt")
            if method == "GET" and e.code in (500, 502, 503) and attempt < attempts - 1:
                _sleep(2 ** attempt * 2)
                continue
            if method == "POST" and 300 <= e.code < 400:
                # A redirect can be returned after the server has applied the
                # write, so a POST answer in the 3xx range says nothing about
                # whether the object now exists. The transport never follows it
                # (NoRedirect), and the outcome must stay uncertain: no retry,
                # no automatic replay, operator reconciliation only.
                raise UncertainWrite(f"POST {url} -> HTTP {e.code} redirect after send; "
                                     "object may or may not exist")
            if method == "POST" and e.code >= 500:
                raise UncertainWrite(f"POST {url} -> HTTP {e.code} after send; "
                                     "object may or may not exist")
            raise ApiError(f"{method} {url} -> HTTP {e.code}: {e.read()[:200]!r}")
        except (urllib.error.URLError, TimeoutError, ConnectionError,
                http.client.HTTPException) as e:
            if method == "GET" and attempt < attempts - 1:
                _sleep(2 ** attempt * 2)
                continue
            if method == "POST":
                raise UncertainWrite(f"POST {url}: network error after send ({e}); "
                                     "object may or may not exist")
            raise ApiError(f"GET {url}: network error: {e}")
    raise ApiError(f"{method} {url}: retries exhausted")


def get_token(args):
    tok = os.environ.get("GENI_ACCESS_TOKEN")
    if not tok and getattr(args, "token_file", None):
        with open(os.path.expanduser(args.token_file), encoding="utf-8") as f:
            tok = f.read().strip()
    return tok


def verify_linkage(token, pid, kind, expect_anchor, log):
    """GET readback after a mutation: poll the profile listing until the
    anchor appears (object exists AND is tagged to this profile)."""
    budget = 13  # immediate read + twelve 30s intervals; rate limiter still applies
    for i in range(budget):
        listing = list_tagged(token, pid, kind)
        if expect_anchor and expect_anchor[0] == "object-id":
            ids = sum(1 for x in listing or [] if x and x[0] == "object-id")
            log.log(f"    readback shape: available={listing is not None} object_ids={ids}")
        if listing is not None and expect_anchor in listing:
            return True
        log.log(f"    readback {i + 1}/{budget}: not yet visible in {kind} listing")
        if i < budget - 1:
            _sleep(30)
    return False


def profile_name_surface(p):
    """Every canonical name field of ONE profile: display_name is only
    first+last in Geni's schema (public client fixtures: middle_name,
    maiden_name, nicknames and per-language names are separate fields),
    so matching display_name alone false-rejects a person whose API
    display shows only the married name while the manifest's expected
    name includes the birth name. Still strict: every expected token
    must appear in THIS profile's own recorded names."""
    fields = [str(p.get(k)) for k in
              ("display_name", "name", "first_name", "middle_name",
               "last_name", "maiden_name")
              if isinstance(p.get(k), str)]
    for n in p.get("nicknames") or []:
        fields.append(str(n))
    for names in (p.get("names") or {}).values():
        if isinstance(names, dict):
            for v in names.values():
                if isinstance(v, str):
                    fields.append(v)
                elif isinstance(v, dict):
                    fields.extend(str(x) for x in v.values()
                                  if isinstance(x, str))
    return " ".join(fields)



def observed_name_fields(p):
    """Compact {field: value} map of ONLY the name fields
    profile_name_surface reads, for the mismatch diagnostic. The plan
    output carrying it is encrypted to the private log repository by the
    Action (and stays on the user's own terminal in local runs); the
    public Actions log never sees it. Names only - never the whole
    profile."""
    out = {}
    for k in ("display_name", "name", "first_name", "middle_name",
              "last_name", "maiden_name"):
        if isinstance(p.get(k), str):
            out[k] = p[k]
    if p.get("nicknames"):
        out["nicknames"] = [str(n) for n in p["nicknames"]]
    if p.get("names") and isinstance(p.get("names"), dict):
        out["names"] = p["names"]
    return json.dumps(out, ensure_ascii=False, sort_keys=True)


def observed_response_keys(p):
    """Structural shape of the profile response - never values.
    Top-level key NAMES plus, when a 'results' envelope is present, its
    TYPE and LENGTH only. Distinguishes an error envelope, an empty
    results set (id not resolving / not visible), a populated results
    wrapper (parser bug), and an unexpected profile schema - without
    carrying any personal data even into the encrypted log."""
    if not isinstance(p, dict):
        return json.dumps({"_type": type(p).__name__})
    out = {"keys": sorted(str(k) for k in p)}
    r = p.get("results")
    if r is not None:
        out["results_type"] = type(r).__name__
        if isinstance(r, (list, dict)):
            out["results_len"] = len(r)
    return json.dumps(out, sort_keys=True)


def profile_node_number(value):
    """Canonical numeric portion of a served API profile node, never a GUID."""
    node = str(value or "").removeprefix("profile-")
    if not node.isdigit():
        raise ApiError("invalid served profile node ID")
    return node


def verify_profile(token, pid, expect_name):
    """Verify a manifest target; return (node_id, display_name).

    Manifest profile_ids are website-URL numbers. Run 11 (pguid mode)
    proved for the manifest's three targets that such numbers can be
    GUIDS rather than node ids: the `profile-<N>` form then silently
    serves an empty result, while `profile-g<N>` serves the profile
    carrying a distinct node id. Resolution is fail-closed and never
    conflates the two spaces:

    1. `profile-<pid>` (node-id form, pre-existing semantics): a served
       profile whose recorded names match expect_name resolves to pid
       itself; a served profile that does NOT match raises immediately
       (a name mismatch never falls through to a second identity
       space); an empty result or HTTP error falls through to the guid
       form.
    2. `profile-g<pid>` (guid form): resolves ONLY when the served guid
       EQUALS pid, the served node id is nonempty, and the same strict
       name guard passes - then the SERVED node id (not pid) is what
       later calls must use.
    Anything else raises: an unresolved target is never guessed.
    """
    try:
        p = execute("GET", "profile", f"{API_BASE}/profile-{pid}", token)
    except ThrottledError:
        raise  # stop-on-throttle: never fall through to another call
    except ApiError:
        p = None
    if isinstance(p, dict) and p.get("results") == []:
        p = None  # silent-empty envelope on guids (run 11 / pguid)
    if p:
        name = p.get("display_name") or ""
        if not name_matches(profile_name_surface(p), expect_name):
            raise ApiError(f"profile {pid}: no recorded name on the profile "
                           "matches the expected name - target SKIPPED "
                           f"(observed name fields: {observed_name_fields(p)}; "
                           f"response keys: {observed_response_keys(p)})")
        return pid, name or profile_name_surface(p)
    g = execute("GET", "profile", f"{API_BASE}/profile-g{pid}", token)
    gobj = g
    if isinstance(gobj, dict) and isinstance(gobj.get("results"), list):
        gobj = gobj["results"][0] if gobj["results"] else {}
    if (isinstance(gobj, dict)
            and str(gobj.get("guid") or "") == pid
            and str(gobj.get("id") or "")
            and name_matches(profile_name_surface(gobj), expect_name)):
        return (profile_node_number(gobj["id"]),
                gobj.get("display_name") or profile_name_surface(gobj))
    raise ApiError(f"profile {pid}: not served as a node id and not "
                   "resolvable as a guid (profile-g) with a matching "
                   "identity - target SKIPPED")


def source_listing_rows(response, kind):
    """Normalize documented collections and a strictly typed singleton."""
    if isinstance(response, list):
        rows = response
    elif isinstance(response, dict) and "error" not in response:
        if "results" in response:
            rows = response["results"]
        else:
            base = "document" if kind == "documents" else "photo"
            oid = str(response.get("id") or "").removeprefix(base + "-")
            if (not oid.isascii() or not oid.isdigit()
                    or not all(isinstance(response.get(k), str) for k in ("guid", "title", "url"))
                    or not isinstance(response.get("tags"), list)):
                raise ApiError("invalid singleton source listing")
            rows = [response]
    else:
        raise ApiError("invalid profile source listing")
    if not isinstance(rows, list) or any(not isinstance(x, dict) or "error" in x for x in rows):
        raise ApiError("invalid profile source listing")
    return rows


def list_tagged(token, pid, kind):
    """Set of idempotency anchors already tagged to the profile.
    Legacy anchors plus (object-id, typed kind, numeric id) for durable proof."""
    ek = "profile_documents" if kind == "documents" else "profile_photos"
    url = f"{API_BASE}/profile-{pid}/{kind}"
    items = []
    pages = 0
    try:
        while url and pages < 10:
            res = execute("GET", ek, url, token)
            rows = source_listing_rows(res, kind)
            items.extend(rows)
            links = [res.get(k) for k in ("next", "next_page") if res.get(k)] if isinstance(res, dict) else []
            if any(not isinstance(x, str) for x in links):
                raise ApiError("invalid listing pagination")
            if len(set(links)) > 1:
                raise ApiError("conflicting listing pagination")
            url = links[0] if links else None
            if url:
                if not isinstance(url, str):
                    raise ApiError("invalid listing pagination")
                url = urllib.parse.urljoin(f"{API_BASE}/profile-{pid}/{kind}", url)
                parsed = urllib.parse.urlsplit(url)
                allowed = urllib.parse.urlsplit(f"{API_BASE}/profile-{pid}/{kind}")
                if (parsed.scheme, parsed.netloc, parsed.path) != (allowed.scheme, allowed.netloc, allowed.path) or parsed.fragment:
                    raise ApiError("listing pagination changed endpoint")
            pages += 1
        if url:
            return None  # pagination incomplete: treat as unavailable
    except ThrottledError:
        raise  # never suppress rate limits as an unavailable photo listing
    except ApiError:
        if kind == "photos":
            return None  # listing unavailable: fall back to state file + warning
        raise
    out = set()
    for d in items:
        if isinstance(d, dict):
            out.add((d.get("title"), d.get("source_url")) if kind == "documents"
                    else (d.get("title"),))
            base = "document" if kind == "documents" else "photo"
            value = str(d.get("id") or "").removeprefix(base + "-")
            if value.isascii() and value.isdigit():
                out.add(("object-id", base, value))
    return out


def anchor(item, kind):
    return (item["title"], item.get("source_url")) if kind == "documents" else (item["title"],)


def upload_payload(item, kind):
    data = {"title": item["title"], "description": render_description(item)}
    for k in ("source_url", "labels", "date", "text"):
        if item.get(k):
            data[k] = str(item[k])
    if item.get("file"):
        with open(item["file"], "rb") as f:
            data["file"] = base64.b64encode(f.read()).decode()
        data["file_name"] = os.path.basename(item["file"])
        data["content_type"] = item.get("content_type",
                                        "image/jpeg" if kind == "photos"
                                        else "application/octet-stream")
    return data


def load_state(path):
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (ValueError, OSError) as exc:
            raise ApiError("state file cannot be read; manual review required") from exc
    return {"uploaded": []}


def save_state(path, state):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def status_path(manifest_path):
    return os.path.join(os.path.dirname(os.path.abspath(manifest_path)), STATUS_NAME)


def load_status(manifest_path, strict=False):
    """Repo-backed per-item completion record, written next to the manifest.
    Items recorded here are treated as done by every future run, anywhere."""
    import yaml
    path = status_path(manifest_path)
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                d = yaml.safe_load(f)
        except (yaml.YAMLError, OSError) as exc:
            raise ApiError("status file cannot be read; manual review required") from exc
        if isinstance(d, dict) and isinstance(d.get("items"), dict):
            return d
        if strict:
            raise ApiError("status file has invalid structure; manual review required")
    return {"items": {}}


def save_status(manifest_path, status):
    import yaml
    path = status_path(manifest_path)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        yaml.safe_dump(status, f, allow_unicode=True, sort_keys=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def repo_sync(manifest_path, log):
    """Commit/push the journal. New mutations require a successful push."""
    try:
        cwd = os.path.dirname(os.path.abspath(manifest_path))
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd,
                             capture_output=True, text=True, timeout=30, check=False)
        if top.returncode != 0:
            log.log("  repo sync: not inside a git repo; status kept in the "
                    "local file only")
            return None
        top = top.stdout.strip()
        rel = os.path.relpath(status_path(manifest_path), top)
        subprocess.run(["git", "add", "--", rel], cwd=top, check=True,
                       capture_output=True, timeout=30)
        changed = subprocess.run(["git", "diff", "--cached", "--quiet", "--", rel],
                                 cwd=top, check=False, timeout=30)
        if changed.returncode:
            subprocess.run(["git", "-c", "user.name=geni-upload (user-run)",
                            "-c", "user.email=geni-upload@localhost",
                            "commit", "-q", "-m", "geni-upload: checkpoint source progress"],
                           cwd=top, check=True, capture_output=True, timeout=30)
        push = subprocess.run(["git", "push"], cwd=top, capture_output=True,
                              text=True, timeout=120, check=False)
        if push.returncode != 0:
            log.log("  repo sync: PUSH FAILED (read-only token or remote moved); "
                    "STOP; pending journal must be reconciled before further writes")
            return False
        log.log("  repo sync: status committed and pushed")
        return True
    except (OSError, subprocess.SubprocessError) as e:
        log.log(f"  repo sync: skipped ({e})")
        return None


def preflight_state_writable(path):
    """Refuse to start `run` unless the state file's directory is writable.
    A state-save failure AFTER a live Geni write would break idempotency,
    so this check must pass BEFORE any mutation (and before any GET)."""
    d = os.path.dirname(os.path.abspath(path))
    try:
        fd, tmp = tempfile.mkstemp(dir=d, suffix=".preflight")
    except OSError as e:
        raise ApiError(
            f"state directory {d!r} is not writable ({e}). Fix --state or its "
            "mount BEFORE uploading: a failed state save after a live write "
            "would lose the idempotency record.")
    os.close(fd)
    os.unlink(tmp)


def plan_summary(m):
    lines = []
    for t in m["targets"]:
        pid = str(t["profile_id"])
        lines.append(f"profile {pid} (expect {t['expect_name']!r}): "
                     f"GET profile, GET profile/documents, GET profile/photos, then "
                     f"{len(t.get('documents') or [])} document uploads + tags, "
                     f"{len(t.get('photos') or [])} photo uploads + tags")
    return lines



def diagnose_whoami(token):
    """Shape-only probe of GET /api/user (the token's authenticated context).

    Returns {key: type-name} for the top-level response object. Values are
    never read into the log, so the diagnostic cannot leak identity fields;
    presence/type of keys such as id/guid separates a user-context token
    from an app-context one (geni-uploader#11). Grounded semantics:
    dmalch/go-geni user/client.go GET api/user returns the authenticated
    user behind the OAuth token.
    """
    res = execute("GET", "user", f"{API_BASE}/user", token)
    if not isinstance(res, dict):
        return {"<non-dict response>": type(res).__name__}
    return {str(k): type(v).__name__ for k, v in res.items()}


def cmd_whoami(args):
    token = get_token(args)
    if not token:
        raise ApiError("whoami: no token available "
                       "(use --token-file or GENI_ACCESS_TOKEN)")
    shape = diagnose_whoami(token)
    print("whoami response shape (keys -> types; values redacted): "
          + json.dumps(shape, sort_keys=True))
    print("No writes performed.")
    return 0


def _profile_payload_shape(res):
    """Shape-only summary of one profile-endpoint payload.

    Keys, list lengths and presence booleans only - never values - so the
    diagnostic cannot leak identity fields (same contract as whoami).
    Handles both the documented envelope form ({"results": [...]}) and the
    bare single-object form observed live from per_page=1.
    """
    if not isinstance(res, dict):
        return {"top_type": type(res).__name__}
    out = {"keys": sorted(str(k) for k in res)}
    results = res.get("results")
    if isinstance(results, list):
        out["results_len"] = len(results)
        if results:
            out["all_items_nonempty_id_name"] = all(
                isinstance(it, dict) and bool(it.get("id")) and bool(it.get("name"))
                for it in results)
    else:
        out["bare_nonempty_id_name"] = bool(res.get("id")) and bool(res.get("name"))
    return out


def _extract_served_id(res):
    """Pull one served profile id VALUE into memory (never logged).

    Accepts both the envelope form and the bare single-object form.
    """
    if not isinstance(res, dict):
        return None
    results = res.get("results")
    if isinstance(results, list) and results:
        item = results[0]
        if isinstance(item, dict) and item.get("id"):
            return str(item["id"])
        return None
    if res.get("id"):
        return str(res["id"])
    return None


def cmd_contrast(args):
    """geni-uploader#11: minimal endpoint contrast diagnostic (read-only).

    Three paced reads through execute() (same 10s+ rate limiter, same 429
    abort), shape-only output, values never logged:
      1. GET user/managed-profiles?fields=id&per_page=1 - one id the token
         provably serves, held in memory only.
      2. GET profile-<that served id> - does the singular profile endpoint
         serve ANY profile for this token?
      3. GET profile?ids=<all manifest targets> - does the documented bulk
         form serve targets the singular form misses?
    The verdict separates "singular endpoint misses for this token" (2 misses)
    from "these targets invisible to this token" (2 serves, 3 misses) from
    "path-form specific" (2 misses, 3 serves).
    """
    m = load_manifest(args.manifest)
    token = get_token(args)
    if not token:
        raise ApiError("contrast: no token available "
                       "(use --token-file or GENI_ACCESS_TOKEN)")
    pids = [str(t["profile_id"]) for t in m["targets"]]
    print(f"contrast: read-only endpoint discriminator over "
          f"{len(pids)} manifest target(s) (shapes only, values redacted)")
    mp = execute("GET", "user_managed_profiles",
                 f"{API_BASE}/user/managed-profiles?fields=id&per_page=1",
                 token)
    print("managed-profiles fields=id per_page=1: "
          + json.dumps(_profile_payload_shape(mp), sort_keys=True))
    served = _extract_served_id(mp)
    if served is None:
        print("singular GET of a served id: SKIPPED "
              "(no served id extracted from managed-profiles)")
    else:
        good = execute("GET", "profile", f"{API_BASE}/profile-{served}", token)
        print("singular GET of a served id: "
              + json.dumps(_profile_payload_shape(good), sort_keys=True))
    # Literal commas: the documented ids= form is comma-separated
    ids = urllib.parse.quote(",".join(pids), safe=",")
    bulk = execute("GET", "profile", f"{API_BASE}/profile?ids={ids}", token)
    print("bulk ids= form for all manifest targets: "
          + json.dumps(_profile_payload_shape(bulk), sort_keys=True))
    print("No writes performed.")
    return 0


def strict_name_match(profile, name):
    def normalize(value):
        return ' '.join(unicodedata.normalize('NFC', value).casefold().split())
    def joined(middle, last):
        return ' '.join(profile[key] for key in ('first_name', middle, last)
                        if key and type(profile.get(key)) is str)
    allowed = [profile.get('name'), profile.get('display_name'),
               joined('middle_name', 'last_name'), joined(None, 'last_name'),
               joined('middle_name', 'maiden_name'), joined(None, 'maiden_name')]
    return any(type(value) is str and normalize(value) == normalize(name) for value in allowed)


def strict_source_read(token, route):
    if not re.fullmatch(
        r"/api/(?:profile\?fields=id|profile-g[1-9][0-9]{0,29}\?fields="
        r"id,guid,display_name,name,first_name,middle_name,last_name,maiden_name,is_alive|"
        r"(?:profile-[1-9][0-9]{0,29}/documents|user/uploaded-documents)"
        r"\?page=(?:[1-9]|1[0-5])&per_page=50|"
        r"document-[1-9][0-9]{0,29}\?fields=id,source_url,tags)", route
    ):
        raise ApiError("protected source preflight route refused")
    return execute("GET", "strict_source_preflight", API_BASE + route[4:], token)


def read_strict_config(path):
    with open(path, encoding="utf-8") as file:
        return json.load(file, object_pairs_hook=_unique_json_pairs)


def strict_mode(args):
    required = bool(getattr(args, 'protected_source', False))
    path = os.environ.get('GENI_SOURCE_PREFLIGHT_PATH')
    if required != bool(path) or (required and path != '/run/source-preflight.json'):
        raise ApiError('protected source arguments and evidence mount disagree')
    return required


def strict_source_admission(args, manifest, status, state, token):
    path = os.environ.get("GENI_SOURCE_PREFLIGHT_PATH")
    if not path:
        return None
    if path != "/run/source-preflight.json" or not token:
        raise ApiError("protected source preflight input or account unavailable")
    try:
        config = read_strict_config(path)
        return source_admission.upload_candidates(
            config=config, manifest_path=args.manifest, manifest=manifest, status=status,
            state=state, checkout_sha=os.environ.get("GENI_SOURCE_DATA_SHA"),
            image_digest=os.environ.get("GENI_SOURCE_IMAGE_DIGEST"),
            read=lambda route: strict_source_read(token, route), name_matches=strict_name_match)
    except (source_preflight.SourceBlocked, OSError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, source_preflight.SourceBlocked) else "input-invalid"
        raise ApiError("protected source preflight blocked: " + reason) from None


def cmd_plan(args):
    summary = plan_report.report("plan")
    visual = visual_plan.new()
    try:
        return _cmd_plan(args, summary, visual)
    finally:
        plan_report.save(summary)
        visual_plan.save(visual)


def _cmd_plan(args, summary, visual):
    visual_ok = True
    m = load_manifest(args.manifest)
    summary["counts"] = plan_report.upload_counts(m)
    summary["checks"]["schema"] = "pass"
    summary["checks"]["preconditions"] = "pass"
    status = load_status(args.manifest, strict=True)
    state = load_state(getattr(args, "state", STATE_DEFAULT))
    if (not isinstance(state, dict)
            or not isinstance(state.get("uploaded", []), list)
            or not isinstance(state.get("uncertain", []), list)
            or not isinstance(state.get("pending", {}), dict)):
        raise ApiError("state file has invalid structure; manual review required")
    token = get_token(args)
    if strict_mode(args):
        try:
            guarded = strict_source_admission(args, m, status, state, token)
            if guarded is None:
                raise ApiError("protected source preflight did not run")
        except ApiError:
            summary["checks"]["preconditions"] = "fail"
            raise
        summary["checks"]["identity"] = "pass"
        summary["checks"]["listing"] = "pass"
        summary["complete"] = True
        print("Protected source preflight passed. No writes performed.")
        print("Protected source receipt SHA-256:", guarded[1]["binding_sha256"])
        return 0
    _VERIFIED.clear()
    ensure_rate_budget(m, status)
    # No verdict up front: VERIFIED is decided only AFTER every profile GET
    # actually succeeded (a 401 must never print under a VERIFIED header).
    print("PLAN:")
    for line in plan_summary(m):
        print(" ", line)
    if not token:
        print("verification: SKIPPED - no token; nothing was checked against Geni")
        return 0
    summary["checks"]["identity"] = "fail"
    summary["checks"]["listing"] = "pass"
    total = len(m["targets"])
    failed = 0
    for t in m["targets"]:
        row = visual_plan.profile(visual)
        pid = str(t["profile_id"])
        try:
            node_id, name = verify_profile(token, pid, t["expect_name"])
            row["identity"] = "confirmed"
            via = " (resolved via guid)" if node_id != pid else ""
            print(f"  profile {pid}: OK ({name}){via}")
            for kind in ("documents", "photos"):
                items = t.get(kind) or []
                if not items:
                    print(f"    {kind}: no proposed sources; listing not required")
                    continue
                tagged = list_tagged(token, node_id, kind)
                if tagged is None:
                    summary["checks"]["listing"] = "fail"
                    print(f"    WARNING: required {kind} listing unavailable; NOT READY")
                for item in items:
                    key = f"{pid}:{kind}:{item['title']}"
                    rec = status["items"].get(key) or {}
                    local_pending = state.get("pending", {}).get(key)
                    if local_pending:
                        rec = {"blocked": True}
                    if not isinstance(rec, dict):
                        rec = {"blocked": True}
                    base = "document" if kind == "documents" else "photo"
                    oid = str(rec.get("object_id") or "")
                    object_anchor = (("object-id", base, oid)
                                     if oid.isascii() and oid.isdigit() else None)
                    # Title anchors can miss a server-normalized title; the
                    # journal's object-id is the durable presence proof.
                    present = tagged is not None and (
                        anchor(item, kind) in tagged
                        or (object_anchor is not None and object_anchor in tagged))
                    recorded_done = (rec.get("status") in ("uploaded", "resolved")
                                     or key in state.get("uploaded", []))
                    extras = [str(x) for x in item.get("also_tag") or []]
                    tags = rec.get("tags")
                    reconcile_ready = (
                        _journal_is_v1(rec)
                        and rec.get("blocked") is True
                        and rec.get("reconcile_readback") is True
                        and rec.get("reason") == "interrupted target/tag"
                        and rec.get("create_intent") is True
                        and object_anchor is not None
                        and isinstance(tags, dict) and pid in tags
                        and all(t in [pid] + extras and isinstance(tag, dict)
                                and tag.get("phase") in ("acknowledged", "verified")
                                for t, tag in tags.items()))
                    blocked = (rec.get("status") not in
                               (None, "not_found", "uploaded", "resolved")
                               or (key in state.get("uncertain", [])
                                   and rec.get("status") not in
                                   ("not_found", "uploaded", "resolved"))
                               or rec.get("blocked") or (rec.get("create_intent")
                                                          and not recorded_done))
                    if blocked:
                        if reconcile_ready and present:
                            # Run mode re-proves every tag GET-only before any
                            # mutation; the plan only confirms the shape + object.
                            verdict = ("RESUME reconcile-marked journal; object-id "
                                       "present in listing")
                        else:
                            verdict = "BLOCKED journal/status requires review"
                            summary["checks"]["preconditions"] = "fail"
                    elif tagged is None:
                        verdict = "UNKNOWN duplicate/completion unconfirmed; listing unavailable"
                    elif recorded_done and not present:
                        verdict = "BLOCKED recorded done but absent from listing"
                        summary["checks"]["preconditions"] = "fail"
                    elif present:
                        verdict = "SKIP already present in server listing"
                    else:
                        verdict = "NEW absent from server listing; no blocking status"
                    try:
                        visual_plan.source(row, kind, verdict.split()[0].lower())
                    except ValueError:
                        visual_ok = False  # optional visual cannot replace plan outcome
                    print(f"    source {item['title']!r}: schema/file=pass; "
                          f"target=pass; duplicate/status={verdict}")
                    if present and not blocked:
                        print(f"    SKIP (already tagged): {item['title']}")
        except ThrottledError:
            rate_record(args.manifest, status)
            raise  # throttle aborts the whole plan: no further requests
        except ApiError as e:
            failed += 1
            print(f"  profile {pid}: {e}")
    rate_record(args.manifest, status)
    if failed:
        print(f"verification: FAILED - {failed} of {total} profile(s) not "
              "confirmed; resolve before `run` (no writes were attempted)")
        return 1
    summary["checks"]["identity"] = "pass"
    summary["complete"] = True
    visual["complete"] = visual_ok
    print(f"verification: OK - all {total} profile(s) confirmed with Geni")
    ready = all(v in ("pass", "not_required")
                for v in summary["checks"].values())
    print("source guards: " + ("PASS" if ready else "NOT READY"))
    print("No writes performed in plan mode.")
    return 0 if ready else 1


def _journal_is_v1(rec):
    # YAML true loads as Python True and True == 1: only an int counts as v1.
    v = rec.get("journal_version") if isinstance(rec, dict) else None
    return type(v) is int and v == 1


def _unique_json_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _journal_record_hash(record):
    return hashlib.sha256(json.dumps(record, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True).encode()).hexdigest()


def _eligible_intent(record):
    return (_journal_is_v1(record) and record.get("status") == "uncertain"
            and record.get("create_intent") is True and "object_id" in record
            and record["object_id"] is None and record.get("tags") == {}
            and "intent_override" not in record and not record.get("blocked")
            and not record.get("reconcile_readback"))


def _prepare_intent_override(args, manifest, status, state):
    """Validate the private instruction before any vendor reads or mutations."""
    deny = ApiError("resolve-intent-override refused: invalid approval or scope")
    digest = getattr(args, "resolve_intent_override", "")
    head = os.environ.get("GENI_UPLOAD_EXPECT_SHA", "")
    if (args.no_repo_sync or args.smoke or not re.fullmatch(r"[a-f0-9]{64}", digest)
            or not re.fullmatch(r"[a-f0-9]{40}", head)
            or state.get("pending") or state.get("uploaded") or state.get("uncertain")):
        raise deny
    manifest_path = os.path.abspath(args.manifest)
    directory = os.path.dirname(manifest_path)
    config_path = os.path.join(directory, OVERRIDE_NAME)
    evidence_path = os.path.join(directory, OVERRIDE_EVIDENCE_NAME)
    paths = (os.path.basename(manifest_path), STATUS_NAME, OVERRIDE_NAME, OVERRIDE_EVIDENCE_NAME)
    try:
        def git(*argv):
            return subprocess.check_output(["git", *argv], cwd=directory,
                                           text=True, timeout=30, stderr=subprocess.DEVNULL)
        if git("rev-parse", "HEAD").strip() != head or any(os.path.islink(os.path.join(
                directory, name)) for name in paths):
            raise deny
        git("ls-files", "--error-unmatch", "--", *paths)
        if git("status", "--porcelain=v1", "--", *paths):
            raise deny
        with open(config_path, "rb") as f:
            raw = f.read(8193)
        with open(evidence_path, "rb") as f:
            evidence = f.read(65537)
        if (len(raw) > 8192 or hashlib.sha256(raw).hexdigest() != digest
                or len(evidence) > 65536 or not evidence.startswith(b"age-encryption.org/v1\n")):
            raise deny
        spec = json.loads(raw, object_pairs_hook=_unique_json_pairs)
        with open(manifest_path, "rb") as f:
            manifest_sha = hashlib.file_digest(f, "sha256").hexdigest()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise deny from exc
    if (not isinstance(spec, dict) or set(spec) != {
            "operation", "manifest_sha256", "journal_record_sha256", "expected_account",
            "approval_record_sha256", "decision", "observation", "approved_at", "expires_at"}
            or spec["operation"] != "resolve-intent-override"
            or spec["decision"] != "accept_duplicate_risk_for_one_attempt"
            or spec["observation"] not in ("not_observed_in_partial_lists",
                                         "not_observed_in_complete_lists")
            or spec["manifest_sha256"] != manifest_sha
            or spec["approval_record_sha256"] != hashlib.sha256(evidence).hexdigest()
            or not isinstance(spec["expected_account"], str)
            or not re.fullmatch(r"[1-9][0-9]{0,24}", spec["expected_account"])
            or type(spec["approved_at"]) is not int or type(spec["expires_at"]) is not int
            or not spec["approved_at"] <= time.time() < spec["expires_at"]
            or spec["expires_at"] - spec["approved_at"] > 21600):
        raise deny
    items = [(str(t["profile_id"]), kind, item) for t in manifest["targets"]
             for kind in ("documents", "photos") for item in t.get(kind) or []]
    target_ids = [str(t["profile_id"]) for t in manifest["targets"]]
    if len(items) != 1 or len(set(target_ids)) != len(target_ids):
        raise deny
    pid, kind, item = items[0]
    if (kind != "documents" or not item.get("source_url") or item.get("file")
            or set(target_ids) != {pid, *(str(x) for x in item.get("also_tag") or [])}):
        raise deny
    key = f"{pid}:{kind}:{item['title']}"
    record = status["items"].get(key)
    if not _eligible_intent(record) or _journal_record_hash(record) != spec["journal_record_sha256"]:
        raise deny
    return {"key": key, "approval": spec, "approval_digest": digest}


def durable_upload(item, kind, base, add_kind, tag_kind, pid, node_id,
                   token, key, state, state_path, status, manifest_path,
                   log, sync_repo, targets_by_pid, intent_override=None, *, strict_nodes=None):
    """Write-ahead journal with no automatic replay.

    Acknowledged operations resume through GET only. Only tags with no intent
    may be sent; identity checks apply on every run. Pending records are pushed
    before AND after each mutation. A failed push stops, never hides behind a
    disposable container's local state.
    """
    data = upload_payload(item, kind)
    extras = [str(x) for x in item.get("also_tag") or []]
    binding = hashlib.sha256(json.dumps(
        {"payload": data, "primary": pid, "extras": extras},
        sort_keys=True).encode()).hexdigest()
    rec = status["items"].get(key)
    if strict_nodes is not None and (rec is not None or not sync_repo or intent_override is not None
                                     or strict_nodes.get(pid) != node_id
                                     or any(target not in strict_nodes for target in extras)):
        raise ApiError("protected source write lost its new-document precondition")
    if rec and _journal_is_v1(rec):
        if (rec.get("binding") != binding
                or profile_node_number(rec.get("primary_node")) != node_id):
            raise ApiError("pending source/target precondition changed; manual review required")
        # Accept only exactly equivalent legacy node representation.
        # Preserve every object ID and operation phase; never clear an intent.
        rec["primary_node"] = node_id
    else:
        if isinstance(rec, dict) and (
                rec.get("reconcile_readback") is True
                or rec.get("blocked") is True
                or rec.get("create_intent") is True
                or rec.get("object_id")
                or rec.get("tags")):
            # A non-v1 or corrupt record with resume markers must never be
            # replaced by a fresh record: the old object-id and tag phases
            # would be lost and /add could be POSTed without the GET-only
            # tag proof. Fail closed for manual review.
            raise UncertainWrite(
                "non-v1 journal record with resume markers; manual review required")
        rec = {"journal_version": 1, "status": "pending", "binding": binding,
               "primary_node": node_id, "object_id": None, "tags": {},
               "also_tagged": [], "also_tag_pending": extras[:]}
        status["items"][key] = rec

    def checkpoint():
        state.setdefault("pending", {})[key] = dict(rec)
        save_state(state_path, state)
        save_status(manifest_path, status)
        if sync_repo and repo_sync(manifest_path, log) is not True:
            raise ApiError("durable journal push failed; STOP before further mutations")

    if rec.get("blocked"):
        tags = rec.get("tags")
        oid = str(rec.get("object_id") or "")
        if (rec.get("reconcile_readback") is not True
                or rec.get("reason") != "interrupted target/tag"
                or rec.get("create_intent") is not True
                or not oid.isascii() or not oid.isdigit()
                or not isinstance(tags, dict) or pid not in tags
                or any(target not in [pid] + extras or not isinstance(tag, dict)
                       or tag.get("phase") not in ("acknowledged", "verified")
                       for target, tag in tags.items())):
            raise UncertainWrite("journal blocked; reviewed acknowledged-tag reconciliation required")
        # Proof phase is read-only. Do not edit phases or unblock incrementally.
        for target, tag in tags.items():
            if target == pid:
                served = node_id
            else:
                xt = targets_by_pid.get(target)
                if xt is None:
                    raise UncertainWrite("reconciliation target absent; block retained")
                served, _ = verify_profile_cached(token, target, xt["expect_name"])
            if profile_node_number(tag.get("node")) != served:
                raise UncertainWrite("reconciliation target changed; block retained")
            if not verify_linkage(token, served, kind, ("object-id", base, oid), log):
                raise VerificationError("reconciliation tag not proven; block retained")
        rec.pop("blocked")
        rec.pop("reason")
        rec.pop("reconcile_readback")
        rec["status"] = "pending"
        checkpoint()  # failure stops BEFORE further service mutations
        log.log("  acknowledged-tag reconciliation proven by GET; journal checkpointed")

    if not rec.get("object_id"):
        if rec.get("create_intent"):
            if (not intent_override or not sync_repo or not _eligible_intent(rec)
                    or intent_override["key"] != key):
                raise UncertainWrite("source create has an unresolved intent; manual reconciliation required")
            approval = intent_override["approval"]
            if time.time() >= approval["expires_at"]:
                raise UncertainWrite("source create intent override expired before checkpoint")
            # Keep the first write unknown. Unique attempt identity prevents concurrent
            # writers from producing an identical commit and both seeing push success.
            rec["intent_override"] = {
                "previous_outcome": "unknown", "status": "consumed_before_post",
                "approval": approval, "approval_digest": intent_override["approval_digest"],
                "attempt_id": str(uuid.uuid4()), "consumed_at": int(time.time()),
                "duplicate_check_required": True,
            }
            checkpoint()  # the normal non-force Git push must succeed BEFORE the POST
            if time.time() >= approval["expires_at"]:
                raise UncertainWrite("source intent override expired while checkpointing")
            log.log("  one-shot operator decision consumed; duplicate check required")
        else:
            rec["create_intent"] = True
            checkpoint()
        try:
            res = execute("POST", add_kind, f"{API_BASE}/{base}/add", token, data)
        except (ApiError, UncertainWrite):
            rec["status"] = "uncertain"
            checkpoint()
            raise
        raw_id = res.get("id") if isinstance(res, dict) else None
        oid = str(raw_id or "").removeprefix(base + "-")
        valid = oid.isascii() and oid.isdigit()
        if strict_nodes is not None:
            valid = valid and isinstance(raw_id, str) and bool(
                source_preflight.matches(source_preflight.DOCUMENT, "document-" + oid))
        if not valid:
            if strict_nodes is not None:
                rec["status"] = "uncertain"
                checkpoint()
            raise UncertainWrite("source add returned no valid object ID; intent preserved")
        rec["object_id"] = oid
        if rec.get("intent_override"):
            rec["intent_override"]["acknowledged_object_id"] = oid
        checkpoint()  # acknowledged object ID durable BEFORE primary tag/readback
        log.log(f"  upload acknowledged: {label(item)} -> {base}-{oid}")
    oid = rec["object_id"]
    if not str(oid).isdigit():
        raise ApiError("invalid journal object ID; manual review required")
    try:
        for target in [pid] + extras:
            if strict_nodes is not None:
                served = strict_nodes[target]
            elif target == pid:
                served = node_id
            else:
                xt = targets_by_pid.get(target)
                if xt is None:
                    raise ApiError("extra target missing; manual review required")
                served, _ = verify_profile_cached(token, target, xt["expect_name"])
            tag = rec["tags"].get(target)
            if tag and profile_node_number(tag.get("node")) != served:
                raise ApiError("journal target identity changed; manual review required")
            if tag:
                tag["node"] = served
            if not tag:
                tag = {"node": served, "phase": "intent"}
                rec["tags"][target] = tag
                checkpoint()  # never resend a tag if its response is lost
                execute("POST", tag_kind,
                        f"{API_BASE}/{base}-{oid}/tag/profile-{served}", token, {})
                tag["phase"] = "acknowledged"
                checkpoint()
            if strict_nodes is not None:
                verified = strict_document_readback(token, served, str(oid), item.get('source_url'))
            else:
                verified = verify_linkage(token, served, kind, ("object-id", base, str(oid)), log)
            if not verified:
                raise VerificationError("source tag not visible; durable pending journal retained; "
                                        "next run verifies only, never recreates or repeats this tag")
            tag["phase"] = "verified"
            rec["also_tagged"] = [x for x in extras
                                  if rec["tags"].get(x, {}).get("phase") == "verified"]
            rec["also_tag_pending"] = [x for x in extras if x not in rec["also_tagged"]]
            checkpoint()
    except VerificationError:
        raise  # acknowledged lag is safe to resume through read-only checks
    except (ApiError, UncertainWrite) as exc:
        rec["status"] = "uncertain"
        rec["blocked"] = True
        rec["reason"] = "429" if isinstance(exc, ThrottledError) else "interrupted target/tag"
        log.log(f"  target/tag stop category: {type(exc).__name__}")
        checkpoint()
        if isinstance(exc, ThrottledError):
            raise
        raise UncertainWrite("target/tag interrupted; explicit reconciliation required") from exc
    rec["status"] = "uploaded"
    rec["verified_by"] = "get-readback"
    checkpoint()
    if key not in state["uploaded"]:
        state["uploaded"].append(key)
    state.setdefault("objects", {})[key] = {"id": oid, "verified": True}
    state.get("pending", {}).pop(key, None)
    save_state(state_path, state)


def process_target(t, token, state, state_path, status, manifest_path,
                   log, smoke=False, sync_repo=True, sync_failed=None,
                   targets_by_pid=None, intent_override=None):
    pid = str(t["profile_id"])
    node_id, _display = verify_profile_cached(token, pid, t["expect_name"])
    if node_id != pid:
        log.log(f"target {pid}: resolved via guid to the served node id")
    log.log(f"target {pid}: profile name verified")
    done_keys = {k for k, v in status["items"].items()
                 if v.get("status") in ("uploaded", "resolved")} \
        | set(state["uploaded"])
    # Reconcile local uncertain markers against the repo status: the marker
    # survives a failed push; only an EXPLICIT user resolution in the repo
    # file ("not_found" = retry, "resolved" = fixed on Geni) lifts it.
    state["uncertain"] = [
        k for k in state.get("uncertain", [])
        if status["items"].get(k, {}).get("status")
        not in ("not_found", "resolved", "uploaded")]
    for k, v in status["items"].items():
        if v.get("status") == "uncertain" and k.startswith(f"{pid}:"):
            if _journal_is_v1(v):
                if not intent_override:
                    log.log("  BLOCKED: unresolved durable source intent; manual review required")
                continue
            log.log(f"  BLOCKED: {k.split(':', 2)[0]}:{k.split(':', 2)[1]} has an "
                    "UNCERTAIN outcome from an earlier run. Check Geni manually, "
                    "then set it to 'not_found' (retry) or 'resolved' (fixed "
                    "manually) in upload-status.yaml. Deleting the entry does "
                    "NOT unblock it (the local marker survives). Not touching it.")
    listings = {k: list_tagged(token, node_id, k)
                for k in ("documents", "photos") if t.get(k)}
    for kind, add_kind, tag_kind, base in (
            ("documents", "document_add", "document_tag", "document"),
            ("photos", "photo_add", "photo_tag", "photo")):
        if t.get(kind) and listings.get(kind) is None:
            log.log(f"  WARNING: {kind} listing unavailable; state file is the only "
                    "duplicate guard for this kind")
        for item in t.get(kind) or []:
            key = f"{pid}:{kind}:{item['title']}"
            it = label(item)
            pending = state.get("pending", {}).get(key)
            if pending:
                status["items"][key] = pending
            if _journal_is_v1(status["items"].get(key, {})):
                if intent_override:
                    # Presence is enough to stop, not enough to adopt an object.
                    rows = listings.get(kind)
                    if rows is None or any(len(row) == 2 and (
                            row[0] == item["title"] or row[1] == item["source_url"]) for row in rows):
                        raise UncertainWrite("override stopped: source listing unavailable or possible match")
                    for extra in item.get("also_tag") or []:
                        target = targets_by_pid[str(extra)]
                        verify_profile_cached(token, str(extra), target["expect_name"])
                durable_upload(item, kind, base, add_kind, tag_kind, pid, node_id,
                               token, key, state, state_path, status, manifest_path,
                               log, sync_repo, targets_by_pid or {}, intent_override)
                continue
            if status["items"].get(key, {}).get("status") == "not_found":
                pass  # user checked Geni: object absent -> safe to retry
            elif status["items"].get(key, {}).get("status") == "uncertain" or \
                    key in state.get("uncertain", []):
                log.log(f"  skip {it}: BLOCKED by an earlier uncertain outcome. "
                        "After checking Geni, set its upload-status.yaml entry "
                        "to 'not_found' (retry) or 'resolved' (fixed manually).")
                continue
            if listings.get(kind) is not None:
                if anchor(item, kind) in listings[kind]:
                    log.log(f"  skip {it}: present in server listing")
                    continue
                if key in done_keys:
                    # Status says done but the server cannot confirm it. NEVER
                    # re-upload automatically: the listing may be stale or the
                    # object may exist untagged. Mark uncertain and stop.
                    status["items"][key] = {
                        "status": "uncertain",
                        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "reason": "recorded done but missing from server listing"}
                    save_status(manifest_path, status)
                    state.setdefault("uncertain", [])
                    if key not in state["uncertain"]:
                        state["uncertain"].append(key)
                    save_state(state_path, state)
                    if sync_repo:
                        repo_sync(manifest_path, log)
                    raise UncertainWrite(
                        f"STOPPED: {it} is recorded as done but the server "
                        "listing does not show it. NOT re-uploaded (duplicate "
                        "risk). Check Geni manually and resolve the entry in "
                        "upload-status.yaml.")
            elif key in done_keys:
                log.log(f"  skip {it}: status/state only (server listing "
                        "unavailable)")
                continue
            durable_upload(item, kind, base, add_kind, tag_kind, pid, node_id,
                           token, key, state, state_path, status, manifest_path,
                           log, sync_repo, targets_by_pid or {})
            if (sync_repo and repo_sync(manifest_path, log) is False
        and sync_failed is not None):
                sync_failed.append(key)
            _sleep(1)
            if smoke:
                log.log("SMOKE MODE: stopping after the first verified upload. "
                        "Verify it on Geni, then re-run without --smoke.")
                return True
    return False


def strict_advance_verified(item, pid, key, nodes, state, args, status, log):
    """Verify-only: finish a journal whose object and tags the preflight just proved.

    No POST. The preflight already compared the document detail and the target
    listings, so only the local journal and uploaded markers advance.
    """
    rec = status["items"].get(key) or state.get("pending", {}).get(key)
    oid = str(rec.get("object_id") or "") if isinstance(rec, dict) else ""
    if not (oid.isascii() and oid.isdigit()) or rec.get("create_intent") is not True:
        raise ApiError("verified resume has no journaled object; manual review required")
    extras = [str(x) for x in item.get("also_tag") or []]
    # Same binding durable_upload computes: a re-pinned description, date, label,
    # text, file or target set must never inherit an older journal's proof.
    binding = hashlib.sha256(json.dumps(
        {"payload": upload_payload(item, "documents"), "primary": pid, "extras": extras},
        sort_keys=True).encode()).hexdigest()
    if (not _journal_is_v1(rec) or rec.get("binding") != binding
            or profile_node_number(rec.get("primary_node")) != nodes[pid]):
        raise ApiError("journal binding changed; manual review required")
    if rec.get("status") == "uploaded" and key in state.get("uploaded", []):
        return
    for target in [pid, *extras]:
        rec.setdefault("tags", {})[target] = {"node": nodes[target], "phase": "verified"}
    rec.pop("blocked", None)
    rec.pop("reason", None)
    rec.pop("reconcile_readback", None)
    rec["also_tagged"] = extras
    rec["also_tag_pending"] = []
    rec["status"] = "uploaded"
    rec["verified_by"] = "get-readback"
    status["items"][key] = rec
    # Mirror durable_upload's checkpoint before the push. If the push is
    # unconfirmed, both local journals retain the same proof, but the item
    # stays pending until a fresh verified run completes the checkpoint.
    state.setdefault("pending", {})[key] = dict(rec)
    save_state(args.state, state)
    save_status(args.manifest, status)
    if repo_sync(args.manifest, log) is not True:
        raise ApiError("durable journal push failed; STOP before further mutations")
    if key not in state["uploaded"]:
        state["uploaded"].append(key)
    state.setdefault("objects", {})[key] = {"id": oid, "verified": True}
    state.get("pending", {}).pop(key, None)
    save_state(args.state, state)
    log.log("  resumed journal advanced from strict GET proof; no POST")


def strict_document_readback(token, served, oid, source_url):
    node = 'profile-' + served
    object_id = 'document-' + oid
    def read(route):
        return strict_source_read(token, route)
    try:
        obj = source_preflight.one_profile(read(f'/api/{object_id}?fields=id,source_url,tags'))
        tags = obj.get('tags')
        return (obj.get('id') == object_id and (not source_url or obj.get('source_url') == source_url)
                and type(tags) is list and all(type(tag) is str for tag in tags)
                and len(set(tags)) == len(tags)
                and any(tag in (node, 'https://www.geni.com/api/' + node) for tag in tags)
                and object_id in source_preflight.visible_rows(
                    source_preflight.collect_document_listing(read, f'/api/{node}/documents')))
    except source_preflight.SourceBlocked:
        return False


def cmd_run(args):
    if args.confirm != "YES":
        print("refused: pass --confirm YES after reviewing the plan", file=sys.stderr)
        return 2
    strict = strict_mode(args)
    token = get_token(args)
    if not token:
        print("refused: no token (GENI_ACCESS_TOKEN or --token-file)", file=sys.stderr)
        return 2
    try:
        preflight_state_writable(args.state)
    except ApiError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    lock_path = os.path.join(os.path.dirname(os.path.abspath(args.state)),
                             ".geni-upload.lock")
    # The flock must be held until the process exits; a with-block would
    # release it after acquisition.
    lock_fd = open(lock_path, "w")  # noqa: SIM115
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock_fd.close()
        print(f"refused: another run holds {lock_path} (concurrent runs are "
              "not safe)", file=sys.stderr)
        return 6
    log_path = args.log or os.path.join(
        os.path.dirname(os.path.abspath(args.state)), "geni-upload-run.log")
    log = RunLog(log_path)
    log.log(f"run start: manifest={args.manifest} state={args.state} "
            f"log={log_path} smoke={bool(args.smoke)}")
    status = None
    try:
        m = load_manifest(args.manifest)
        state = load_state(args.state)
        override_supplied = bool(getattr(args, "resolve_intent_override", ""))
        status = load_status(args.manifest, strict=override_supplied or strict)
        if strict and (override_supplied or args.no_repo_sync or args.smoke):
            log.log("protected source RUN requires durable Git sync and no override or smoke mode")
            return 1
        _VERIFIED.clear()
        ensure_rate_budget(m, status)
        if strict:
            try:
                guarded = strict_source_admission(args, m, status, state, token)
                if guarded is None:
                    raise ApiError("protected source preflight did not run")
                m, receipt, strict_nodes, resume = guarded
                log.log("protected source preflight passed; receipt sha256 "
                        + receipt["binding_sha256"])
            except ApiError as error:
                log.log(f"error: {error}")
                return 1
        intent_override = (_prepare_intent_override(args, m, status, state)
                           if override_supplied else None)
        if intent_override:
            account = execute("GET", "user", f"{API_BASE}/user", token)
            if (not isinstance(account, dict) or profile_node_number(account.get("id"))
                    != intent_override["approval"]["expected_account"]):
                raise ApiError("resolve-intent-override refused: account did not match")
        sync_failed = []
        if not args.no_repo_sync and not strict:
            missing = [k for k in state["uploaded"] if k not in status["items"]]
            if missing:
                log.log(f"repo sync: {len(missing)} item(s) verified in an earlier "
                        "run are not in the repo status (earlier push failed?); "
                        "retrying the sync now")
                for k in missing:
                    rec = {"status": "uploaded",
                           "verified_at": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                        time.gmtime()),
                           "verified_by": "get-readback"}
                    obj = state.get("objects", {}).get(k)
                    if obj and obj.get("id"):
                        rec["object_id"] = obj["id"]
                    status["items"][k] = rec
                save_status(args.manifest, status)
                if repo_sync(args.manifest, log) is False:
                    sync_failed.extend(missing)
        if strict:
            try:
                for guid, item, key in resume:
                    strict_advance_verified(item, guid, key, strict_nodes, state, args, status, log)
            except ApiError as error:
                log.log(f"error: {error}")
                return 1
        for t in m["targets"]:
            if strict and not t.get("documents"):
                continue
            try:
                if strict:
                    pid = str(t['profile_id'])
                    for item in t['documents']:
                        durable_upload(item, 'documents', 'document', 'document_add', 'document_tag',
                                       pid, strict_nodes[pid], token,
                                       f"{pid}:documents:{item['title']}", state, args.state,
                                       status, args.manifest, log, True, {}, strict_nodes=strict_nodes)
                    continue
                if process_target(t, token, state, args.state, status,
                                  args.manifest, log, smoke=args.smoke,
                                  sync_repo=not args.no_repo_sync,
                                  sync_failed=sync_failed, intent_override=intent_override,
                                  targets_by_pid={str(x["profile_id"]): x
                                                  for x in m["targets"]}):
                    log.log("run end: smoke stop, exit 0")
                    return 0
            except UncertainWrite as e:
                log.log(f"error: {e}")
                log.log("run end: UNCERTAIN write stop, exit 3 (see message above; "
                        "no mutation was retried)")
                return 3
            except VerificationError as e:
                log.log(f"error: {e}")
                log.log("run end: verification failure, exit 4 (acknowledged POST "
                        "not confirmed by GET readback)")
                return 4
            except ApiError as e:
                log.log(f"error: {e}")
                log.log("run end: failure, exit 1")
                return 1
        done = len(state["uploaded"])
        if sync_failed:
            log.log(f"run complete: {done} item(s) VERIFIED on Geni, but "
                    f"{len(sync_failed)} repo-status push(es) FAILED, exit 5. "
                    "Duplicates are still guarded by the Geni listing; the next "
                    "run on this machine retries the sync automatically.")
            return 5
        log.log(f"run complete: {done} item(s) recorded as done, exit 0")
        return 0
    finally:
        if isinstance(status, dict):
            rate_record(args.manifest, status)
        log.close()
        lock_fd.close()


def cmd_auth_url(args):
    # Verified against Geni's documented Desktop App flow (implicit grant):
    # geni.com/platform/developer/help/oauth_desktop - response_type=token,
    # display=desktop, no redirect_uri needed; the token is shown on a page
    # the user copies manually.
    q = {"client_id": args.client_id, "response_type": "token",
         "display": "desktop"}
    if args.redirect_uri:
        q["redirect_uri"] = args.redirect_uri
    url = "https://www.geni.com/platform/oauth/authorize?" + urllib.parse.urlencode(q)
    print("Open in your browser and authorize:")
    print(url)
    print("Copy the access_token from the resulting page and save it as your "
          "Geni token file (mode 600), or set GENI_ACCESS_TOKEN.")
    return 0


def cmd_guidmap(args):
    """geni-uploader#11: bounded guid/id resolution diagnostic (read-only).

    Contrast (run 8) showed the singular profile GET serves an API-native id
    but both singular and bulk forms miss the manifest targets' website-URL
    numbers. Hypothesis under test: the URL numbers are guids, not node ids.

    Bounded scan: managed-profiles?fields=id,guid (per_page=50), count-
    first (page 1's total_count sizes the scan) with a hard cap of 10
    pages / 500 profiles. Each target's URL number is compared IN MEMORY
    against
    served id AND guid values; values are never logged. Every matched target
    is confirmed with a follow-up singular GET of the resolved id (shape
    only). ALL matches across the full budget are collected - first match
    never wins; >1 DISTINCT resolved id is reported AMBIGUOUS and the
    follow-up GET is skipped. Unmatched within budget is reported as
    UNKNOWN - a page-1/2 miss does NOT eliminate the hypothesis
    (pagination / management filter).
    """
    m = load_manifest(args.manifest)
    token = get_token(args)
    if not token:
        raise ApiError("guidmap: no token available "
                       "(use --token-file or GENI_ACCESS_TOKEN)")
    pids = [str(t["profile_id"]) for t in m["targets"]]
    # pid -> {"fields": set(), "ids": set()} - values held in memory only.
    # ALL matches are collected across the FULL page budget: first match
    # never wins; >1 DISTINCT resolved id means AMBIGUOUS and no follow-up.
    matches = {}
    max_pages = 10  # hard cap: 500 managed profiles scanned, never more
    print(f"guidmap: read-only guid/id resolution over {len(pids)} manifest "
          f"target(s), bounded to at most {max_pages} managed-profiles "
          "page(s) (shapes only, values redacted)")
    pages_to_scan = max_pages
    scanned = 0
    for page in range(1, max_pages + 1):
        if page > pages_to_scan:
            break
        res = execute("GET", "user_managed_profiles",
                      f"{API_BASE}/user/managed-profiles"
                      f"?fields=id,guid&per_page=50&page={page}", token)
        if page == 1 and isinstance(res, dict) and "total_count" in res:
            import math
            total = res["total_count"]
            # A single integer (size of the managed set) is logged to size
            # the bounded scan; it is not a profile value.
            print(f"managed-profiles total_count: {total}")
            if isinstance(total, int) and total >= 0:
                pages_to_scan = min(math.ceil(total / 50) or 1, max_pages)
        if not isinstance(res, dict):
            print(f"page {page}: "
                  f"{json.dumps(_profile_payload_shape(res), sort_keys=True)};"
                  " stopping scan")
            break
        scanned = page
        items = res.get("results")
        if isinstance(items, list):
            page_items = items
        elif res.get("id"):
            page_items = [res]  # bare single-object form
        else:
            page_items = []
        page_matches = 0
        for item in page_items:
            if not isinstance(item, dict):
                continue
            iid = str(item.get("id") or "")
            iguid = str(item.get("guid") or "")
            for pid in pids:
                if iguid and pid == iguid:
                    entry = matches.setdefault(pid, {"fields": set(),
                                                     "ids": set()})
                    entry["fields"].add("guid")
                    entry["ids"].add(iid)
                    page_matches += 1
                elif iid and pid == iid:
                    entry = matches.setdefault(pid, {"fields": set(),
                                                     "ids": set()})
                    entry["fields"].add("id")
                    entry["ids"].add(iid)
                    page_matches += 1
        has_next = bool(res.get("next_page"))
        print(f"page {page}: results_len {len(page_items)}, "
              f"matches {page_matches}, next_page {has_next}")
        if not page_items or not has_next:
            break
    for i, pid in enumerate(pids, 1):
        entry = matches.get(pid)
        if not entry:
            print(f"target #{i}: UNRESOLVED after scanning {scanned} page(s) "
                  f"({scanned * 50} managed profiles) - unknown, "
                  "not eliminated")
            continue
        distinct = {rid for rid in entry["ids"] if rid}
        if len(distinct) != 1:
            print(f"target #{i}: AMBIGUOUS - {len(distinct)} distinct "
                  "resolved id(s) across the scan; follow-up GET skipped")
            continue
        rid = next(iter(distinct))
        fields = "/".join(sorted(entry["fields"]))
        good = execute("GET", "profile", f"{API_BASE}/profile-{rid}", token)
        print(f"target #{i}: matched via {fields}; "
              "singular GET of resolved id: "
              + json.dumps(_profile_payload_shape(good), sort_keys=True))
    print("No writes performed.")
    return 0


def cmd_pguid(args):
    """geni-uploader#43: profile-g URL-number contrast (read-only, 3 reads).

    Run 8 showed the singular `profile-<N>` GET and bulk `?ids=` forms miss
    the manifest targets' website-URL numbers; runs 9/10 showed the numbers
    match neither id nor guid among the first 500 of 1054 managed profiles.
    Third-party evidence (dmalch/go-geni issue #71, live-probed there, NOT
    verified here) claims the API resolves a guid ONLY as
    `api/profile-g<guid>`. This diagnostic probes exactly that form: one
    paced singular GET per manifest target, `api/profile-g<URL number>`.

    Per target only booleans are logged - never values: api_id_nonempty,
    guid_nonempty, guid_equals_input, id_equals_input, name_match (strict
    manifest name guard). RESOLVED-MAPPED requires nonempty id AND strict
    name match AND guid_equals_input: serve+name alone does NOT prove the
    guid space, and an empty/error response does NOT kill the guid
    hypothesis universally (visibility rules remain possible). No writes;
    strict stop on 429 via execute's standing contract.
    """
    m = load_manifest(args.manifest)
    token = get_token(args)
    if not token:
        raise ApiError("pguid: no token available "
                       "(use --token-file or GENI_ACCESS_TOKEN)")
    targets = m["targets"]
    print(f"pguid: read-only profile-g contrast over {len(targets)} manifest "
          "target(s) (booleans only, values redacted)")
    for i, t in enumerate(targets, 1):
        pid = str(t["profile_id"])
        try:
            res = execute("GET", "profile", f"{API_BASE}/profile-g{pid}",
                          token)
        except ThrottledError:
            raise  # strict 429 stop: never continue to the next target
        except ApiError:
            print(f"target #{i}: HTTP error from profile-g GET - unknown, "
                  "not eliminated (guid hypothesis not excluded)")
            continue
        obj = res if isinstance(res, dict) else {}
        if isinstance(obj.get("results"), list):
            obj = obj["results"][0] if obj["results"] else {}
        if not isinstance(obj, dict) or not obj:
            print(f"target #{i}: empty response - unknown, not eliminated "
                  "(guid hypothesis not excluded)")
            continue
        iid = str(obj.get("id") or "")
        iguid = str(obj.get("guid") or "")
        nm = name_matches(profile_name_surface(obj), t["expect_name"])
        api_id_nonempty = bool(iid)
        guid_nonempty = bool(iguid)
        guid_eq = guid_nonempty and iguid == pid
        id_eq = api_id_nonempty and iid == pid
        resolved = api_id_nonempty and nm and guid_eq
        verdict = ("RESOLVED-MAPPED (nonempty id + strict name guard + "
                   "guid_equals_input)" if resolved
                   else "served-partial or mismatch - unknown preserved")
        print(f"target #{i}: {verdict}; api_id_nonempty={api_id_nonempty} "
              f"guid_nonempty={guid_nonempty} guid_equals_input={guid_eq} "
              f"id_equals_input={id_eq} name_match={nm}")
    print("No writes performed.")
    return 0

def listing_shape(response):
    """Bounded value-free structural summary; unknown key names may be PII."""
    known = {"results", "next", "next_page", "prev_page", "page", "total_count",
             "id", "guid", "title", "source_url", "url", "tags", "error"}
    def shape(value):
        out = {"type": type(value).__name__}
        if isinstance(value, (list, dict)):
            out["count"] = len(value)
        if isinstance(value, dict):
            out["keys"] = sorted(k for k in value if k in known)
            out["unknown_keys"] = sum(k not in known for k in value)
            out["field_types"] = {k: type(value[k]).__name__ for k in out["keys"]}
        return out
    out = {"response": shape(response)}
    rows = response.get("results") if isinstance(response, dict) else response
    out["results"] = shape(rows)
    if isinstance(rows, list):
        out["entry_types"] = {name: sum(type(x).__name__ == name for x in rows)
                              for name in sorted({type(x).__name__ for x in rows})}
        out["entries_sample"] = [shape(x) for x in rows[:3]]
    candidates = rows if isinstance(rows, list) else [response] if isinstance(response, dict) else []
    out["tags_samples"] = []
    for candidate in candidates[:3]:
        if isinstance(candidate, dict) and "tags" in candidate:
            tags = candidate["tags"]
            item = {"container": shape(tags)}
            if isinstance(tags, list):
                item["entry_types"] = {name: sum(type(x).__name__ == name for x in tags)
                                       for name in sorted({type(x).__name__ for x in tags})}
                item["entries_sample"] = [shape(x) for x in tags[:3]]
            out["tags_samples"].append(item)
    return out


def cmd_listing_shape(args):
    token = get_token(args)
    if not token:
        raise ApiError("listing-shape requires a token")
    manifest = load_manifest(args.manifest)
    for index, target in enumerate(manifest["targets"]):
        kinds = [kind for kind in ("documents", "photos") if target.get(kind)]
        if not kinds:
            continue
        try:
            node, _ = verify_profile(token, str(target["profile_id"]), target["expect_name"])
            for kind in kinds:
                endpoint = "profile_documents" if kind == "documents" else "profile_photos"
                response = execute("GET", endpoint, f"{API_BASE}/profile-{node}/{kind}", token)
                print(json.dumps({"target_index": index, "kind": kind,
                                  "shape": listing_shape(response)}, sort_keys=True))
        except ThrottledError:
            raise
        except ApiError:
            print(json.dumps({"target_index": index, "error": "identity-or-listing-failed"}))
            return 1
    print("listing-shape complete: first pages only; no writes, no pagination")
    return 0


def main():
    # All user-facing text comes from cli_spec, the single source of truth that
    # also feeds the man pages (issue #515). Only parser mechanics live here.
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--token-file", help=cli_spec.TOKEN_FILE.help)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("auth-url", help=cli_spec.UPLOAD_COMMANDS["auth-url"].summary,
                       description=cli_spec.UPLOAD_COMMANDS["auth-url"].summary)
    p.add_argument("--client-id", required=True,
                   help=cli_spec.upload_opt("auth-url", "--client-id").help)
    p.add_argument("--redirect-uri", default=None,
                   help=cli_spec.upload_opt("auth-url", "--redirect-uri").help)
    p.set_defaults(fn=cmd_auth_url)
    p = sub.add_parser("whoami", help=cli_spec.UPLOAD_COMMANDS["whoami"].summary,
                       description=cli_spec.UPLOAD_COMMANDS["whoami"].summary)
    p.set_defaults(fn=cmd_whoami)
    for name, fn in (("plan", cmd_plan), ("run", cmd_run),
                     ("contrast", cmd_contrast), ("guidmap", cmd_guidmap),
                     ("pguid", cmd_pguid), ("listing-shape", cmd_listing_shape)):
        p = sub.add_parser(name, help=cli_spec.UPLOAD_COMMANDS[name].summary,
                           description=cli_spec.UPLOAD_COMMANDS[name].summary)
        p.add_argument("--manifest", required=True,
                       help=cli_spec.upload_opt(name, "--manifest").help)
        p.set_defaults(fn=fn)
    sub.choices["run"].add_argument(
        "--confirm", default="", help=cli_spec.upload_opt("run", "--confirm").help)
    for name in ("plan", "run"):
        sub.choices[name].add_argument('--protected-source', action='store_true',
                                      help=argparse.SUPPRESS)
        sub.choices[name].add_argument(
            "--log", default=None, help=cli_spec.upload_opt(name, "--log").help)
    for name in ("plan", "run"):
        sub.choices[name].add_argument(
            "--state", default=STATE_DEFAULT,
            help=cli_spec.upload_opt(name, "--state").help)
    sub.choices["run"].add_argument("--smoke", action="store_true",
                                    help=cli_spec.upload_opt("run", "--smoke").help)
    sub.choices["run"].add_argument(
        "--no-repo-sync", action="store_true",
        help=cli_spec.upload_opt("run", "--no-repo-sync").help)
    sub.choices["run"].add_argument(
        "--resolve-intent-override", default="", metavar="SHA256",
        help=cli_spec.upload_opt("run", "--resolve-intent-override").help)
    args = ap.parse_args()
    try:
        return args.fn(args)
    except ThrottledError:
        # Value-free stop line: the exception text embeds the request URL,
        # which can carry a private id. Shapes only, everywhere.
        print("error: throttled (HTTP 429) - stopped without automatic "
              "retry; re-run only as a fresh, deliberate attempt",
              file=sys.stderr)
        return 1
    except RateBudgetExhausted as e:
        # Refused before any request: the shared window cannot cover this run.
        print(f"error: {e}", file=sys.stderr)
        return 7
    except ApiError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

"""Custody preflight: custody-only credentials fail closed on upload paths, legacy strict bundles unchanged."""
import json

import pytest

from geni_uploader.runners import custody_preflight as cp

OWNER = "profile-99000"
TOKEN = "ZZTOKEN-12345678"


def bundle(**kw):
    base = {"schema": 1, "client_id": "ZZCLIENT", "client_secret": "ZZAPPSECRET",
            "redirect_uri": "https://oauth-bootstrap.example/callback", "refresh_token": "ZZREFRESH"}
    base.update(kw)
    return json.dumps(base)


def attestation(**kw):
    base = {"owner_node": OWNER, "merge_status": "unknown",
            "observed_at": "2026-11-24T09:00:00Z", "policy_version": "pinned-primary-custody-v1",
            "credential_storage_only": True, "upload_ready": False}
    base.update(kw)
    return base


def ready_attestation(**kw):
    base = attestation(credential_storage_only=False, upload_ready=True,
                       policy_version="pinned-primary-upload-ready-v1")
    base.update(kw)
    return base


def fail_lookup(_token):
    raise AssertionError("owner lookup must not run on this path")


def assert_silent(line):
    for secret in ("ZZREFRESH", "ZZCLIENT", "ZZAPPSECRET", "ZZTOKEN", OWNER):
        assert secret not in line


# -- legacy paths: unchanged, never probed ------------------------------------

def test_no_bundle_secret_allows_legacy_token_only_path():
    assert cp.verdict(None, access_token=TOKEN, owner_lookup=fail_lookup)[0] == 0
    assert cp.verdict("", access_token=None, owner_lookup=fail_lookup)[0] == 0
    assert cp.verdict("   ", owner_lookup=fail_lookup)[0] == 0


def test_legacy_strict_bundle_without_attestation_allowed_and_never_probed():
    code, line = cp.verdict(bundle(), access_token=None, owner_lookup=fail_lookup)
    assert code == 0 and "legacy strict" in line
    assert_silent(line)


# -- malformed / partial / non-final bundles ----------------------------------

def test_malformed_or_partial_bundle_refused():
    partials = [
        "not-json", "[1]", "null", "42",
        json.dumps({"schema": 2, "client_id": "ZZCLIENT", "client_secret": "ZZAPPSECRET",
                    "redirect_uri": "https://oauth-bootstrap.example/callback", "refresh_token": "ZZREFRESH"}),
        json.dumps({"schema": 1.0, "client_id": "ZZCLIENT", "client_secret": "ZZAPPSECRET",
                    "redirect_uri": "https://oauth-bootstrap.example/callback", "refresh_token": "ZZREFRESH"}),
        json.dumps({"schema": True, "client_id": "ZZCLIENT", "client_secret": "ZZAPPSECRET",
                    "redirect_uri": "https://oauth-bootstrap.example/callback", "refresh_token": "ZZREFRESH"}),
    ]
    for field in ("schema", "client_id", "client_secret", "redirect_uri", "refresh_token"):
        base = json.loads(bundle())
        del base[field]
        partials.append(json.dumps(base))
    for raw in partials:
        code, line = cp.verdict(raw, access_token=TOKEN, owner_lookup=fail_lookup)
        assert code == 3, raw
        assert_silent(line)


def test_empty_or_wrong_type_required_fields_refused():
    for field, value in (("refresh_token", ""), ("client_id", ""), ("client_secret", ""),
                         ("redirect_uri", ""), ("refresh_token", None), ("client_secret", 42),
                         ("redirect_uri", ["https://oauth-bootstrap.example/callback"])):
        code, line = cp.verdict(bundle(**{field: value}), access_token=TOKEN, owner_lookup=fail_lookup)
        assert code == 3, (field, value)
        assert_silent(line)


def test_pending_transaction_fields_refused_as_not_final():
    for extra in ({"pending_access_token": TOKEN},
                  {"pending_expires_at": 1899999999},
                  {"pending_access_token": TOKEN, "pending_expires_at": 1899999999}):
        code, line = cp.verdict(bundle(**extra), access_token=TOKEN, owner_lookup=fail_lookup)
        assert code == 3 and "not final" in line
        assert_silent(line)


def test_unknown_extra_field_refused():
    code, line = cp.verdict(bundle(unexpected="x"), access_token=TOKEN, owner_lookup=fail_lookup)
    assert code == 3
    assert_silent(line)


# -- attestation schema --------------------------------------------------------

def test_present_null_attestation_is_malformed_not_legacy():
    code, line = cp.verdict(bundle(owner_attestation=None), access_token=TOKEN, owner_lookup=fail_lookup)
    assert code == 3 and "legacy" not in line
    assert_silent(line)


def test_attestation_shape_must_be_exact_reviewed_form():
    extra = attestation(extra_key=True)
    missing = attestation(); del missing["observed_at"]
    non_dict = "profile-99000"
    for att in (extra, missing, non_dict, [], 0):
        code, line = cp.verdict(bundle(owner_attestation=att), access_token=TOKEN, owner_lookup=fail_lookup)
        assert code == 3, str(att)
        assert_silent(line)


def test_owner_node_must_be_canonical_profile_id():
    for bad in (None, 99000, "", "99000", "profile-", "profile-abc", "union-99000",
                "profile-99000 ", " profile-99000", "PROFILE-99000"):
        code, line = cp.verdict(bundle(owner_attestation=attestation(owner_node=bad)),
                                access_token=TOKEN, owner_lookup=fail_lookup)
        assert code == 3, repr(bad)
        assert_silent(line)


def test_merge_status_must_be_known_value():
    for bad in (None, "clear", "merged", "FALSE", ""):
        code, line = cp.verdict(bundle(owner_attestation=attestation(merge_status=bad)),
                                access_token=TOKEN, owner_lookup=fail_lookup)
        assert code == 3, repr(bad)
        assert_silent(line)


def test_observed_at_must_be_tz_aware_past_timestamp():
    for bad in (None, "not-a-time", "2026-11-24 09:00:00", "2026-11-24T09:00:00",
                "2999-01-01T00:00:00Z", 1700000000):
        code, line = cp.verdict(bundle(owner_attestation=attestation(observed_at=bad)),
                                access_token=TOKEN, owner_lookup=fail_lookup)
        assert code == 3, repr(bad)
        assert_silent(line)
    ok, _ = cp.verdict(bundle(owner_attestation=attestation(observed_at="2026-11-24T11:00:00+02:00")),
                       access_token=TOKEN, owner_lookup=fail_lookup)
    assert ok == 2  # valid timestamp, still custody-only


def test_policy_version_must_be_pinned_known_value():
    for bad in (None, "pinned-primary-custody-v2", "legacy", "", 1):
        code, line = cp.verdict(bundle(owner_attestation=attestation(policy_version=bad)),
                                access_token=TOKEN, owner_lookup=fail_lookup)
        assert code == 3, repr(bad)
        assert_silent(line)
    for good in ("pinned-primary-custody-v1", "pinned-secondary-custody-v1"):
        code, _ = cp.verdict(bundle(owner_attestation=attestation(policy_version=good)),
                             access_token=TOKEN, owner_lookup=fail_lookup)
        assert code == 2  # known policy, still custody-only


def test_upload_ready_policy_pin_accepted_only_with_consistent_flags_and_binding():
    code, line = cp.verdict(
        bundle(owner_attestation=ready_attestation(policy_version="pinned-primary-upload-ready-v1")),
        access_token=TOKEN, owner_lookup=lambda _t: OWNER)
    assert code == 0 and "owner bound" in line
    assert_silent(line)


def test_policy_pin_must_agree_with_custody_flags():
    # readiness pin with custody flags is a mismatch, not a custody refusal
    code, line = cp.verdict(
        bundle(owner_attestation=attestation(policy_version="pinned-primary-upload-ready-v1")),
        access_token=TOKEN, owner_lookup=fail_lookup)
    assert code == 3 and "does not match" in line
    assert_silent(line)


def test_custody_policy_pin_never_permits_upload_readiness():
    # the reviewed hole: consistent flipped flags under a custody pin must not upload
    for pin in ("pinned-primary-custody-v1", "pinned-secondary-custody-v1"):
        code, line = cp.verdict(
            bundle(owner_attestation=ready_attestation(policy_version=pin)),
            access_token=TOKEN, owner_lookup=lambda _t: OWNER)
        assert code == 3 and "does not permit upload readiness" in line, pin
        assert_silent(line)


def test_ready_policy_pin_contradictory_flags_refused():
    code, line = cp.verdict(
        bundle(owner_attestation=attestation(policy_version="pinned-primary-upload-ready-v1",
                                             upload_ready=True)),
        access_token=TOKEN, owner_lookup=fail_lookup)
    assert code == 3 and "contradictory" in line
    assert_silent(line)


def test_custody_flags_must_be_real_booleans():
    for field, value in (("credential_storage_only", "true"), ("credential_storage_only", 1),
                         ("upload_ready", "false"), ("upload_ready", 0), ("upload_ready", None)):
        code, line = cp.verdict(bundle(owner_attestation=attestation(**{field: value})),
                                access_token=TOKEN, owner_lookup=fail_lookup)
        assert code == 3, (field, value)
        assert_silent(line)


# -- contradiction and custody-only refusal ------------------------------------

def test_contradictory_storage_only_and_upload_ready_refused():
    for status in ("unknown", "explicit_false"):
        code, line = cp.verdict(bundle(owner_attestation=attestation(
            merge_status=status, credential_storage_only=True, upload_ready=True)),
            access_token=TOKEN, owner_lookup=fail_lookup)
        assert code == 3 and "contradictory" in line
        assert_silent(line)


def test_custody_unknown_and_explicit_false_refused_closed_without_token_use():
    for status in ("unknown", "explicit_false"):
        code, line = cp.verdict(bundle(owner_attestation=attestation(merge_status=status)),
                                access_token=TOKEN, owner_lookup=fail_lookup)
        assert code == 2 and "custody-only" in line and status in line
        assert_silent(line)


# -- upload-ready path: live owner binding --------------------------------------

def test_upload_ready_requires_present_well_shaped_access_token():
    for bad in (None, "", "short", "has space in it", 42):
        code, line = cp.verdict(bundle(owner_attestation=ready_attestation()),
                                access_token=bad, owner_lookup=fail_lookup)
        assert code == 3, repr(bad)
        assert_silent(line)


def test_upload_ready_owner_binding_compares_token_self_to_attested_owner():
    calls = []

    def lookup(token):
        calls.append(token)
        return OWNER

    code, line = cp.verdict(bundle(owner_attestation=ready_attestation()),
                            access_token=TOKEN, owner_lookup=lookup)
    assert code == 0 and "owner bound" in line
    assert calls == [TOKEN]
    assert_silent(line)


def test_upload_ready_refused_when_token_owner_differs():
    code, line = cp.verdict(bundle(owner_attestation=ready_attestation()),
                            access_token=TOKEN, owner_lookup=lambda _t: "profile-1188")
    assert code == 3 and "does not match" in line
    assert_silent(line)


def test_upload_ready_refused_when_owner_lookup_fails():
    def boom(_token):
        raise ValueError("ZZREFRESH transport detail")

    code, line = cp.verdict(bundle(owner_attestation=ready_attestation()),
                            access_token=TOKEN, owner_lookup=boom)
    assert code == 3
    assert_silent(line)


# -- live_owner shape checks (transport faked) ----------------------------------

class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self._body = body

    def read(self, _limit):
        return self._body


class FakeConnection:
    response = FakeResponse(200, b'{"id": "profile-99000"}')
    requests = []  # noqa: RUF012 - class-level request log shared by the fake

    def __init__(self, host, timeout=None):
        assert host == "www.geni.com"
        assert timeout == 10

    def request(self, method, path, headers=None):
        self.requests.append((method, path, headers))

    def getresponse(self):
        return self.response

    def close(self):
        pass


def test_live_owner_happy_path(monkeypatch):
    FakeConnection.response = FakeResponse(200, b'{"id": "profile-99000"}')
    FakeConnection.requests = []
    monkeypatch.setattr(cp.http.client, "HTTPSConnection", FakeConnection)
    assert cp.live_owner(TOKEN) == OWNER
    method, path, headers = FakeConnection.requests[0]
    assert method == "GET" and path == "/api/profile?fields=id"
    assert headers["Authorization"] == "Bearer " + TOKEN


@pytest.mark.parametrize("status,body", [
    (401, b'{"id": "profile-99000"}'),
    (200, b'{"error": "nope"}'),
    (200, b'{"results": []}'),
    (200, b'{"id": "not-a-profile"}'),
    (200, b'{"id": 99000}'),
    (200, b'[1,2]'),
    (200, b'not-json'),
    (200, b'{"id": "profile-99000"' + b' ' * 20000),
])
def test_live_owner_refuses_bad_responses(monkeypatch, status, body):
    FakeConnection.response = FakeResponse(status, body)
    FakeConnection.requests = []
    monkeypatch.setattr(cp.http.client, "HTTPSConnection", FakeConnection)
    with pytest.raises(ValueError):
        cp.live_owner(TOKEN)


def test_live_owner_wraps_transport_errors(monkeypatch):
    class Down(FakeConnection):
        def request(self, *a, **k):
            raise OSError("ZZREFRESH network detail")

    monkeypatch.setattr(cp.http.client, "HTTPSConnection", Down)
    with pytest.raises(ValueError) as excinfo:
        cp.live_owner(TOKEN)
    assert "ZZREFRESH" not in str(excinfo.value)


# -- entry point -----------------------------------------------------------------

def test_main_reads_env_and_propagates_exit_code(monkeypatch, capsys):
    monkeypatch.setenv("GENI_OAUTH_REFRESH_BUNDLE", bundle(owner_attestation=attestation()))
    monkeypatch.setenv("GENI_ACCESS_TOKEN", TOKEN)
    assert cp.main() == 2
    out = capsys.readouterr().out
    assert "custody-only" in out
    for secret in ("ZZREFRESH", "ZZCLIENT", "ZZAPPSECRET", "ZZTOKEN"):
        assert secret not in out
    monkeypatch.setenv("GENI_OAUTH_REFRESH_BUNDLE", bundle())
    monkeypatch.delenv("GENI_ACCESS_TOKEN")
    assert cp.main() == 0

"""Custody preflight: custody-only credentials fail closed on upload paths, legacy strict bundles unchanged."""
import json

from geni_uploader.runners import custody_preflight as cp


def bundle(**kw):
    base = {"schema": 1, "client_id": "ZZCLIENT", "refresh_token": "ZZREFRESH"}
    base.update(kw)
    return json.dumps(base)


def attestation(**kw):
    base = {"owner_node": "profile-99000", "merge_status": "unknown",
            "observed_at": "2026-11-24T09:00:00Z", "policy_version": "pinned-primary-custody-v1",
            "credential_storage_only": True, "upload_ready": False}
    base.update(kw)
    return base


def test_no_bundle_secret_allows_legacy_token_only_path():
    assert cp.verdict(None)[0] == 0
    assert cp.verdict("")[0] == 0
    assert cp.verdict("   ")[0] == 0


def test_legacy_strict_bundle_without_attestation_allowed():
    code, line = cp.verdict(bundle())
    assert code == 0 and "legacy strict" in line


def test_custody_unknown_and_explicit_false_refused_closed():
    for status in ("unknown", "explicit_false"):
        code, line = cp.verdict(bundle(owner_attestation=attestation(merge_status=status)))
        assert code == 2 and "custody-only" in line and status in line
        assert "ZZREFRESH" not in line and "ZZCLIENT" not in line


def test_malformed_or_partial_bundle_refused():
    for raw in ("not-json", "[1]", json.dumps({"schema": 2, "client_id": "ZZCLIENT", "refresh_token": "ZZREFRESH"}),
                json.dumps({"schema": 1, "refresh_token": "ZZREFRESH"}),
                json.dumps({"schema": 1, "client_id": "ZZCLIENT"}),
                json.dumps({"schema": 1, "client_id": "ZZCLIENT", "refresh_token": ""})):
        code, line = cp.verdict(raw)
        assert code == 3 and "ZZREFRESH" not in line and "ZZCLIENT" not in line, raw


def test_attestation_shape_must_be_exact_reviewed_form():
    extra = attestation(extra_key=True)
    missing = attestation(); del missing["observed_at"]
    bad_status = attestation(merge_status="clear")
    non_dict = "profile-99000"
    for att in (extra, missing, bad_status, non_dict):
        code, line = cp.verdict(bundle(owner_attestation=att))
        assert code == 3 and "ZZREFRESH" not in line, str(att)


def test_future_upload_ready_true_attestation_allowed():
    code, line = cp.verdict(bundle(owner_attestation=attestation(upload_ready=True)))
    assert code == 0 and "upload-ready" in line


def test_main_reads_env_and_propagates_exit_code(monkeypatch, capsys):
    monkeypatch.setenv("GENI_OAUTH_REFRESH_BUNDLE", bundle(owner_attestation=attestation()))
    assert cp.main() == 2
    out = capsys.readouterr().out
    assert "custody-only" in out and "ZZREFRESH" not in out and "ZZCLIENT" not in out
    monkeypatch.setenv("GENI_OAUTH_REFRESH_BUNDLE", bundle())
    assert cp.main() == 0

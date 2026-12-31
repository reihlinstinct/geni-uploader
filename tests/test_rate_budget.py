"""Synthetic offline cases for Geni rate budgeting (issue: run 429s).

No live Geni call is made: the transport is replaced or the helpers are
exercised directly. The point of the change is that a plan run and the upload
after it share one rate window, so the budget a plan spends has to be carried
in the repo-backed status file instead of being forgotten with the container.
"""
import time
import urllib.error
from unittest.mock import Mock, patch

import pytest

import geni_uploader.client.upload as g

MANIFEST = {"targets": [{"profile_id": "990001", "expect_name": "ZZ Person",
                         "documents": [{"title": "ZZ doc",
                                        "source_url": "https://example.invalid/a"}]}]}
EMPTY_MANIFEST = {"targets": [{"profile_id": "990002", "expect_name": "ZZ",
                               "documents": [], "photos": []}]}


def _reset():
    g._RATE.update({"min_interval": 10.0, "last": 0.0, "retry_after": 0.0,
                    "limit": None, "window": None, "remaining": None,
                    "reset_at": None})
    g._VERIFIED.clear()


@pytest.fixture(autouse=True)
def clean_rate():
    _reset()
    yield
    _reset()


class Headers(dict):
    def get(self, key, default=None):
        return dict.get(self, key, default)


def test_estimate_counts_listing_add_tag_readback():
    # two identity GETs (profile + guid fallback), one listing, add, tag, readback
    assert g.estimate_calls(MANIFEST) == 2 + 1 + 3
    assert g.estimate_calls(EMPTY_MANIFEST) == 2


def test_estimate_counts_extra_tag_targets():
    m = {"targets": [{"profile_id": "990002", "expect_name": "ZZ",
                      "documents": [{"title": "ZZ", "source_url": "https://x.invalid",
                                     "also_tag": ["2", "3"]}]}]}
    assert g.estimate_calls(m) == 2 + 1 + 3 + 4


def test_budget_refused_before_any_request():
    status = {"items": {}, "rate": {"limit": 10, "window": 3600, "remaining": 1,
                                    "reset_at": time.time() + 600}}
    with patch.object(g, "execute") as call:
        with pytest.raises(g.RateBudgetExhausted) as exc:
            g.ensure_rate_budget(MANIFEST, status)
        call.assert_not_called()
    message = str(exc.value)
    assert "resets at" in message
    assert "needs about" in message


def test_budget_allows_a_run_that_fits():
    status = {"items": {}, "rate": {"limit": 100, "window": 3600, "remaining": 90,
                                    "reset_at": None}}
    g.ensure_rate_budget(MANIFEST, status)  # must not raise
    assert g._RATE["remaining"] == 90


def test_budget_allows_once_the_window_has_reset():
    status = {"items": {}, "rate": {"limit": 10, "window": 3600, "remaining": 0,
                                    "reset_at": time.time() - 1}}
    g.ensure_rate_budget(MANIFEST, status)
    assert g._RATE["retry_after"] <= time.time()


def test_budget_unknown_is_not_a_refusal():
    g.ensure_rate_budget(MANIFEST, {"items": {}})


def test_budget_survives_the_status_file(tmp_path):
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text("targets: []\n", encoding="utf-8")
    g._update_rate(Headers({"X-API-Rate-Limit": "10", "X-API-Rate-Window": "3600",
                            "X-API-Rate-Remaining": "0"}))
    status = {"items": {}}
    g.rate_record(str(manifest), status)
    saved = g.load_status(str(manifest))
    assert saved["rate"]["remaining"] == 0
    assert saved["rate"]["window"] == 3600
    assert saved["rate"]["observed_at"].endswith("Z")
    # A fresh container (no in-memory rate state) restores the cooldown and
    # refuses the next run instead of spending its first GET on a 429.
    _reset()
    with pytest.raises(g.RateBudgetExhausted):
        g.ensure_rate_budget(MANIFEST, saved)


def test_rate_record_is_a_no_op_without_headers(tmp_path):
    manifest = tmp_path / "manifest.yaml"
    status = {"items": {}}
    g.rate_record(str(manifest), status)
    assert "rate" not in status
    assert not (tmp_path / "upload-status.yaml").exists()


def test_pace_adds_jitter_within_bounds(monkeypatch):
    slept = []
    monkeypatch.setattr(g, "_sleep", lambda s: slept.append(s))
    monkeypatch.setattr(g, "_jitter_frac", lambda: 0.1)
    g._RATE["min_interval"] = 10.0
    g._RATE["last"] = time.time()
    g._pace()
    assert 10.9 <= slept[-1] <= 11.1


def test_pace_waits_for_the_recorded_cooldown(monkeypatch):
    slept = []
    monkeypatch.setattr(g, "_sleep", lambda s: slept.append(s))
    monkeypatch.setattr(g, "_jitter_frac", lambda: 0.0)
    g._RATE["min_interval"] = 1.0
    g._RATE["last"] = time.time()
    g._RATE["retry_after"] = time.time() + 30
    g._pace()
    assert slept[-1] >= 29


def test_throttle_uses_retry_after_header(monkeypatch):
    err = urllib.error.HTTPError("https://www.geni.com/api/profile-990001", 429,
                                 "rate limited", Headers({"Retry-After": "120"}), None)
    monkeypatch.setattr(g, "transport_open", lambda *a, **k: (_ for _ in ()).throw(err))
    monkeypatch.setattr(g, "_sleep", lambda s: None)
    monkeypatch.setattr(g, "_jitter_frac", lambda: 0.0)
    before = time.time()
    with pytest.raises(g.ThrottledError):
        g.execute("GET", "profile", "https://www.geni.com/api/profile-990001", "ZZ")
    assert g._RATE["retry_after"] >= before + 100
    assert g._RATE["retry_after"] <= before + 130


def test_throttle_never_retries(monkeypatch):
    calls = []
    err = urllib.error.HTTPError("https://www.geni.com/api/profile-990001", 429,
                                 "rate limited", Headers({}), None)

    def boom(*a, **k):
        calls.append(1)
        raise err

    monkeypatch.setattr(g, "transport_open", boom)
    monkeypatch.setattr(g, "_sleep", lambda s: None)
    with pytest.raises(g.ThrottledError):
        g.execute("GET", "profile", "https://www.geni.com/api/profile-990001", "ZZ")
    assert len(calls) == 1  # the standing stop-on-throttle rule is unchanged


def test_no_listing_for_a_kind_with_no_sources(tmp_path, monkeypatch):
    kinds = []
    monkeypatch.setattr(g, "verify_profile", lambda t, p, e: (str(p), "ZZ Person"))
    monkeypatch.setattr(g, "list_tagged",
                        lambda t, p, k: kinds.append(k) or [])
    monkeypatch.setattr(g, "save_state", lambda *a: None)
    monkeypatch.setattr(g, "save_status", lambda *a: None)
    target = {"profile_id": "990001", "expect_name": "ZZ Person", "documents": []}
    g.process_target(target, "ZZ", {"uploaded": [], "pending": {}},
                     str(tmp_path / "state.json"), {"items": {}},
                     str(tmp_path / "manifest.yaml"), Mock(), sync_repo=False)
    assert kinds == []  # no GET spent listing an empty kind


def test_documents_listing_still_runs_when_sources_exist(tmp_path, monkeypatch):
    kinds = []
    monkeypatch.setattr(g, "verify_profile", lambda t, p, e: (str(p), "ZZ Person"))
    monkeypatch.setattr(g, "list_tagged", lambda t, p, k: kinds.append(k) or [])
    monkeypatch.setattr(g, "save_state", lambda *a: None)
    monkeypatch.setattr(g, "save_status", lambda *a: None)
    monkeypatch.setattr(g, "durable_upload", lambda *a, **k: None)
    target = {"profile_id": "990001", "expect_name": "ZZ Person",
              "documents": [{"title": "ZZ doc", "source_url": "https://example.invalid/a"}]}
    g.process_target(target, "ZZ", {"uploaded": [], "pending": {}},
                     str(tmp_path / "state.json"), {"items": {}},
                     str(tmp_path / "manifest.yaml"), Mock(), sync_repo=False)
    assert kinds == ["documents"]


def test_identity_cache_is_per_credential(monkeypatch):
    seen = []

    def verify(token, pid, expect):
        seen.append((token, str(pid)))
        return (str(pid), expect)

    monkeypatch.setattr(g, "verify_profile", verify)
    g.verify_profile_cached("ZZ-one", "990001", "ZZ Person")
    g.verify_profile_cached("ZZ-two", "990001", "ZZ Person")
    assert seen == [("ZZ-one", "990001"), ("ZZ-two", "990001")]


def test_429_without_rate_headers_still_records_a_cooldown(monkeypatch, tmp_path):
    err = urllib.error.HTTPError("https://www.geni.com/api/profile-990001", 429,
                                 "rate limited", Headers({"Retry-After": "90"}), None)
    monkeypatch.setattr(g, "transport_open", lambda *a, **k: (_ for _ in ()).throw(err))
    monkeypatch.setattr(g, "_sleep", lambda s: None)
    monkeypatch.setattr(g, "_jitter_frac", lambda: 0.0)
    before = time.time()
    with pytest.raises(g.ThrottledError):
        g.execute("GET", "profile", "https://www.geni.com/api/profile-990001", "ZZ")
    snap = g.rate_snapshot()
    assert snap["remaining"] == 0
    assert snap["reset_at"] >= before + 80
    # and the next run inherits it instead of walking into the same 429
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text("targets: []\n", encoding="utf-8")
    status = {"items": {}}
    g.rate_record(str(manifest), status)
    _reset()
    with pytest.raises(g.RateBudgetExhausted):
        g.ensure_rate_budget(MANIFEST, g.load_status(str(manifest)))


def test_restore_paces_at_the_recorded_rate():
    """A restored window sets the pacing interval instead of the default one."""
    g.rate_restore({"rate": {"limit": 10, "window": 60, "remaining": 8,
                             "reset_at": None}})
    assert g._RATE["min_interval"] == pytest.approx(6.0)


def test_zero_remaining_without_a_window_records_no_cooldown():
    """A bare zero is recorded, but no cooldown is invented without a window."""
    before = g._RATE["retry_after"]
    g._update_rate(Headers({"X-API-Rate-Remaining": "0"}))
    assert g._RATE["remaining"] == 0
    assert g._RATE["retry_after"] == before


def test_remaining_is_recorded_without_the_window_header():
    """A response can carry the remaining count without the window header."""
    g._update_rate(Headers({"X-API-Rate-Remaining": "3"}))
    assert g._RATE["remaining"] == 3


def test_partly_spent_window_is_checked():
    g._update_rate(Headers({"X-API-Rate-Limit": "10", "X-API-Rate-Window": "60",
                            "X-API-Rate-Remaining": "5"}))
    snap = g.rate_snapshot()
    assert snap["remaining"] == 5
    assert snap["reset_at"] > time.time()
    # the manifest needs more than the 5 requests that are left
    with pytest.raises(g.RateBudgetExhausted):
        g.ensure_rate_budget(MANIFEST, {"items": {}, "rate": snap})


def test_a_healthy_window_still_allows_the_run():
    g._update_rate(Headers({"X-API-Rate-Limit": "100", "X-API-Rate-Window": "60",
                            "X-API-Rate-Remaining": "99"}))
    g.ensure_rate_budget(MANIFEST, {"items": {}, "rate": g.rate_snapshot()})


def test_skipped_kind_does_not_warn_about_a_missing_listing(tmp_path, monkeypatch):
    log = Mock()
    monkeypatch.setattr(g, "verify_profile", lambda t, p, e: (str(p), "ZZ Person"))
    monkeypatch.setattr(g, "list_tagged", lambda t, p, k: [])
    monkeypatch.setattr(g, "save_state", lambda *a: None)
    monkeypatch.setattr(g, "save_status", lambda *a: None)
    monkeypatch.setattr(g, "durable_upload", lambda *a, **k: None)
    target = {"profile_id": "990001", "expect_name": "ZZ Person",
              "documents": [{"title": "ZZ doc", "source_url": "https://example.invalid/a"}]}
    g.process_target(target, "ZZ", {"uploaded": [], "pending": {}},
                     str(tmp_path / "state.json"), {"items": {}},
                     str(tmp_path / "manifest.yaml"), log, sync_repo=False)
    messages = " ".join(str(c.args[0]) for c in log.log.call_args_list)
    assert "listing unavailable" not in messages


def test_missing_listing_for_a_used_kind_still_warns(tmp_path, monkeypatch):
    log = Mock()
    monkeypatch.setattr(g, "verify_profile", lambda t, p, e: (str(p), "ZZ Person"))
    monkeypatch.setattr(g, "list_tagged", lambda t, p, k: None)
    monkeypatch.setattr(g, "save_state", lambda *a: None)
    monkeypatch.setattr(g, "save_status", lambda *a: None)
    monkeypatch.setattr(g, "durable_upload", lambda *a, **k: None)
    # a kind the manifest actually uses, whose listing fetch failed: the
    # operator must be told the state file is now the only duplicate guard
    target = {"profile_id": "990001", "expect_name": "ZZ Person",
              "documents": [{"title": "ZZ doc", "source_url": "https://example.invalid/a",
                             "description_en": "ZZ synthetic source description for the "
                                               "missing listing warning test"}]}
    g.process_target(target, "ZZ", {"uploaded": [], "pending": {}},
                     str(tmp_path / "state.json"), {"items": {}},
                     str(tmp_path / "manifest.yaml"), log, sync_repo=False)
    messages = " ".join(str(c.args[0]) for c in log.log.call_args_list)
    assert "documents listing unavailable" in messages
    assert "state file is the only duplicate guard" in messages


def test_one_identity_get_per_target_per_run(monkeypatch):
    seen = []

    def verify(token, pid, expect):
        seen.append(str(pid))
        return (str(pid), expect)

    monkeypatch.setattr(g, "verify_profile", verify)
    g.verify_profile_cached("ZZ", "990001", "ZZ Person")
    g.verify_profile_cached("ZZ", "990001", "ZZ Person")
    assert seen == ["990001"]


def test_budget_refusal_stops_run_before_any_request(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "load_manifest", lambda path: MANIFEST)
    monkeypatch.setattr(g, "load_status", lambda path, strict=False: {
        "items": {}, "rate": {"limit": 10, "window": 3600, "remaining": 0,
                              "reset_at": time.time() + 600}})
    monkeypatch.setattr(g, "load_state", lambda path: {"uploaded": [], "uncertain": [],
                                                       "pending": {}})
    monkeypatch.setattr(g, "get_token", lambda args: "ZZ")
    args = Mock(manifest=str(tmp_path / "manifest.yaml"), state=str(tmp_path / "s.json"),
                log=None, confirm="YES", smoke=False, no_repo_sync=True,
                resolve_intent_override="", protected_source=False)
    with patch.object(g, "execute") as call:
        with pytest.raises(g.RateBudgetExhausted):
            g.cmd_run(args)
        call.assert_not_called()


def test_main_returns_seven_for_a_budget_refusal(monkeypatch, capsys):
    def boom(args):
        raise g.RateBudgetExhausted("rate budget exhausted: 0 request(s) left")

    monkeypatch.setattr(g, "cmd_run", boom)
    monkeypatch.setattr(g.sys, "argv", ["geni-upload", "run", "--manifest",
                                        "m.yaml", "--confirm", "YES"])
    assert g.main() == 7
    assert "rate budget exhausted" in capsys.readouterr().err

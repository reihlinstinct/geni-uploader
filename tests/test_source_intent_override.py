"""Offline checks for an explicitly approved second create, never a remote test."""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path

import pytest
import yaml

from geni_uploader.client import upload as g

NOW = 1_800_000_000
KEY = "123:documents:Synthetic record"
FAKE_URL = "https://example.test/source"
MANIFEST = {"targets": [
    {"profile_id": "123", "expect_name": "Primary Example", "documents": [{
        "title": "Synthetic record", "source_url": FAKE_URL, "also_tag": ["456"],
        "description_en": "A synthetic record for the offline regression test.",
    }]},
    {"profile_id": "456", "expect_name": "Extra Example"},
]}


@pytest.fixture
def intent(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    manifest = repo / "manifest.yaml"
    manifest.write_text(yaml.safe_dump(MANIFEST))
    item = MANIFEST["targets"][0]["documents"][0]
    binding = hashlib.sha256(json.dumps({"payload": g.upload_payload(item, "documents"),
        "primary": "123", "extras": ["456"]}, sort_keys=True).encode()).hexdigest()
    record = {"journal_version": 1, "status": "uncertain", "binding": binding,
              "primary_node": "123", "create_intent": True, "object_id": None, "tags": {},
              "also_tagged": [], "also_tag_pending": ["456"]}
    g.save_status(manifest, {"items": {KEY: record}})
    spec = {"operation": "resolve-intent-override",
            "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
            "journal_record_sha256": g._journal_record_hash(record),
            "approval_record_sha256": "1" * 64, "expected_account": "789",
            "decision": "accept_duplicate_risk_for_one_attempt",
            "observation": "not_observed_in_partial_lists",
            "approved_at": NOW - 30, "expires_at": NOW + 30}
    args = argparse.Namespace(manifest=str(manifest), state=str(tmp_path / "state.json"),
                              log=str(tmp_path / "run.log"), confirm="YES",
                              token_file=None, smoke=False, no_repo_sync=False)

    def seal(**changes):
        raw = json.dumps(spec | changes).encode()
        (repo / g.OVERRIDE_NAME).write_bytes(raw)
        args.resolve_intent_override = hashlib.sha256(raw).hexdigest()
        subprocess.run(["git", "add", "."], cwd=repo, check=True)
        subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=dev@example.test",
                        "commit", "-q", "--allow-empty", "-m", "fixture"], cwd=repo, check=True)
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
        monkeypatch.setenv("GENI_UPLOAD_EXPECT_SHA", head)

    seal()
    calls, pushes = [], []
    def synced(path, _log):
        pushes.append(g.load_status(path)["items"][KEY])
        return True

    def execute(method, kind, url, token, data=None):
        calls.append((method, kind, url))
        if kind == "user":
            return {"id": "profile-789"}
        if kind == "document_add":
            assert pushes[-1]["create_intent"] is True
            assert pushes[-1]["status"] == "uncertain"
            assert pushes[-1]["object_id"] is None
            assert pushes[-1]["intent_override"]["status"] == "consumed_before_post"
            return {"id": "document-999"}
        assert kind == "document_tag"
        return {}

    monkeypatch.setattr(g, "repo_sync", synced)
    monkeypatch.setattr(g, "execute", execute)
    monkeypatch.setattr(g, "get_token", lambda _: "synthetic")
    monkeypatch.setattr(g, "verify_profile", lambda token, pid, name: (pid, name))
    monkeypatch.setattr(g, "list_tagged", lambda *_: set())
    monkeypatch.setattr(g, "verify_linkage", lambda *_: True)
    monkeypatch.setattr(g.time, "time", lambda: NOW)
    return args, seal, calls, pushes


def read_record(args):
    return g.load_status(args.manifest)["items"][KEY]


def test_override_consumed_before_write_and_retains_audit(intent):
    args, _, calls, pushes = intent
    assert g.cmd_run(args) == 0
    assert [c[1] for c in calls] == ["user", "document_add", "document_tag", "document_tag"]
    record = read_record(args)
    assert record["status"] == "uploaded"
    assert record["create_intent"] is True
    audit = record["intent_override"]
    assert audit["previous_outcome"] == "unknown"
    assert audit["duplicate_check_required"] is True
    assert audit["acknowledged_object_id"] == "999"
    assert pushes[0]["intent_override"]["approval"]["observation"] == (
        "not_observed_in_partial_lists")


@pytest.mark.parametrize("case", ["expired", "repo-moved", "hash", "manifest-changed",
                                  "approval-binding", "no-sync", "smoke"])
def test_invalid_scope_stops_before_vendor_read(intent, monkeypatch, case):
    args, seal, calls, pushes = intent
    if case == "expired":
        seal(expires_at=NOW)
    elif case == "repo-moved":
        monkeypatch.setenv("GENI_UPLOAD_EXPECT_SHA", "f" * 40)
    elif case == "hash":
        args.resolve_intent_override = "f" * 64
    elif case == "manifest-changed":
        with open(args.manifest, "a") as f:
            f.write("\n# different bytes\n")
    elif case == "approval-binding":
        seal(journal_record_sha256="9" * 64)
    else:
        setattr(args, "no_repo_sync" if case == "no-sync" else "smoke", True)
    with pytest.raises(g.ApiError, match="invalid approval or scope"):
        g.cmd_run(args)
    assert not calls and not pushes


def test_known_match_stops_without_consumption(intent, monkeypatch):
    args, _, calls, pushes = intent
    monkeypatch.setattr(g, "list_tagged", lambda *_: {("A different title", FAKE_URL)})
    assert g.cmd_run(args) == 3
    assert [c[1] for c in calls] == ["user"]
    assert not pushes
    assert "intent_override" not in read_record(args)


def test_push_conflict_stops_before_post(intent, monkeypatch):
    args, _, calls, _ = intent
    monkeypatch.setattr(g, "repo_sync", lambda *_: False)
    assert g.cmd_run(args) == 1
    assert [c[1] for c in calls] == ["user"]


def test_unknown_again_blocks_every_future_create_even_with_new_approval(intent, monkeypatch):
    args, seal, calls, _ = intent
    run_execute = g.execute
    def lost_response(method, kind, url, token, data=None):
        if kind == "document_add":
            calls.append((method, kind, url))
            raise g.UncertainWrite("simulated lost response")
        return run_execute(method, kind, url, token, data)

    monkeypatch.setattr(g, "execute", lost_response)
    assert g.cmd_run(args) == 3
    record = read_record(args)
    assert record["status"] == "uncertain" and record["object_id"] is None
    assert record["intent_override"]["status"] == "consumed_before_post"
    assert "acknowledged_object_id" not in record["intent_override"]
    Path(args.state).unlink()
    seal(journal_record_sha256=g._journal_record_hash(record))
    with pytest.raises(g.ApiError, match="invalid approval or scope"):
        g.cmd_run(args)
    args.resolve_intent_override = ""
    fresh_runner = Path(args.state).parent / "fresh-runner"
    fresh_runner.mkdir()
    args.state = str(fresh_runner / "state.json")
    assert g.cmd_run(args) == 3
    assert [c[1] for c in calls].count("document_add") == 1

"""Offline checks for an explicitly approved second create, never a remote test."""
import argparse
import copy
import hashlib
import json
import subprocess
from pathlib import Path

import pytest
import yaml

from geni_uploader.client import upload as g

NOW = 1_800_000_000
REAL_REPO_SYNC = g.repo_sync
KEY = "990001:documents:Synthetic record"
FAKE_URL = "https://example.test/source"
MANIFEST = {"targets": [
    {"profile_id": "990001", "expect_name": "Abqef-2465 Torlin-3352", "documents": [{
        "title": "Synthetic record", "source_url": FAKE_URL, "also_tag": ["990002"],
        "description_en": "A synthetic record for the offline regression test.",
    }]},
    {"profile_id": "990002", "expect_name": "Veshka-3935 Droban-6120"},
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
        "primary": "990001", "extras": ["990002"]}, sort_keys=True).encode()).hexdigest()
    record = {"journal_version": 1, "status": "uncertain", "binding": binding,
              "primary_node": "990001", "create_intent": True, "object_id": None, "tags": {},
              "also_tagged": [], "also_tag_pending": ["990002"]}
    g.save_status(manifest, {"items": {KEY: record}})
    evidence = b"age-encryption.org/v1\nSYNTHETIC-HEADER-ONLY-FIXTURE\n"
    (repo / g.OVERRIDE_EVIDENCE_NAME).write_bytes(evidence)
    spec = {"operation": "resolve-intent-override",
            "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
            "journal_record_sha256": g._journal_record_hash(record),
            "approval_record_sha256": hashlib.sha256(evidence).hexdigest(), "expected_account": "990003",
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
            return {"id": "profile-990003"}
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
                                  "approval-binding", "evidence-binding", "no-sync", "smoke"])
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
    elif case == "evidence-binding":
        seal(approval_record_sha256="9" * 64)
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


def test_two_stale_workspaces_can_send_at_most_one_override(intent, monkeypatch):
    args, _, _, _ = intent
    package = Path(args.manifest).parent
    sandbox = package.parent
    remote = sandbox / "remote.git"
    def git(directory, *args):
        return subprocess.check_output(["git", *args], cwd=directory, text=True,
                                       stderr=subprocess.PIPE).strip()
    git(sandbox, "init", "--bare", str(remote))
    git(package, "remote", "add", "origin", str(remote))
    git(package, "push", "-u", "origin", "HEAD")
    second = sandbox / "clone"
    git(sandbox, "clone", str(remote), str(second))
    second_args = copy.copy(args)
    second_args.manifest = str(second / "manifest.yaml")
    second_args.state = str(second / "state.json")
    second_args.log = str(second / "run.log")
    monkeypatch.setattr(g, "repo_sync", REAL_REPO_SYNC)
    calls = []
    def uncertain_response(method, kind, url, token, data=None):
        if kind == "user":
            return {"id": "profile-990003"}
        assert kind == "document_add"
        calls.append(kind)
        raise g.UncertainWrite("simulated lost response")
    monkeypatch.setattr(g, "execute", uncertain_response)
    assert g.cmd_run(args) == 3
    assert g.cmd_run(second_args) == 1
    assert calls == ["document_add"]
    first_id = read_record(args)["intent_override"]["attempt_id"]
    second_id = read_record(second_args)["intent_override"]["attempt_id"]
    assert first_id != second_id
    remote_head = git(package, "ls-remote", "origin", "HEAD").split()[0]
    assert remote_head == git(package, "rev-parse", "HEAD")


def test_hosted_override_has_no_other_route():
    root = Path(__file__).resolve().parents[1]
    workflow = yaml.safe_load((root / ".github/workflows/geni-upload.yml").read_text())
    # YAML 1.1 loaders treat the workflow's `on` key as boolean; 1.2 readers do not.
    events = workflow.get("on", workflow.get(True))
    assert events["workflow_dispatch"]["inputs"]["intent_override_sha256"]["default"] == ""
    assert "intent_override_sha256" not in events["workflow_call"]["inputs"]
    job = workflow["jobs"]["upload"]
    assert "github.ref == 'refs/heads/master'" in job["if"]
    assert "github.run_attempt == 1" in job["if"]
    assert "inputs.mode == 'run' && 'geni-upload-write'" in job["environment"]
    assert "github.event.inputs.intent_override_sha256" not in str(job)
    validate = job["steps"][0]
    assert validate["env"]["INTENT_OVERRIDE_SHA256"] == "${{ inputs.intent_override_sha256 }}"
    assert '[ "$MODE" != "run" ] || [ "$CONFIRM" != "YES" ]' in validate["run"]
    assert '^[a-f0-9]{64}$' in validate["run"]
    run = next(s for s in job["steps"] if s["name"].startswith("Run the pinned container"))
    assert run["env"]["INTENT_OVERRIDE_SHA256"] == "${{ inputs.intent_override_sha256 }}"
    assert 'ARGS+=(--resolve-intent-override "$INTENT_OVERRIDE_SHA256")' in run["run"]

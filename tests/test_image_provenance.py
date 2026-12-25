"""Offline image provenance regression (issue #100).

Synthetic repositories only: a tiny Dockerfile, entrypoint, two engine files
and an upload workflow, committed to a throwaway local git repo. No registry,
Docker, network, token or Geni.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import image_lane_preflight as lane
import image_provenance as ip

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="needs git")

DIGEST = "ghcr.io/reihlinstinct/geni-uploader@sha256:" + "a" * 64
OTHER = "ghcr.io/reihlinstinct/geni-uploader@sha256:" + "b" * 64
ENTRY = "/usr/local/bin/geni-uploader-entrypoint"

DOCKERFILE = f"""FROM python:3.12-slim@sha256:{'c' * 64}
RUN pip install --no-cache-dir \\
    "PyYAML==6.0.3"
COPY engine.py /opt/engine.py
COPY report.py /opt/report.py
COPY entrypoint.sh {ENTRY}
ENTRYPOINT ["{ENTRY}"]
CMD []
"""

WORKFLOW = f"""name: synthetic upload
jobs:
  run:
    env:
      IMAGE: {DIGEST}
    steps:
      - run: |
          docker run "${{ARGS[@]}}" "$IMAGE" plan
          docker run --rm --network none --entrypoint python \\
            -v "$RUNNER_TEMP/r:/run/r:ro" \\
            "$IMAGE" /opt/report.py /run/r/report.json || true
"""


def git(root, *args):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True, env=env
    ).stdout.strip()


def commit(root, message):
    git(root, "add", "-A")
    git(root, "-c", "user.name=ZZ Synthetic", "-c", "user.email=zz@example.invalid",
        "commit", "-q", "-m", message)
    return git(root, "rev-parse", "HEAD")


def descriptor_for(root, rev, **overrides):
    copies, entry = ip.dockerfile_layout((root / "Dockerfile").read_text())
    data = {
        "schema": 1,
        "image": DIGEST,
        "engine_revision": rev,
        "entrypoint": entry,
        "files": {d: ip.sha256_bytes((root / s).read_bytes()) for d, s in copies.items()},
    }
    data.update(overrides)
    path = root / "release.json"
    path.write_text(json.dumps(data))
    return path


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / "Dockerfile").write_text(DOCKERFILE)
    (root / "entrypoint.sh").write_text("#!/bin/sh\nexec python /opt/engine.py \"$@\"\n")
    (root / "engine.py").write_text("VERSION = 'zz-1'\n")
    (root / "report.py").write_text("print('zz report')\n")
    (root / ip.WORKFLOW).write_text(WORKFLOW)
    git(root, "init", "-q")
    rev = commit(root, "synthetic release")
    return root, rev


def fails(root, desc, match, **kw):
    with pytest.raises(ip.ProvenanceError, match=match):
        ip.check(root, desc, **kw)


# --- matching -------------------------------------------------------------

def test_matching_descriptor_passes_and_verifies_revision(repo):
    root, rev = repo
    notes = ip.check(root, descriptor_for(root, rev))
    assert notes == ["engine_revision verified against local git objects"]


def test_cli_exit_codes_and_value_free_failure(repo, capsys):
    root, rev = repo
    desc = descriptor_for(root, rev)
    assert ip.main([str(desc), "--root", str(root)]) == 0
    (root / "engine.py").write_text("VERSION = 'zz-secret-marker'\n")
    assert ip.main([str(desc), "--root", str(root)]) == 1
    err = capsys.readouterr().err
    assert "stale" in err and "zz-secret-marker" not in err


# --- stale image / engine revision ---------------------------------------

def test_engine_fix_merged_after_image_is_stale(repo):
    root, rev = repo
    desc = descriptor_for(root, rev)
    (root / "engine.py").write_text("VERSION = 'zz-2-fixed'\n")
    commit(root, "fix merged, image not rebuilt")
    fails(root, desc, r"engine\.py differs .* stale")


def test_stale_image_allowed_for_rebuild(repo):
    root, rev = repo
    desc = descriptor_for(root, rev)
    (root / "engine.py").write_text("VERSION = 'zz-2-fixed'\n")
    commit(root, "fix merged, image not rebuilt")
    notes = ip.check(root, desc, allow_stale_image=True)
    assert any("allowed for a rebuild" in n and "engine.py" in n for n in notes)
    assert "engine_revision verified against local git objects" in notes


def test_cli_allow_stale_image_exits_zero(repo, capsys):
    root, rev = repo
    desc = descriptor_for(root, rev)
    (root / "engine.py").write_text("VERSION = 'zz-2-fixed'\n")
    assert ip.main([str(desc), "--root", str(root), "--allow-stale-image"]) == 0
    assert "allowed for a rebuild" in capsys.readouterr().out


def test_allow_stale_image_still_requires_every_source(repo):
    root, rev = repo
    desc = descriptor_for(root, rev)
    (root / "report.py").unlink()
    fails(root, desc, r"COPY source report\.py is missing", allow_stale_image=True)


def test_entrypoint_change_without_rebuild_is_stale(repo):
    root, rev = repo
    desc = descriptor_for(root, rev)
    (root / "entrypoint.sh").write_text("#!/bin/sh\nexit 0\n")
    fails(root, desc, r"entrypoint\.sh differs")


def test_revision_whose_blobs_differ_is_rejected(repo):
    root, old = repo
    (root / "engine.py").write_text("VERSION = 'zz-2'\n")
    commit(root, "newer engine")
    # Hashes describe the new files, but the revision names the old commit.
    fails(root, descriptor_for(root, old), r"engine\.py at engine_revision")


def test_unknown_revision_fails_closed_unless_explicitly_allowed(repo):
    root, _ = repo
    desc = descriptor_for(root, "d" * 40)
    fails(root, desc, "not available locally")
    notes = ip.check(root, desc, allow_missing_revision=True)
    assert notes == ["engine_revision not available locally; revision blobs NOT verified"]


@pytest.mark.parametrize("rev", ["abc123", "D" * 40, "e" * 39, 7, None])
def test_malformed_revision_is_rejected(repo, rev):
    root, _ = repo
    fails(root, descriptor_for(root, rev), "40-hex commit")


# --- digest -----------------------------------------------------------------

def test_workflow_pin_differs_from_descriptor(repo):
    root, rev = repo
    fails(root, descriptor_for(root, rev, image=OTHER), "IMAGE pin differs")


@pytest.mark.parametrize("image", [
    "ghcr.io/reihlinstinct/geni-uploader:latest",
    "ghcr.io/reihlinstinct/geni-uploader:" + "a" * 40,
    "ghcr.io/someone-else/geni-uploader@sha256:" + "a" * 64,
    "ghcr.io/reihlinstinct/geni-uploader@sha256:" + "A" * 64,
    DIGEST + "x",
])
def test_descriptor_must_pin_the_uploader_by_digest(repo, image):
    root, rev = repo
    fails(root, descriptor_for(root, rev, image=image), "pinned by digest")


def test_workflow_must_have_exactly_one_pin(repo):
    root, rev = repo
    wf = root / ip.WORKFLOW
    wf.write_text(wf.read_text().replace(f"IMAGE: {DIGEST}", f"IMAGE: {DIGEST}\n      IMAGE: {DIGEST}"))
    fails(root, descriptor_for(root, rev), "exactly one IMAGE pin")


# --- file set ---------------------------------------------------------------

def test_descriptor_listing_a_file_not_copied_fails(repo):
    root, rev = repo
    desc = descriptor_for(root, rev)
    data = json.loads(desc.read_text())
    data["files"]["/opt/ghost.py"] = "f" * 64
    desc.write_text(json.dumps(data))
    fails(root, desc, r"not copied \['/opt/ghost.py'\]")


def test_new_copy_without_descriptor_entry_fails(repo):
    root, rev = repo
    desc = descriptor_for(root, rev)
    (root / "extra.py").write_text("")
    df = root / "Dockerfile"
    df.write_text(df.read_text().replace("COPY report.py", "COPY extra.py /opt/extra.py\nCOPY report.py"))
    fails(root, desc, r"not described \['/opt/extra.py'\]")


@pytest.mark.parametrize("line", [
    "ADD engine.py /opt/engine2.py",
    "COPY --chown=1 engine.py /opt/engine2.py",
    "COPY engine.py report.py /opt/",
    "COPY engine.py /opt/engine.py",
])
def test_unsupported_or_duplicate_copy_forms_fail(repo, line):
    root, rev = repo
    desc = descriptor_for(root, rev)
    df = root / "Dockerfile"
    df.write_text(df.read_text().replace("CMD []", line + "\nCMD []"))
    fails(root, desc, "unsupported|duplicate")


@pytest.mark.parametrize("bad", [
    {"schema": 2},
    {"files": {}},
    {"files": {"/opt/engine.py": "not-a-hash"}},
    {"entrypoint": 5},
])
def test_malformed_descriptor_fields_fail(repo, bad):
    root, rev = repo
    fails(root, descriptor_for(root, rev, **bad), "schema|files|sha256|entrypoint")


def test_unknown_or_missing_descriptor_keys_fail(repo):
    root, rev = repo
    desc = descriptor_for(root, rev, extra="x")
    fails(root, desc, "keys must be exactly")
    data = json.loads(desc.read_text())
    del data["extra"], data["entrypoint"]
    desc.write_text(json.dumps(data))
    fails(root, desc, "keys must be exactly")
    desc.write_text("{not json")
    fails(root, desc, "not valid JSON")


# --- entrypoint routing ----------------------------------------------------

def test_descriptor_entrypoint_mismatch_fails(repo):
    root, rev = repo
    fails(root, descriptor_for(root, rev, entrypoint="/opt/engine.py"), "ENTRYPOINT differs")


def test_entrypoint_must_be_the_copied_entrypoint_script(repo):
    root, rev = repo
    df = root / "Dockerfile"
    df.write_text(df.read_text().replace(f'ENTRYPOINT ["{ENTRY}"]', 'ENTRYPOINT ["/opt/engine.py"]'))
    fails(root, descriptor_for(root, rev), "not the entrypoint.sh")


@pytest.mark.parametrize("entry", ['ENTRYPOINT /x', 'ENTRYPOINT ["/a", "/b"]', ""])
def test_entrypoint_forms(repo, entry):
    root, rev = repo
    desc = descriptor_for(root, rev)
    df = root / "Dockerfile"
    df.write_text(df.read_text().replace(f'ENTRYPOINT ["{ENTRY}"]', entry))
    fails(root, desc, "ENTRYPOINT")


@pytest.mark.parametrize("old,new,match", [
    ('"$IMAGE" plan', f'{OTHER} plan', 'target the pinned'),
    ('"$IMAGE" plan', '"$IMAGE" "$IMAGE" plan', 'target the pinned'),
    ('"$IMAGE" plan', f'"$IMAGE" {OTHER} plan', 'other than the pinned'),
    ('/opt/report.py', '/opt/missing.py', r'/opt/missing\.py'),
    ('--entrypoint python', '--entrypoint sh', 'entrypoint override'),
    ('docker run "${ARGS[@]}"', 'ARGS+=(--entrypoint sh)\n          docker run "${ARGS[@]}"',
     'only appear literally'),
])
def test_workflow_routing_mismatches_fail(repo, old, new, match):
    root, rev = repo
    wf = root / ip.WORKFLOW
    wf.write_text(wf.read_text().replace(old, new))
    fails(root, descriptor_for(root, rev), match)


@pytest.mark.parametrize("old,new,match", [
    # Review 5697494171: a trailing --entrypoint is a clean refusal, not an IndexError.
    ('"$IMAGE" plan', '"$IMAGE" plan --entrypoint', 'entrypoint override'),
    # A second run chained on the same line is checked on its own, whatever the registry.
    ('"$IMAGE" plan', '"$IMAGE" plan && docker run quay.io/zz/other:1 plan', 'target the pinned'),
    ('"$IMAGE" plan', '"$IMAGE" plan; docker run registry.example.invalid/zz plan',
     'target the pinned'),
    ('--entrypoint python', '--entrypoint=sh', 'only appear literally'),
])
def test_review_edge_cases_fail_closed(repo, old, new, match):
    root, rev = repo
    wf = root / ip.WORKFLOW
    wf.write_text(wf.read_text().replace(old, new))
    fails(root, descriptor_for(root, rev), match)


def test_comments_mentioning_the_flag_do_not_false_positive(repo):
    root, rev = repo
    wf = root / ip.WORKFLOW
    wf.write_text(wf.read_text().replace(
        "      - run: |", "      # never pass --entrypoint sh here\n      - run: |"))
    assert ip.check(root, descriptor_for(root, rev))


def test_workflow_without_docker_run_fails(repo):
    root, rev = repo
    wf = root / ip.WORKFLOW
    wf.write_text(wf.read_text().replace("docker run", "echo"))
    fails(root, descriptor_for(root, rev), "no docker run")


# --- the real repository -----------------------------------------------------

def test_real_dockerfile_and_workflow_routing_are_consistent():
    """Routing half of the check on the shipped files."""
    copies, entry = ip.dockerfile_layout((ROOT / "Dockerfile").read_text())
    assert copies[entry] == "entrypoint.sh"
    workflow = (ROOT / ip.WORKFLOW).read_text()
    assert ip.IMAGE_RE.fullmatch(ip.workflow_image(workflow))
    runs = ip.workflow_runs(workflow)
    ip.check_runs(runs, set(copies))
    lines = ip._uncommented(workflow)
    assert sum(x.count("--entrypoint") for x in lines) == sum(t.count("--entrypoint") for t in runs)
    for src in copies.values():
        assert (ROOT / src).is_file()


def test_shipped_release_descriptor_matches_pinned_image_and_baked_sources():
    """Full provenance for the legacy release, not the unpublished root build."""
    notes = lane.check_legacy(ROOT)
    assert notes == ["engine_revision verified against local git objects"]


def test_legacy_provenance_ci_uses_full_history():
    """The required legacy revision must reach every job that runs this suite."""
    workflow = yaml.load((ROOT / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
    for name in ("test", "coverage", "docker", "py315"):
        steps = workflow["jobs"][name]["steps"]
        checkout, = [step for step in steps if step.get("uses", "").startswith("actions/checkout@")]
        assert checkout["with"]["fetch-depth"] == "0", name
    assert "COPY . ." in (ROOT / "Dockerfile.test").read_text().splitlines()


def test_protected_executor_uses_same_qualified_image():
    from geni_uploader.runners import protected_source_approval as protected

    descriptor = ip.load_descriptor(ROOT / "docs/image-release.json")
    assert protected.IMAGE == descriptor["image"]


@pytest.fixture
def frozen_lane(repo, monkeypatch):
    root, revision = repo
    monkeypatch.setattr(lane, 'LEGACY_ENGINE_REVISION', revision)
    release = root / lane.LEGACY_DESCRIPTOR
    release.parent.mkdir(parents=True)
    descriptor_for(root, revision).rename(release)
    runner = root / lane.LEGACY_RUNNER
    runner.parent.mkdir(parents=True)
    runner.write_text(f'IMAGE = {DIGEST!r}\n')
    return root, revision, release, runner


def test_frozen_legacy_context_does_not_skip_live_legacy_routes_or_bytes(frozen_lane):
    root, _, release, _ = frozen_lane
    (root / 'engine.py').write_text("VERSION = 'zz-strict-engine'\n")
    (root / 'extra.py').write_text('print(17)\n')
    (root / 'Dockerfile').write_text(DOCKERFILE.replace('CMD', 'COPY extra.py /opt/extra.py\nCMD'))
    fails(root, release, 'not described')
    assert lane.check_legacy(root) == ['engine_revision verified against local git objects']


@pytest.mark.parametrize('change', ['workflow_pin', 'workflow_route', 'executor_pin',
                                    'release_bytes', 'release_revision', 'relaxed_flags'])
def test_frozen_legacy_refuses_each_drift(frozen_lane, change):
    root, revision, release, runner = frozen_lane
    workflow = root / ip.WORKFLOW
    data = json.loads(release.read_text())
    if change == 'workflow_pin':
        workflow.write_text(WORKFLOW.replace(DIGEST, OTHER))
    elif change == 'workflow_route':
        workflow.write_text(WORKFLOW.replace('"$IMAGE" plan', f'{OTHER} plan'))
    elif change == 'executor_pin':
        runner.write_text(f'IMAGE = {OTHER!r}\n')
    elif change == 'release_bytes':
        data['files']['/opt/engine.py'] = '8' * 64
    elif change == 'release_revision':
        data['engine_revision'] = '7' * 40
    else:
        for kw in [{'allow_missing_revision': True}, {'check_pin': False}]:
            with pytest.raises(ip.ProvenanceError, match='requires complete'):
                ip.check(root, release, frozen_context_revision=revision, **kw)
        return
    release.write_text(json.dumps(data))
    with pytest.raises(ip.ProvenanceError):
        lane.check_legacy(root)


@pytest.mark.parametrize('change', [None, 'missing', 'extra', 'duplicate', 'wrong_hash',
                                    'wrong_tree', 'unknown_commit'])
def test_strict_candidate_no_push_receipt_checks_exact_ref(repo, change):
    root, revision = repo
    tree = git(root, 'rev-parse', 'HEAD^{tree}')
    files = json.loads(descriptor_for(root, revision).read_text())['files']
    receipt = [f'{digest}  {dest}' for dest, digest in sorted(files.items())]
    if change == 'missing':
        receipt.pop()
    elif change == 'extra':
        receipt.append(f'{"8" * 64}  /opt/extra.py')
    elif change == 'duplicate':
        receipt.append(receipt[0])
    elif change == 'wrong_hash':
        receipt[0] = '9' * 64 + receipt[0][64:]
    elif change == 'wrong_tree':
        tree = '6' * 40
    elif change == 'unknown_commit':
        revision = '6' * 40
    text = '\n'.join(receipt) + '\n'
    if change:
        with pytest.raises(ip.ProvenanceError):
            lane.check_strict_candidate(root, revision, tree, text)
    else:
        (root / 'engine.py').write_text('working copy is irrelevant to exact Git receipt')
        result = lane.check_strict_candidate(root, revision, tree, text)
        assert result['matched_destinations'] == len(files)
        assert result['status'] == 'strict_candidate_no_push_inventory_only'
        assert 'image' not in result and 'engine_revision' not in result

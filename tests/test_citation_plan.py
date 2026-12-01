"""Synthetic offline citation-plan classification. No network, no browser."""
import json
import stat
import subprocess
import sys
from pathlib import Path

from geni_uploader.client import citation_plan as cp

REPO = Path(__file__).resolve().parents[1]
PROFILE, DOCUMENT = "6000000000000000001", "6000000000000000002"


def item(item_id, fact="death_date"):
    return {"id": item_id,
            "expect": {"profile_guid": PROFILE, "document_guid": DOCUMENT,
                       "fact": fact, "current_value": "15 Dec 1929"},
            "set": {"value": "15 December 1929", "note": "ZZ synthetic"},
            "status": "planned"}


def observation(**kw):
    obs = {"schema": 1,
           "profile_url": f"https://www.geni.com/people/ZZ-Name/{PROFILE}",
           "document_guid": DOCUMENT,
           "sources_tab": True, "add_source_count": 1, "citation_dialog": True,
           "profile_edit": False, "login": False, "challenge": False,
           "restricted": False,
           "rows": [{"label": "Death Date", "value_controls": 1, "note_controls": 1,
                     "enabled": True, "readonly": False}]}
    obs.update(kw)
    return obs


def setup_dir(tmp_path, items, observations):
    man = tmp_path / "manifest.json"
    man.write_text(json.dumps({"schema_version": 1, "items": items}), encoding="utf-8")
    obsdir = tmp_path / "obs"
    obsdir.mkdir()
    for item_id, obs in observations.items():
        (obsdir / (item_id + ".json")).write_text(json.dumps(obs), encoding="utf-8")
    return man, obsdir


def run_plan(tmp_path, items, observations):
    man, obsdir = setup_dir(tmp_path, items, observations)
    return cp.plan(json.loads(man.read_text(encoding="utf-8")), str(obsdir))


def test_ready_case(tmp_path):
    results = run_plan(tmp_path, [item("zz-death")], {"zz-death": observation()})
    assert results == [{"id": "zz-death", "status": "ready", "reason": None}]


def test_stopped_cases(tmp_path):
    items = [item("zz-a"), item("zz-b"), item("zz-c"), item("zz-d"), item("zz-e")]
    results = run_plan(tmp_path, items, {
        "zz-a": observation(challenge=True),
        "zz-b": observation(login=True),
        "zz-c": observation(restricted=True),
        "zz-d": observation(rows=[{"label": "Death Date", "value_controls": 2,
                                   "note_controls": 1, "enabled": True, "readonly": False}]),
        "zz-e": observation(schema=2)})
    assert [r["status"] for r in results] == ["stopped"] * 5
    assert [r["reason"] for r in results] == ["challenge", "login", "restricted",
                                              "layout", "invalid_observation"]


def test_missing_observation_file_stops(tmp_path):
    results = run_plan(tmp_path, [item("zz-gone")], {})
    assert results == [{"id": "zz-gone", "status": "stopped",
                        "reason": "invalid_observation"}]


def test_guid_mismatch(tmp_path):
    results = run_plan(tmp_path, [item("zz-x")],
                       {"zz-x": observation(document_guid="6000000000000000099")})
    assert results == [{"id": "zz-x", "status": "mismatch", "reason": None}]


def test_unsupported_fact_label_layout_stop(tmp_path):
    results = run_plan(tmp_path, [item("zz-birth", fact="birth_date")],
                       {"zz-birth": observation(rows=[{"label": "Birth Date",
                                                       "value_controls": 1, "note_controls": 1,
                                                       "enabled": True, "readonly": False}])})
    assert results == [{"id": "zz-birth", "status": "stopped", "reason": "layout"}]


def test_item_order_stable(tmp_path):
    items = [item("zz-1"), item("zz-2"), item("zz-3")]
    results = run_plan(tmp_path, items, {"zz-2": observation(), "zz-1": observation(),
                                         "zz-3": observation(challenge=True)})
    assert [r["id"] for r in results] == ["zz-1", "zz-2", "zz-3"]
    assert [r["status"] for r in results] == ["ready", "ready", "stopped"]


def test_cli_output_file_mode_0600_and_no_values(tmp_path):
    man, obsdir = setup_dir(tmp_path, [item("zz-death")], {"zz-death": observation()})
    out = tmp_path / "report.json"
    script = REPO / "src" / "geni_uploader" / "client" / "citation_plan.py"
    run = subprocess.run([sys.executable, str(script), "--manifest", str(man),
                          "--observations", str(obsdir), "--output", str(out)],
                         check=False, capture_output=True, text=True)
    assert run.returncode == 0
    assert run.stdout.strip() == "citation-plan zz-death: ready"
    assert "15 December 1929" not in run.stdout and "ZZ synthetic" not in run.stdout
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report == {"schema": 1, "results": [{"id": "zz-death", "status": "ready",
                                                "reason": None}]}
    rerun = subprocess.run([sys.executable, str(script), "--manifest", str(man),
                            "--observations", str(obsdir), "--output", str(out)],
                           check=False, capture_output=True, text=True)
    assert rerun.returncode != 0

"""Synthetic offline citation-manifest validation. No network."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from geni_uploader.client import citation_manifest as cm

REPO = Path(__file__).resolve().parents[1]


def item(item_id="zz-death"):
    return {"id": item_id,
            "expect": {"profile_guid": "6000000000000000001",
                       "document_guid": "6000000000000000002",
                       "fact": "death_date", "current_value": "15 Dec 1929"},
            "set": {"value": "15 December 1929", "note": "ZZ synthetic record"},
            "status": "planned"}


def manifest(**kw):
    data = {"schema_version": 1, "items": [item()]}
    data.update(kw)
    return data


def test_valid_manifest_accepted():
    assert cm.validate(manifest()) == 1
    assert cm.validate({"schema_version": 1, "items": [item("zz-a"), item("zz-b")]}) == 2


def test_unknown_keys_rejected_at_every_level():
    with pytest.raises(cm.ManifestError):
        cm.validate(manifest(extra=True))
    bad = item(); bad["extra"] = 1
    with pytest.raises(cm.ManifestError):
        cm.validate({"schema_version": 1, "items": [bad]})
    bad = item(); bad["expect"]["extra"] = 1
    with pytest.raises(cm.ManifestError):
        cm.validate({"schema_version": 1, "items": [bad]})
    bad = item(); bad["set"]["extra"] = 1
    with pytest.raises(cm.ManifestError):
        cm.validate({"schema_version": 1, "items": [bad]})


def test_schema_and_items_shape():
    for data in ({}, {"schema_version": 2, "items": [item()]},
                 {"schema_version": 1, "items": []},
                 {"schema_version": 1, "items": "zz"}):
        with pytest.raises(cm.ManifestError):
            cm.validate(data)


def test_identifiers_and_fact_and_status():
    for key in ("profile_guid", "document_guid"):
        for value in ("", "abc", "12a", 123, None):
            bad = item(); bad["expect"][key] = value
            with pytest.raises(cm.ManifestError):
                cm.validate({"schema_version": 1, "items": [bad]})
    for fact in ("Death Date", "death", "death_date ", 1):
        bad = item(); bad["expect"]["fact"] = fact
        with pytest.raises(cm.ManifestError):
            cm.validate({"schema_version": 1, "items": [bad]})
    for status in ("done", "ready", "", 1):
        bad = item(); bad["status"] = status
        with pytest.raises(cm.ManifestError):
            cm.validate({"schema_version": 1, "items": [bad]})
    for fact in ("death_date", "birth_date", "burial", "baptism"):
        ok = item(); ok["expect"]["fact"] = fact
        assert cm.validate({"schema_version": 1, "items": [ok]}) == 1


def test_duplicate_and_invalid_ids():
    with pytest.raises(cm.ManifestError):
        cm.validate({"schema_version": 1, "items": [item("zz-a"), item("zz-a")]})
    for slug in ("", "ZZ", "-zz", "zz_a", "zz a", "zz.a", 1):
        with pytest.raises(cm.ManifestError):
            cm.validate({"schema_version": 1, "items": [item(slug)]})


def test_text_caps_control_chars_and_credentialed_urls():
    bad = item(); bad["set"]["value"] = "x" * (cm.VALUE_CAP + 1)
    with pytest.raises(cm.ManifestError):
        cm.validate({"schema_version": 1, "items": [bad]})
    bad = item(); bad["set"]["note"] = "x" * (cm.NOTE_CAP + 1)
    with pytest.raises(cm.ManifestError):
        cm.validate({"schema_version": 1, "items": [bad]})
    for field, container in (("value", "set"), ("note", "set"), ("current_value", "expect")):
        bad = item(); bad[container][field] = "line\nbreak"
        with pytest.raises(cm.ManifestError):
            cm.validate({"schema_version": 1, "items": [bad]})
        bad = item(); bad[container][field] = "see https://user:pass@example.invalid/x"
        with pytest.raises(cm.ManifestError):
            cm.validate({"schema_version": 1, "items": [bad]})
    bad = item(); bad["set"]["value"] = ""
    with pytest.raises(cm.ManifestError):
        cm.validate({"schema_version": 1, "items": [bad]})


def test_load_rejects_symlink_and_duplicate_keys(tmp_path):
    target = tmp_path / "m.json"
    target.write_text(json.dumps(manifest()), encoding="utf-8")
    assert cm.validate(cm.load(str(target))) == 1
    link = tmp_path / "link.json"
    link.symlink_to(target)
    with pytest.raises(cm.ManifestError):
        cm.load(str(link))
    dupe = tmp_path / "dupe.json"
    dupe.write_text('{"schema_version": 1, "schema_version": 1, "items": []}',
                    encoding="utf-8")
    with pytest.raises(cm.ManifestError):
        cm.load(str(dupe))


def test_cli_valid_and_invalid_without_echoing_content(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(manifest()), encoding="utf-8")
    script = REPO / "src" / "geni_uploader" / "client" / "citation_manifest.py"
    run = subprocess.run([sys.executable, str(script), "validate", "--manifest", str(good)],
                         check=False, capture_output=True, text=True)
    assert run.returncode == 0 and "valid (1 item)" in run.stdout
    secret = "ZZ-SENSITIVE-VALUE"
    bad = item(); bad["set"]["value"] = secret + "\n"
    badfile = tmp_path / "bad.json"
    badfile.write_text(json.dumps({"schema_version": 1, "items": [bad]}), encoding="utf-8")
    run = subprocess.run([sys.executable, str(script), "validate", "--manifest", str(badfile)],
                         check=False, capture_output=True, text=True)
    assert run.returncode == 2 and "invalid" in run.stderr
    assert secret not in run.stderr and secret not in run.stdout


def test_modules_import_no_network_or_browser(tmp_path):
    code = ("import sys; sys.path.insert(0, {src!r}); "
            "import geni_uploader.client.citation_manifest, "
            "geni_uploader.client.citation_plan; "
            "blocked = [m for m in sys.modules if m.split('.')[0] in "
            "{'requests', 'urllib3', 'httpx', 'socket', 'selenium', 'playwright'}]; "
            "sys.exit(1 if blocked else 0)").replace(
        "{src!r}", repr(str(REPO / "src")))
    run = subprocess.run([sys.executable, "-S", "-c", code], check=False, capture_output=True)
    assert run.returncode == 0


def test_schema_version_must_be_the_integer_one():
    for version in (True, 1.0, "1", None):
        with pytest.raises(cm.ManifestError):
            cm.validate({"schema_version": version, "items": [item()]})


@pytest.mark.parametrize("text", [
    "see https://example.invalid/page?token=ZZ",
    "see https://example.invalid/page?a=1&api_key=ZZ",
    "see https://example.invalid/page#access_token=ZZ",
    "password: ZZ",
    "api-key=ZZ",
    "Authorization: Bearer ZZZZZZZZZZ",
    "-----BEGIN PRIVATE KEY-----",
    "ghp_" + "Z" * 24,
])
def test_secret_like_content_rejected_in_value_and_note(text):
    for field in ("value", "note"):
        bad = item(); bad["set"][field] = text
        with pytest.raises(cm.ManifestError) as err:
            cm.validate({"schema_version": 1, "items": [bad]})
        assert "ZZ" not in str(err.value)


def test_ordinary_text_still_accepted():
    ok = item()
    ok["set"]["note"] = "Source: https://example.invalid/records/12?page=3 (death notice, ZZ)"
    ok["set"]["value"] = "Authorized by the registrar, 15 December 1929"
    assert cm.validate({"schema_version": 1, "items": [ok]}) == 1


def test_stderr_uses_sys_not_os_sys():
    assert "os.sys" not in Path(cm.__file__).read_text()


def test_secret_text_check_is_linear_on_capped_input():
    shapes = ("://&" * 500, "://a&" * 400, "://" * 700, "?" + "a=&" * 700,
              "x://h/?" + "q" * 2000, "a" * 2000)
    for text in shapes:
        start = time.monotonic()
        for _ in range(20):
            cm._query_secret(text)
        assert (time.monotonic() - start) / 20 < 0.02
    big = "://&" * 75000
    start = time.monotonic()
    cm._query_secret(big)
    assert time.monotonic() - start < 0.5


def test_secret_query_parameters_are_still_detected():
    assert cm._query_secret("see https://x.org/p?a=1&token=abc")
    assert cm._query_secret("https://x.org/p#access_token=z")
    assert cm._query_secret("https://x.org/p?foo_token=z")
    assert not cm._query_secret("https://x.org/p?page=2&q=tokenize")
    assert not cm._query_secret("no url here token=")


def test_text_validation_is_fast_on_adversarial_capped_notes():
    for text in ("://&" * 500, "://a&" * 400, "://@" * 500, "password" * 250,
                 "x://u:" * 330, "AKIA" * 500):
        start = time.monotonic()
        try:
            cm._text(text[:2000], 2000, False)
        except cm.ManifestError:
            pass
        assert time.monotonic() - start < 0.25

"""Synthetic: the CI run-summary jobs read never follows a redirect.

No socket and no real token: the opener is exercised through a fake transport
that answers with a redirect, which must reach the caller as an HTTPError and
degrade the section instead of following the Location with the bearer token.
"""
import importlib.util
import io
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / "scripts" / "ci" / "run_summary.py"


def load():
    spec = importlib.util.spec_from_file_location("run_summary_under_test", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_redirect_handler_refuses_every_redirect():
    handler = load().NoRedirect()
    for code in (301, 302, 303, 307, 308):
        assert handler.redirect_request(object(), None, code, "moved", {}, "https://ZZ.invalid/") is None


def test_jobs_read_refuses_redirect_and_degrades(monkeypatch):
    module = load()
    seen = []

    class SyntheticHTTPS(urllib.request.HTTPSHandler):
        def https_open(self, req):
            seen.append(req.full_url)
            headers = Message()
            headers["Location"] = "https://ZZ-other.invalid/api/ZZ"
            response = urllib.response.addinfourl(io.BytesIO(b"ZZ"), headers, req.full_url, 302)
            response.msg = "ZZ redirect"
            return response

    opener = urllib.request.build_opener(module.NoRedirect, SyntheticHTTPS())
    monkeypatch.setattr(module, "_OPENER", opener)
    env = {"GITHUB_REPOSITORY": "ZZ/repo", "GITHUB_RUN_ID": "1",
           "GITHUB_API_URL": "https://ZZ-api.invalid", "GITHUB_TOKEN": "ZZ-synthetic"}
    assert module.job_durations(env) == {}
    assert seen == ["https://ZZ-api.invalid/repos/ZZ/repo/actions/runs/1/jobs?per_page=100"]

"""Synthetic HTTP handler, no socket or real credential."""
import io
import urllib.error
import urllib.request
from email.message import Message

import pytest

from geni_uploader.client import upload as g


@pytest.mark.parametrize('code', [301, 302, 303, 307, 308])
@pytest.mark.parametrize('method,kind', [('GET', 'profile'), ('POST', 'document_add')])
@pytest.mark.parametrize('location', ['https://ZZ-other.invalid/api/ZZ', '/api/ZZ'])
def test_redirect_never_reaches_second_endpoint(monkeypatch, code, method, kind, location):
    seen = []
    class SyntheticHTTPS(urllib.request.HTTPSHandler):
        def https_open(self, req):
            seen.append((req.full_url, req.get_header('Authorization')))
            headers = Message(); headers['Location'] = location
            response = urllib.response.addinfourl(io.BytesIO(b'ZZ redirect'), headers, req.full_url, code)
            response.msg = 'ZZ redirect'
            return response
    original = urllib.request.build_opener
    monkeypatch.setattr(g.urllib.request, 'build_opener',
                        lambda handler: original(handler, SyntheticHTTPS()))
    monkeypatch.setattr(g, '_pace', lambda: None)
    with pytest.raises(g.ApiError):
        g.execute(method, kind, 'https://ZZ-origin.invalid/api/ZZ', 'ZZ-synthetic-token',
                  {'title': 'ZZ'} if method == 'POST' else None)
    assert seen == [('https://ZZ-origin.invalid/api/ZZ', 'Bearer ZZ-synthetic-token')]


def test_default_urlopen_is_not_used(monkeypatch):
    monkeypatch.setattr(g.urllib.request, 'urlopen',
                        lambda *_a, **_k: pytest.fail('default redirect transport used'))
    observed = []
    class Opener:
        def open(self, req, data=None, timeout=None):
            observed.append((req, data, timeout))
            return 'ZZ-response'
    def build(handler):
        assert handler is g.NoRedirect
        return Opener()
    monkeypatch.setattr(g.urllib.request, 'build_opener', build)
    assert g.transport_open('ZZ-request', b'ZZ', 17) == 'ZZ-response'
    assert observed == [('ZZ-request', b'ZZ', 17)]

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
                        lambda *handlers: original(*handlers, SyntheticHTTPS()))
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
    def build(*handlers):
        assert handlers[-1] is g.NoRedirect
        assert any(isinstance(h, urllib.request.ProxyHandler) for h in handlers)
        return Opener()
    monkeypatch.setattr(g.urllib.request, 'build_opener', build)
    assert g.transport_open('ZZ-request', b'ZZ', 17) == 'ZZ-response'
    assert observed == [('ZZ-request', b'ZZ', 17)]


@pytest.mark.parametrize('code', [301, 302, 303, 307, 308])
def test_post_redirect_is_an_uncertain_write(monkeypatch, code):
    """A 3xx after a POST may follow a committed write, so the outcome is
    uncertain: UncertainWrite (no retry, no replay), never a certain ApiError."""
    class SyntheticHTTPS(urllib.request.HTTPSHandler):
        def https_open(self, req):
            headers = Message(); headers['Location'] = 'https://ZZ-other.invalid/api/ZZ'
            response = urllib.response.addinfourl(io.BytesIO(b'ZZ redirect'), headers, req.full_url, code)
            response.msg = 'ZZ redirect'
            return response
    original = urllib.request.build_opener
    monkeypatch.setattr(g.urllib.request, 'build_opener',
                        lambda *handlers: original(*handlers, SyntheticHTTPS()))
    monkeypatch.setattr(g, '_pace', lambda: None)
    with pytest.raises(g.UncertainWrite):
        g.execute('POST', 'document_add', 'https://ZZ-origin.invalid/api/ZZ', 'ZZ-synthetic-token',
                  {'title': 'ZZ'})


@pytest.mark.parametrize('code', [301, 302, 303, 307, 308])
def test_get_redirect_stays_a_certain_api_error(monkeypatch, code):
    """A GET writes nothing, so a refused redirect stays an ordinary refusal."""
    class SyntheticHTTPS(urllib.request.HTTPSHandler):
        def https_open(self, req):
            headers = Message(); headers['Location'] = 'https://ZZ-other.invalid/api/ZZ'
            response = urllib.response.addinfourl(io.BytesIO(b'ZZ redirect'), headers, req.full_url, code)
            response.msg = 'ZZ redirect'
            return response
    original = urllib.request.build_opener
    monkeypatch.setattr(g.urllib.request, 'build_opener',
                        lambda *handlers: original(*handlers, SyntheticHTTPS()))
    monkeypatch.setattr(g, '_pace', lambda: None)
    with pytest.raises(g.ApiError) as error:
        g.execute('GET', 'profile', 'https://ZZ-origin.invalid/api/ZZ', 'ZZ-synthetic-token')
    assert not isinstance(error.value, g.UncertainWrite)


def test_answer_from_another_url_is_refused(monkeypatch):
    """The response URL identity is asserted, so a handler cannot reroute an
    allowlisted call even without a redirect status."""
    class Opener:
        def __init__(self, answered): self.answered = answered
        def open(self, req, data=None, timeout=None):
            return _Answer(self.answered)
    class _Answer:
        def __init__(self, url):
            self._url = url; self.headers = {}
        def geturl(self): return self._url
        def read(self): return b'{}'
        def __enter__(self): return self
        def __exit__(self, *exc): return False
    monkeypatch.setattr(g, '_pace', lambda: None)
    monkeypatch.setattr(g, 'transport_open', lambda req, data=None, timeout=60: Opener('https://ZZ-other.invalid/api/ZZ').open(req))
    with pytest.raises(g.ApiError):
        g.execute('GET', 'profile', 'https://ZZ-origin.invalid/api/ZZ', 'ZZ-synthetic-token')
    with pytest.raises(g.UncertainWrite):
        g.execute('POST', 'document_add', 'https://ZZ-origin.invalid/api/ZZ', 'ZZ-synthetic-token', {'title': 'ZZ'})


def test_opener_carries_an_empty_proxy_map_and_no_redirect(monkeypatch):
    captured = {}
    class Opener:
        def open(self, req, data=None, timeout=None): return 'ZZ-response'
    def build(*handlers):
        captured['handlers'] = handlers
        return Opener()
    monkeypatch.setattr(g.urllib.request, 'build_opener', build)
    assert g.transport_open('ZZ-request', b'ZZ', 5) == 'ZZ-response'
    assert g.NoRedirect in captured['handlers']
    proxies = [h for h in captured['handlers'] if isinstance(h, urllib.request.ProxyHandler)]
    assert proxies and proxies[0].proxies == {}

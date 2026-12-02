import importlib.util
import unittest
import urllib.error
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    'connectivity_check', Path(__file__).parents[1] / 'tools/connectivity_check.py')
connectivity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(connectivity)


class Response:
    def __init__(self, status, raw):
        self.status, self.raw = status, raw
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def read(self, size):
        return self.raw[:size]


class Opener:
    def __init__(self, response=None, error=None):
        self.calls = []
        self.response, self.error = response, error
    def open(self, request, timeout):
        self.calls.append((request, timeout))
        if self.error:
            raise self.error
        return self.response


def http_error(code, raw):
    err = urllib.error.HTTPError('https://zz.invalid', code, '', {}, None)
    err.read = lambda size=-1: raw[:size] if size >= 0 else raw
    return err


class Tests(unittest.TestCase):
    def test_one_get_fixed_url_no_token(self):
        o = Opener(error=http_error(401, b'{"message":"ZZ_SYNTHETIC"}'))
        verdict, code = connectivity.check(o)
        self.assertEqual((verdict, code), ('REACHABLE_AUTH_WALL', 0))
        self.assertEqual(len(o.calls), 1)
        request, timeout = o.calls[0]
        self.assertEqual((request.full_url, request.method, request.data, timeout),
                         (connectivity.URL, 'GET', None, 20))
        self.assertIsNone(request.get_header('Authorization'))

    def test_auth_wall_variants(self):
        for raw, verdict in (
                (b'{"message":"ZZ"}', 'REACHABLE_AUTH_WALL'),
                (b'not json', 'HTTP_4XX_NONJSON'),
                (b'{"error":"ZZ"}', 'HTTP_4XX_JSON_OTHER'),
                (b'<html>ZZ</html>', 'HTTP_4XX_NONJSON')):
            with self.subTest(raw=raw):
                self.assertEqual(
                    connectivity.check(Opener(error=http_error(401, raw)))[0], verdict)

    def test_other_status_classes(self):
        cases = [(403, b'<html>ZZ</html>', 'HTTP_4XX_NONJSON'),
                 (403, b'{"message":"ZZ"}', 'HTTP_4XX_JSON_MESSAGE'),
                 (500, b'ZZ', 'HTTP_5XX_NONJSON'),
                 (302, b'', 'HTTP_3XX_NONJSON'),
                 (429, b'{"message":"ZZ"}', 'RATE_LIMITED_NO_RETRY')]
        for status, raw, verdict in cases:
            with self.subTest(status=status):
                self.assertEqual(
                    connectivity.check(Opener(error=http_error(status, raw)))[0],
                    verdict)

    def test_200_is_not_a_pass(self):
        for raw in (b'{"message":"ZZ"}', b'{}', b''):
            self.assertEqual(
                connectivity.check(Opener(Response(200, raw)))[0],
                'HTTP_2XX_' + ('JSON_MESSAGE' if raw == b'{"message":"ZZ"}'
                               else 'NONJSON' if raw == b'' else 'JSON_OTHER'))

    def test_transport_failures(self):
        for error in (urllib.error.URLError('zz'), TimeoutError(), OSError(),
                      ValueError()):
            with self.subTest(error=type(error).__name__):
                verdict, code = connectivity.check(Opener(error=error))
                self.assertEqual((verdict, code),
                                 ('TRANSPORT_UNVERIFIABLE_NO_RETRY', 1))

    def test_oversize_and_unreadable_bodies(self):
        err = http_error(401, b'x' * 65537)
        self.assertEqual(connectivity.check(Opener(error=err))[0],
                         'HTTP_4XX_OVERSIZE')


if __name__ == '__main__':
    unittest.main()

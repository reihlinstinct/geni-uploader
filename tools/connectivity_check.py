"""Tokenless runner-to-Geni connectivity check. Fixed verdicts only.

One unauthenticated GET to the Geni API. A healthy path answers the API's
documented auth wall (HTTP 401, JSON body with a message string). Anything
else (another status class, non-JSON body, redirect, transport failure)
means the runner network path to Geni is not behaving normally. No token,
no body bytes, no headers and no exception text ever leave this process.
"""
import json
import sys
import urllib.error
import urllib.request

URL = 'https://www.geni.com/api/profile'
MAX_BYTES = 65536


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def body_class(opener_response_or_error):
    try:
        raw = opener_response_or_error.read(MAX_BYTES + 1)
    except Exception:  # noqa: BLE001 - fixed verdict prevents detail disclosure
        return 'UNREADABLE'
    if len(raw) > MAX_BYTES:
        return 'OVERSIZE'
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return 'NONJSON'
    if isinstance(data, dict) and isinstance(data.get('message'), str):
        return 'JSON_MESSAGE'
    return 'JSON_OTHER'


def check(opener=None):
    # Exactly one request attempt. No token, redirect, retry, cookie or proxy.
    if opener is None:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect())
    request = urllib.request.Request(
        URL, headers={'Accept': 'application/json'}, method='GET')
    try:
        with opener.open(request, timeout=20) as response:
            status = response.status
            kind = body_class(response)
    except urllib.error.HTTPError as error:
        try:
            status = error.code
            kind = body_class(error)
        finally:
            error.close()
    except Exception:  # noqa: BLE001 - fixed verdict prevents detail disclosure
        return 'TRANSPORT_UNVERIFIABLE_NO_RETRY', 1
    if not isinstance(status, int) or not 100 <= status <= 599:
        return 'TRANSPORT_UNVERIFIABLE_NO_RETRY', 1
    if status == 401 and kind == 'JSON_MESSAGE':
        return 'REACHABLE_AUTH_WALL', 0
    if status == 429:
        return 'RATE_LIMITED_NO_RETRY', 1
    return f'HTTP_{status // 100}XX_{kind}', 1


def main():
    verdict, code = check()
    print(verdict)
    print('GENI_WRITES=0; AUTHENTICATED_CALLS=0')
    return code


if __name__ == '__main__':
    sys.exit(main())

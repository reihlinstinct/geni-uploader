"""Value-free diagnostic for one approved private source repository (#859)."""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def configuration(env):
    match = re.fullmatch(r'https://github\.com/([A-Za-z0-9_-]+/[A-Za-z0-9_.-]+)\.git', env.get('PRIVATE_REPO_URL', ''))
    if not match:
        raise ValueError('configuration')
    ref, sha, path = (env.get(k, '') for k in ('PRIVATE_REF', 'PRIVATE_EXPECT_SHA', 'MANIFEST_PATH'))
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_./-]{0,199}', ref):
        raise ValueError('configuration')
    if any(v in ref for v in ('..', '//', '@{')) or ref.endswith(('/', '.', '.lock')):
        raise ValueError('configuration')
    if not re.fullmatch(r'[a-f0-9]{40}', sha):
        raise ValueError('configuration')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_./-]{0,499}', path):
        raise ValueError('configuration')
    if any(p in ('', '.', '..') for p in path.split('/')):
        raise ValueError('configuration')
    token = env.get('FAMILY_TREE_PAT', '')
    if not token or any(c.isspace() for c in token) or len(token) > 16384:
        raise ValueError('configuration')
    return match[1], ref, sha, path, token


def diagnose(env, get):
    result = dict.fromkeys(('configuration', 'credential', 'repository', 'ref', 'expected_sha', 'manifest'), False)
    try:
        repo_name, ref, sha, path, token = configuration(env)
        result['configuration'] = True
        get('user', token)
        result['credential'] = True
        repo = get(f'repos/{repo_name}', token)
        if repo.get('full_name') != repo_name or repo.get('private') is not True:
            return result
        result['repository'] = True
        branch = get(f'repos/{repo_name}/git/ref/heads/{urllib.parse.quote(ref, safe="")}', token)
        actual = branch.get('object', {}).get('sha')
        if not re.fullmatch(r'[a-f0-9]{40}', actual or ''):
            return result
        result['ref'] = True
        if actual != sha:
            return result
        result['expected_sha'] = True
        item = get(f'repos/{repo_name}/contents/{urllib.parse.quote(path, safe="/")}?ref={sha}', token)
        result['manifest'] = item.get('type') == 'file' and item.get('path') == path
    except Exception:  # noqa: BLE001, S110 - never publish response or exception contents
        pass
    return result


def get(endpoint, token):
    request = urllib.request.Request('https://api.github.com/' + endpoint,
                                    headers={'Authorization': 'Bearer ' + token,
                                             'Accept': 'application/vnd.github+json'})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as response:
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError('oversized')
        return json.loads(raw)


def main():
    result = diagnose(os.environ, get)
    print(json.dumps(result, sort_keys=True))
    return 0 if all(result.values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())

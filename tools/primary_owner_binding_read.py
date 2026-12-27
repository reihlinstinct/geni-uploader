"""Read-only adapter for the upload gate's exact primary owner binding."""
from __future__ import annotations

import os

from geni_uploader.runners import custody_preflight as custody

BOUND_VERDICT = (0, 'custody-preflight: allow (attested upload-ready bundle, token owner bound)')
BOUND = 'PRIMARY_OWNER_BOUND'
BLOCKED_BEFORE_GET = 'PRIMARY_OWNER_NOT_VERIFIED_NO_GET'
BLOCKED_AFTER_GET = 'PRIMARY_OWNER_NOT_VERIFIED_ONE_LOOKUP_ATTEMPT'


def check(raw, token, *, owner_lookup=None):
    """Accept only the finalized attested path, never a legacy allow verdict."""
    lookups = 0
    lookup = custody.live_owner if owner_lookup is None else owner_lookup

    def once(access_token):
        nonlocal lookups
        if lookups:
            lookups += 1  # reject even if a future shared gate ignores the error
            raise ValueError('only one lookup is allowed')
        lookups += 1
        return lookup(access_token)

    result = custody.verdict(raw, access_token=token, owner_lookup=once)
    if result == BOUND_VERDICT and lookups == 1:
        return BOUND
    return BLOCKED_AFTER_GET if lookups else BLOCKED_BEFORE_GET


def main():
    try:
        status = check(os.environ.get('GENI_OAUTH_REFRESH_BUNDLE'), os.environ.get('GENI_ACCESS_TOKEN'))
    except Exception:  # noqa: BLE001 - never print credentials or traceback from a workflow
        status = 'PRIMARY_OWNER_NOT_VERIFIED_INTERNAL_ERROR'
    print(status)
    return 0 if status == BOUND else 1


if __name__ == '__main__':
    raise SystemExit(main())

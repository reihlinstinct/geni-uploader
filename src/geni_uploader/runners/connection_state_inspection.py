"""Bounded current injected-state categories. No network, files or owner lookup."""
import json
import os
import re

READY = 'pinned-primary-upload-ready-v1'
CUSTODY = 'pinned-primary-custody-v1'
FIELDS = {'schema', 'client_id', 'client_secret', 'redirect_uri', 'refresh_token',
          'owner_attestation'}


def inspect(env):
    token = env.get('PRIMARY_SOURCE_TOKEN', '')
    raw = env.get('PRIMARY_SOURCE_BUNDLE', '')
    if not (type(token) is str and re.fullmatch(r'[A-Za-z0-9._~-]{8,4096}', token)
            and type(raw) is str and 0 < len(raw) <= 65536):
        print('connection-state: injected-pair-missing-or-malformed')
        return
    try:
        bundle = json.loads(raw)
    except (ValueError, TypeError):
        print('connection-state: bundle-malformed')
        return
    if type(bundle) is not dict:
        print('connection-state: bundle-malformed')
        return
    if set(bundle) != FIELDS or type(bundle.get('schema')) is not int or bundle['schema'] != 1:
        print('connection-state: bundle-not-final-reviewed-shape')
        return
    if not all(type(bundle.get(k)) is str and 0 < len(bundle[k]) <= 4096
               for k in ('client_id', 'client_secret', 'redirect_uri', 'refresh_token')):
        print('connection-state: bundle-not-final-reviewed-shape')
        return
    att = bundle.get('owner_attestation')
    if type(att) is not dict:
        print('connection-state: attestation-absent-or-malformed')
        return
    if att.get('policy_version') == READY:
        print('connection-state: policy-known-ready')
    elif att.get('policy_version') == CUSTODY:
        print('connection-state: policy-known-primary-custody')
    else:
        print('connection-state: policy-absent-or-other')
    if att.get('credential_storage_only') is False and att.get('upload_ready') is True:
        print('connection-state: flags-ready-shaped')
    elif att.get('credential_storage_only') is True and att.get('upload_ready') is False:
        print('connection-state: flags-storage-shaped')
    else:
        print('connection-state: flags-inconsistent-or-other')
    print('connection-state: no-owner-or-pair-transaction-binding-verified')


def main():
    try:
        inspect(os.environ)
    except Exception:  # noqa: BLE001 - never expose external content in diagnostic output
        print('connection-state: inspection-stopped')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

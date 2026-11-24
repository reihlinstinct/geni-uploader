"""Custody preflight: a custody-only stored credential must never reach an upload-capable run path.

Reads the GENI_OAUTH_REFRESH_BUNDLE Actions secret (JSON written by the
oauth-bootstrap worker) and fails closed when the bundle carries a permanent
owner_attestation whose upload_ready is not explicitly true. Legacy strict
bundles (no attestation) keep working unchanged. Prints fixed-format lines
only and never prints any secret material.
"""
from __future__ import annotations

import json
import os
import sys

ATTESTATION_KEYS = {
    "owner_node",
    "merge_status",
    "observed_at",
    "policy_version",
    "credential_storage_only",
    "upload_ready",
}
MERGE_STATUSES = {"unknown", "explicit_false"}


def verdict(raw):
    """Return (exit_code, fixed_format_line). Never includes secret material."""
    if raw is None or raw.strip() == "":
        return 0, "custody-preflight: allow (no bundle secret present; legacy token-only path)"
    try:
        bundle = json.loads(raw)
    except ValueError:
        return 3, "custody-preflight: refuse (bundle is not valid JSON)"
    if not isinstance(bundle, dict):
        return 3, "custody-preflight: refuse (bundle is not an object)"
    if bundle.get("schema") != 1:
        return 3, "custody-preflight: refuse (bundle schema missing or unsupported)"
    if not isinstance(bundle.get("refresh_token"), str) or not bundle["refresh_token"]:
        return 3, "custody-preflight: refuse (bundle missing refresh token field)"
    if not isinstance(bundle.get("client_id"), str) or not bundle["client_id"]:
        return 3, "custody-preflight: refuse (bundle missing client id field)"
    attestation = bundle.get("owner_attestation")
    if attestation is None:
        return 0, "custody-preflight: allow (legacy strict bundle without attestation)"
    if not isinstance(attestation, dict) or set(attestation) != ATTESTATION_KEYS:
        return 3, "custody-preflight: refuse (attestation shape is not the reviewed form)"
    if attestation.get("merge_status") not in MERGE_STATUSES:
        return 3, "custody-preflight: refuse (attestation merge status is not a known value)"
    if attestation.get("upload_ready") is not True:
        return 2, ("custody-preflight: refuse (custody-only credential, merge_status=%s, "
                   "upload_ready is not true; uploads stay blocked)" % attestation["merge_status"])
    return 0, "custody-preflight: allow (attested upload-ready bundle)"


def main() -> int:
    code, line = verdict(os.environ.get("GENI_OAUTH_REFRESH_BUNDLE"))
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())

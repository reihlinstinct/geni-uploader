"""Custody preflight: a custody-only stored credential must never reach an upload-capable run path.

Reads the GENI_OAUTH_REFRESH_BUNDLE Actions secret (JSON written by the
oauth-bootstrap worker) and fails closed when the bundle carries a permanent
owner_attestation whose upload_ready is not explicitly true, when the bundle
is malformed or partial, or when its write transaction is not yet final
(pending fields still present). Legacy strict bundles (no attestation key at
all) keep working unchanged and are never probed. An upload-ready
attestation is accepted only when its policy pin is the reviewed
upload-readiness version, its custody flags are consistent, and the supplied
access token is bound live, read-only, to the attested owner node. Prints
fixed-format lines only and never prints any secret material.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import sys
from datetime import UTC, datetime

FINAL_BUNDLE_KEYS = {"schema", "client_id", "client_secret", "redirect_uri", "refresh_token"}
PENDING_KEYS = {"pending_access_token", "pending_expires_at"}
ATTESTATION_KEYS = {
    "owner_node",
    "merge_status",
    "observed_at",
    "policy_version",
    "credential_storage_only",
    "upload_ready",
}
MERGE_STATUSES = {"unknown", "explicit_false"}
CUSTODY_POLICIES = {"pinned-primary-custody-v1", "pinned-secondary-custody-v1"}
READY_POLICY = "pinned-primary-upload-ready-v1"
POLICY_VERSIONS = CUSTODY_POLICIES | {READY_POLICY}
TOKEN_SHAPE = re.compile(r"[A-Za-z0-9._~-]{8,4096}\Z")
OWNER_SHAPE = re.compile(r"profile-[0-9]{1,30}\Z")
OBSERVED_AT_SKEW_SECONDS = 300
MAX_BODY = 16384


def _non_empty(value, limit=4096):
    return type(value) is str and 0 < len(value) <= limit


def _observed_at_valid(value):
    if type(value) is not str or len(value) > 64:
        return False
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return False
    if moment.tzinfo is None:
        return False
    now = datetime.now(UTC).timestamp()
    return moment.timestamp() <= now + OBSERVED_AT_SKEW_SECONDS


def live_owner(access_token):
    """One bounded read-only owner lookup; returns the token's self profile id.

    Raises ValueError on any transport, format or shape deviation. Never
    raises carrying secret material and never follows redirects.
    """
    connection = http.client.HTTPSConnection("www.geni.com", timeout=10)
    try:
        connection.request("GET", "/api/profile?fields=id", headers={
            "Authorization": "Bearer " + access_token,
            "Accept": "application/json",
        })
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("owner lookup status")
        body = response.read(MAX_BODY + 1)
        if len(body) > MAX_BODY:
            raise ValueError("owner lookup size")
        payload = json.loads(body.decode("utf-8", "strict"))
    except (OSError, http.client.HTTPException, UnicodeDecodeError, ValueError):
        raise ValueError("owner lookup failed") from None
    finally:
        connection.close()
    if type(payload) is not dict or set(payload) & {"error", "results"}:
        raise ValueError("owner lookup failed")
    owner = payload.get("id")
    if type(owner) is not str or OWNER_SHAPE.fullmatch(owner) is None:
        raise ValueError("owner lookup failed")
    return owner


def verdict(raw, access_token=None, owner_lookup=None):
    """Return (exit_code, fixed_format_line). Never includes secret material."""
    if raw is None or raw.strip() == "":
        return 0, "custody-preflight: allow (no bundle secret present; legacy token-only path)"
    try:
        bundle = json.loads(raw)
    except ValueError:
        return 3, "custody-preflight: refuse (bundle is not valid JSON)"
    if not isinstance(bundle, dict):
        return 3, "custody-preflight: refuse (bundle is not an object)"
    keys = set(bundle)
    if keys & PENDING_KEYS:
        return 3, "custody-preflight: refuse (bundle write transaction is not final)"
    if keys != FINAL_BUNDLE_KEYS and keys != FINAL_BUNDLE_KEYS | {"owner_attestation"}:
        return 3, "custody-preflight: refuse (bundle fields are not the exact final form)"
    if bundle.get("schema") != 1 or type(bundle.get("schema")) is not int:
        return 3, "custody-preflight: refuse (bundle schema missing or unsupported)"
    for field in ("refresh_token", "client_id", "client_secret", "redirect_uri"):
        if not _non_empty(bundle.get(field)):
            return 3, "custody-preflight: refuse (bundle is missing a required field)"
    if "owner_attestation" not in bundle:
        return 0, "custody-preflight: allow (legacy strict bundle without attestation)"
    attestation = bundle["owner_attestation"]
    if not isinstance(attestation, dict) or set(attestation) != ATTESTATION_KEYS:
        return 3, "custody-preflight: refuse (attestation shape is not the reviewed form)"
    owner_node = attestation["owner_node"]
    if type(owner_node) is not str or OWNER_SHAPE.fullmatch(owner_node) is None:
        return 3, "custody-preflight: refuse (attestation owner node is malformed)"
    if attestation["merge_status"] not in MERGE_STATUSES:
        return 3, "custody-preflight: refuse (attestation merge status is not a known value)"
    if not _observed_at_valid(attestation["observed_at"]):
        return 3, "custody-preflight: refuse (attestation observation time is not a valid past timestamp)"
    policy = attestation["policy_version"]
    if policy not in POLICY_VERSIONS:
        return 3, "custody-preflight: refuse (attestation policy version is not a pinned known value)"
    storage_only = attestation["credential_storage_only"]
    upload_ready = attestation["upload_ready"]
    if type(storage_only) is not bool or type(upload_ready) is not bool:
        return 3, "custody-preflight: refuse (attestation custody flags are not booleans)"
    if storage_only and upload_ready:
        return 3, "custody-preflight: refuse (contradictory custody flags: storage-only cannot be upload-ready)"
    if upload_ready is not True:
        if policy not in CUSTODY_POLICIES:
            return 3, "custody-preflight: refuse (attestation policy pin does not match custody flags)"
        merge_status = attestation["merge_status"]
        return 2, (f"custody-preflight: refuse (custody-only credential, merge_status={merge_status}, "
                   "upload_ready is not true; uploads stay blocked)")
    if policy != READY_POLICY:
        return 3, "custody-preflight: refuse (attestation policy pin does not permit upload readiness)"
    if not _non_empty(access_token) or TOKEN_SHAPE.fullmatch(access_token) is None:
        return 3, "custody-preflight: refuse (access token missing or malformed for owner binding)"
    lookup = owner_lookup if owner_lookup is not None else live_owner
    try:
        token_owner = lookup(access_token)
    except Exception:  # noqa: BLE001 - any lookup failure must refuse, never crash open
        return 3, "custody-preflight: refuse (owner binding lookup failed)"
    if token_owner != owner_node:
        return 3, "custody-preflight: refuse (access token owner does not match attested owner)"
    return 0, "custody-preflight: allow (attested upload-ready bundle, token owner bound)"


def main() -> int:
    code, line = verdict(os.environ.get("GENI_OAUTH_REFRESH_BUNDLE"),
                         access_token=os.environ.get("GENI_ACCESS_TOKEN"))
    print(line)
    return code


if __name__ == "__main__":
    sys.exit(main())

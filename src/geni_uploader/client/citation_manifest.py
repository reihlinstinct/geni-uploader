"""Offline citation manifest schema and validator. No browser, network or write client.

A manifest describes citations the user may later attach to existing profile
facts through a separately reviewed route. Validation is offline and strict:
unknown keys are rejected, identifiers are digits only, fact labels are fixed
English vocabulary, text has length caps, and credentialed URLs and control
characters are rejected. Rejection messages are fixed tokens; manifest content
is never echoed. A verified status becomes accurate only through read-back by a
separately approved apply step; a document attachment or tag is not a
citation. Private manifests stay in private repositories.
"""
import argparse
import json
import os
import re
import stat
import sys

FACTS = frozenset({"death_date", "birth_date", "burial", "baptism"})
STATUSES = frozenset({"planned", "verified", "incomplete"})
TOP_KEYS = frozenset({"schema_version", "items"})
ITEM_KEYS = frozenset({"id", "expect", "set", "status"})
EXPECT_KEYS = frozenset({"profile_guid", "document_guid", "fact", "current_value"})
SET_KEYS = frozenset({"value", "note"})
MAX_ITEMS = 200
VALUE_CAP = 500
NOTE_CAP = 2000
CURRENT_CAP = 500
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
_GUID = re.compile(r"[1-9][0-9]{0,29}")
_CREDENTIAL_URL = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^/\s]*@")
_SENSITIVE_NAME = (r"(?:access[_-]?token|id[_-]?token|refresh[_-]?token|token|api[_-]?key|apikey|"
                   r"secret|passwd|password|pwd|session(?:id)?|sig(?:nature)?|auth(?:orization)?|"
                   r"cookie|credential)")
# A URL query or fragment carrying a sensitive parameter name.
# A sensitive parameter name inside a URL query or fragment. The name may sit after a
# prefix inside the parameter (foo_token=); the prefix class stops at separators, so a
# scan is linear and cannot backtrack across repeated "://" starts.
_PARAM_SECRET = re.compile(r"[?#&][^\s=&?#]*" + _SENSITIVE_NAME + r"=", re.IGNORECASE)


def _query_secret(value):
    """True when a URL-like token carries a sensitive query or fragment parameter."""
    for token in value.split():
        start = token.find("://")
        if start >= 0 and _PARAM_SECRET.search(token, start + 3):
            return True
    return False


# A bare assignment such as "password: x" or "api_key=x" anywhere in text.
_ASSIGNED_SECRET = re.compile(r"\b" + _SENSITIVE_NAME + r"\s*[:=]\s*\S", re.IGNORECASE)
# Well-known secret shapes: bearer values, private key blocks, common token prefixes.
_SECRET_SHAPE = re.compile(r"(?:\bBearer\s+\S{8,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
                           r"\bghp_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}|"
                           r"\bAKIA[0-9A-Z]{16}\b|\bxox[abprs]-[A-Za-z0-9-]{10,})")


class ManifestError(ValueError):
    """Fixed-category manifest rejection; the message carries no content."""


def _guid(value):
    return isinstance(value, str) and _GUID.fullmatch(value) is not None


def _text(value, cap, allow_empty):
    if not isinstance(value, str) or len(value) > cap:
        raise ManifestError("invalid text field")
    if not allow_empty and not value:
        raise ManifestError("empty text field")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ManifestError("control character in text")
    if _CREDENTIAL_URL.search(value):
        raise ManifestError("credentialed URL in text")
    if (_query_secret(value) or _ASSIGNED_SECRET.search(value)
            or _SECRET_SHAPE.search(value)):
        raise ManifestError("secret-like content in text")


def validate(data):
    """Reject anything outside schema v1 before any other use. Returns item count."""
    if not isinstance(data, dict) or set(data) != TOP_KEYS:
        raise ManifestError("invalid schema")
    version = data["schema_version"]
    if type(version) is not int or version != 1:
        raise ManifestError("invalid schema")
    items = data["items"]
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise ManifestError("invalid items")
    seen = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != ITEM_KEYS:
            raise ManifestError("invalid item fields")
        if not isinstance(item["id"], str) or _SLUG.fullmatch(item["id"]) is None:
            raise ManifestError("invalid item id")
        if item["id"] in seen:
            raise ManifestError("duplicate item id")
        seen.add(item["id"])
        expect, updates = item["expect"], item["set"]
        if not isinstance(expect, dict) or set(expect) != EXPECT_KEYS:
            raise ManifestError("invalid expect fields")
        if not _guid(expect["profile_guid"]) or not _guid(expect["document_guid"]):
            raise ManifestError("invalid identifier")
        if expect["fact"] not in FACTS:
            raise ManifestError("unsupported fact label")
        _text(expect["current_value"], CURRENT_CAP, allow_empty=True)
        if not isinstance(updates, dict) or set(updates) != SET_KEYS:
            raise ManifestError("invalid set fields")
        _text(updates["value"], VALUE_CAP, allow_empty=False)
        _text(updates["note"], NOTE_CAP, allow_empty=True)
        if item["status"] not in STATUSES:
            raise ManifestError("unsupported status")
    return len(items)


def load(path):
    """Read a manifest file without following symlinks or trusting its keys."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        raise ManifestError("invalid manifest file")
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ManifestError("invalid manifest file")
        raw = stream.read(100_001)
    if len(raw) > 100_000:
        raise ManifestError("manifest too large")
    def unique(pairs):
        data = {}
        for key, value in pairs:
            if key in data:
                raise ManifestError("duplicate key")
            data[key] = value
        return data
    try:
        data = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, UnicodeDecodeError):
        raise ManifestError("invalid manifest file")
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("validate", help="offline schema validation only")
    check.add_argument("--manifest", required=True)
    args = parser.parse_args(argv)
    try:
        count = validate(load(args.manifest))
    except ManifestError as exc:
        print(f"citation-manifest: invalid ({exc})", file=sys.stderr)
        return 2
    print(f"citation-manifest: valid ({count} item{'s' if count != 1 else ''})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

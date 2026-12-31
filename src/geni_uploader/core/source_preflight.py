"""Offline admission policy for bounded, existing-profile source attachments.

This module does not authenticate a reader, call Geni, approve a deployment, or
change any journal. It checks the data that a protected reader and its caller
must bind to a specific owner-reviewed package. None of its results grants a
write. The mutation caller must recheck the live inputs under the owner gate.
"""

import hashlib
import json
import re
from urllib.parse import parse_qsl, urljoin, urlsplit

SHA256 = re.compile(r"[a-f0-9]{64}\Z")
SHA1 = re.compile(r"[a-f0-9]{40}\Z")
NODE = re.compile(r"profile-[1-9][0-9]{0,29}\Z")
GUID = re.compile(r"[1-9][0-9]{0,29}\Z")
DOCUMENT = re.compile(r"document-[1-9][0-9]{0,29}\Z")
MAX_TARGETS = 12
MAX_SOURCES = 30
MAX_VISIBLE_DOCUMENTS = 750


class SourceBlocked(ValueError):
    """Fixed reason only. Never includes account, names, locators or attachment data."""


def need(ok, reason):
    if not ok:
        raise SourceBlocked(reason)


def matches(pattern, value):
    return type(value) is str and pattern.fullmatch(value) is not None


def bytes_hash(value):
    return hashlib.sha256(value).hexdigest()


def fields(value, expected, reason):
    need(type(value) is dict and set(value) == set(expected.split()), reason)


def is_locator(value):
    if type(value) is not str or not 0 < len(value) <= 2048:
        return False
    if not value.isascii() or any(not 33 <= ord(ch) <= 126 for ch in value):
        return False
    try:
        u = urlsplit(value)
        return (u.scheme == "https" and bool(u.hostname) and u.username is None
                and u.password is None and not u.fragment and "\\" not in value)
    except ValueError:
        return False


def check_reviewed(reviewed):
    """Owner-reviewed attachment content hashes of already-existing documents."""
    if reviewed is None:
        return {}
    need(type(reviewed) is dict and len(reviewed) <= MAX_VISIBLE_DOCUMENTS, "reviewed-shape")
    for oid, digest in reviewed.items():
        need(matches(DOCUMENT, oid) and matches(SHA256, digest), "reviewed-entry")
    return reviewed


def matrix_hash(target_specs, sources, reviewed=None):
    """Owner-reviewed target/source mapping, without mutable journal facts.

    `reviewed` (object id to attachment SHA-256 from a read-only owner reconciliation)
    is bound only when supplied, so the same pin also pins the comparison.
    """
    reviewed = check_reviewed(reviewed)
    need(type(sources) is list and 0 < len(sources) <= MAX_SOURCES, "source-set")
    matrix = []
    for source in sources:
        fields(source, "locators asset targets journal_object unresolved_create", "source-shape")
        matrix.append({k: source[k] for k in ("locators", "asset", "targets")})
    payload = {"targets": target_specs, "sources": matrix}
    if reviewed:
        payload["reviewed"] = reviewed
    return bytes_hash(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())


def check_binding(pin, manifest_bytes, assets, checkout_sha, image_digest):
    """Recompute data and asset hashes rather than trusting precomputed inputs."""
    fields(pin, "account commit manifest_sha256 assets image_digest matrix_sha256", "package-shape")
    need(matches(NODE, pin["account"]), "package-account")
    need(matches(SHA1, checkout_sha) and pin["commit"] == checkout_sha, "package-commit")
    need(type(image_digest) is str and image_digest.startswith("sha256:")
         and matches(SHA256, image_digest[7:]) and pin["image_digest"] == image_digest,
         "package-image")
    need(type(manifest_bytes) is bytes and pin["manifest_sha256"] == bytes_hash(manifest_bytes),
         "package-manifest")
    need(type(assets) is dict and type(pin["assets"]) is dict
         and len(assets) <= MAX_SOURCES and set(assets) == set(pin["assets"]), "package-assets")
    for k, content in assets.items():
        need(type(k) is str and type(content) is bytes
             and pin["assets"][k] == bytes_hash(content), "package-asset-bytes")


def check_targets(expected, observed):
    """Require the same exact target set, GUID and returned API node before any POST."""
    need(type(expected) is dict and type(observed) is dict and set(expected) == set(observed)
         and 0 < len(expected) <= MAX_TARGETS, "target-set")
    for node, spec in expected.items():
        fields(spec, "guid expected_name", "target-spec")
        live = observed[node]
        fields(live, "guid id matched_expected_name is_alive", "target-response-shape")
        need(matches(NODE, node) and live["id"] == node, "target-node")
        need(matches(GUID, spec["guid"]) and live["guid"] == spec["guid"], "target-guid")
        # The protected reader must match the expected name to the recorded name(s)
        # on this exact returned profile, not copy it unconditionally from the pin.
        name = spec["expected_name"]
        need(type(name) is str and 2 <= len(name.split()) <= 8
             and live["matched_expected_name"] == name, "target-name")
        need(live["is_alive"] is False, "target-not-confirmed-deceased")


def collect_document_listing(read_page, prefix):
    """Read only the account or a pinned target's document list, without following links.

    `read_page` must be the authenticated, paced, no-write reader admitted by the
    protected job. A throttle is allowed to propagate without retry. Even a
    short page does not establish completion without the recorded total, except
    Geni's exact unpaginated empty-list shape.
    """
    need(prefix == "/api/user/uploaded-documents" or (type(prefix) is str and re.fullmatch(
        r"/api/profile-[1-9][0-9]{0,29}/documents", prefix)), "listing-route")
    seen, rows, expected_total = set(), [], None
    for page in range(1, 16):
        route = f"{prefix}?page={page}&per_page=50"
        value = read_page(route)
        need(type(value) is dict and set(value) <= {
            "results", "page", "total_count", "next_page", "next", "prev_page", "previous_page"
        } and type(value.get("results")) is list and len(value["results"]) <= 50,
            "listing-response")
        if page == 1 and value == {"results": []}:
            return {"complete": True, "total": 0, "rows": []}
        count = value.get("total_count")
        if "total_count" in value:
            need(type(count) is int and 0 <= count <= MAX_VISIBLE_DOCUMENTS
                 and (expected_total is None or expected_total == count), "listing-count")
            expected_total = count
        unpaged = page == 1 and set(value) == {"results", "total_count"} and (
            count == len(value["results"]) < 50)
        need(unpaged or (type(value.get("page")) is int and value["page"] == page),
             "listing-page")
        for row in value["results"]:
            need(type(row) is dict and "error" not in row and matches(DOCUMENT, row.get("id"))
                 and row["id"] not in seen, "listing-row-or-drift")
            locator = row.get("source_url", "")
            need(locator == "" or is_locator(locator), "listing-locator")
            seen.add(row["id"])
            # The API surface has no verified attachment-digest field. A reviewed
            # protected attachment reader may enrich these rows; do not guess it.
            rows.append({"id": row["id"], "locator": locator or None, "attachment_sha256": None})
        need(expected_total is None or len(rows) <= expected_total, "listing-count")
        nxt = value.get("next_page")
        need(value.get("next") is None or value["next"] == nxt, "listing-next-conflict")
        if nxt is None or nxt == "":
            need(expected_total is not None and expected_total == len(rows), "listing-incomplete")
            return {"complete": True, "total": expected_total, "rows": rows}
        need(type(nxt) is str and 0 < len(nxt) <= 2048 and len(value["results"]) > 0
             and (expected_total is None or len(rows) < expected_total), "listing-next")
        try:
            u = urlsplit(urljoin("https://www.geni.com" + route, nxt))
            pairs = parse_qsl(u.query, strict_parsing=True)
        except ValueError:
            raise SourceBlocked("listing-next") from None
        need(u.scheme == "https" and u.netloc == "www.geni.com" and u.path == prefix
             and not u.fragment and len(dict(pairs)) == len(pairs)
             and dict(pairs) in ({"page": str(page + 1)}, {"page": str(page + 1), "per_page": "50"}),
             "listing-next")
    raise SourceBlocked("listing-page-bound")


def visible_rows(snapshot):
    """Fail closed on unknown completeness, count mismatches and duplicate IDs.

    The protected adapter must derive the completeness flag by checking the live
    pagination protocol. Do not set it from a short page or a caller assertion.
    """
    fields(snapshot, "complete total rows", "listing-shape")
    rows, total = snapshot["rows"], snapshot["total"]
    need(snapshot["complete"] is True and type(total) is int
         and type(rows) is list and len(rows) == total <= MAX_VISIBLE_DOCUMENTS,
         "listing-incomplete")
    out = {}
    for row in rows:
        fields(row, "id locator attachment_sha256", "listing-row-shape")
        oid, loc, asset = row["id"], row["locator"], row["attachment_sha256"]
        need(matches(DOCUMENT, oid) and oid not in out, "listing-object-id")
        need(loc is None or is_locator(loc), "listing-locator")
        need(asset is None or matches(SHA256, asset), "listing-attachment-digest")
        out[oid] = (loc, asset)
    return out


def one_profile(value):
    need(type(value) is dict and "error" not in value, "profile-response")
    if "results" in value:
        rows = value["results"]
        need(type(rows) is list and len(rows) == 1 and type(rows[0]) is dict, "profile-response")
        value = rows[0]
    need("error" not in value, "profile-response")
    return value


def inspect_package(*, read, name_matches, pin, manifest_bytes, assets, checkout_sha,
                    image_digest, target_specs, sources, reviewed=None):
    """Build the admission result through fixed GET routes and an injected transport.

    The protected workflow must supply a user-authorized, endpoint-bound,
    non-retrying transport and its own recorded-name matcher. No endpoint here
    downloads a file or sends a tag. Limit raw responses to private runtime memory.
    """
    check_binding(pin, manifest_bytes, assets, checkout_sha, image_digest)
    need(type(target_specs) is dict and 0 < len(target_specs) <= MAX_TARGETS,
         "target-set")
    need(pin["matrix_sha256"] == matrix_hash(target_specs, sources, reviewed), "wrong-source-matrix")
    account = one_profile(read("/api/profile?fields=id")).get("id")
    need(account == pin["account"], "wrong-upload-account")
    target_reads = {}
    projection = "id,guid,display_name,name,first_name,middle_name,last_name,maiden_name,is_alive"
    for node, spec in sorted(target_specs.items()):
        fields(spec, "guid expected_name", "target-spec")
        guid, name = spec["guid"], spec["expected_name"]
        need(matches(NODE, node) and matches(GUID, guid) and type(name) is str, "target-spec")
        profile = one_profile(read(f"/api/profile-g{guid}?fields={projection}"))
        target_reads[node] = {"id": profile.get("id"), "guid": profile.get("guid"),
                              "is_alive": profile.get("is_alive"),
                              "matched_expected_name": name if name_matches(profile, name) else None}
        check_targets({node: spec}, {node: target_reads[node]})
    target_documents = {node: collect_document_listing(read, f"/api/{node}/documents")
                        for node in sorted(target_specs)}
    account_documents = collect_document_listing(read, "/api/user/uploaded-documents")
    visible = set(visible_rows(account_documents))
    for documents in target_documents.values():
        visible.update(visible_rows(documents))
    tags = {}
    for oid in sorted({s["journal_object"] for s in sources if matches(DOCUMENT, s["journal_object"])}):
        need(oid in visible, "known-document-not-visible")
        document = one_profile(read(f"/api/{oid}?fields=id,source_url,tags"))
        need(document.get("id") == oid and type(document.get("tags")) is list,
             "document-tag-evidence-missing")
        by_id = [row["locator"] for snap in [account_documents, *target_documents.values()]
                 for row in snap["rows"] if row["id"] == oid]
        need(all(loc == (document.get("source_url") or None) for loc in by_id),
             "conflicting-object-metadata")
        tags[oid] = [tag.removeprefix("https://www.geni.com/api/") if type(tag) is str else tag
                     for tag in document["tags"]]
    return preflight(pin=pin, manifest_bytes=manifest_bytes, assets=assets,
                     checkout_sha=checkout_sha, image_digest=image_digest, account=account,
                     target_specs=target_specs, target_reads=target_reads,
                     account_documents=account_documents, target_documents=target_documents,
                     sources=sources, verified_object_tags=tags, reviewed=reviewed)


def preflight(*, pin, manifest_bytes, assets, checkout_sha, image_digest, account,
              target_specs, target_reads, account_documents, target_documents, sources,
              verified_object_tags=None, reviewed=None):
    check_binding(pin, manifest_bytes, assets, checkout_sha, image_digest)
    need(account == pin["account"], "wrong-upload-account")
    check_targets(target_specs, target_reads)
    need(pin["matrix_sha256"] == matrix_hash(target_specs, sources, reviewed), "wrong-source-matrix")
    reviewed = check_reviewed(reviewed)
    need(type(target_documents) is dict and set(target_documents) == set(target_specs),
         "missing-target-listing")
    per_target = {node: visible_rows(documents) for node, documents in target_documents.items()}
    visible = visible_rows(account_documents)
    for rows in per_target.values():
        for oid, provenance in rows.items():
            if oid in visible:
                need(visible[oid] == provenance, "conflicting-object-metadata")
            visible[oid] = provenance
    need(type(sources) is list and 0 < len(sources) <= MAX_SOURCES, "source-set")
    results, used_locators, used_assets, used_objects, used_targets = [], set(), set(), set(), set()
    if verified_object_tags is None:
        verified_object_tags = {}
    need(type(verified_object_tags) is dict, "document-tag-evidence-shape")
    for slot, source in enumerate(sources, 1):
        fields(source, "locators asset targets journal_object unresolved_create", "source-shape")
        locators, asset, targets = source["locators"], source["asset"], source["targets"]
        known, unresolved = source["journal_object"], source["unresolved_create"]
        need(type(locators) is list and len(locators) <= 8
             and all(is_locator(u) for u in locators) and len(set(locators)) == len(locators),
             "source-locators")
        need(asset is None or (type(asset) is str and asset in assets), "source-asset-pin")
        need(bool(locators) or asset is not None, "source-provenance-missing")
        digest = pin["assets"][asset] if asset is not None else None
        need(not (set(locators) & used_locators) and (digest is None or digest not in used_assets),
             "duplicate-package-source")
        used_locators.update(locators)
        if digest is not None:
            used_assets.add(digest)
        need(type(targets) is list and len(targets) > 0 and all(type(n) is str for n in targets)
             and len(set(targets)) == len(targets) and set(targets) <= set(target_specs),
             "source-target-matrix")
        used_targets.update(targets)
        need(type(unresolved) is bool and (known is None or matches(DOCUMENT, known)),
             "source-journal-binding")
        hits = set()
        unknown_file = False
        for oid, (observed_locator, listed_digest) in visible.items():
            observed_digest = listed_digest or reviewed.get(oid)
            if observed_locator in locators or (digest is not None and observed_digest == digest):
                hits.add(oid)
            elif oid not in reviewed and (observed_locator is None or digest is not None):
                # A different byte hash alone cannot exclude a renamed or re-encoded
                # copy. Only an owner-pinned review of this exact object clears it.
                unknown_file = True
        if len(hits) > 1 or (known is not None and hits != {known}):
            raise SourceBlocked("ambiguous-or-mismatching-document")
        if hits:
            oid = next(iter(hits))
            need(oid not in used_objects, "duplicate-package-object")
            used_objects.add(oid)
            missing = sorted(node for node in targets if oid not in per_target[node])
            # An orphan found after a timeout is a reconciliation decision, not
            # permission to claim the object or send its missing tags.
            action = "REVIEW_EXISTING"
            if known is not None:
                tags = verified_object_tags.get(oid)
                need(type(tags) is list and all(matches(NODE, node) for node in tags)
                     and len(set(tags)) == len(tags), "document-tag-evidence-missing")
                need(all((node in tags) == (oid in per_target[node]) for node in targets),
                     "document-tag-evidence-conflicts")
                action = "REVIEW_MISSING_TAGS" if missing else "VERIFY_EXISTING"
            results.append({"slot": slot, "action": action, "object": oid, "missing": missing})
        elif unresolved:
            raise SourceBlocked("unresolved-create-never-replay")
        elif unknown_file:
            raise SourceBlocked("uncompared-attachment")
        else:
            results.append({"slot": slot, "action": "NEW_CANDIDATE"})
    need(used_targets == set(target_specs), "unused-target-in-evidence")
    # Deliberately an internal exact binding; never attach raw results to a public job.
    receipt = {"pins": pin, "target_specs": target_specs, "target_reads": target_reads,
               "account_documents": visible_rows(account_documents), "profile_documents": per_target,
               "verified_object_tags": verified_object_tags, "sources": sources, "reviewed": reviewed, "results": results}
    return {"binding_sha256": bytes_hash(json.dumps(
        receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()),
        "results": results}

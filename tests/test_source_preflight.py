import copy

import pytest

from geni_uploader.core import source_preflight as p

OWNER = "profile-990001"
TARGET = "profile-990002"
EXTRA = "profile-990003"
URL = "https://example.invalid/archive/document-42"
OTHER = "https://example.invalid/archive/document-43"
ASSET = b"synthetic archive crop"


def listing(*rows):
    return {"complete": True, "total": len(rows), "rows": list(rows)}


def doc(oid="document-86", url=URL, asset=None):
    return {"id": oid, "locator": url, "attachment_sha256": asset}


def fixture():
    manifest = b"synthetic manifest"
    asset_path = "crop.jpg"
    checkout = "a" * 40
    image = "sha256:" + "b" * 64
    target_specs = {TARGET: {"guid": "992", "expected_name": "Test Person"}}
    target_reads = {TARGET: {"guid": "992", "id": TARGET,
                              "matched_expected_name": "Test Person", "is_alive": False}}
    pin = {"account": OWNER, "commit": checkout, "image_digest": image,
           "manifest_sha256": p.bytes_hash(manifest), "assets": {asset_path: p.bytes_hash(ASSET)}}
    source = {"locators": [URL], "asset": asset_path, "targets": [TARGET],
              "journal_object": None, "unresolved_create": False}
    pin["matrix_sha256"] = p.matrix_hash(target_specs, [source])
    return {"pin": pin, "manifest_bytes": manifest, "assets": {asset_path: ASSET},
            "checkout_sha": checkout, "image_digest": image, "account": OWNER,
            "target_specs": target_specs, "target_reads": target_reads,
            "account_documents": listing(), "target_documents": {TARGET: listing()},
            "sources": [source]}


@pytest.mark.parametrize("bad", [None, True, 0, "false"])
def test_whole_batch_stops_if_additional_target_not_confirmed_deceased(bad):
    f = fixture()
    f["target_specs"][EXTRA] = {"guid": "993", "expected_name": "Other Person"}
    f["target_reads"][EXTRA] = {"id": EXTRA, "guid": "993", "is_alive": bad,
                               "matched_expected_name": "Other Person"}
    f["target_documents"][EXTRA] = listing()
    f["sources"][0]["targets"].append(EXTRA)
    with pytest.raises(p.SourceBlocked, match="target-not-confirmed-deceased"):
        p.preflight(**f)


@pytest.mark.parametrize("field,value,reason", [
    ("id", EXTRA, "target-node"), ("guid", "993", "target-guid"),
    ("matched_expected_name", "Different Person", "target-name"),
])
def test_exact_profile_response(field, value, reason):
    f = fixture()
    f["target_reads"][TARGET][field] = value
    with pytest.raises(p.SourceBlocked, match=reason):
        p.preflight(**f)


@pytest.mark.parametrize("field,value,reason", [
    ("account", EXTRA, "wrong-upload-account"),
    ("checkout_sha", "c" * 40, "package-commit"),
    ("image_digest", "sha256:" + "c" * 64, "package-image"),
    ("manifest_bytes", b"different manifest", "package-manifest"),
    ("assets", {"crop.jpg": b"different asset"}, "package-asset-bytes"),
])
def test_no_cross_package_evidence(field, value, reason):
    f = fixture()
    f[field] = value
    with pytest.raises(p.SourceBlocked, match=reason):
        p.preflight(**f)


@pytest.mark.parametrize("listing_key", ["account_documents", "target_documents"])
def test_incomplete_pagination_blocks_new_and_known_object(listing_key):
    f = fixture()
    result = dict(listing(doc()), complete=True, total=2)
    if listing_key == "target_documents":
        f[listing_key][TARGET] = result
    else:
        f[listing_key] = result
    with pytest.raises(p.SourceBlocked, match="listing-incomplete"):
        p.preflight(**f)


def test_duplicate_across_title_or_untagged_account_is_never_new():
    f = fixture()
    f["account_documents"] = listing(doc())  # title not part of the evidence contract
    assert p.preflight(**f)["results"] == [
        {"slot": 1, "action": "REVIEW_EXISTING", "object": "document-86", "missing": [TARGET]}]


def test_file_only_exact_bytes_match_but_unknown_or_reencoded_bytes_block():
    f = fixture()
    f["account_documents"] = listing(doc(url=None, asset=p.bytes_hash(ASSET)))
    assert p.preflight(**f)["results"][0]["action"] == "REVIEW_EXISTING"
    f["account_documents"] = listing(doc(url=None, asset=p.bytes_hash(b"other encoding")))
    with pytest.raises(p.SourceBlocked, match="uncompared-attachment"):
        p.preflight(**f)
    f["account_documents"] = listing(doc(url=None, asset=None))
    with pytest.raises(p.SourceBlocked, match="uncompared-attachment"):
        p.preflight(**f)


def test_known_object_repair_excludes_verified_tags_and_never_creates():
    f = fixture()
    f["sources"][0].update(journal_object="document-86", unresolved_create=True)
    f["account_documents"] = listing(doc())
    f["verified_object_tags"] = {"document-86": []}
    assert p.preflight(**f)["results"][0]["action"] == "REVIEW_MISSING_TAGS"
    f["target_documents"][TARGET] = listing(doc())
    with pytest.raises(p.SourceBlocked, match="document-tag-evidence-conflicts"):
        p.preflight(**f)
    f["verified_object_tags"]["document-86"] = [TARGET]
    assert p.preflight(**f)["results"][0]["action"] == "VERIFY_EXISTING"
    assert p.preflight(**f)["results"][0]["missing"] == []


def test_unknown_timeout_blocks_even_when_both_complete_listings_are_empty():
    f = fixture()
    f["sources"][0]["unresolved_create"] = True
    with pytest.raises(p.SourceBlocked, match="unresolved-create-never-replay"):
        p.preflight(**f)


def test_conflicting_or_multiple_candidates_block():
    f = fixture()
    f["account_documents"] = listing(doc(), doc("document-87"))
    with pytest.raises(p.SourceBlocked, match="ambiguous-or-mismatching-document"):
        p.preflight(**f)
    f["account_documents"] = listing(doc())
    f["target_documents"][TARGET] = listing(doc(url=OTHER))
    with pytest.raises(p.SourceBlocked, match="conflicting-object-metadata"):
        p.preflight(**f)


def test_source_to_profile_matrix_is_pinned_independently_of_manifest_bytes():
    f = fixture()
    f["sources"][0]["locators"] = [OTHER]
    with pytest.raises(p.SourceBlocked, match="wrong-source-matrix"):
        p.preflight(**f)


def test_new_candidate_binds_exact_pin_and_results():
    f = fixture()
    result = p.preflight(**f)
    assert result["results"] == [{"slot": 1, "action": "NEW_CANDIDATE"}]
    assert p.preflight(**copy.deepcopy(f)) == result
    f["account_documents"] = listing(doc())
    assert p.preflight(**f)["binding_sha256"] != result["binding_sha256"]


@pytest.mark.parametrize("change,reason", [
    ("no-total", "listing-incomplete"), ("drift", "listing-row-or-drift"),
    ("bad-next", "listing-next"), ("truncated", "listing-incomplete"),
])
def test_listing_fetches_only_canonical_pages_and_requires_terminal_count(change, reason):
    prefix = "/api/user/uploaded-documents"
    first = {"results": [{"id": "document-1", "source_url": URL}],
             "page": 1, "next_page": "?page=2"}
    second = {"results": [{"id": "document-2"}], "page": 2, "total_count": 2}
    if change == "no-total":
        second.pop("total_count")
    if change == "drift":
        second["results"][0]["id"] = "document-1"
    if change == "bad-next":
        first["next_page"] = prefix + "?page=3"
    if change == "truncated":
        second["total_count"] = 3
    calls = []

    def read(path):
        calls.append(path)
        assert path == f"{prefix}?page={len(calls)}&per_page=50"
        return (first, second)[len(calls) - 1]

    with pytest.raises(p.SourceBlocked, match=reason):
        p.collect_document_listing(read, prefix)
    assert len(calls) == (1 if change == "bad-next" else 2)


def test_empty_or_total_bound_pagination_is_complete_and_file_only_stays_unknown():
    prefix = f"/api/{TARGET}/documents"
    assert p.collect_document_listing(lambda _: {"results": []}, prefix) == listing()
    data = {"results": [{"id": "document-1"}], "total_count": 1}
    assert p.collect_document_listing(lambda _: data, prefix) == listing(doc("document-1", url=None))


def test_prewrite_throttle_never_retries_or_fetches_next_listing_page():
    from geni_uploader.client.upload import ThrottledError

    calls = []

    def read(path):
        calls.append(path)
        raise ThrottledError("synthetic 429")

    with pytest.raises(ThrottledError):
        p.collect_document_listing(read, "/api/user/uploaded-documents")
    assert len(calls) == 1


@pytest.mark.parametrize("denied_at", ["account", "deceased", "listing", None])
def test_inspection_orders_reads_and_fails_before_broader_access(denied_at):
    f = fixture()
    arguments = {k: f[k] for k in ("pin", "manifest_bytes", "assets", "checkout_sha",
                                    "image_digest", "target_specs", "sources")}
    calls = []

    def read(path):
        calls.append(path)
        if path == "/api/profile?fields=id":
            return {"id": EXTRA if denied_at == "account" else OWNER}
        if path.startswith("/api/profile-g992?fields="):
            return {"id": TARGET, "guid": "992", "display_name": "Test Person",
                    "is_alive": None if denied_at == "deceased" else False}
        if path == f"/api/{TARGET}/documents?page=1&per_page=50":
            return {"results": [], "page": 1} if denied_at == "listing" else {"results": []}
        if path == "/api/user/uploaded-documents?page=1&per_page=50":
            return {"results": []}
        raise AssertionError("unexpected protected read")

    def name_matches(profile, expected):
        return profile["display_name"] == expected

    if denied_at is None:
        assert p.inspect_package(read=read, name_matches=name_matches, **arguments)["results"] == [
            {"slot": 1, "action": "NEW_CANDIDATE"}]
    else:
        with pytest.raises(p.SourceBlocked):
            p.inspect_package(read=read, name_matches=name_matches, **arguments)
    assert len(calls) == {"account": 1, "deceased": 2, "listing": 3, None: 4}[denied_at]


def test_listing_digest_alone_never_clears_an_unreviewed_document():
    f = fixture()
    f["account_documents"] = listing(doc("document-87", url="https://example.invalid/o",
                                         asset=p.bytes_hash(b"other encoding")))
    with pytest.raises(p.SourceBlocked, match="uncompared-attachment"):
        p.preflight(**f)


def with_reviewed(f, reviewed):
    f["reviewed"] = reviewed
    f["pin"]["matrix_sha256"] = p.matrix_hash(f["target_specs"], f["sources"], reviewed)
    return f


def test_pinned_owner_comparison_admits_file_with_unrelated_existing_documents():
    f = fixture()
    other = "document-87"
    f["account_documents"] = listing(doc(other, url="https://example.invalid/other", asset=None))
    with pytest.raises(p.SourceBlocked, match="uncompared-attachment"):
        p.preflight(**f)
    with_reviewed(f, {other: p.bytes_hash(b"different bytes")})
    assert p.preflight(**f)["results"] == [{"slot": 1, "action": "NEW_CANDIDATE"}]


def test_pinned_comparison_cannot_cover_a_document_added_after_review():
    f = fixture()
    f["account_documents"] = listing(doc("document-87", url=None, asset=None),
                                     doc("document-88", url=None, asset=None))
    with_reviewed(f, {"document-87": p.bytes_hash(b"different bytes")})
    with pytest.raises(p.SourceBlocked, match="uncompared-attachment"):
        p.preflight(**f)


def test_pinned_comparison_matching_content_is_a_duplicate_never_new():
    f = fixture()
    f["account_documents"] = listing(doc("document-87", url=None, asset=None))
    with_reviewed(f, {"document-87": p.bytes_hash(ASSET)})
    assert p.preflight(**f)["results"][0]["action"] == "REVIEW_EXISTING"


def test_comparison_is_part_of_the_pinned_matrix():
    f = fixture()
    f["account_documents"] = listing(doc("document-87", url=None, asset=None))
    with_reviewed(f, {"document-87": p.bytes_hash(b"different bytes")})
    f["reviewed"] = {"document-87": p.bytes_hash(b"another claim")}
    with pytest.raises(p.SourceBlocked, match="wrong-source-matrix"):
        p.preflight(**f)
    for bad in ({"document-0": "a" * 64}, {"document-87": "XYZ"}, ["document-87"]):
        with pytest.raises(p.SourceBlocked, match="reviewed"):
            p.matrix_hash(f["target_specs"], f["sources"], bad)

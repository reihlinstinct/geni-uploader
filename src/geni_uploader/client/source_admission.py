"""Protected document-only PLAN/RUN adapter. The caller owns workflow approval."""

from pathlib import Path

from geni_uploader.core import source_preflight as p


def upload_candidates(*, config, manifest_path, manifest, status, state, checkout_sha,
                      image_digest, read, name_matches):
    p.need(type(config) is dict and set(config) in ({"pin", "targets", "sources"},
                                                  {"pin", "targets", "sources", "reviewed"}),
           "strict-config-shape")
    targets, specs = config["targets"], config["sources"]
    p.need(type(targets) is dict and type(specs) is list and 0 < len(specs) <= p.MAX_SOURCES
           and 0 < len(targets) <= p.MAX_TARGETS, "strict-config-shape")
    p.need(type(state) is dict and type(state.get('uploaded')) is list
           and type(state.get('uncertain', [])) is list and type(state.get('pending', {})) is dict,
           'state-shape')
    data = Path(manifest_path)
    parent = data.resolve().parent
    by_guid = {}
    for node, spec in targets.items():
        p.fields(spec, "guid expected_name", "target-spec")
        guid = spec["guid"]
        p.need(p.matches(p.NODE, node) and p.matches(p.GUID, guid) and guid not in by_guid,
               "target-spec")
        by_guid[guid] = node
    configured = {}
    for target in manifest["targets"]:
        guid = str(target["profile_id"])
        p.need(guid in by_guid and guid not in configured and not target.get("photos"),
               "manifest-target")
        p.need(target["expect_name"] == targets[by_guid[guid]]["expected_name"], "manifest-name")
        configured[guid] = target
    p.need(set(configured) == set(by_guid), "manifest-target-set")
    assets, sources, records, keys = {}, [], [], set()
    for guid, target in configured.items():
        for item in target.get("documents") or []:
            slot = len(sources)
            p.need(slot < len(specs), "manifest-source-count")
            spec = specs[slot]
            p.fields(spec, "locators asset targets", "manifest-source-spec")
            extra = [str(x) for x in item.get("also_tag") or []]
            p.need(all(x in by_guid for x in extra), "manifest-tag-target")
            p.need(spec["targets"] == [by_guid[guid], *(by_guid[x] for x in extra)],
                   "manifest-tag-target")
            p.need(type(spec["locators"]) is list and (item.get("source_url") in spec["locators"]
                   if item.get("source_url") else not spec["locators"]), "manifest-locator")
            path = item.get("file")
            local = None
            if path:
                try:
                    local = Path(path).resolve().relative_to(parent).as_posix()
                except ValueError as e:
                    raise p.SourceBlocked("manifest-asset") from e
                assets[local] = Path(path).read_bytes()
            p.need(spec["asset"] == local, "manifest-asset")
            key = f"{guid}:documents:{item['title']}"
            p.need(key not in keys, 'duplicate-journal-key')
            keys.add(key)
            old = status["items"].get(key, {})
            pending = state.get("pending", {}).get(key, {})
            p.need(type(old) is dict and type(pending) is dict and (not old or not pending or old == pending),
                   "journal-conflict")
            entry = old or pending
            oid = entry.get("object_id")
            if oid is not None:
                p.need(type(oid) is str and p.matches(p.DOCUMENT, "document-" + oid), "journal-object")
            guarded = (key in status['items'] or key in state.get('pending', {})
                       or key in state.get('uncertain', []) or key in state.get('uploaded', []))
            sources.append(dict(spec, journal_object="document-" + oid if oid else None,
                                unresolved_create=guarded))
            records.append((guid, item, key))
    p.need(len(sources) == len(specs), "manifest-source-count")
    # Reject a possibly renamed uncertain source elsewhere in this journal.
    p.need(not (set(status['items']) - keys or set(state.get('pending', {})) - keys
                or set(state.get('uncertain', [])) - keys or set(state['uploaded']) - keys),
           'unmatched-package-journal')
    verdict = p.inspect_package(read=read, name_matches=name_matches, pin=config["pin"],
                                manifest_bytes=data.read_bytes(), assets=assets,
                                checkout_sha=checkout_sha, image_digest=image_digest,
                                target_specs=targets, sources=sources,
                                reviewed=config.get("reviewed"))
    p.need(all(row["action"] in {"NEW_CANDIDATE", "VERIFY_EXISTING"} for row in verdict["results"]),
           "existing-document-reconciliation-required")
    if any(row['action'] == 'NEW_CANDIDATE' for row in verdict['results']):
        p.need(len(records) == 1, 'protected-new-write-is-one-source-only')
    admitted = {guid: [] for guid in configured}
    resume = []
    for (guid, item, key), result in zip(records, verdict["results"], strict=True):
        if result["action"] == "NEW_CANDIDATE":
            admitted[guid].append(item)
        else:
            resume.append((guid, item, key))
    return (dict(manifest, targets=[dict(t, documents=admitted[g]) for g, t in configured.items()]),
            verdict, {guid: node.removeprefix('profile-') for guid, node in by_guid.items()},
            resume)

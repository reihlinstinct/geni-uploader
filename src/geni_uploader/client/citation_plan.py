"""Offline citation plan. Read-only diagnostic; no browser, network, login or secrets.

Combines a validated citation manifest with one operator-supplied
citation_ui_check schema1 observation per item and classifies each item with a
fixed vocabulary:

  ready               the observation shows the citation dialog with exactly
                      one matching fact row with one Value and one Note control
  stopped:<reason>    challenge, login, restricted, layout or
                      invalid_observation
  mismatch            the observation identity does not equal the manifest
                      profile and document GUIDs

A "ready" result is a diagnostic only. It does not authorize a write, prove
edit permission, or prove a citation exists. This module never writes to any
service, never fills a form, and never echoes manifest or observation values.
"""
import argparse
import json
import os
import sys

from geni_uploader.client import citation_manifest, citation_ui_check

_REASON = {"challenge": "challenge",
           "login_required": "login",
           "restricted": "restricted",
           "unsupported_layout": "layout",
           "invalid_observation": "invalid_observation"}


def plan(manifest_data, observations_dir):
    """Classify each manifest item in manifest order against its observation."""
    citation_manifest.validate(manifest_data)
    results = []
    for item in manifest_data["items"]:
        path = os.path.join(observations_dir, item["id"] + ".json")
        try:
            observation = citation_ui_check.load(path)
        except (ValueError, OSError):
            results.append({"id": item["id"], "status": "stopped",
                            "reason": "invalid_observation"})
            continue
        outcome = citation_ui_check.check(observation,
                                          item["expect"]["profile_guid"],
                                          item["expect"]["document_guid"])
        status = outcome["status"]
        if status == "controls_observed":
            results.append({"id": item["id"], "status": "ready", "reason": None})
        elif status == "identity_mismatch":
            results.append({"id": item["id"], "status": "mismatch", "reason": None})
        else:
            results.append({"id": item["id"], "status": "stopped",
                            "reason": _REASON[status]})
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--observations", required=True,
                        help="directory with one <item id>.json observation per item")
    parser.add_argument("--output", help="optional report path, created mode 0600, "
                                         "never overwriting an existing file")
    args = parser.parse_args(argv)
    try:
        results = plan(citation_manifest.load(args.manifest), args.observations)
    except citation_manifest.ManifestError as exc:
        print("citation-plan: invalid manifest (%s)" % exc, file=sys.stderr)
        return 2
    for row in results:
        if row["status"] == "stopped":
            print("citation-plan %s: stopped:%s" % (row["id"], row["reason"]))
        else:
            print("citation-plan %s: %s" % (row["id"], row["status"]))
    if args.output:
        fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"schema": 1, "results": results}, stream, sort_keys=True)
            stream.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

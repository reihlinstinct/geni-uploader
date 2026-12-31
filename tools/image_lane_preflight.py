"""Check frozen legacy release and exact-ref strict no-push evidence offline.

This never builds, publishes, reads a registry, or creates a release descriptor.
The strict check compares supplied native receipt bytes to local Git objects. It
cannot authenticate a hosted receipt or its source signature; the reviewer must
establish those separately before supplying the exact revision/tree and hashes.
"""
from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
from pathlib import Path

import image_descriptor
import image_provenance as ip

# None means the descriptor names its own build root, the way the publisher
# guard now works: a fixed revision blocks every release after the first
# rebuild. Tests pin a specific revision through this name.
LEGACY_ENGINE_REVISION = None
LEGACY_DESCRIPTOR = Path("docs/image-release.json")
LEGACY_RUNNER = Path("src/geni_uploader/runners/protected_source_approval.py")


def check_legacy(root: Path) -> list[str]:
    """The historical bytes are fixed; both production legacy consumers are current."""
    descriptor = root / LEGACY_DESCRIPTOR
    revision = LEGACY_ENGINE_REVISION or ip.load_descriptor(descriptor)["engine_revision"]
    notes = ip.check(root, descriptor, frozen_context_revision=revision)
    runner = ast.parse((root / LEGACY_RUNNER).read_text(encoding="utf-8"))
    pins = [statement.value for statement in runner.body if isinstance(statement, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "IMAGE" for target in statement.targets)]
    if (len(pins) != 1 or not isinstance(pins[0], ast.Constant)
            or pins[0].value != ip.load_descriptor(descriptor)["image"]):
        raise ip.ProvenanceError("protected legacy executor pin differs from the descriptor")
    return notes


def git(root: Path, *args: str) -> bytes:
    result = subprocess.run(["git", "--no-replace-objects", "-C", str(root), *args], check=False, capture_output=True)
    if result.returncode:
        raise ip.ProvenanceError("required exact Git object is unavailable")
    return result.stdout


def check_strict_candidate(root: Path, revision: str, tree: str, receipt: str) -> dict:
    if not ip.REVISION_RE.fullmatch(revision) or not ip.REVISION_RE.fullmatch(tree):
        raise ip.ProvenanceError("strict candidate revision and tree must be full 40-hex IDs")
    if git(root, "cat-file", "-t", revision).strip() != b"commit":
        raise ip.ProvenanceError("strict candidate ref is not a commit")
    if git(root, "rev-parse", "--verify", f"{revision}^{{tree}}").decode().strip() != tree:
        raise ip.ProvenanceError("strict candidate tree differs from the receipt binding")
    dockerfile = git(root, "show", f"{revision}:Dockerfile")
    copies, entrypoint = ip.dockerfile_layout(dockerfile.decode("utf-8"))
    if not copies or copies.get(entrypoint) != "entrypoint.sh":
        raise ip.ProvenanceError("strict candidate COPY/ENTRYPOINT contract is not satisfied")
    hashes = image_descriptor.parse_hashes(receipt, sorted(copies))
    for destination, source in sorted(copies.items()):
        if hashes[destination] != ip.sha256_bytes(git(root, "show", f"{revision}:{source}")):
            raise ip.ProvenanceError(f"strict candidate baked bytes differ for {destination}")
    return {"status": "strict_candidate_no_push_inventory_only", "source_revision": revision,
            "source_tree": tree, "dockerfile_sha256": ip.sha256_bytes(dockerfile),
            "receipt_sha256": ip.sha256_bytes(receipt.encode()), "matched_destinations": len(hashes)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    lanes = parser.add_subparsers(dest="lane", required=True)
    lanes.add_parser("legacy")
    strict = lanes.add_parser("strict-candidate")
    strict.add_argument("--revision", required=True)
    strict.add_argument("--tree", required=True)
    strict.add_argument("--baked-hashes", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.lane == "legacy":
            notes = check_legacy(args.root)
            print("legacy frozen build provenance: OK; both legacy image pins checked")
            for note in notes:
                print(note)
        else:
            receipt = args.baked_hashes.read_bytes().decode("utf-8")
            print(json.dumps(check_strict_candidate(args.root, args.revision, args.tree, receipt), sort_keys=True))
    except (ip.ProvenanceError, OSError, SyntaxError, UnicodeError) as exc:
        reason = str(exc) if isinstance(exc, ip.ProvenanceError) else "required local evidence cannot be read"
        print(f"image lane preflight: FAIL: {reason}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Verify the vendored media taxonomy has not drifted from its recorded source digest."""

import json
from hashlib import sha256
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = ROOT / "src" / "common" / "media_taxonomy"
VENDORED_FILE = PACKAGE_DIR / "media-taxonomy.json"
SOURCE_RECORD = PACKAGE_DIR / "source.json"

assert VENDORED_FILE.is_file(), f"vendored media taxonomy is missing: {VENDORED_FILE}"
assert SOURCE_RECORD.is_file(), f"media taxonomy source record is missing: {SOURCE_RECORD}"

source = json.loads(SOURCE_RECORD.read_text())
for key in ("repository", "commit", "path", "vendored_as", "sha256"):
    assert key in source, f"source.json is missing required key: {key}"
assert len(source["commit"]) == 40, "source.json commit must be a full 40-character SHA"
assert source["vendored_as"] == "src/common/media_taxonomy/media-taxonomy.json"

actual_digest = sha256(VENDORED_FILE.read_bytes()).hexdigest()
assert actual_digest == source["sha256"], (
    f"vendored media taxonomy digest drift: expected {source['sha256']} (recorded in "
    f"source.json for {source['repository']}@{source['commit']}), got {actual_digest}. "
    "Re-vendor the file from the design repository and update source.json."
)

print(f"media taxonomy digest verified: {actual_digest} ({source['repository']}@{source['commit']})")

# The contract digest: the SHA-256 of design's v1/contract.sha256 manifest, which lists the
# vocabulary, both schemas and every conformance fixture. Every fixture this repository replays
# must match its manifest line, and every fixture the manifest lists must be vendored.
contract = source.get("contract")
assert contract, "source.json must record the design contract digest under 'contract'"
for key in ("commit", "path", "vendored_as", "sha256"):
    assert key in contract, f"source.json contract is missing required key: {key}"
assert len(contract["commit"]) == 40, "contract commit must be a full 40-character SHA"

MANIFEST = ROOT / contract["vendored_as"]
FIXTURE_DIR = MANIFEST.parent
assert MANIFEST.is_file(), f"vendored contract manifest is missing: {MANIFEST}"
contract_digest = sha256(MANIFEST.read_bytes()).hexdigest()
assert contract_digest == contract["sha256"], (
    f"contract digest drift: expected {contract['sha256']} (source.json), got {contract_digest}. "
    "Re-vendor contract.sha256 and every listed fixture from design, then update source.json."
)

listed_fixtures: set[str] = set()
for line in MANIFEST.read_text().splitlines():
    digest, _, name = line.partition("  ")
    if name.startswith("fixtures/"):
        target = FIXTURE_DIR / name.removeprefix("fixtures/")
        listed_fixtures.add(target.name)
        assert target.is_file(), f"fixture listed by the contract is not vendored: {name}"
        assert sha256(target.read_bytes()).hexdigest() == digest, f"vendored fixture differs from the contract: {name}"
    elif name == "media-taxonomy.json":
        assert digest == source["sha256"], "contract lists a different vocabulary digest than source.json"

vendored_fixtures = {p.name for p in FIXTURE_DIR.glob("*.json")}
assert vendored_fixtures == listed_fixtures, (
    f"vendored fixtures differ from the contract: extra={sorted(vendored_fixtures - listed_fixtures)} "
    f"missing={sorted(listed_fixtures - vendored_fixtures)}"
)

print(f"media contract digest verified: {contract_digest} ({len(listed_fixtures)} fixtures)")

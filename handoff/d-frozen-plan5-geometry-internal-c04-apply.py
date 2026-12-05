"""Re-encode the tracked test fixture on a clean worktree; ships no capture data."""
from pathlib import Path
import copy
import hashlib
import json
import subprocess

root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
fixture = root / "tests/contracts/fixtures/legacy_plan5_geometry.json"
loader = root / "tests/contracts/test_support/legacy_plan5_geometry.py"


def require(path, digest):
    text = path.read_text(encoding="utf-8")
    if hashlib.sha256(text.encode()).hexdigest() != digest:
        raise SystemExit(f"unexpected preimage: {path}")
    return text


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


original = require(fixture, "e256a6b62efa70f6ba46f762183567534b8b999788610a41efc0f633598c8deb")
loader_text = require(loader, "7e3ec3696142f9d8ed877599f22fdbb96c5d2ea4189d71d6d35a5c23b15cdf2b")
body = json.loads(original)
payload = body["payload"]
geometry_sha = "9eb2ae1c3dc0d8f9a559f125b0a55aab3a662fe6fc037d30d63feaeb6a04ff77"
assert body["schema_version"] == 1
assert hashlib.sha256(canonical(payload)).hexdigest() == body["payload_sha256"] == geometry_sha
assembly, compiled = payload["assembly"], payload["compiled"]
assert set(assembly) == {"components_resolved", "composition_plan"}
assert canonical(assembly["components_resolved"]) == canonical(compiled["components_resolved"])
assert canonical(assembly["composition_plan"]) == canonical(compiled["frontend_geometry"]["composition_plan"])
before = canonical(payload)
body["schema_version"] = 2
del payload["assembly"]
restored = {"assembly": {
    "components_resolved": copy.deepcopy(compiled["components_resolved"]),
    "composition_plan": copy.deepcopy(compiled["frontend_geometry"]["composition_plan"]),
}, **payload}
assert canonical(restored) == before

changes = (
    ("import hashlib", "from copy import deepcopy\nimport hashlib"),
    ("def load_legacy_geometry_payload():",
     f'_GEOMETRY_PAYLOAD_SHA256 = "{geometry_sha}"\n\n\ndef load_legacy_geometry_payload():'),
    ("fixture['schema_version'] != 1", "fixture['schema_version'] != 2"),
    ("    payload = fixture['payload']\n    raw", """    # The recorded assembly repeated these exact values from its compiled
    # snapshot. Restore independent inputs without running any compiler.
    compiled = fixture['payload']['compiled']
    assembly = {
        'components_resolved': deepcopy(compiled['components_resolved']),
        'composition_plan': deepcopy(compiled['frontend_geometry']['composition_plan']),
    }
    payload = {'assembly': assembly, **fixture['payload']}
    raw"""),
    ("    if hashlib.sha256(raw).hexdigest() != fixture['payload_sha256']:",
     """    if (fixture['payload_sha256'] != _GEOMETRY_PAYLOAD_SHA256
            or hashlib.sha256(raw).hexdigest() != _GEOMETRY_PAYLOAD_SHA256):"""),
)
for old, new in changes:
    if old not in loader_text:
        raise SystemExit(f"unexpected loader section: {old}")
    loader_text = loader_text.replace(old, new, 1)
fixture.write_bytes((json.dumps(body, sort_keys=True, indent=2) + "\n").encode())
loader.write_bytes(loader_text.encode())

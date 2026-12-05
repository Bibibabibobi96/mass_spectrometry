# D4: historical transport fixture, exact 3d1c17f

Formal tip verified via GitHub compare: `3d1c17f3657eaced5b3f7f07d58dbe59faba81f0`, task ref ahead 0. No commercial tools or Repository gate run.

## Scope and application

Run the following standalone Python 3.11 script from an exact isolated checkout. It writes one complete unified patch to stdout and does not change the checkout. Redirect stdout outside it and run `git apply --check <generated.patch>`, then `git apply <generated.patch>` in the same isolated checkout after checking SHA-256 `73cdb6387ecee465d8806414b357e10763bd05b648e55b81c87c4e5fa5bfdfea`. Verified generation and whitespace-strict apply-check against exact 3d1c. Carrier only; do not merge. No command in this carrier runs any gate. Do not apply over unrelated catalog WIP. Review tracked delta before committing; the three paths are fixture JSON, private test loader, and Changed catalog only. This notes package contains source commands only, not archived fixture bytes.

- Before JSON: 13,307 lines, 435,849 B, SHA256 `0fb1ca54cb955cf9758633a7619ebf052b8a2e3ea7fd38c8baf891e402ff5304`.
- After JSON: 8,952 lines, 298,635 B, SHA256 `4f41cafce2d9f83ca91bd096d2c214fbf1508de2f262406322424aa3aed87e00`.
- The archived payload canonical SHA remains `ca8861f2f1ab29264b676bad1325357025810e98d08e96de3b5e038280dbc132`. Expansion reproduced every original record byte, dict and array order, type and all five consumer cases. Unknown names reject, separate results do not share mutation. No production, scientific values or historical oracle generator changed.
- 4 focused read-only A/B tests passed both sides using actual current assertions (retired author rejected, fine-window bounds, archived group data, forged binding rejected). The scoped candidate A/B injected only the reconstructed fixture bytes into the loader read, rather than modifying the original test tree. Broader Program/IOB/pulse and native/Windows are not validated by this proof.
- Catalog A/B PowerShell 7 matched exact 1 contract + 4 Assembly modules on either file alone and both combined. Existing broad assembly_contracts stage also matches the loader via tests/assembly/ and is intentionally unchanged. Patch introduces no exclusions/whitelist.
- Compatible with MR `b9ee956896893c4fd1fc18938fc931d31f2a9b04dce9d06ae888296155a22340`: catalog hunks reproduce identical bytes in either order. The generator is intentionally guarded to emit against 3d's pristine catalog; the generated patch can be applied before or after MR. The earlier merged field-geometry fixture is excluded; this saves 4,355 JSON physical lines, adds 25 test loader lines and 51 catalog lines (net −4,279 across three files, no new file).

```python
"""One-time lossless transport witness reduction on exact D 95a0 bytes."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path


OLD = '0fb1ca54cb955cf9758633a7619ebf052b8a2e3ea7fd38c8baf891e402ff5304'
NEW = '4f41cafce2d9f83ca91bd096d2c214fbf1508de2f262406322424aa3aed87e00'


def encode(record):
    return json.dumps(record, indent=2, sort_keys=True, allow_nan=False)


def overlapping(a, b):
    return a[:len(b)] == b or b[:len(a)] == a


def transform(original):
    if sha256(original).hexdigest() != OLD:
        raise ValueError('unexpected original historical witness bytes')
    record = json.loads(original)
    payload = record['payload']
    groups = defaultdict(list)

    def visit(value, path):
        if not isinstance(value, (dict, list)) or not value:
            return
        serialized = encode(value)
        if len(serialized.splitlines()) >= 16:
            groups[serialized].append(path)
        children = value.items() if isinstance(value, dict) else enumerate(value)
        for key, child in children:
            visit(child, (*path, key))

    def at(path):
        parent = payload
        for key in path:
            parent = parent[key]
        return parent

    visit(payload, ())
    reserved = []
    while True:
        candidates = []
        for serialized, paths in groups.items():
            free = [p for p in paths if not any(overlapping(p, q) for q in reserved)]
            if len(free) > 1:
                benefit = (len(free) - 1) * (len(serialized.splitlines()) - 3)
                candidates.append((benefit, free))
        if not candidates:
            break
        _, free = max(candidates, key=lambda match: match[0])
        reserved.extend(free)
        donor, *references = free
        for path in references:
            at(path[:-1])[path[-1]] = {'$subtree': '/'.join(map(str, donor))}
    reduced = (encode(record) + '\n').encode()
    if sha256(reduced).hexdigest() != NEW:
        raise ValueError('unexpected reduced historical witness bytes')
    return reduced


import difflib
import subprocess
import sys

json_path = Path("tests/fixtures/single_reflection_historical/legacy_transport.json")
loader_path = Path("tests/assembly/single_reflection/test_support/legacy_transport.py")
catalog_path = Path("tools/repository/gate_catalog.json")
if sha256(catalog_path.read_bytes()).hexdigest() != "d8f733aad3c5af732dca397697ffe47e788ba184332b00746e0de52bc6194f4c":
    raise ValueError("unexpected catalog preimage; generate before composing the MR patch")
if subprocess.check_output(["git", "hash-object", str(loader_path)], text=True).strip() != "741208569bb9d229f6590591d62f37b7c39c7444":
    raise ValueError("unexpected loader preimage")
original = json_path.read_bytes()
reduced = transform(original)
fixture_patch = "".join(difflib.unified_diff(
    original.decode().splitlines(keepends=True),
    reduced.decode().splitlines(keepends=True),
    f"a/{json_path.as_posix()}",
    f"b/{json_path.as_posix()}",
))
loader_patch = "diff --git a/tests/assembly/single_reflection/test_support/legacy_transport.py b/tests/assembly/single_reflection/test_support/legacy_transport.py\nindex 7412085..b78d145 100644\n--- a/tests/assembly/single_reflection/test_support/legacy_transport.py\n+++ b/tests/assembly/single_reflection/test_support/legacy_transport.py\n@@ -5,13 +5,38 @@ import json\n from pathlib import Path\n \n \n+RECORD_SHA256 = '0fb1ca54cb955cf9758633a7619ebf052b8a2e3ea7fd38c8baf891e402ff5304'\n PAYLOAD_SHA256 = 'ca8861f2f1ab29264b676bad1325357025810e98d08e96de3b5e038280dbc132'\n \n \n+\n+def _expand_subtrees(node, frozen_payload):\n+    \"\"\"Expand fixture-local references to complete, non-reference subtrees.\"\"\"\n+    if isinstance(node, dict):\n+        if node.keys() == {'$subtree'}:\n+            target = frozen_payload\n+            for part in node['$subtree'].split('/'):\n+                target = target[int(part) if isinstance(target, list) else part]\n+            return copy.deepcopy(target)\n+        return {key: _expand_subtrees(value, frozen_payload) for key, value in node.items()}\n+    if isinstance(node, list):\n+        return [_expand_subtrees(value, frozen_payload) for value in node]\n+    return node\n+\n+\n+def _decode_frozen_record(record):\n+    payload = record['payload']\n+    record = dict(record, payload=_expand_subtrees(payload, payload))\n+    exact_bytes = (json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + '\\n').encode()\n+    if hashlib.sha256(exact_bytes).hexdigest() != RECORD_SHA256:\n+        raise ValueError('historical transport witness record identity differs')\n+    return record\n+\n+\n def load_transport_case(name):\n     \"\"\"Decode one recorded case; callers receive independent mutable test inputs.\"\"\"\n     path = Path(__file__).resolve().parents[4] / 'tests/fixtures/single_reflection_historical/legacy_transport.json'\n-    record = json.loads(path.read_text(encoding='utf-8'))\n+    record = _decode_frozen_record(json.loads(path.read_text(encoding='utf-8')))\n     if record['schema_version'] != 1 or record['role'] != 'historical_single_reflection_transport_witness':\n         raise ValueError('unsupported historical transport witness')\n     payload = record['payload']\n"
catalog_patch = "--- a/tools/repository/gate_catalog.json\n+++ b/tools/repository/gate_catalog.json\n@@ -1052,6 +1052,14 @@\n         {\n           \"exact\": \"tests/contracts/test_particle_physics.py\",\n           \"reason\": \"physical_constant_test_changed\"\n+        },\n+        {\n+          \"exact\": \"tests/fixtures/single_reflection_historical/legacy_transport.json\",\n+          \"reason\": \"legacy_transport_witness_changed\"\n+        },\n+        {\n+          \"exact\": \"tests/assembly/single_reflection/test_support/legacy_transport.py\",\n+          \"reason\": \"legacy_transport_witness_changed\"\n         }\n       ],\n       \"command\": {\n@@ -3463,6 +3471,22 @@\n             ],\n             \"modules\": [\n               \"tests/contracts/test_installed_scientific_core.py\"\n+            ],\n+            \"dependency_profile\": \"locked\"\n+          },\n+          {\n+            \"matches\": [\n+              {\n+                \"exact\": \"tests/fixtures/single_reflection_historical/legacy_transport.json\",\n+                \"reason\": \"legacy_transport_witness_changed\"\n+              },\n+              {\n+                \"exact\": \"tests/assembly/single_reflection/test_support/legacy_transport.py\",\n+                \"reason\": \"legacy_transport_witness_changed\"\n+              }\n+            ],\n+            \"modules\": [\n+              \"tests/contracts/test_simion_frontend_projection.py\"\n             ],\n             \"dependency_profile\": \"locked\"\n           }\n@@ -4669,6 +4693,14 @@\n         {\n           \"exact\": \"src/msplatform/adapters/simion/resources/rf_drive.lua\",\n           \"reason\": \"installed_shared_simion_resource_consumer_changed\"\n+        },\n+        {\n+          \"exact\": \"tests/fixtures/single_reflection_historical/legacy_transport.json\",\n+          \"reason\": \"legacy_transport_witness_changed\"\n+        },\n+        {\n+          \"exact\": \"tests/assembly/single_reflection/test_support/legacy_transport.py\",\n+          \"reason\": \"legacy_transport_witness_changed\"\n         }\n       ],\n       \"command\": {\n@@ -5211,6 +5243,25 @@\n               }\n             ],\n             \"modules\": [\"tests/execution/test_dependencies.py\"],\n+            \"dependency_profile\": \"locked\"\n+          },\n+          {\n+            \"matches\": [\n+              {\n+                \"exact\": \"tests/fixtures/single_reflection_historical/legacy_transport.json\",\n+                \"reason\": \"legacy_transport_witness_changed\"\n+              },\n+              {\n+                \"exact\": \"tests/assembly/single_reflection/test_support/legacy_transport.py\",\n+                \"reason\": \"legacy_transport_witness_changed\"\n+              }\n+            ],\n+            \"modules\": [\n+              \"tests/assembly/single_reflection/test_single_reflection_geometry.py\",\n+              \"tests/assembly/single_reflection/test_single_reflection_iob_verifier.py\",\n+              \"tests/assembly/single_reflection/test_single_reflection_program.py\",\n+              \"tests/assembly/single_reflection/test_single_reflection_pulse.py\"\n+            ],\n             \"dependency_profile\": \"locked\"\n           }\n         ]\n"
sys.stdout.buffer.write((fixture_patch + loader_patch + catalog_patch).encode())
```

## Assembly duplication separate from this change

Exact d8e0 actual Repository PlanOnly + discovery established 53 Assembly modules in both old assembly_contracts and canonical instrument_assembly; 484 observed method identities in 51 importable files matched across both (2 baseline import errors). Instrument Assembly includes 21 execution modules not owned by old Assembly. Single-owner candidate handed off at `ce66ae79144daef72db3f46416859ddf7778b9db:handoff/d-d8e0-assembly-gate-single-owner.md`; requires re-pin at latest separately. Preserve all former unique trigger populations, ordinary single-file Changed scope and all non-Assembly stages; no old owner alias and no scientific test deletion. Currently formal still contains both owners.

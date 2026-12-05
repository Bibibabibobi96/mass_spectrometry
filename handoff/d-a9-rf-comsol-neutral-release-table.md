## COMSOL RF wire reads the neutral particle-table codec

Base `a9df298f82f5a4db7adbc257d334effd3063ba2a`. Extract patch between diff fences, include final LF, SHA-256 `94664087c10b21142a10cb8536789359e07286b8ed7bb1818f4acdaba9939fa6`. Apply only source/test patch; do not merge handoff branch. Four paths; source reader/writer code is moved into `io`, not forked. The current particle-release receipt layer retains deterministic identity validation and unchanged current stable consumer API. COMSOL adapter reads the neutral codec directly, so it no longer imports the particle generator package. Existing private vendor wire CSV remains exactly as required; no new default CSV. Does not modify RF PowerShell or scientific boundary rules.

Verification: 28 focused source tests, installed ordinary wheel -I detached real wire CLI and release/metrics 11/11, three old versus new particle families (Halton, continuous, MT19937) with exact same Parquet bytes and native vendor CSV; verified old installed data cold read on current candidate. Bad SHA, wrong metadata, tamper, non-current input refuse. Existing unchanged unrelated platform-rounding expectations are not claimed pass. This removes one concrete edge yielding three warnings; does not close all boundary diagnostics. No native solver or full Repository.

```diff
--- a/src/msplatform/adapters/comsol/rf_source_wire.py
+++ b/src/msplatform/adapters/comsol/rf_source_wire.py
@@ -8,7 +8,7 @@
 from tempfile import NamedTemporaryFile
 
 from msplatform.io.file_identity import file_sha256
-from msplatform.particle_release.state_table import CANONICAL_COLUMNS, read_release_state_table
+from msplatform.io.release_state_table import CANONICAL_COLUMNS, read_release_state_table
 
 
 def materialize_rf_source_wire(
--- /dev/null
+++ b/src/msplatform/io/release_state_table.py
@@ -0,0 +1,66 @@
+"""Exact Parquet codec for ordered solver-neutral release-state rows."""
+
+from __future__ import annotations
+
+import math
+from pathlib import Path
+from typing import Any, Mapping, Sequence
+
+import pyarrow as pa
+import pyarrow.parquet as pq
+
+from msplatform.io.file_identity import file_sha256
+
+CANONICAL_COLUMNS = (
+    "particle_id", "birth_time_s", "x_mm", "y_mm", "z_mm", "vx_m_s",
+    "vy_m_s", "vz_m_s", "mass_amu", "charge_state",
+)
+_INTEGER_COLUMNS = {"particle_id", "charge_state"}
+RELEASE_STATE_TABLE_FORMAT = "release_state_parquet_v1"
+_SCHEMA = pa.schema(
+    [pa.field(name, pa.int64() if name in _INTEGER_COLUMNS else pa.float64(), nullable=False)
+     for name in CANONICAL_COLUMNS],
+    metadata={b"msplatform.table": RELEASE_STATE_TABLE_FORMAT.encode("ascii")},
+)
+
+
+def _validate_rows(rows: Sequence[Mapping[str, Any]]) -> None:
+    seen: set[int] = set()
+    for row in rows:
+        if set(row) != set(CANONICAL_COLUMNS) or any(
+            type(row[name]) is not int or not -(2**63) <= row[name] < 2**63
+            if name in _INTEGER_COLUMNS else type(row[name]) is not float or not math.isfinite(row[name])
+            for name in CANONICAL_COLUMNS
+        ):
+            raise ValueError("release state-table row differs from canonical numeric types")
+        pid = row["particle_id"]
+        if pid <= 0 or pid in seen or row["charge_state"] == 0 or row["mass_amu"] <= 0:
+            raise ValueError("release state-table row has invalid particle identity or species")
+        seen.add(pid)
+
+
+def _require_path(path: Path) -> None:
+    if path.suffix != ".parquet":
+        raise ValueError("current release state tables require a .parquet file")
+
+
+def write_release_state_table(path: Path, states: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
+    _require_path(path)
+    _validate_rows(states)
+    path.parent.mkdir(parents=True, exist_ok=True)
+    pq.write_table(pa.Table.from_pylist(list(states), schema=_SCHEMA), path)
+    return dict(path=str(path.resolve()), bytes=path.stat().st_size, sha256=file_sha256(path),
+                columns=list(CANONICAL_COLUMNS), format=RELEASE_STATE_TABLE_FORMAT)
+
+
+def read_release_state_table(path: Path) -> list[dict[str, Any]]:
+    _require_path(path)
+    try:
+        table = pq.ParquetFile(path).read()
+    except (OSError, pa.ArrowInvalid) as error:
+        raise ValueError("release state-table is unreadable") from error
+    if not table.schema.equals(_SCHEMA, check_metadata=True):
+        raise ValueError("release state-table schema differs from its canonical schema")
+    rows = table.to_pylist()
+    _validate_rows(rows)
+    return rows
--- a/src/msplatform/particle_release/state_table.py
+++ b/src/msplatform/particle_release/state_table.py
@@ -1,29 +1,29 @@
-"""One typed table and identity binding for newly materialized release states."""
+"""Logical identity and receipt verification for exact release-state tables."""
+
 from __future__ import annotations
 
 import hashlib
 import json
-import math
 from pathlib import Path
 from typing import Any, Mapping, Sequence
 
-import pyarrow as pa
-import pyarrow.parquet as pq
-
 from msplatform.io.file_identity import file_sha256
-
-CANONICAL_COLUMNS = (
-    "particle_id", "birth_time_s", "x_mm", "y_mm", "z_mm", "vx_m_s",
-    "vy_m_s", "vz_m_s", "mass_amu", "charge_state",
-)
-_INTEGER_COLUMNS = {"particle_id", "charge_state"}
-RELEASE_STATE_TABLE_FORMAT = "release_state_parquet_v1"
-_SCHEMA = pa.schema(
-    [pa.field(name, pa.int64() if name in _INTEGER_COLUMNS else pa.float64(), nullable=False)
-     for name in CANONICAL_COLUMNS],
-    metadata={b"msplatform.table": RELEASE_STATE_TABLE_FORMAT.encode("ascii")},
+from msplatform.io.release_state_table import (
+    CANONICAL_COLUMNS,
+    RELEASE_STATE_TABLE_FORMAT,
+    read_release_state_table,
+    write_release_state_table,
 )
 
+__all__ = [
+    "CANONICAL_COLUMNS",
+    "RELEASE_STATE_TABLE_FORMAT",
+    "read_release_state_table",
+    "release_state_identity",
+    "verify_release_state_table",
+    "write_release_state_table",
+]
+
 
 def release_state_identity(states: Sequence[Mapping[str, Any]]) -> dict[str, str]:
     def digest(value: Any) -> str:
@@ -34,48 +34,6 @@
             "canonical_states_sha256": digest(list(states))}
 
 
-def _validate_rows(rows: Sequence[Mapping[str, Any]]) -> None:
-    seen: set[int] = set()
-    for row in rows:
-        if set(row) != set(CANONICAL_COLUMNS) or any(
-            type(row[name]) is not int or not -(2**63) <= row[name] < 2**63
-            if name in _INTEGER_COLUMNS else type(row[name]) is not float or not math.isfinite(row[name])
-            for name in CANONICAL_COLUMNS
-        ):
-            raise ValueError("release state-table row differs from canonical numeric types")
-        pid = row["particle_id"]
-        if pid <= 0 or pid in seen or row["charge_state"] == 0 or row["mass_amu"] <= 0:
-            raise ValueError("release state-table row has invalid particle identity or species")
-        seen.add(pid)
-
-
-def _require_path(path: Path) -> None:
-    if path.suffix != ".parquet":
-        raise ValueError("current release state tables require a .parquet file")
-
-
-def write_release_state_table(path: Path, states: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
-    _require_path(path)
-    _validate_rows(states)
-    path.parent.mkdir(parents=True, exist_ok=True)
-    pq.write_table(pa.Table.from_pylist(list(states), schema=_SCHEMA), path)
-    return dict(path=str(path.resolve()), bytes=path.stat().st_size, sha256=file_sha256(path),
-                columns=list(CANONICAL_COLUMNS), format=RELEASE_STATE_TABLE_FORMAT)
-
-
-def read_release_state_table(path: Path) -> list[dict[str, Any]]:
-    _require_path(path)
-    try:
-        table = pq.ParquetFile(path).read()
-    except (OSError, pa.ArrowInvalid) as error:
-        raise ValueError("release state-table is unreadable") from error
-    if not table.schema.equals(_SCHEMA, check_metadata=True):
-        raise ValueError("release state-table schema differs from its canonical schema")
-    rows = table.to_pylist()
-    _validate_rows(rows)
-    return rows
-
-
 def verify_release_state_table(
     record: Any, states: Sequence[Mapping[str, Any]], *, base_dir: Path | None = None,
 ) -> None:
--- a/tests/components/rf_multipole_ion_optics/analysis/test_comsol_rf_source_wire.py
+++ b/tests/components/rf_multipole_ion_optics/analysis/test_comsol_rf_source_wire.py
@@ -4,6 +4,8 @@
 
 import csv
 
+import subprocess
+import sys
 import tempfile
 import unittest
 from pathlib import Path
@@ -73,3 +75,41 @@
                 self.assertRaisesRegex(ValueError, "changed while materializing"):
             wire.materialize_rf_source_wire(source, digest, target)
         assert sorted(self.root.iterdir()) == [source]
+
+    def test_wire_cold_import_has_no_release_authoring_dependency(self):
+        source, _, digest = make_source(self.root)
+        target = self.root / "private-wire.csv"
+        package_parent = Path(wire.__file__).resolve().parents[3]
+        bootstrap = """
+import importlib.abc
+from pathlib import Path
+import sys
+class DisallowAuthoring(importlib.abc.MetaPathFinder):
+    def find_spec(self, fullname, *args):
+        if fullname == "msplatform.particle_release" or fullname.startswith("msplatform.particle_release."):
+            raise ImportError("release authoring is not an adapter dependency")
+sys.meta_path.insert(0, DisallowAuthoring())
+sys.path.insert(0, sys.argv[1])
+from msplatform.adapters.comsol import rf_source_wire
+assert Path(rf_source_wire.__file__).resolve().is_relative_to(Path(sys.argv[1]))
+rf_source_wire.materialize_rf_source_wire(Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]))
+"""
+        result = subprocess.run(
+            [sys.executable, "-I", "-B", "-c", bootstrap, str(package_parent),
+             str(source), digest, str(target)],
+            cwd=self.root, capture_output=True, text=True, timeout=30,
+        )
+        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
+        self.assertEqual(target.read_bytes().splitlines()[1].split(b",")[0], str(2**53 + 1).encode("ascii"))
+
+    def test_valid_hash_is_not_authority_for_an_invalid_parquet_schema(self):
+        import pyarrow.parquet as pq
+
+        source, _, _ = make_source(self.root)
+        with pq.ParquetFile(source) as parquet:
+            table = parquet.read()
+        pq.write_table(table.replace_schema_metadata({b"msplatform.table": b"wrong_version"}), source)
+        target = self.root / "private-wire.csv"
+        with self.assertRaisesRegex(ValueError, "schema differs"):
+            wire.materialize_rf_source_wire(source, file_sha256(source), target)
+        self.assertEqual(list(self.root.iterdir()), [source])
```

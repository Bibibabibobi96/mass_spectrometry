# OA three-zone current resolved record owner

Exact clean formal `5573ebac785641f4a8d756edb04a18557ade6e95`. Public source schemas, ownership emission, direct consumers, test fixtures and two matching active docs only. No scientific parameters, file assets, protected results or solver changes. Current v3 owner is assembly/instrument_assembly and strict readers reject old resolved v2; genuine ownerless v1 working point and archived cold readers are unchanged. Public current working-point and 250/300 phase physics/provenance parity independently verified; Linux root checked published working-point before/after and ten typed negatives, and 27 software methods passed with on-disk diagnostic byte guards in place of Windows-only deny-write (not native proof). Genuine Windows installed CLI and locking tests are still required. Raw patch is 23,080 B SHA-256 `99ff7d05818ff08a01b299e38a5341666b1f6737120020fd4e47183a79238875`. Do not merge this carrier. No local Repository or commercial solve authorization.

```diff
diff --git a/src/msplatform/applications/oa_three_zone_design.py b/src/msplatform/applications/oa_three_zone_design.py
index b954ff9e90c5ae83e416d82e8f4bfce3a0c2c7ec..003c978515a4a653eccdf041a44c874105fa28be 100644
--- a/src/msplatform/applications/oa_three_zone_design.py
+++ b/src/msplatform/applications/oa_three_zone_design.py
@@ -4,6 +4,7 @@ import json
 from pathlib import Path
 from typing import Any
 from msplatform.contracts.machine_contracts import load_json, validate_schema
+from msplatform.contracts.oa_three_zone_design import validate_resolved_design
 from msplatform.io.file_identity import guarded_file_identity
 from msplatform.io.manifest_records import file_record
 from msplatform.inputs.oa_ideal_selection import capture_ideal_selection
@@ -41,7 +42,7 @@ def _write_author_json(document,output_path):
 
 
 def _write_resolved_design(design,output_path):
-    validate_schema(design,'oa_three_zone_resolved_design.schema.json')
+    validate_resolved_design(design)
     return _write_author_json(design,output_path)
 
 
diff --git a/src/msplatform/assembly/models/oa_tof/physical_control.py b/src/msplatform/assembly/models/oa_tof/physical_control.py
index af19e0fe9e0d1b2f6b1ec8dd26814ca4f82d59ec..f68355987aa0e84804f819ecef3c303f9b27b975 100644
--- a/src/msplatform/assembly/models/oa_tof/physical_control.py
+++ b/src/msplatform/assembly/models/oa_tof/physical_control.py
@@ -12,13 +12,12 @@ from hashlib import sha256
 import json
 import math
 from typing import Any, Mapping, Sequence
-from msplatform.contracts.machine_contracts import validate_schema
+from msplatform.contracts.oa_three_zone_design import validate_resolved_design
 from msplatform.assembly.models.oa_tof.paired_control_derivative import C3_SCALES as CONTROL_SCALES
 
 ELECTRODES = ("repeller", "intermediate1", "intermediate2", "exit")
 MOVABLE_PLANES = ("intermediate2", "exit")
 REFLECTRON_CONTROLS = ("u_r1_v", "f_r2_v_per_mm")
-RESOLVED_DESIGN_SCHEMA = "oa_three_zone_resolved_design.schema.json"
 
 
 def _canonical_sha256(value: object) -> str:
@@ -91,14 +90,7 @@ class LinearControlRequest:
 
 
 def _base_values(base: Mapping[str, Any]) -> tuple[dict[str, float], dict[str, float], dict[str, float]]:
-    validate_schema(dict(base), RESOLVED_DESIGN_SCHEMA)
-    if (
-        type(base.get("schema_version")) is not int
-        or base["schema_version"] != 2
-        or base.get("role") != "oa_tof_three_zone_resolved_design"
-        or base.get("scientific_qualification") != "not_granted"
-    ):
-        raise ValueError("linear physical control local control requires a three-zone unqualified design input")
+    validate_resolved_design(base)
     topology = base.get("accelerator_topology")
     if not isinstance(topology, Mapping) or topology.get("topology_id") != "three_zone_accelerator_ideal_v1":
         raise ValueError("linear physical control local control resolved design topology differs")
diff --git a/src/msplatform/assembly/models/oa_tof/three_zone_resolved_design.py b/src/msplatform/assembly/models/oa_tof/three_zone_resolved_design.py
index 9240a79129e36a8555dccd3bf05bc2de7ee6d505..fe4cff35af01d36f7b4fcd12ac3a769ca439cacb 100644
--- a/src/msplatform/assembly/models/oa_tof/three_zone_resolved_design.py
+++ b/src/msplatform/assembly/models/oa_tof/three_zone_resolved_design.py
@@ -7,13 +7,12 @@ from scipy.optimize import root
 from msplatform.assembly.models.oa_tof.ideal_acceptance_theory import axial_time_coefficients
 from msplatform.assembly.models.oa_tof.ideal_source_comparison import IdealWorkingPoint, NumericalSourceSpec
 from typing import Any, Mapping
-from msplatform.contracts.machine_contracts import validate_schema
+from msplatform.contracts.oa_three_zone_design import resolved_design_identity, validate_resolved_design
 from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import (
     AffineSource, OuterGeometry, derive_three_zone_state,
 )
 from msplatform.assembly.models.oa_tof.ideal_time_of_flight import InnerSolution, ReflectronGeometry, compute_time_derivatives
 
-OUTPUT_SCHEMA = "oa_three_zone_resolved_design.schema.json"
 
 def _finite_float(value: Any, *, label: str) -> float:
     if isinstance(value, bool):
@@ -82,10 +81,7 @@ def derive_working_point_design(author, *, author_record):
     intermediate1_z = intermediate2_z - state.zone2_length_mm
     repeller_z = intermediate1_z - state.zone1_length_mm
     result = {
-        "schema_version": 2,
-        "role": "oa_tof_three_zone_resolved_design",
-        "project_id": "single_reflection_oa_tof_mass_analyzer",
-        "scientific_qualification": "not_granted",
+        **resolved_design_identity(),
         "derivation_method": "EXPLICIT_WORKING_POINT_V2",
         "working_point": author_record,
         "source_identity": {
@@ -135,7 +131,7 @@ def derive_working_point_design(author, *, author_record):
             "real-field scientific_qualification, manufacturing scientific_qualification, or Formal promotion."
         ),
     }
-    validate_schema(result, OUTPUT_SCHEMA)
+    validate_resolved_design(result)
     return result
 
 
@@ -195,10 +191,7 @@ def derive_selected_ideal_design(
     if source["center_x_mm"] >= d1:
         raise ValueError("selected source center is outside the first accelerator zone")
     result = {
-        "schema_version": 2,
-        "role": "oa_tof_three_zone_resolved_design",
-        "project_id": "single_reflection_oa_tof_mass_analyzer",
-        "scientific_qualification": "not_granted",
+        **resolved_design_identity(),
         "derivation_method": f"IDEAL_ACCEPTANCE_{int(total_length_mm)}MM_SELECTED_POINT_V2",
         "campaign": {"campaign_id": f"ideal_acceptance_{int(total_length_mm)}mm", "file": dict(configuration_record)},
         "ideal_acceptance_evidence": {
@@ -245,7 +238,7 @@ def derive_selected_ideal_design(
         },
         "claim_limit": f"Exploration-only {total_length_mm:g} mm ideal-field selected point. Square and cylindrical real fields, collection, numerical convergence, and Formal qualification remain unverified.",
     }
-    validate_schema(result, OUTPUT_SCHEMA)
+    validate_resolved_design(result)
     return result
 
 def _nearest_grid(value: float, grid: float) -> float:
@@ -372,7 +365,7 @@ def realize_ideal_design_grid(base, configuration, reference, *, axial_grid_z_mm
         f"{axial_grid_z_mm:g} mm axial grid. Square and cylindrical real fields, collection, "
         "numerical convergence, and Formal qualification remain unverified."
     )
-    validate_schema(result, OUTPUT_SCHEMA)
+    validate_resolved_design(result)
     return result
 
 def _topology(
diff --git a/src/msplatform/components/single_reflection_oa_tof/docs/ANALYSIS.md b/src/msplatform/components/single_reflection_oa_tof/docs/ANALYSIS.md
index a43ebdd9b473a380db8da271362bb67de3c62d56..29f81db95f459d34de2f8d2df11785545f539fba 100644
--- a/src/msplatform/components/single_reflection_oa_tof/docs/ANALYSIS.md
+++ b/src/msplatform/components/single_reflection_oa_tof/docs/ANALYSIS.md
@@ -61,7 +61,8 @@ separate evidence boundaries.
 科学条件、授权与各阶段原始历史资料见 [三区理论与结果边界](theory/three_zone_accelerator_ideal_theory.md#8-理想场计算与研究依据)。
 
 用 `msplatform oa-three-zone-design --working-point <point.json> --output <design.json>` 从明确的源、尺寸、
-内根和反射镜参数生成三区布局使用的 v2 设计文件。设计包含来源身份、三区各平面和反射器数据。
+内根和反射镜参数生成三区布局使用的 v3 设计文件，由 `instrument_assembly` 发布。
+文件保留来源身份、三区各平面和反射器数据；现行读入口拒绝旧 v2，也不会自动转换。
 后续场和粒子计算各自提交明确请求并由 Store 记录。
 
 跨项目finite-interval布局只能把四个物理相空间量、源宽和一级长度作为request传给项目公共
diff --git a/src/msplatform/components/single_reflection_oa_tof/docs/theory/three_zone_accelerator_ideal_theory.md b/src/msplatform/components/single_reflection_oa_tof/docs/theory/three_zone_accelerator_ideal_theory.md
index 7d6774094f3362d767caea129500f1f6512d0c29..31a5eed507337a090d41e9f4fab8b77e24f2f0c5 100644
--- a/src/msplatform/components/single_reflection_oa_tof/docs/theory/three_zone_accelerator_ideal_theory.md
+++ b/src/msplatform/components/single_reflection_oa_tof/docs/theory/three_zone_accelerator_ideal_theory.md
@@ -116,7 +116,7 @@ $\ell_1,\ell_{23},\lambda$ 和第一段压降作为受控外层离散域；这
 `accelerator_stage1/accelerator_stage2`、`repeller/grid1/grid2`及 `accel1/accel2`；其中现有
 `grid2` 是双区出口，不是三区新增中间边界。
 
-`msplatform oa-three-zone-design --working-point FILE --output FILE` 将显式已选工作点转换为 v2 resolved design。
+`msplatform oa-three-zone-design --working-point FILE --output FILE` 将显式已选工作点转换为 v3 resolved design，发布归属为 `instrument_assembly`。
 作者输入写明源、外层尺寸、选定内根和反射镜。参考[工作点输入](../../config/experiments/three_zone_working_point.json)。
 integration region-field schema v2只在显式
 `three_zone_accelerator_ideal_v1`拓扑下接受三区region/plane/field；电极拓扑注册表保持旧双区
diff --git a/src/msplatform/components/single_reflection_oa_tof/layout.py b/src/msplatform/components/single_reflection_oa_tof/layout.py
index c673b4dc4054103d6aa3ee8d5fa213a6ebe2e379..83299f4b8642e044d92a61ba5b077366ef4629c0 100644
--- a/src/msplatform/components/single_reflection_oa_tof/layout.py
+++ b/src/msplatform/components/single_reflection_oa_tof/layout.py
@@ -7,6 +7,7 @@ import copy
 import math
 from typing import Any
 from msplatform.contracts.machine_contracts import ContractError, validate_schema
+from msplatform.contracts.oa_three_zone_design import validate_resolved_design
 from .design_compilation import compile_design_overrides, derive_accelerator_outer_envelope_min_z, derive_shield_bounds
 from .finite_interval_design_compiler import compile_finite_interval_oatof_design
 
@@ -68,21 +69,9 @@ def _compile_three_zone_design(
 ) -> tuple[dict[str, Any], dict[str, Any]]:
     """Map one hash-bound three-zone design into the layout surface."""
 
-    if (
-        type(design.get("schema_version")) is not int or design["schema_version"] != 2
-        or design.get("role") != "oa_tof_three_zone_resolved_design"
-        or design.get("scientific_qualification") != "not_granted"
-        or design.get("derivation_method") not in {
-            "EXPLICIT_WORKING_POINT_V2",
-            "IDEAL_ACCEPTANCE_250MM_SELECTED_POINT_V2",
-            "IDEAL_ACCEPTANCE_250MM_GRID_REALIZED_V2",
-            "IDEAL_ACCEPTANCE_300MM_SELECTED_POINT_V2",
-            "IDEAL_ACCEPTANCE_300MM_GRID_REALIZED_V2",
-        }
-        or set(design_binding) != {"path", "sha256"}
-    ):
-        raise ContractError("three-zone design identity is invalid")
-    validate_schema(design, "oa_three_zone_resolved_design.schema.json")
+    validate_resolved_design(design)
+    if set(design_binding) != {"path", "sha256"}:
+        raise ContractError("three-zone design binding is invalid")
     identities = design.get("identities", {})
     expected_identities = {
         "topology_id": profile["topology_id"],
diff --git a/src/msplatform/contracts/oa_three_zone_design.py b/src/msplatform/contracts/oa_three_zone_design.py
new file mode 100644
index 0000000000000000000000000000000000000000..cd3697c5c40beb8ae6529f69019ef552a967ecfe
--- /dev/null
+++ b/src/msplatform/contracts/oa_three_zone_design.py
@@ -0,0 +1,27 @@
+"""Current unqualified OA–TOF design identity, independent of solver and Store."""
+
+from collections.abc import Mapping
+from typing import Any
+
+from msplatform.contracts.machine_contracts import ContractError, validate_schema
+
+RESOLVED_DESIGN_SCHEMA = "oa_three_zone_resolved_design.schema.json"
+RESOLVED_DESIGN_VERSION = 3
+
+
+def resolved_design_identity() -> dict[str, int | str]:
+    """Identity of a new assembly-owned design; not a physical composition ID."""
+    return {
+        "schema_version": RESOLVED_DESIGN_VERSION,
+        "role": "oa_tof_three_zone_resolved_design",
+        "owner_kind": "assembly",
+        "owner_id": "instrument_assembly",
+        "scientific_qualification": "not_granted",
+    }
+
+
+def validate_resolved_design(document: Mapping[str, Any]) -> None:
+    """Admit only the current complete design; archived v2 is not normalized."""
+    if type(document.get("schema_version")) is not int or document["schema_version"] != RESOLVED_DESIGN_VERSION:
+        raise ContractError("OA three-zone resolved design requires integer schema_version 3")
+    validate_schema(dict(document), RESOLVED_DESIGN_SCHEMA)
diff --git a/src/msplatform/contracts/schemas/oa_three_zone_resolved_design.schema.json b/src/msplatform/contracts/schemas/oa_three_zone_resolved_design.schema.json
index 691098c086abf5c8317a814b2fe17777337d9696..4437546c40047e4b9e411940b9b383f881e5e62d 100644
--- a/src/msplatform/contracts/schemas/oa_three_zone_resolved_design.schema.json
+++ b/src/msplatform/contracts/schemas/oa_three_zone_resolved_design.schema.json
@@ -7,7 +7,8 @@
   "required": [
     "schema_version",
     "role",
-    "project_id",
+    "owner_kind",
+    "owner_id",
     "scientific_qualification",
     "derivation_method",
     "source_identity",
@@ -19,13 +20,16 @@
   ],
   "properties": {
     "schema_version": {
-      "const": 2
+      "const": 3
     },
     "role": {
       "const": "oa_tof_three_zone_resolved_design"
     },
-    "project_id": {
-      "const": "single_reflection_oa_tof_mass_analyzer"
+    "owner_kind": {
+      "const": "assembly"
+    },
+    "owner_id": {
+      "const": "instrument_assembly"
     },
     "scientific_qualification": {
       "const": "not_granted"
diff --git a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_bounded_physical_control_pool.py b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_bounded_physical_control_pool.py
index aae488b36c72678fde9dfd57c6f0cc6eba07d244..630baf54d35a26ea67269945dcefe662a00bb211 100644
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_bounded_physical_control_pool.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_bounded_physical_control_pool.py
@@ -151,8 +151,13 @@ class BoundedPhysicalControlPoolTests(unittest.TestCase):
             derive_bounded_control_pool(current_design(), request)
 
     def test_retired_active_design_is_refused_without_schema_alias(self):
+        old = _retired_design()
+        with self.assertRaisesRegex(ValueError, "integer schema_version 3"):
+            derive_bounded_control_pool(old, _request())
+        forged = {key: value for key, value in old.items() if key != "project_id"}
+        forged.update(schema_version=3, owner_kind="assembly", owner_id="instrument_assembly")
         with self.assertRaisesRegex(ValueError, "T5_FROZEN_PRIMARY_AND_BRANCH_V2|t5_evidence"):
-            derive_bounded_control_pool(_retired_design(), _request())
+            derive_bounded_control_pool(forged, _request())
 
     def test_order_and_source_are_preserved(self):
         base = current_design()
@@ -179,11 +184,13 @@ class BoundedPhysicalControlPoolTests(unittest.TestCase):
             derive_bounded_control_pool(base, request)
 
     def test_retired_pool_module_cannot_execute(self):
-        import importlib.util, subprocess, sys, tempfile
+        import subprocess, sys, tempfile
         from pathlib import Path
 
+        from tests.test_support.retirement import module_is_retired
+
         name = "msplatform.workflows.oa_tof_design.paper1_j2_candidate_pool"
-        self.assertIsNone(importlib.util.find_spec(name))
+        self.assertTrue(module_is_retired(name))
         with tempfile.TemporaryDirectory() as external:
             result = subprocess.run(
                 [sys.executable, "-I", "-c",
diff --git a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_explicit_three_zone_design.py b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_explicit_three_zone_design.py
index 48d847961494402a7e7dc57649c5e608e1acd131..cef6eefd7a01d847dd81c2fb3b84e68ba9e7c6fc 100644
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_explicit_three_zone_design.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_explicit_three_zone_design.py
@@ -36,6 +36,9 @@ class WorkingPointTests(unittest.TestCase):
         for left,right,key in [('repeller','intermediate1','d1'),('intermediate1','intermediate2','d2'),('intermediate2','exit','d3')]:
             self.assertAlmostEqual(planes[right]-planes[left],lengths[key])
         self.assertEqual(out['scientific_qualification'],'not_granted')
+        self.assertEqual((type(out['schema_version']),out['schema_version'],out['owner_kind'],out['owner_id']),
+                         (int,3,'assembly','instrument_assembly'))
+        self.assertNotIn('project_id',out)
         self.assertNotIn('t5_evidence',out)
         validate_schema(out,'oa_three_zone_resolved_design.schema.json')
 
@@ -61,7 +64,11 @@ class WorkingPointTests(unittest.TestCase):
         command=[sys.executable,'-I','-m','msplatform','oa-three-zone-design','--working-point',str(self.path),'--output',str(output)]
         result=subprocess.run(command,cwd=self.tmp.name,capture_output=True,text=True,encoding='utf-8',timeout=30)
         self.assertEqual(result.returncode,0,result.stdout+result.stderr)
-        self.assertEqual(json.loads(output.read_text(encoding='utf-8'))['derivation_method'],'EXPLICIT_WORKING_POINT_V2')
+        document=json.loads(output.read_text(encoding='utf-8'))
+        self.assertEqual(document['derivation_method'],'EXPLICIT_WORKING_POINT_V2')
+        self.assertEqual((document['schema_version'],document['owner_kind'],document['owner_id']),
+                         (3,'assembly','instrument_assembly'))
+        self.assertNotIn('project_id',document)
         old=subprocess.run([sys.executable,'-I','-m','msplatform','oa-three-zone-design','--campaign',str(self.path),'--t5-receipt',str(self.path),'--output',str(output)],cwd=self.tmp.name,capture_output=True,text=True,encoding='utf-8',timeout=30)
         self.assertNotEqual(old.returncode,0)
 
@@ -81,3 +88,29 @@ class WorkingPointTests(unittest.TestCase):
         old=dict(design,derivation_method='T5_FROZEN_PRIMARY_AND_BRANCH_V2')
         with self.assertRaises(ValueError):
             _compile_three_zone_design(base,profile,old,binding,design_catalog=catalog)
+
+    def test_both_direct_current_readers_reject_old_v2_and_wrong_owner(self):
+        from msplatform.assembly.models.oa_tof.physical_control import _base_values
+        from msplatform.components.single_reflection_oa_tof.layout import _compile_three_zone_design
+        from msplatform.io.file_identity import file_sha256
+
+        cfg=ROOT/'src/msplatform/components/single_reflection_oa_tof/config'
+        base=json.loads((cfg/'resolved_geometry.json').read_bytes())
+        profile=json.loads((cfg/'single_flight_layout_profiles.json').read_bytes())['profiles'][0]
+        catalog=json.loads((cfg/'design_variables.json').read_bytes())
+        output=Path(self.tmp.name)/'bound-resolved.json'
+        design=app.write_working_point_design(self.path,output)
+        binding={'path':str(output),'sha256':file_sha256(output)}
+        def layout(record):
+            return _compile_three_zone_design(base,profile,record,binding,design_catalog=catalog)
+        _base_values(design)
+        layout(design)
+
+        v2={k:v for k,v in design.items() if k not in ('owner_kind','owner_id')}
+        v2.update(schema_version=2,project_id='single_reflection_oa_tof_mass_analyzer')
+        for reader in (_base_values,layout):
+            for bad in (v2,dict(design,schema_version=3.0),
+                        dict(design,owner_kind='component'),dict(design,owner_id='single_reflection_tof'),
+                        dict(design,project_id='single_reflection_oa_tof_mass_analyzer')):
+                with self.subTest(reader=reader.__name__,bad=bad), self.assertRaises(ValueError):
+                    reader(bad)
diff --git a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_ideal_three_zone_design.py b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_ideal_three_zone_design.py
index 0323f4b56200b12e3b58eab1026a2dda1047d3a8..153ff05f865536aa958d294124eb9b1c14c781df 100644
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_ideal_three_zone_design.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_ideal_three_zone_design.py
@@ -219,6 +219,9 @@ class IdealThreeZoneDesignTests(unittest.TestCase):
                 _write_json(self.manifest_path,self.manifest)
                 before={p:p.read_bytes() for p in (self.configuration,self.reference,self.selected,self.manifest_path)}
                 value=compiler.compile_ideal_resolved_design(self.configuration,self.manifest_path,self.selected,total_length_mm=length)
+                self.assertEqual((value['schema_version'],value['owner_kind'],value['owner_id']),
+                                 (3,'assembly','instrument_assembly'))
+                self.assertNotIn('project_id',value)
                 self.assertEqual(sum(value['accelerator_physics']['lengths_mm'].values()),length)
                 self.assertEqual(value['accelerator_topology']['planes_global_z_mm']['exit'],-40.0)
                 self.assertEqual(value['ideal_acceptance_evidence']['selected_result']['sha256'],file_record(self.selected)['sha256'])
diff --git a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_linear_physical_control.py b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_linear_physical_control.py
index e477726e9cf2381399f545a148c45b6e7716a9c3..7fdf31f59d701c3e4d6474441667522e5df91a30 100644
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_linear_physical_control.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_linear_physical_control.py
@@ -102,11 +102,13 @@ class LinearPhysicalControlTests(unittest.TestCase):
             derive_linear_control_family(self.base_design, request)
 
     def test_retired_linear_module_cannot_execute(self):
-        import importlib.util, subprocess, sys, tempfile
+        import subprocess, sys, tempfile
         from pathlib import Path
 
+        from tests.test_support.retirement import module_is_retired
+
         name = "msplatform.workflows.oa_tof_design.paper1_candidate_control"
-        self.assertIsNone(importlib.util.find_spec(name))
+        self.assertTrue(module_is_retired(name))
         with tempfile.TemporaryDirectory() as external:
             result = subprocess.run(
                 [sys.executable, "-I", "-c",
```

# Retire unused paired static helpers

Exact re-verified against `5d7da4592ceb397d12207f794c54bc228325c72e`, one public production file `src/msplatform/assembly/models/oa_tof/paired_static_field.py`, Git blob `10260b27c0fc297028c04332513f3e057c2b97f9` to `96a4b0cf153b0a6af8d0e3204676ed311da36abe`; -52 lines. Remove two uncalled old private definitions only, all live split assembly physical, admission and Store behavior unchanged. Exact A/B 5 passed and 5 same cloud Store rejected path due protected fake `.git` ancestry. Do not waive guards; run original Windows three file suites in a real non-worktree temp root. Test vendor stubs are existing intentional configuration, no actual commercial/native require. Raw patch is 3273 B SHA-256 `cfc75799f682ef4c0a33470df00f360b83275cc37c81e12f8d2710777f95aa6d`; do not merge carrier. No local Repository authorization.

```diff
diff --git a/src/msplatform/assembly/models/oa_tof/paired_static_field.py b/src/msplatform/assembly/models/oa_tof/paired_static_field.py
--- a/src/msplatform/assembly/models/oa_tof/paired_static_field.py
+++ b/src/msplatform/assembly/models/oa_tof/paired_static_field.py
@@ -27,58 +27,6 @@
     if not isinstance(value, dict) or set(value) != set("xyz"):
         raise ValueError("cell_mm_xyz requires x, y, and z")
     return {axis: _finite(value[axis], f"cell_mm_xyz.{axis}", positive=True) for axis in "xyz"}
-
-
-def _local_electrodes(frontend: dict[str, Any]) -> tuple[str, dict[str, Any]]:
-    plan = frontend.get("composition_plan")
-    if not isinstance(plan, dict):
-        raise ValueError("frontend geometry lacks composition_plan")
-    scope = plan.get("scope")
-    components = plan.get("components")
-    if not isinstance(scope, dict) or not isinstance(components, dict):
-        raise ValueError("frontend geometry composition plan is incomplete")
-    instance_ids = scope.get("instance_ids")
-    if not isinstance(instance_ids, list):
-        raise ValueError("frontend geometry scope lacks instance IDs")
-    candidates = [
-        instance_id
-        for instance_id in instance_ids
-        if isinstance(instance_id, str)
-        and isinstance(components.get(instance_id), dict)
-        and components[instance_id].get("component_id") == "single_reflection_oa_tof_mass_analyzer"
-    ]
-    if len(candidates) != 1:
-        raise ValueError("OA-only comparison requires exactly one oaTOF instance in scope")
-    oatof_id = candidates[0]
-    bindings = frontend.get("electrode_bindings")
-    if not isinstance(bindings, dict) or oatof_id not in bindings or not isinstance(bindings[oatof_id], dict):
-        raise ValueError("frontend geometry lacks oaTOF electrode bindings")
-    return oatof_id, bindings[oatof_id]
-
-
-def _on_voltages(electrical: dict[str, Any], bindings: dict[str, Any]) -> dict[str, float]:
-    fixed = {
-        "common_ground": "shield",
-        "accelerator_repeller": "repeller",
-        "accelerator_intermediate_grid_1": "grid1",
-        "accelerator_intermediate_grid_2": "intermediate2",
-        "accelerator_exit_grid": "grid2",
-    }
-    ring_groups = sorted(key for key in bindings if key.startswith("accelerator_ring_"))
-    if any(key not in bindings for key in fixed) or len(bindings) != len(fixed) + len(ring_groups):
-        raise ValueError("OA-only comparison requires the exact three-zone OA electrode bindings")
-    values = electrical["operating_voltages_v"]
-    ids: dict[str, float] = {
-        str(bindings[group]): float(values[role]) for group, role in fixed.items()
-    }
-    ring_values = values["rings"]
-    if len(ring_groups) != len(ring_values):
-        raise ValueError("OA ring binding differs from provider ON voltage projection")
-    ids.update({str(bindings[group]): float(voltage)
-                for group, voltage in zip(ring_groups, ring_values, strict=True)})
-    if len(ids) != len(fixed) + len(ring_groups) or any(not math.isfinite(value) for value in ids.values()):
-        raise ValueError("OA static ON electrode table is invalid")
-    return ids
 
 
 def _validate_grid_dimensions(box: dict[str, float], pitch: dict[str, float]) -> None:
```

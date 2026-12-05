# Retire unreachable OA–TOF whole-layout compiler and duplicate unused frontend fixture wrappers

Exact base d8e0f883aaa05115d5161292e0132ef3b07a0af1. Source-only diff starts at first `diff --git` and ends at EOF including LF, raw SHA-256 `18589624f22a8613942115fe422ad77c98cac367e57c04492d783d496dac97d2`. Do not merge this artifact branch. Changes only existing composite layout.py and frontend_fixtures.py. Apply only after exact preimage/owner checks; does not touch paired custody or the OA v5 tests. Removes 211 net production and 22 test lines, no new files. No live caller references the old full wrapper; its only import was an unused legacy frontend fixture re-export. Explicit three-zone compiler used by the remaining direct test is preserved byte-for-byte; no frozen inputs, numerical tolerances or physical rules changed. Three actual v9 Assembly cases through the current provider resolve with complete electrode groups after removal; old wrapper no longer exists. Same 21 targeted cases base and candidate: exact same 13 errors and 3 platform last-bit failure records, not a clean pass. Runs exposed additional old OA v1/v2 expectations and the Windows write-exclusion primitive, both outside this patch and held for separate scoped validation. No Repository execution, installation claim or commercial solver.

diff --git a/src/msplatform/components/single_reflection_oa_tof/layout.py b/src/msplatform/components/single_reflection_oa_tof/layout.py
index c673b4d..5dba216 100644
--- a/src/msplatform/components/single_reflection_oa_tof/layout.py
+++ b/src/msplatform/components/single_reflection_oa_tof/layout.py
@@ -1,7 +1,4 @@
-"""Scientific layout compiler promoted from the real frozen author implementation.
-
-Only the numerical SIMION placement tail is excluded; no source is sampled.
-"""
+"""Three-zone geometry projection and its explicit design provenance."""
 from __future__ import annotations
 import copy
 import math
@@ -335,210 +332,3 @@ def _compile_three_zone_design(
     # original bytes and are not normalized by this compiler.
     compilation["resolved_design_derivation_method"] = design["derivation_method"]
     return geometry, compilation
-
-def compile_geometry_and_port(
-    base_geometry: dict[str, Any],
-    base_port: dict[str, Any],
-    profile: dict[str, Any],
-    *,
-    three_zone_design: dict[str, Any] | None = None,
-    three_zone_design_binding: dict[str, str] | None = None,
-    design_catalog: dict[str, Any],
-) -> tuple[dict[str, Any], dict[str, Any], dict[str, float]]:
-    if base_geometry.get("role") != "oa_tof_resolved_contract_do_not_edit":
-        raise ContractError("single-flight layout requires the resolved oaTOF geometry")
-    validate_schema(base_port, "component_port.schema.json")
-    coordinate = base_geometry["coordinate_convention"]
-    base_axis = float(coordinate["accelerator_axis_x"])
-    base_detector = float(coordinate["detector_x"])
-    base_port_x = float(base_port["mating_surface"]["center_mm"][0])
-    scale = math.sqrt(
-        float(profile["target_injection_energy_eV"])
-        / float(profile["reference_injection_energy_eV"])
-    )
-    axis_x = base_axis * scale
-    detector_offset = base_detector + base_axis
-    detector_x = -axis_x + detector_offset
-    port_offset = base_port_x - base_axis
-    port_x = axis_x + port_offset
-
-    overrides = profile.get("design_overrides", [])
-    if profile["method"] == "three_zone_resolved_design_v2":
-        if three_zone_design is None or three_zone_design_binding is None:
-            raise ContractError(
-                "three-zone design layout requires a hash-bound design"
-            )
-        geometry, design_derivation = _compile_three_zone_design(
-            base_geometry,
-            profile,
-            three_zone_design,
-            three_zone_design_binding,
-            design_catalog=design_catalog,
-        )
-    elif three_zone_design is not None or three_zone_design_binding is not None:
-        raise ContractError(
-            "three-zone design requires its explicit layout profile"
-        )
-    elif overrides:
-        try:
-            geometry, design_derivation = compile_design_overrides(
-                base_geometry, overrides, catalog=design_catalog
-            )
-        except (KeyError, TypeError, ValueError) as error:
-            raise ContractError(f"single-flight design compilation failed: {error}") from error
-    else:
-        geometry = copy.deepcopy(base_geometry)
-        design_derivation = {
-            "method": "catalog_design_overrides_with_theory_closure_v1",
-            "changed_variables": [],
-            "rebuild_effects": [],
-            "simion_rebuild_plan": {
-                "frontend_pa": False,
-                "flight_tube_pa": False,
-                "reflectron_pa": False,
-            },
-        }
-    finite_fields = {
-        "finite_interval_phase_space_input",
-        "finite_interval_source_full_width_mm",
-        "accelerator_stage1_length_mm",
-    }
-    finite_interval_input_provenance = None
-    if finite_fields & profile.keys():
-        missing = finite_fields - profile.keys()
-        if missing:
-            raise ContractError(
-                f"finite-interval layout {profile['layout_profile_id']} lacks explicit "
-                f"inputs: {', '.join(sorted(missing))}"
-            )
-        finite_owned_variables = {
-            "accelerator_stage1_length",
-            "accelerator_stage2_length",
-            "source_release_full_width",
-            "accelerator_repeller_voltage",
-            "accelerator_grid1_voltage",
-        }
-        conflicting_overrides = [
-            item for item in overrides if item.get("variable") in finite_owned_variables
-        ]
-        if conflicting_overrides:
-            raise ContractError(
-                "finite-interval accelerator profile owns the source-width design"
-            )
-        frozen = profile["finite_interval_phase_space_input"]
-        required_phase_space_keys = {
-            "authority",
-            "mass_to_charge_Th",
-            "release_position_mm",
-            "mean_initial_velocity_m_per_s",
-            "velocity_slope_m_per_s_per_mm",
-        }
-        if (
-            not isinstance(frozen, dict)
-            or set(frozen) != required_phase_space_keys
-            or frozen["authority"] != "solver_native_zero_mean_zero_slope"
-            or float(frozen["mean_initial_velocity_m_per_s"]) != 0.0
-            or float(frozen["velocity_slope_m_per_s_per_mm"]) != 0.0
-            or float(frozen["mass_to_charge_Th"]) <= 0.0
-            or not math.isfinite(float(frozen["release_position_mm"]))
-        ):
-            raise ContractError(
-                "finite-interval phase-space input is not the governed zero-zero input"
-            )
-        stage1_length_mm = float(profile["accelerator_stage1_length_mm"])
-        source_full_width_mm = float(profile["finite_interval_source_full_width_mm"])
-        if stage1_length_mm <= 0 or source_full_width_mm <= 0:
-            raise ContractError(
-                "finite-interval stage-1 length and source width must be positive"
-            )
-        physical_phase_space = {
-            name: frozen[name]
-            for name in (
-                "mass_to_charge_Th",
-                "release_position_mm",
-                "mean_initial_velocity_m_per_s",
-                "velocity_slope_m_per_s_per_mm",
-            )
-        }
-        try:
-            geometry, design_derivation = compile_finite_interval_oatof_design(
-                geometry,
-                {
-                    "phase_space_input": physical_phase_space,
-                    "accelerator_stage1_length_mm": stage1_length_mm,
-                    "source_full_width_mm": source_full_width_mm,
-                },
-                prior_rebuild_plan=design_derivation["simion_rebuild_plan"],
-            )
-        except (KeyError, TypeError, ValueError) as error:
-            raise ContractError(
-                f"finite-interval oaTOF design compilation failed: {error}"
-            ) from error
-        finite_interval_input_provenance = {
-            "phase_space_input": copy.deepcopy(frozen),
-        }
-    # The grounded connector owns a fixed mating plane.  Anchor the
-    # accelerator by its negative-x shield face, not by a historical centre
-    # coordinate.  This preserves the legacy placement at its legacy width
-    # while keeping any controlled transverse realization connected.
-    accelerator_outer_half_width = (
-        float(geometry["geometry_mm"]["accelerator_bore_half"])
-        + float(geometry["geometry_mm"]["accelerator_ring_width"])
-        + float(geometry["geometry_mm"]["accelerator_insulation_gap"])
-        + float(geometry["geometry_mm"]["accelerator_shield_wall"])
-    )
-    if not math.isfinite(accelerator_outer_half_width) or accelerator_outer_half_width <= 0.0:
-        raise ContractError("accelerator transverse enclosure width is invalid")
-    axis_x = port_x + accelerator_outer_half_width
-    geometry["coordinate_convention"]["accelerator_axis_x"] = axis_x
-    geometry["coordinate_convention"]["detector_x"] = detector_x
-    geometry["coordinate_convention"]["origin"] = (
-        "diagnostic symmetric injection-energy-scaled accelerator/detector layout"
-    )
-    geometry["particle_source"]["center_x_mm"] = axis_x
-    geometry["single_flight_layout_derivation"] = {
-        "layout_profile_id": profile["layout_profile_id"],
-        "architecture_generation_id": profile["architecture_generation_id"],
-        "method": profile["method"],
-        "reference_injection_energy_eV": float(profile["reference_injection_energy_eV"]),
-        "target_injection_energy_eV": float(profile["target_injection_energy_eV"]),
-        "speed_scale": scale,
-        "base_accelerator_axis_x_mm": base_axis,
-        "accelerator_axis_x_mm": axis_x,
-        "accelerator_negative_x_face_mm": port_x,
-        "detector_x_mm": detector_x,
-        "entry_port_x_mm": port_x,
-        "claim_status": profile["claim_status"],
-        "design_compilation": design_derivation,
-    }
-    if finite_interval_input_provenance is not None:
-        geometry["single_flight_layout_derivation"][
-            "finite_interval_input_provenance"
-        ] = finite_interval_input_provenance
-
-    port = copy.deepcopy(base_port)
-    port["profile_scope"] = {
-        "scope_id": profile["layout_profile_id"],
-        "scope_kind": "integration_oracle",
-        "family_experiment_port": True,
-    }
-    port["mating_surface"]["center_mm"][0] = port_x
-    port["mating_surface"]["center_mm"][1] = float(
-        geometry["particle_source"]["center_y_mm"]
-    )
-    port["mating_surface"]["center_mm"][2] = float(
-        geometry["particle_source"]["center_z_mm"]
-    )
-    # The entry port is part of the controlled accelerator realization.  Its
-    # clear radius must track the derived physical bore, otherwise a widened
-    # shell can be placed at the correct plane while retaining an obsolete
-    # nominal 5 mm mating aperture in the connection contract.
-    port["mating_surface"]["aperture_radius_mm"] = float(
-        geometry["geometry_mm"]["accelerator_bore_half"]
-    )
-    return geometry, port, {
-        "accelerator_axis_x_mm": axis_x,
-        "detector_x_mm": detector_x,
-        "entry_port_x_mm": port_x,
-        "speed_scale": scale,
-    }
diff --git a/tests/assembly/frontend/frontend_fixtures.py b/tests/assembly/frontend/frontend_fixtures.py
index 98811ad..f7f5502 100644
--- a/tests/assembly/frontend/frontend_fixtures.py
+++ b/tests/assembly/frontend/frontend_fixtures.py
@@ -6,8 +6,6 @@ inputs only; no execution workflow or qualification run consumes them.
 
 from __future__ import annotations
 
-from msplatform.adapters.simion.tof_geometry import derive_simion_geometry, resolve_physical_geometry
-
 def canonical_bare_assembly_fixture(case_id='two_zone_oatof'):
     """Use recorded physical facts through current component/Assembly authority.
 
@@ -71,23 +69,3 @@ def canonical_two_zone_frontend_contract() -> dict:
                 "source_exit_center_mm": {"x": -1.0, "y": 2.0, "z": -38.0},
                 "instance_origin_mm": {"x": -10.0, "y": -20.0, "z": -43.0}}
     return frontend
-
-
-from msplatform.components.single_reflection_oa_tof.layout import (
-    _derive_three_zone_ring_placement as _derive_three_zone_ring_placement,
-    _compile_three_zone_design as _canonical_compile_three_zone_design,
-    compile_geometry_and_port as _canonical_compile_geometry_and_port,
-)
-
-def _design_catalog():
-    from pathlib import Path
-    import json
-    return json.loads((Path(__file__).resolve().parents[3] / "src/msplatform/components/single_reflection_oa_tof/config/design_variables.json").read_text(encoding="utf-8"))
-
-def _compile_three_zone_design(base_geometry, profile, candidate, candidate_binding):
-    return _canonical_compile_three_zone_design(base_geometry, profile, candidate, candidate_binding, design_catalog=_design_catalog())
-
-def compile_geometry_and_port(base_geometry, base_port, profile, *, three_zone_design=None, three_zone_design_binding=None):
-    geometry, port, layout = _canonical_compile_geometry_and_port(base_geometry, base_port, profile, three_zone_design=three_zone_design, three_zone_design_binding=three_zone_design_binding, design_catalog=_design_catalog())
-    geometry["derived"] = derive_simion_geometry(geometry=geometry["geometry_mm"], coordinate=geometry["coordinate_convention"], build=geometry["simion_geometry_build"], marker=geometry["simion_detector_marker"], source=geometry["particle_source"], physical_detector=resolve_physical_geometry(geometry)["simion"]["detector_body"])
-    return geometry, port, layout

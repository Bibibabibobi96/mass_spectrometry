from __future__ import annotations

from pathlib import Path
import json
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import copy
import sys


REPO_ROOT = Path(__file__).resolve().parents[4]


class NativeCorridorBunchScreeningRunnerTest(unittest.TestCase):











    def test_recorded_cohort_identity_and_field_are_checked_without_mutation(self):
        from msplatform.applications.mr_screening_cohort import validate_recorded_cohort
        summary = dict(source_particle_count=3, stripe_biases_v=[1., 2.], prism_voltages_v=[3., 4.],
            source_cohort=dict(mother_particle_count=1000,
                selection=dict(parent_particle_states_sha256='a'*64, particle_ids=[14, 28, 91])),
            accelerator_pulse=dict(mode='static'), terminal_states=['unknown', 'lost', 'arrived'])
        source = dict(particle_count=100, mother_particle_count=1000, particle_states_sha256='a'*64)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            paths = [root/name for name in ('summary.json', 'source.json', 'config.json', 'field.json', 'other.json')]
            summary_path, source_path, config_path, field, other = paths
            field.write_text('field identity', encoding='utf-8')
            other.write_text('different field', encoding='utf-8')
            config_path.write_text(json.dumps(dict(inputs=dict(static_field_binding=str(field)))), encoding='utf-8')
            source_path.write_text(json.dumps(source), encoding='utf-8')
            def validate(value, expected_field=field):
                summary_path.write_text(json.dumps(value), encoding='utf-8')
                before = {p: p.read_bytes() for p in paths}
                try:
                    validate_recorded_cohort(summary_path, source_path, particle_count=3,
                        voltages_v=[1, 2, 3, 4], config_path=config_path, field_binding_path=expected_field)
                finally:
                    self.assertEqual(before, {p: p.read_bytes() for p in paths})
            validate(summary)
            for key, value in (('source_particle_count', True), ('source_particle_count', 2),
                               ('stripe_biases_v', [1., 9.]), ('accelerator_pulse', dict(mode='timed'))):
                broken = copy.deepcopy(summary); broken[key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    validate(broken)
            for key, value in (('mother_particle_count', 100),
                               ('selection', dict(parent_particle_states_sha256='b'*64))):
                broken = copy.deepcopy(summary); broken['source_cohort'][key] = value
                with self.subTest(key=key), self.assertRaises(ValueError):
                    validate(broken)
            with self.assertRaisesRegex(ValueError, 'actual static field'):
                validate(summary, other)





    def _selected_static_center(self, *, mismatch=False, duplicate=False, manifest_only=False):
        from msplatform.applications import mr_screening_admission as admission
        from msplatform.io.manifest_records import file_record
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "results").mkdir()
            children = []
            bindings = []
            for index in (1, 2):
                child = root / f"child{index}"
                (child / "results").mkdir(parents=True)
                binding = child / "field_binding.json"
                binding.write_text("{}", encoding="utf-8")
                bindings.append(binding)
                materialization = child / "results" / "two_prism_trial_materialization.json"
                materialization.write_text(json.dumps({
                    "schema_version": 1, "role": "mrtof_finite_3d_two_prism_voltage_trial", "status": "materialized",
                    "field_binding": {"mode": "native_static_pa" if manifest_only else "comsol_static_scalar_v", "path": str(binding)},
                    "stripe_biases_v": [-27, 54], "prism_voltages_v": [191 + index, -190],
                }), encoding="utf-8")
                config = child / "run_config.json"
                identity = dict(schema_version=1, run_id=child.name, project="instrument_assembly", mode="oa_mr")
                config.write_text(json.dumps(dict(**identity, selected_child=index, inputs={}, parameters={})),
                                  encoding="utf-8")
                manifest = child / "run_manifest.json"
                manifest.write_text(json.dumps(dict(**identity, role="simulation_run_manifest", status="success",
                    run_config=file_record(config), inputs=dict(trial_materialization=file_record(materialization)),
                    outputs=[])), encoding="utf-8")
                children.append(dict(child_manifest=str(manifest), child_manifest_sha256=file_record(manifest)["sha256"]))
                if not manifest_only:
                    children[-1]["materialization"] = str(materialization)
            if duplicate:
                children.append(children[0])
            lineage = root / "results" / "iteration_lineage.json"
            lineage.write_text(json.dumps({"children": children}), encoding="utf-8")
            (root / "run_manifest.json").write_text(json.dumps(dict(outputs=[file_record(lineage)])), encoding="utf-8")
            handoff = root / "handoff.json"
            handoff.write_text(json.dumps({"selected_history_ordinal": 1,
                "selected_workpoint": {
                    "field_binding": {"mode": "native_static_pa" if manifest_only else "comsol_static_scalar_v", "path": str(bindings[0])},
                    "voltages_v": [-27, 54, 999 if mismatch else 192, -190]}}), encoding="utf-8")
            try:
                selected = admission.selected_static_center(root, json.loads(handoff.read_text()))
                return {"caught": "", "child": selected['config']['selected_child']}
            except ValueError as error:
                return {"caught": str(error), "child": 0}

    def test_static_handoff_selects_actual_earlier_center_not_latest_field(self):
        self.assertEqual(self._selected_static_center(), {"caught": "", "child": 1})

    def test_native_handoff_resolves_manifest_only_lineage(self):
        self.assertEqual(self._selected_static_center(manifest_only=True), {"caught": "", "child": 1})

    def test_static_handoff_voltage_mismatch_blocks_selection(self):
        result = self._selected_static_center(mismatch=True)
        self.assertEqual(result["child"], 0)
        self.assertIn("different P/S", result["caught"])

    def test_static_handoff_ambiguous_child_blocks_selection(self):
        result = self._selected_static_center(duplicate=True)
        self.assertEqual(result["child"], 0)
        self.assertIn("one actual centre child", result["caught"])




    def _static_problem(self, *, missing_review=False, wrong_geometry=False, wrong_source=False,
                        owner_mode="resolved_engineering_cad_export", missing_geometry_key=False,
                        wrong_geometry_hash=False):
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 is required")
        from msplatform.applications import mr_screening_admission as admission
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            review = root / "review"
            oa = root / "oa"
            review.mkdir()
            (oa / "results").mkdir(parents=True)
            geometry = root / "resolved_geometry.json"
            geometry.write_text('{"geometry":"same"}', encoding="utf-8")
            selected_geometry = root / "selected_geometry.json"
            selected_geometry.write_text('{"geometry":"different"}' if wrong_geometry else geometry.read_text(), encoding="utf-8")
            import hashlib
            geometry_key = "resolved_geometry" if owner_mode == "native_static_field_provider" else "resolved_geometry.json"
            record = {"exists": True, "path": str(geometry),
                      "sha256": "wrong" if wrong_geometry_hash else hashlib.sha256(geometry.read_bytes()).hexdigest()}
            (review / "run_manifest.json").write_text(json.dumps({
                "status": "success", "project": "multi_reflection_tof", "mode": owner_mode,
                "inputs": {} if missing_geometry_key else {geometry_key: record}}), encoding="utf-8")
            binding = root / "binding.json"
            binding.write_text(json.dumps({"parent": {"geometry_authority_path": str(selected_geometry)}}), encoding="utf-8")
            receipt = oa / "results/mrtof_runtime_receipt.json"
            receipt.write_text('{"provider_workflow_receipt":{"path":"workflow"}}', encoding="utf-8")
            frozen_receipt = root / "frozen_receipt.json"
            frozen_receipt.write_bytes(receipt.read_bytes())
            mother = root / "mother.json"
            mother.write_text('{"source_y_offset_mm":0}', encoding="utf-8")
            frozen_source = root / "frozen_source.json"
            frozen_source.write_text('{"source_y_offset_mm":1}' if wrong_source else mother.read_text(), encoding="utf-8")
            contract = root / "contract.json"
            contract.write_text(json.dumps({"simion": {"trajectory_profiles": {"center_screening": {"maximum_step_us": .002}}}}), encoding="utf-8")
            selected = root / "selected.json"
            selected.write_text(json.dumps({"materialization": {
                "field_binding": {"mode": "native_static_pa", "path": str(binding)},
                "trajectory_profile": {"base_profile_id": "center_screening", "profile_id": "center_screening__step_scale_0.25", "maximum_step_us": .0005}},
                "config": {"inputs": {"accelerator_run_manifest": str(oa / "run_manifest.json"),
                    "accelerator_provider_receipt": str(frozen_receipt), "bunch_source_receipt": str(frozen_source),
                    "mirror_run_manifest": str(root / "mirror/run_manifest.json"), "stripe_run_manifest": str(root / "stripe/run_manifest.json")}}}), encoding="utf-8")
            def source_check(actual, frozen, provider):
                if json.loads(actual.read_text())['source_y_offset_mm'] != json.loads(frozen.read_text())['source_y_offset_mm']:
                    raise ValueError('Screening source physical state differs: source_y_offset_mm')
            with patch.object(admission, 'manifest_output', side_effect=lambda manifest, name: manifest.parent / 'results' / name), patch.object(admission, 'validate_source_physics', side_effect=source_check):
                try:
                    value = admission.static_center_problem(json.loads(selected.read_text()), contract, mother, None if missing_review else review)
                    return {"caught": "", "value": value}
                except ValueError as error:
                    return {"caught": str(error), "value": None}

    def test_native_static_problem_transports_original_owners_and_scaled_profile(self):
        result = self._static_problem()
        self.assertEqual(result["caught"], "")
        self.assertEqual(result["value"]["trajectory_profile"], "center_screening")
        self.assertEqual(result["value"]["trajectory_step_scale"], .25)
        self.assertTrue(result["value"]["accelerator_provider_receipt"].endswith("mrtof_runtime_receipt.json"))
        self.assertNotIn("native_system_runtime_bundle", result["value"])

    def test_native_static_problem_requires_review_owner(self):
        self.assertIn("original GeometryReviewRunPath", self._static_problem(missing_review=True)["caught"])

    def test_native_static_field_owner_uses_its_declared_geometry_key(self):
        result = self._static_problem(owner_mode="native_static_field_provider")
        self.assertEqual(result["caught"], "")
        self.assertIn("required geometry review input record", self._static_problem(
            owner_mode="native_static_field_provider", missing_geometry_key=True)["caught"])
        self.assertIn("Frozen geometry review differs", self._static_problem(
            owner_mode="native_static_field_provider", wrong_geometry_hash=True)["caught"])
        self.assertIn("unsupported mode", self._static_problem(owner_mode="unregistered_owner")["caught"])

    def test_native_static_problem_rejects_different_review_geometry(self):
        self.assertIn("sealed native field geometry", self._static_problem(wrong_geometry=True)["caught"])

    def test_native_static_problem_rejects_different_mother_source(self):
        self.assertIn("physical state differs", self._static_problem(wrong_source=True)["caught"])

    def _te1_field_preflight(self, mutation=None, *, variation_enabled=True, center_view=False):
        from msplatform.applications import static_field_binding as fields
        from msplatform.components.multi_reflection_tof import voltage_authority
        from msplatform.applications import mr_screening_admission as admission
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            center_path, actual_path, source_path = [root / name for name in ("center.json", "actual.json", "source.json")]
            values = [-27., 54., 190., -189.]
            candidate = dict(zip(("s1", "s2", "p1", "p2"), values))
            authority = voltage_authority.resolve_voltage_authority({"analyzer_electrode_voltages_v": [0.] * 20,
                                                     "component_voltages": {"oa": 30.}}, candidate)
            center = {"mode": "native_static_pa", "manifest": str(root / "source_manifest.json"),
                      "authority": authority, "geometry": {"physical": "same"},
                      "grid": {"pitch_mm": [.5, 1., 1.]},
                      "native_solver_numerics": {"boundary_mode": "grounded_enclosure"},
                      "refinement_windows": [{"name": "window", "grid": {"pitch_mm": [.25, .25, .2]},
                                              "active_box_mm": [[-22, 22], [-99, 389], [-324, 324]],
                                              "native_solver_numerics": {"refine_stopping": "installed_default"}}],
                      "instances": [{"role": name, "origin_mm": [0, 0, 0],
                                     "record": {"bytes": 1, "sha256": name}}
                                    for name in ("global_fallback", "native_corridor", "accelerator", "detector")]}
            expected = (voltage_authority.resolve_voltage_authority(authority, candidate, mirror_voltages_v=[0, 1, 2, 3, 4])
                        if variation_enabled else copy.deepcopy(authority))
            actual = copy.deepcopy(center)
            actual.update(authority=copy.deepcopy(expected), manifest=str(root / "run_manifest.json"))
            original_layout = [copy.deepcopy(center), *copy.deepcopy(center["refinement_windows"])]
            if center_view:
                center["consumer_view"] = {"kind": "x_symmetry_plane", "stored_x_nodes": 5}
                center["grid"]["dimensions"] = [5, 2, 2]
                center["refinement_windows"][0]["grid"]["dimensions"] = [5, 2, 2]
                center["refinement_windows"][0]["active_box_mm"][0] = [-.5, .5]
            # Parent bytes legitimately change with the declared mirror voltage.
            actual["instances"][0]["record"]["sha256"] = "new-parent"
            if mutation == "voltage":
                actual["authority"]["analyzer_electrode_voltages_v"][18] = 1
            elif mutation == "component":
                actual["authority"]["component_voltages"]["oa"] = 31
            elif mutation == "geometry":
                actual["geometry"]["physical"] = "different"
            elif mutation == "grid":
                actual["grid"]["pitch_mm"][1] = .5
            elif mutation == "window":
                actual["refinement_windows"][0]["active_box_mm"][1][1] = 388
            elif mutation == "numerics":
                actual["native_solver_numerics"]["convergence_v"] = 1e-5
            elif mutation == "window_numerics":
                actual["refinement_windows"][0]["native_solver_numerics"] = {
                    "refine_stopping": "contract_convergence", "convergence_v": 1e-5}
            elif mutation == "collision":
                actual["instances"][2]["record"]["sha256"] = "different"
            elif mutation == "mirror":
                actual["authority"]["analyzer_electrode_voltages_v"][1] = 9
            variation = root / "variation.json"
            frozen_variation = root / "frozen_variation.json"
            variation_data = {"coordinate": 1, "base_mirror_voltages_v": [0, 0, 0, 0, 0],
                "target_mirror_voltages_v": [0, 1, 2, 3, 4], "voltage_delta_v": [1, 2, 3, 4],
                "mode": "TE1", "detector_plane_root_fit": {"samples": [
                    {"coordinate": 0, "detector_dt_d_initial_z_us_per_mm": .05,
                     "diagnostic_path": "current-analysis.json"}]}}
            saved_variation = copy.deepcopy(variation_data)
            if mutation == "variation":
                saved_variation["coordinate"] = 2
            elif mutation == "diagnostic_locator":
                saved_variation["detector_plane_root_fit"]["samples"][0]["diagnostic_path"] = "previous-analysis.json"
            elif mutation == "variation_base":
                saved_variation["base_mirror_voltages_v"][1] = 1
            elif mutation == "variation_target":
                saved_variation["target_mirror_voltages_v"][1] = 2
            elif mutation == "variation_delta":
                saved_variation["voltage_delta_v"][0] = -1
            elif mutation == "variation_slope":
                saved_variation["detector_plane_root_fit"]["samples"][0]["detector_dt_d_initial_z_us_per_mm"] = .06
            variation.write_text(json.dumps(variation_data), encoding="utf-8")
            frozen_variation.write_text(json.dumps(saved_variation), encoding="utf-8")
            request = {"schema_version": 1, "role": "mrtof_native_static_field_provider_request",
                       "source_binding_path": str(source_path), "source_field_manifest": center["manifest"],
                       "candidate_voltages_v": dict(candidate), "mirror_voltage_variation_path": str(frozen_variation),
                       "mirror_reference_trial_manifest": "original-reference"}
            if mutation == "undeclared":
                request.pop("mirror_voltage_variation_path")
            elif mutation == "prism":
                request["candidate_voltages_v"]["p1"] += 1
            request_path = root / "request.json"
            request_path.write_text(json.dumps(request), encoding="utf-8")
            materialization_path = root / "materialization.json"
            materialization = {"source_position_project_mm": [0., -55., 32.],
                               "source_direction_project": [0., 1., 0.]}
            if mutation == "source_position":
                materialization["source_position_project_mm"][0] = .01
            elif mutation == "source_direction":
                materialization["source_direction_project"][0] = .01
            materialization_path.write_text(json.dumps(materialization), encoding="utf-8")
            (root / "run_config.json").write_text(json.dumps({"inputs": {"request": str(request_path)}}), encoding="utf-8")
            def derive(q, source_authority):
                self.assertEqual(q["mirror_voltage_variation_path"], str(variation))
                self.assertEqual(q["mirror_contract_path"], "active-contract")
                self.assertEqual(q["mirror_reference_trial_manifest"], "original-reference")
                self.assertEqual(source_authority, authority)
                return expected, {}
            def load(path):
                return actual if path == actual_path else center
            with patch.object(admission, "load_binding", side_effect=load), patch.object(admission, "_record") as record, \
                    patch.object(admission, "derive_reference_field_authority", side_effect=derive), \
                    patch.object(fields, "original_native_consumer_layout", return_value=original_layout), \
                    patch.object(sys, "argv", ["check", str(center_path), str(actual_path),
                                               str(variation) if variation_enabled else "",
                                               "active-contract", json.dumps(values), str(materialization_path)]):
                admission.validate_static_field({"materialization": {"field_binding": {"mode": "native_static_pa", "path": str(center_path)}}, "materialization_path": str(materialization_path)}, actual_path, str(variation) if variation_enabled else "", "active-contract", values)
                record.assert_called_once_with(Path(actual["manifest"]), request_path)

    def test_native_te1_rebinding_retains_anchor_and_accepts_declared_mirror_change(self):
        self._te1_field_preflight()

    def test_native_te1_rebinding_accepts_republished_diagnostic_locators_only(self):
        self._te1_field_preflight("diagnostic_locator")

    def test_native_full_field_continues_verified_center_storage_view(self):
        for variation_enabled in (False, True):
            with self.subTest(variation=variation_enabled):
                self._te1_field_preflight(variation_enabled=variation_enabled, center_view=True)

    def test_native_storage_projection_rejects_actual_off_plane_center(self):
        for mutation in ("source_position", "source_direction"):
            with self.subTest(mutation=mutation), self.assertRaisesRegex(ValueError, "actual source"):
                self._te1_field_preflight(mutation, variation_enabled=False, center_view=True)

    def test_native_storage_continuation_retains_physics_numerics_and_collision_checks(self):
        for variation_enabled in (False, True):
            for mutation in ("prism", "voltage", "component", "mirror", "geometry", "grid", "window",
                             "numerics", "window_numerics", "collision"):
                with self.subTest(variation=variation_enabled, mutation=mutation), self.assertRaises(ValueError):
                    self._te1_field_preflight(mutation, variation_enabled=variation_enabled, center_view=True)

    def test_native_te1_rebinding_rejects_unrelated_physics_or_numerics(self):
        for mutation in ("undeclared", "variation", "prism", "voltage", "component", "mirror",
                         "geometry", "grid", "window", "numerics", "window_numerics", "collision", "variation_base",
                         "variation_target", "variation_delta", "variation_slope"):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                self._te1_field_preflight(mutation)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_comsol_screening_still_rejects_different_field_bytes(self):
        from msplatform.applications.mr_screening_admission import validate_static_field
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            center, other = root / 'center.json', root / 'other.json'
            center.write_text('{}'); other.write_text('{"different":true}')
            with self.assertRaisesRegex(ValueError, 'cannot rebind'):
                validate_static_field({'materialization': {'field_binding': {'mode': 'comsol_static_scalar_v', 'path': str(center)}}}, other, '', Path('contract'), [1,2,3,4])

    def _source_physical_comparison(self, mutation=None):
        from msplatform.applications import mr_screening_admission as admission
        definition = {
            "coordinate_semantics": {"workbench_from_project": "identity"},
            "center_rule": "resolved_provider_accelerator_release_position", "field_cache_dependency": "none",
            "aperture_plane_axes": [0, 2], "acceleration_axis": 1, "position_radius_mm": .5,
            "acceleration_axis_full_width_mm": 1, "kinetic_energy_center_ev": 5.374,
            "kinetic_energy_full_width_ev": .1, "nominal_direction_workbench": [0, 1, 0],
            "angular_full_width_deg": 0, "mass_th": 524, "charge_e": 1, "common_time_of_birth_us": 0,
        }
        receipt = {
            "cohort_role": "controlled_diagnostic", "source_profile_id": "controlled",
            "nominal_center_state": {"position_workbench_mm": [0, -56, 32], "direction_workbench": [0, 1, 0],
                                     "mass_th": 524, "charge_e": 1, "kinetic_energy_ev": 5.374, "tob_us": 0},
            "species": {"mass_th": 524, "charge_e": 1}, "frame_id": "xyz", "clock_basis": "common",
            "common_time_of_birth_us": 0, "source_y_offset_mm": -1,
            "center_rule": definition["center_rule"], "geometry_contract": {"derived_center_workbench_mm": [0, -56, 32]},
        }
        projection = {"accepted_release": {"radius_mm": .5}, "geometry": {"gap_1_mm": 4},
                      "endpoint_voltages_v": [4700, 4000, 0], "ring_voltages_v": [3700, 250],
                      "target_axial_energy_per_charge_v": 4372, "required_source_y_offset_from_accelerator_axis_mm": -1}
        provider = {"role": "orthogonal_accelerator_mrtof_runtime_receipt", "resolved_campaign": {"sha256": "same-science"},
                    "mrtof_projection": projection}
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            mother, actual = copy.deepcopy(receipt), copy.deepcopy(receipt)
            actual.update(cohort_role="formal_volume", source_profile_id="formal", expected_particle_ids=[17, 18])
            actual_definition = copy.deepcopy(definition)
            actual_provider = copy.deepcopy(provider)
            if mutation is not None:
                kind, key = mutation
                if kind == "state":
                    actual[key] = "drift" if key in ("frame_id", "clock_basis", "center_rule") else {"drift": 1}
                elif kind == "definition":
                    actual_definition[key] = "drift"
                elif kind == "oa":
                    actual_provider["mrtof_projection"][key] = "drift"
                elif kind == "campaign":
                    actual_provider["resolved_campaign"]["sha256"] = "other-science"
                elif kind == "geometry":
                    actual["geometry_contract"]["derived_center_workbench_mm"][1] += 1
            for label, data, d, p in (("mother", mother, definition, provider), ("formal", actual, actual_definition, actual_provider)):
                definition_path, provider_path = root / (label + "_definition.json"), root / (label + "_oa.json")
                definition_path.write_text(json.dumps(d), encoding="utf-8")
                provider_path.write_text(json.dumps(dict(p, owner=label)), encoding="utf-8")
                data["definition"] = {"path": str(definition_path)}
                data["accelerator_provider_receipt"] = {"path": str(provider_path)}
            current = root / "current_oa.json"
            current.write_text(json.dumps(provider), encoding="utf-8")
            with patch.object(admission, "load_verified_bunch_source_receipt", side_effect=[actual, mother]), \
                    patch.object(sys, "argv", ["check", "formal", "mother", str(current)]):
                admission.validate_source_physics(Path('formal'), Path('mother'), current)

    def test_formal_source_may_differ_in_role_sampling_and_owner_with_same_physics(self):
        self._source_physical_comparison()

    def test_static_screening_rejects_source_physics_and_oa_projection_drift(self):
        for kind, keys in (
            ("state", ("nominal_center_state", "species", "frame_id", "clock_basis", "common_time_of_birth_us", "source_y_offset_mm", "center_rule")),
            ("definition", ("position_radius_mm", "acceleration_axis_full_width_mm", "kinetic_energy_center_ev", "kinetic_energy_full_width_ev", "nominal_direction_workbench", "angular_full_width_deg", "kinetic_energy_distribution")),
            ("oa", ("accepted_release", "geometry", "endpoint_voltages_v", "ring_voltages_v", "target_axial_energy_per_charge_v", "required_source_y_offset_from_accelerator_axis_mm")),
            ("campaign", ("sha256",)), ("geometry", ("centre",)),
        ):
            for key in keys:
                with self.subTest(kind=kind, key=key), self.assertRaises(ValueError):
                    self._source_physical_comparison((kind, key))

if __name__ == "__main__":
    unittest.main()


class SelectedOaAuthorityInputTests(unittest.TestCase):
    pass


class ScreeningAdmissionAuthorityTests(unittest.TestCase):
    def test_exact_manifest_selection_rejects_tamper_and_drive_mismatch(self):
        from msplatform.applications.mr_screening_admission import selected_static_center
        from msplatform.io.manifest_records import file_record
        for current in (True, False):
            with self.subTest(current=current), TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                child = root / 'child'
                (child / 'results').mkdir(parents=True)
                materialization = child / 'results/two_prism_trial_materialization.json'
                binding = child / 'binding.json'
                binding.write_text('{}')
                value = dict(schema_version=1, role='mrtof_finite_3d_two_prism_voltage_trial',
                    status='materialized', stripe_biases_v=[-27, 54], prism_voltages_v=[192, -190],
                    field_binding=dict(mode='comsol_static_scalar_v', path=str(binding)))
                materialization.write_text(json.dumps(value))
                config = child / 'run_config.json'
                project, mode = (('instrument_assembly', 'oa_mr') if current else
                    ('multi_reflection_tof', 'finite_3d_two_prism_voltage_trial'))
                identity = dict(schema_version=1, run_id=child.name, project=project, mode=mode)
                config.write_text(json.dumps(dict(**identity, inputs={}, parameters={})))
                manifest = child / 'run_manifest.json'
                record = file_record(materialization)
                document = dict(**identity, role='simulation_run_manifest', status='success',
                    run_config=file_record(config), inputs=dict(trial_materialization=record) if current else {},
                    outputs=[] if current else [record])
                lineage = root / 'iteration_lineage.json'
                def seal():
                    manifest.write_text(json.dumps(document))
                    lineage.write_text(json.dumps(dict(children=[dict(child_manifest=str(manifest),
                        child_manifest_sha256=file_record(manifest)['sha256'])])))
                    (root / 'run_manifest.json').write_text(json.dumps(dict(outputs=[file_record(lineage)])))

                seal()
                handoff = dict(selected_workpoint=dict(field_binding=value['field_binding'],
                    voltages_v=[-27, 54, 192, -190]))
                before = {path: path.read_bytes() for path in root.rglob('*') if path.is_file()}
                self.assertEqual(selected_static_center(root, handoff)['manifest'], str(manifest))
                handoff['selected_workpoint']['voltages_v'][2] = 999
                with self.assertRaisesRegex(ValueError, 'different P/S'):
                    selected_static_center(root, handoff)
                handoff['selected_workpoint']['voltages_v'][2] = 192
                self.assertTrue(all(path.read_bytes() == data for path, data in before.items()))
                materialization.write_text(json.dumps(dict(value, stripe_biases_v=[0, 0])))
                with self.assertRaises((ValueError, AssertionError)):
                    selected_static_center(root, handoff)
                materialization.write_bytes(before[materialization])
                if current:
                    document['outputs'] = [record]
                    seal()
                    with self.assertRaisesRegex(ValueError, 'more than one manifest binding'):
                        selected_static_center(root, handoff)
                    document['inputs'] = {}
                    seal()
                    with self.assertRaisesRegex(ValueError, 'inputs.trial_materialization'):
                        selected_static_center(root, handoff)
                document['mode'] = 'another_owner'
                seal()
                with self.assertRaisesRegex(ValueError, 'not a successful downstream trial'):
                    selected_static_center(root, handoff)

    def test_lower_field_api_rejects_invalid_voltages_before_reading_any_field(self):
        from msplatform.applications.mr_screening_admission import validate_static_field
        for values in ([1, 2, 3], [1, 2, 3, float('nan')], [1, 2, 3, True]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                validate_static_field({}, Path('absent'), '', Path('absent'), values)

"""Current explicit pair science and immutable historical pair1 bytes; no alternate plan producer."""
from __future__ import annotations
from tests.test_support.retirement import module_is_retired
import copy
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from tools.repository.repository_root import REPO_ROOT
from msplatform.contracts.machine_contracts import ContractError,validate_schema
from msplatform.io.file_identity import file_sha256,repository_text_sha256
from msplatform.io.manifest_records import file_record
from msplatform.assembly.port_mating import derive_direct_mating_translation,derive_mating_translation_with_gap
from msplatform.inputs.connection import load_connection_profile_registry
from msplatform.applications.connection import validate_port_pair,write_port_connection_validation,verify_port_connection_file
from msplatform.results.connection import read_historical_pair_data,read_port_connection_validation


class ResolveConnectionTests(unittest.TestCase):
    def test_direct_mating_translation_is_derived_from_both_port_centers(self) -> None:
            rotation = [[0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]
            self.assertEqual(
                derive_direct_mating_translation(
                    rotation, [0.0, 0.0, 80.6], [-88.0, 0.0, -18.4]
                ),
                [-168.6, 0.0, -18.4],
            )

    def test_zero_gap_translation_is_exactly_direct_mating(self) -> None:
            rotation = [[0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]
            direct = derive_direct_mating_translation(
                rotation, [0.0, 0.0, 80.6], [-88.0, 0.0, -18.4]
            )
            with_gap = derive_mating_translation_with_gap(
                rotation,
                [0.0, 0.0, 80.6],
                [0.0, 0.0, 1.0],
                [-88.0, 0.0, -18.4],
                0.0,
            )
            self.assertEqual(with_gap, direct)

    def test_gap_translation_separates_centers_along_rotated_normal(self) -> None:
            rotation = [[0.0, 0.0, 1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]
            translation = derive_mating_translation_with_gap(
                rotation,
                [0.0, 0.0, 80.6],
                [0.0, 0.0, 1.0],
                [-88.0, 0.0, -18.4],
                3.2,
            )
            self.assertEqual(translation, [-171.79999999999998, 0.0, -18.4])
            transformed_center = [
                sum(row[index] * [0.0, 0.0, 80.6][index] for index in range(3))
                + translation[row_index]
                for row_index, row in enumerate(rotation)
            ]
            transformed_normal = [row[2] for row in rotation]
            separation = [
                downstream - upstream
                for downstream, upstream in zip(
                    [-88.0, 0.0, -18.4], transformed_center, strict=True
                )
            ]
            for actual, expected in zip(
                separation,
                [3.2 * component for component in transformed_normal],
                strict=True,
            ):
                self.assertAlmostEqual(actual, expected, delta=1e-12)

    def test_gap_translation_rejects_negative_gap_and_nonunit_normal(self) -> None:
            identity = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
            with self.assertRaisesRegex(ContractError, "gap must be nonnegative"):
                derive_mating_translation_with_gap(
                    identity,
                    [0.0, 0.0, 0.0],
                    [1.0, 0.0, 0.0],
                    [1.0, 0.0, 0.0],
                    -1.0,
                )
            with self.assertRaisesRegex(ContractError, "normal must be a unit vector"):
                derive_mating_translation_with_gap(
                    identity,
                    [0.0, 0.0, 0.0],
                    [2.0, 0.0, 0.0],
                    [1.0, 0.0, 0.0],
                    1.0,
                )

    def test_gap_translation_respects_negative_outward_normal_direction(self) -> None:
            identity = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
            translation = derive_mating_translation_with_gap(
                identity,
                [0.0, 0.0, 0.0],
                [-1.0, 0.0, 0.0],
                [0.0, 0.0, 0.0],
                2.0,
            )
            self.assertEqual(translation, [2.0, 0.0, 0.0])

    def test_gap_translation_rejects_nonrigid_rotation(self) -> None:
            with self.assertRaisesRegex(ContractError, "rotation is not orthonormal"):
                derive_mating_translation_with_gap(
                    [[2.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
                    [0.0, 0.0, 0.0],
                    [1.0, 0.0, 0.0],
                    [1.0, 0.0, 0.0],
                    1.0,
                )

    def test_direct_mating_translation_keeps_invalid_input_failures(self) -> None:
            identity = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
            with self.assertRaisesRegex(ContractError, "requires 3D rotation and centers"):
                derive_direct_mating_translation(
                    identity[:2], [0.0, 0.0, 0.0], [1.0, 0.0, 0.0]
                )
            with self.assertRaisesRegex(ContractError, "inputs must be finite"):
                derive_direct_mating_translation(
                    identity, [0.0, 0.0, math.nan], [1.0, 0.0, 0.0]
                )

    def setUp(self) -> None:
            self.temporary = tempfile.TemporaryDirectory()
            self.workspace_root = Path(self.temporary.name)
            self.repo_root = self.workspace_root / "simulation_repo"
            self.upstream_relative = (
                "src/msplatform/components/upstream/config/interfaces/provided/exit.json"
            )
            self.downstream_relative = (
                "src/msplatform/components/downstream/config/interfaces/required/entry.json"
            )
            self.upstream_path = self.repo_root / self.upstream_relative
            self.downstream_path = self.repo_root / self.downstream_relative
            self.upstream_source_relative = (
                "src/msplatform/components/upstream/config/baseline.json"
            )
            self.downstream_source_relative = (
                "src/msplatform/components/downstream/config/baseline.json"
            )
            self.upstream_source_path = self.repo_root / self.upstream_source_relative
            self.downstream_source_path = self.repo_root / self.downstream_source_relative
            self._write_json(
                self.upstream_source_path,
                {"interface": {"aperture_radius_mm": 2.5}},
            )
            self._write_json(
                self.downstream_source_path,
                {"interface": {"aperture_radius_mm": 2.5}},
            )
            self.upstream = self._port(
                "upstream", "exit", "provided", [0.0, 0.0, 0.0], [0.0, 0.0, 1.0]
            )
            self.downstream = self._port(
                "downstream", "entry", "required", [0.0, 0.0, 1.0], [0.0, 0.0, -1.0]
            )
            self.upstream["authority"] = self._authority(
                self.upstream_source_relative, self.upstream_source_path
            )
            self.downstream["authority"] = self._authority(
                self.downstream_source_relative, self.downstream_source_path
            )
            self.profile = {
                "schema_version": 3,
                "assembly_definition_id": "upstream_to_downstream",
                "connection_profile_id": "grounded_tube",
                "upstream": {
                    "component_id": "upstream",
                    "port_id": "exit",
                    "port_contract": self.upstream_relative,
                },
                "downstream": {
                    "component_id": "downstream",
                    "port_id": "entry",
                    "port_contract": self.downstream_relative,
                },
                "coupling_mode": "monolithic_joint_solve",
                "spatial_registration": {
                    "rotation_upstream_to_downstream": [
                        [1.0, 0.0, 0.0],
                        [0.0, 1.0, 0.0],
                        [0.0, 0.0, 1.0],
                    ],
                    "translation_mm": [0.0, 0.0, 0.0],
                    "expected_gap_mm": 1.0,
                    "position_tolerance_mm": 1e-6,
                    "angular_tolerance_rad": 1e-6,
                },
                "connector": {
                    "length_mm": 1.0,
                    "cross_section_binding": "upstream_grounded_shield_v1",
                    "wall_thickness_mm": 0.5,
                },
                "transition_aperture": {
                    "shape": "rectangle",
                    "full_width_mm": 3.0,
                    "full_height_mm": 3.2,
                    "width_axis_downstream_frame": [1.0, 0.0, 0.0],
                    "height_axis_downstream_frame": [0.0, 1.0, 0.0],
                },
                "minimum_clear_radius_mm": 1.5,
                "potential_alignment": {"mode": "continuous", "tolerance_V": 1e-9},
                "clock_alignment": {"mode": "same_origin", "offset_s": 0.0},
                "field_ownership_segments": [
                    {"start_mm": 0.0, "end_mm": 1.0, "owner": "assembly"}
                ],
            }
            self.registry_path = self.repo_root / "profiles.json"
            self._write_inputs()

    def tearDown(self) -> None:
            self.temporary.cleanup()

    @staticmethod
    def _port(
            component_id: str,
            port_id: str,
            direction: str,
            center: list[float],
            normal: list[float],
        ) -> dict:
            return {
                "schema_version": 4,
                "role": "component_port",
                "component_id": component_id,
                "port_id": port_id,
                "direction": direction,
                "profile_scope": {
                    "scope_id": "test_profile",
                    "scope_kind": "design_profile",
                    "family_experiment_port": False,
                },
                "state_contract": {
                    "schema_id": "component_particle_state",
                    "schema_version": 1,
                },
                "coordinate_frame": {
                    "frame_id": f"{component_id}_frame",
                    "length_unit": "mm",
                    "handedness": "right_handed",
                },
                "mating_surface": {
                    "center_mm": center,
                    "outward_normal": normal,
                    "aperture_radius_mm": 2.5,
                    "potential_V": 0.0,
                },
                "clock": {"time_unit": "s", "origin_id": "instrument_trigger"},
                "field_boundary": {"field_reaches_surface": False},
            }

    def _write_json(self, path: Path, value: dict) -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")

    def test_both_public_registry_boundaries_reject_malformed_nested_profile(self) -> None:
            registry = load_connection_profile_registry(self.registry_path)
            del registry["profiles"][0]["connector"]["length_mm"]
            self._write_json(self.registry_path, registry)
            with self.assertRaises(ContractError):
                load_connection_profile_registry(self.registry_path)
            with self.assertRaises(ContractError):
                validate_port_pair(registry, "grounded_tube", source_root=self.repo_root, artifact_root=self.workspace_root / "artifacts/projects")

    def test_current_profile_resolution_rejects_retired_state_transport(self) -> None:
            self.profile['coupling_mode'] = 'state_handoff'
            self._write_inputs()
            with self.assertRaises(ContractError):
                self._resolve()

    def test_resolves_explicit_five_tuple_and_source_hashes(self) -> None:
            resolved = self._resolve()
            self.assertEqual(
                resolved["selection"],
                {
                    "upstream_component_id": "upstream",
                    "upstream_port_id": "exit",
                    "downstream_component_id": "downstream",
                    "downstream_port_id": "entry",
                    "connection_profile_id": "grounded_tube",
                },
            )
            self.assertEqual(resolved["compatibility"]["status"], "pass")
            self.assertEqual(len(resolved["sources"]["profile_sha256"]), 64)
            self.assertEqual(resolved["effective_clear_radius_mm"], 1.5)
            self.assertEqual(
                resolved["port_geometry"]["upstream"]["coordinate_frame"],
                self.upstream["coordinate_frame"],
            )
            self.assertEqual(
                resolved["port_geometry"]["downstream"]["mating_surface"],
                self.downstream["mating_surface"],
            )
            self.assertEqual(
                resolved["port_geometry"]["upstream"]["clock"],
                {"time_unit": "s", "origin_id": "instrument_trigger"},
            )
            self.assertEqual(
                resolved["port_geometry"]["downstream"]["clock"],
                {"time_unit": "s", "origin_id": "instrument_trigger"},
            )
            self.assertEqual(
                resolved["transition_aperture"],
                {
                    "shape": "rectangle",
                    "coordinate_frame_id": "downstream_frame",
                    "center_mm": [0.0, 0.0, 1.0],
                    "surface_normal": [0.0, 0.0, -1.0],
                    "full_width_mm": 3.0,
                    "full_height_mm": 3.2,
                    "width_axis": [1.0, 0.0, 0.0],
                    "height_axis": [0.0, 1.0, 0.0],
                },
            )
            self.assertNotIn("transition_aperture", self.upstream)
            self.assertNotIn("transition_aperture", self.downstream)

    def test_static_upstream_binding_requires_run_local_materialization(self) -> None:
            template = json.loads(json.dumps(self.profile))
            template["upstream"].pop("port_contract")
            template["upstream"]["port_binding"] = "source_run_resolved_design"
            registry = {
                "schema_version": 3,
                "role": "connection_profile_registry",
                "assembly_definition_id": "upstream_to_downstream",
                "profiles": [template],
            }
            validate_schema(template, "connection_profile_v3.schema.json")
            with self.assertRaisesRegex(ContractError, "port binding is unresolved"):
                validate_port_pair(
                    registry, "grounded_tube", source_root=self.repo_root, artifact_root=self.workspace_root / "artifacts/projects"
                )

            run_local = json.loads(json.dumps(registry))
            upstream = run_local["profiles"][0]["upstream"]
            upstream.pop("port_binding")
            upstream["port_contract"] = file_record(self.upstream_path,recorded_path=Path(self.upstream_relative))
            resolved = validate_port_pair(
                run_local, "grounded_tube", source_root=self.repo_root, artifact_root=self.workspace_root / "artifacts/projects"
            )
            self.assertEqual(resolved["compatibility"]["status"], "pass")

    def test_upstream_binding_is_exclusive_and_downstream_requires_contract(self) -> None:
            invalid_upstream = json.loads(json.dumps(self.profile))
            invalid_upstream["upstream"]["port_binding"] = (
                "source_run_resolved_design"
            )
            with self.assertRaises(ContractError):
                validate_schema(invalid_upstream, "connection_profile_v3.schema.json")

            invalid_downstream = json.loads(json.dumps(self.profile))
            invalid_downstream["downstream"].pop("port_contract")
            invalid_downstream["downstream"]["port_binding"] = (
                "source_run_resolved_design"
            )
            with self.assertRaises(ContractError):
                validate_schema(invalid_downstream, "connection_profile_v3.schema.json")

    def test_rejects_stale_authority_and_binding_value_drift(self) -> None:
            self.upstream["authority"]["source"]["sha256"] = "A" * 64
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "source SHA-256 is stale"):
                self._resolve()
            self.upstream["authority"]["source"]["sha256"] = file_sha256(
                self.upstream_source_path
            )
            self.upstream["mating_surface"]["aperture_radius_mm"] = 2.4
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "binding value differs"):
                self._resolve()

    def test_rejects_wrong_port_identity_and_direction(self) -> None:
            self.upstream["direction"] = "required"
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "direction must be provided"):
                self._resolve()
            self.upstream["direction"] = "provided"
            self.upstream["port_id"] = "other_exit"
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "identity differs"):
                self._resolve()

    def test_rejects_component_port_without_profile_scope(self) -> None:
            del self.upstream["profile_scope"]
            self._write_inputs()
            with self.assertRaises(ContractError):
                self._resolve()

    def test_rejects_normal_gap_and_rotation_conflicts(self) -> None:
            self.downstream["mating_surface"]["outward_normal"] = [0.0, 0.0, 1.0]
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "normals are not opposed"):
                self._resolve()
            self.downstream["mating_surface"]["outward_normal"] = [0.0, 0.0, -1.0]
            self.profile["spatial_registration"]["expected_gap_mm"] = 2.0
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "gap differs"):
                self._resolve()
            self.profile["spatial_registration"]["expected_gap_mm"] = 1.0
            self.profile["spatial_registration"]["rotation_upstream_to_downstream"][0][0] = 2.0
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "not orthonormal"):
                self._resolve()

    def test_rejects_aperture_potential_and_clock_conflicts(self) -> None:
            self.profile["minimum_clear_radius_mm"] = 2.1
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "aperture"):
                self._resolve()
            self.profile["minimum_clear_radius_mm"] = 1.5
            self.downstream["mating_surface"]["potential_V"] = 1.0
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "potential step"):
                self._resolve()
            self.downstream["mating_surface"]["potential_V"] = 0.0
            self.downstream["clock"]["origin_id"] = "other_trigger"
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "clock alignment"):
                self._resolve()

    def test_rejects_transition_aperture_axis_conflicts(self) -> None:
            aperture = self.profile["transition_aperture"]
            aperture["width_axis_downstream_frame"] = [2.0, 0.0, 0.0]
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "width axis is not a unit vector"):
                self._resolve()

            aperture["width_axis_downstream_frame"] = [0.0, 0.0, 1.0]
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "not in the downstream mating plane"):
                self._resolve()

            aperture["width_axis_downstream_frame"] = [1.0, 0.0, 0.0]
            aperture["height_axis_downstream_frame"] = [1.0, 0.0, 0.0]
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "in-plane axes are not orthogonal"):
                self._resolve()

    def test_transition_aperture_is_an_effective_clearance_not_a_threshold(self) -> None:
            self.profile["minimum_clear_radius_mm"] = 0.4
            self.profile["transition_aperture"]["full_width_mm"] = 1.0
            self.profile["transition_aperture"]["full_height_mm"] = 0.9
            self._write_inputs()
            resolved = self._resolve()
            self.assertEqual(resolved["effective_clear_radius_mm"], 0.45)
            self.assertEqual(self.profile["minimum_clear_radius_mm"], 0.4)

    def test_profile_rejects_a_second_transition_aperture_center_authority(self) -> None:
            self.profile["transition_aperture"]["center_mm"] = [0.0, 0.0, 1.0]
            self._write_inputs()
            with self.assertRaises(ContractError):
                self._resolve()

    def test_declared_clock_offset_preserves_both_materialized_origins(self) -> None:
            self.downstream["clock"]["origin_id"] = "downstream_trigger"
            self.profile["clock_alignment"] = {
                "mode": "declared_offset",
                "offset_s": 2.5e-6,
            }
            self._write_inputs()
            resolved = self._resolve()
            self.assertEqual(
                resolved["port_geometry"]["upstream"]["clock"]["origin_id"],
                "instrument_trigger",
            )
            self.assertEqual(
                resolved["port_geometry"]["downstream"]["clock"]["origin_id"],
                "downstream_trigger",
            )
            self.assertEqual(resolved["clock_alignment"]["offset_s"], 2.5e-6)

    def test_rejects_field_gap_overlap_and_missing_overlap_owner(self) -> None:
            self.profile["field_ownership_segments"] = [
                {"start_mm": 0.1, "end_mm": 1.0, "owner": "field_free"}
            ]
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "field responsibility has a gap"):
                self._resolve()
            self.profile["field_ownership_segments"] = [
                {"start_mm": 0.0, "end_mm": 0.6, "owner": "upstream"},
                {"start_mm": 0.5, "end_mm": 1.0, "owner": "downstream"},
            ]
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "field responsibility has a overlap"):
                self._resolve()
            self.profile["field_ownership_segments"] = [
                {"start_mm": 0.0, "end_mm": 1.0, "owner": "upstream"}
            ]
            self.profile["coupling_mode"] = "field_overlap"
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "assembly-owned"):
                self._resolve()

    def test_rejects_field_responsibility_missing_at_active_port(self) -> None:
            # A joint-field plan still requires the correct owner at each active port.
            self.profile['field_ownership_segments'] = [
                dict(start_mm=0., end_mm=.25, owner='field_free'),
                dict(start_mm=.25, end_mm=.75, owner='assembly'),
                dict(start_mm=.75, end_mm=1., owner='field_free')]
            self.upstream["field_boundary"]["field_reaches_surface"] = True
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "upstream field responsibility"):
                self._resolve()
            self.upstream["field_boundary"]["field_reaches_surface"] = False
            self.downstream["field_boundary"]["field_reaches_surface"] = True
            self._write_inputs()
            with self.assertRaisesRegex(ContractError, "downstream field responsibility"):
                self._resolve()

    def test_zero_length_direct_mating_has_no_connector_field_segment(self) -> None:
            self.downstream["mating_surface"]["center_mm"] = [0.0, 0.0, 1e-14]
            registration = self.profile["spatial_registration"]
            registration["expected_gap_mm"] = 0.0
            self.profile["connector"]["length_mm"] = 0.0
            self.profile["field_ownership_segments"] = []
            self._write_inputs()
            resolved = self._resolve()
            self.assertEqual(resolved["spatial_registration"]["actual_gap_mm"], 0.0)

    @staticmethod
    def _authority(relative,source_path):
        return dict(source=file_record(source_path,recorded_path=Path(relative)),bindings=[dict(
            port_json_pointer='/mating_surface/aperture_radius_mm',source_json_pointer='/interface/aperture_radius_mm')])

    def _write_inputs(self):
        self._write_json(self.upstream_path,self.upstream);self._write_json(self.downstream_path,self.downstream)
        self.profile['upstream']['port_contract']=file_record(self.upstream_path,recorded_path=Path(self.upstream_relative))
        self.profile['downstream']['port_contract']=file_record(self.downstream_path,recorded_path=Path(self.downstream_relative))
        self._write_json(self.registry_path,dict(schema_version=3,role='connection_profile_registry',
            assembly_definition_id='upstream_to_downstream',profiles=[self.profile]))

    def _resolve(self):
        return validate_port_pair(load_connection_profile_registry(self.registry_path),'grounded_tube',self.repo_root,
            artifact_root=self.workspace_root/'explicit_pair_payload')

    def _write_artifact_inputs(self,base=None):
        base=self.workspace_root/'explicit_pair_payload' if base is None else base
        base.mkdir(parents=True,exist_ok=True)
        source=base/'baseline.json';source.write_bytes(b'{\r\n  "interface": {"aperture_radius_mm": 2.5}\r\n}\r\n')
        port=copy.deepcopy(self.upstream);port['authority']=self._authority(str(source),source)
        port_path=base/'exit.json';self._write_json(port_path,port)
        profile=copy.deepcopy(self.profile);profile['upstream']['port_contract']=file_record(port_path)
        registry=base/'profiles.json';self._write_json(registry,dict(schema_version=3,role='connection_profile_registry',
            assembly_definition_id='upstream_to_downstream',profiles=[profile]))
        return registry

    def test_explicit_artifact_base_keeps_raw_records_and_never_guesses_a_sibling(self):
        registry=self._write_artifact_inputs();base=registry.parent
        report=self.repo_root/'report.json'
        write_port_connection_validation(registry,'grounded_tube',report,self.repo_root,artifact_root=base)
        verify_port_connection_file(report,source_root=self.repo_root,artifact_root=base)
        value=json.loads(report.read_bytes());record=value['sources']['upstream_authority']
        self.assertTrue(Path(record['path']).is_absolute())
        self.assertEqual(record['sha256'],file_sha256(base/'baseline.json'))
        self.assertNotEqual(record['sha256'],repository_text_sha256(base/'baseline.json'))
        with self.assertRaisesRegex(ContractError,'outside'):
            validate_port_pair(load_connection_profile_registry(registry),'grounded_tube',self.repo_root)
        before=report.read_bytes();payload=(base/'baseline.json').read_bytes()
        (base/'baseline.json').write_bytes(payload.replace(b'\r\n',b'\n'))
        with self.assertRaisesRegex(ContractError,'source SHA-256 is stale'):
            verify_port_connection_file(report,source_root=self.repo_root,artifact_root=base)
        self.assertEqual(report.read_bytes(),before)

    def test_nested_artifact_and_repository_authorities_both_use_current_raw_identity(self):
        registry=self._write_artifact_inputs(self.repo_root/'nested_payload');base=registry.parent
        report=self.repo_root/'report.json'
        write_port_connection_validation(registry,'grounded_tube',report,self.repo_root,artifact_root=base)
        original=self.downstream_source_path.read_bytes()
        changed=original.replace(b'\r\n',b'\n').replace(b'\n',b'\r\n') if b'\r\n' not in original else original.replace(b'\r\n',b'\n')
        self.downstream_source_path.write_bytes(changed)
        with self.assertRaisesRegex(ContractError,'source SHA-256 is stale'):
            verify_port_connection_file(report,source_root=self.repo_root,artifact_root=base)

    def test_moved_artifacts_are_not_relocated_by_legacy_prefix_or_new_root(self):
        registry=self._write_artifact_inputs();value=load_connection_profile_registry(registry)
        base=registry.parent;new_base=self.workspace_root/'moved_payload';base.rename(new_base)
        with self.assertRaisesRegex(ContractError,'outside'):
            validate_port_pair(value,'grounded_tube',self.repo_root,artifact_root=new_base)
        value['profiles'][0]['upstream']['port_contract']['path']='artifacts/projects/upstream/exit.json'
        with self.assertRaisesRegex(ContractError,'missing'):
            validate_port_pair(value,'grounded_tube',self.repo_root,artifact_root=new_base)

    def test_source_scope_rejects_parent_escape_and_accepts_explicit_root_relative_files(self):
        value=load_connection_profile_registry(self.registry_path)
        for path in ('../outside.json',str(self.workspace_root/'outside.json')):
            invalid=copy.deepcopy(value);invalid['profiles'][0]['upstream']['port_contract']['path']=path
            with self.subTest(path=path),self.assertRaises(ContractError):
                validate_port_pair(invalid,'grounded_tube',self.repo_root)
        moved=self.repo_root/'ordinary_author_port.json';moved.write_bytes(self.upstream_path.read_bytes())
        value['profiles'][0]['upstream']['port_contract']=file_record(moved,recorded_path=Path(moved.name))
        self.assertEqual(validate_port_pair(value,'grounded_tube',self.repo_root)['compatibility']['status'],'pass')

    def test_current_file_records_reject_incomplete_or_stale_authority(self):
        value=load_connection_profile_registry(self.registry_path)
        for field in ('path','exists','bytes','sha256'):
            invalid=copy.deepcopy(value);del invalid['profiles'][0]['upstream']['port_contract'][field]
            with self.subTest(field=field),self.assertRaises(ContractError):
                validate_port_pair(invalid,'grounded_tube',self.repo_root)
        value['profiles'][0]['upstream']['port_contract']['sha256']='A'*64
        with self.assertRaisesRegex(ContractError,'source SHA-256 is stale'):
            validate_port_pair(value,'grounded_tube',self.repo_root)

    def test_current_reports_do_not_manufacture_an_assembly_plan_and_reject_edits(self):
        report=self.repo_root/'report.json'
        write_port_connection_validation(self.registry_path,'grounded_tube',report,self.repo_root)
        verify_port_connection_file(report,source_root=self.repo_root)
        value=json.loads(report.read_bytes())
        self.assertEqual((value['schema_version'],value['role']),(3,'validated_port_connection'))
        self.assertNotIn('execution_steps',value);self.assertNotIn('composition',value)
        self.assertFalse((self.repo_root/'composition_plan.json').exists())
        value['effective_clear_radius_mm']=1.9;self._write_json(report,value)
        with self.assertRaisesRegex(ContractError,'differs'):
            verify_port_connection_file(report,source_root=self.repo_root)

    def test_reverification_rejects_changed_component_port(self):
        report=self.repo_root/'report.json'
        write_port_connection_validation(self.registry_path,'grounded_tube',report,self.repo_root)
        self.upstream['mating_surface']['aperture_radius_mm']=2.4;self._write_json(self.upstream_path,self.upstream)
        with self.assertRaisesRegex(ContractError,'source SHA-256 is stale'):
            verify_port_connection_file(report,source_root=self.repo_root)

    def test_real_cli_outside_repository_validates_reverifies_and_refuses_corrupt_source(self):
        report=self.repo_root/'report.json';environment={**os.environ,'PYTHONPATH':str(REPO_ROOT/'src')}
        command=[sys.executable,'-m','msplatform.cli']
        actual=subprocess.run(command+['connection-validate','--registry',str(self.registry_path),'--profile-id','grounded_tube',
            '--source-root',str(self.repo_root),'--output',str(report)],cwd=self.workspace_root,env=environment,capture_output=True,text=True,timeout=30)
        self.assertEqual(actual.returncode,0,actual.stdout+actual.stderr)
        arguments=['connection-verify','--report',str(report),'--source-root',str(self.repo_root)]
        actual=subprocess.run(command+arguments,cwd=self.workspace_root,env=environment,capture_output=True,text=True,timeout=30)
        self.assertEqual(actual.returncode,0,actual.stdout+actual.stderr);self.assertIn('PORT_CONNECTION_VERIFIED=PASS',actual.stdout)
        original=report.read_bytes();self.upstream_source_path.write_text('{}',encoding='utf8')
        actual=subprocess.run(command+arguments,cwd=self.workspace_root,env=environment,capture_output=True,text=True,timeout=30)
        self.assertNotEqual(actual.returncode,0);self.assertEqual(report.read_bytes(),original)

    def test_current_connection_rejects_retired_id_and_owner_fields(self):
        registry = load_connection_profile_registry(self.registry_path)
        variants = []
        old_version = copy.deepcopy(registry); old_version['schema_version'] = 2
        variants.append(old_version)
        old_registry = copy.deepcopy(registry)
        old_registry['integration_id'] = old_registry.pop('assembly_definition_id')
        variants.append(old_registry)
        old_profile = copy.deepcopy(registry)
        profile = old_profile['profiles'][0]
        profile['integration_id'] = profile.pop('assembly_definition_id')
        variants.append(old_profile)
        old_endpoint = copy.deepcopy(registry)
        endpoint = old_endpoint['profiles'][0]['upstream']
        endpoint['project_id'] = endpoint.pop('component_id')
        variants.append(old_endpoint)
        old_owner = copy.deepcopy(registry)
        old_owner['profiles'][0]['field_ownership_segments'][0]['owner'] = 'integration'
        variants.append(old_owner)
        for variant in variants:
            with self.subTest(variant=variant), self.assertRaises(ContractError):
                validate_port_pair(variant, 'grounded_tube', self.repo_root)
        old_port = copy.deepcopy(self.upstream)
        old_port['schema_version'] = 3
        old_port['project_id'] = old_port.pop('component_id')
        with self.assertRaises(ContractError):
            validate_schema(old_port, 'component_port_v4.schema.json')
        report = self._resolve()
        self.assertEqual(report['assembly_definition_id'], 'upstream_to_downstream')
        self.assertEqual(report['field_ownership_segments'][0]['owner'], 'assembly')
        self.assertNotIn('integration_id', report)
        self.assertNotIn('upstream_project_id', report['selection'])
        legacy_report = copy.deepcopy(report)
        legacy_report['schema_version'] = 2
        with self.assertRaises(ContractError):
            read_port_connection_validation(legacy_report)

    def test_retired_current_authors_and_old_executable_do_not_reenter(self):
        value=load_connection_profile_registry(self.registry_path);value['schema_version']=1
        with patch('msplatform.applications.connection.resolve_port_connection') as untouched,self.assertRaises(ContractError):
            validate_port_pair(value,'grounded_tube',self.repo_root)
        untouched.assert_not_called()
        self.assertTrue(module_is_retired('msplatform.workflows.connection_inputs'))
        actual=subprocess.run([sys.executable,'-m','msplatform.workflows.connection_inputs'],cwd=self.workspace_root,
            env={**os.environ,'PYTHONPATH':str(REPO_ROOT/'src')},capture_output=True,text=True,timeout=20)
        self.assertNotEqual(actual.returncode,0)

    def test_original_pair1_bytes_cold_read_without_current_author_or_plan_creation(self):
        def identity(name,payload,digest):return dict(path=name,exists=True,bytes=len(payload),sha256=digest)
        plan_record=identity('sealed/plan.json',_HISTORICAL_PAIR_PLAN_BYTES,_HISTORICAL_PAIR_PLAN_SHA)
        resolved_record=identity('sealed/resolved.json',_HISTORICAL_PAIR_RESOLVED_BYTES,_HISTORICAL_PAIR_RESOLVED_SHA)
        before=(_HISTORICAL_PAIR_PLAN_BYTES,_HISTORICAL_PAIR_RESOLVED_BYTES)
        value=read_historical_pair_data(*before,plan_identity=plan_record,resolved_identity=resolved_record)
        self.assertEqual(value['plan']['schema_version'],1)
        self.assertEqual(value['resolved']['effective_clear_radius_mm'],1.5)
        for payload in (_HISTORICAL_PAIR_RESOLVED_BYTES+b' ',_HISTORICAL_PAIR_RESOLVED_BYTES.replace(b'1.5',b'1.9',1)):
            with self.assertRaisesRegex(ContractError,'immutable identity'):
                read_historical_pair_data(_HISTORICAL_PAIR_PLAN_BYTES,payload,plan_identity=plan_record,resolved_identity=resolved_record)
        with self.assertRaises(ContractError):read_port_connection_validation(value['resolved'])
        value['resolved']['effective_clear_radius_mm']=99
        self.assertEqual(before,(_HISTORICAL_PAIR_PLAN_BYTES,_HISTORICAL_PAIR_RESOLVED_BYTES))


# Exact original pair1 publication bytes; cold data only, never current author inputs.
_HISTORICAL_PAIR_PLAN_BYTES = b'{\r\n  "schema_version": 1,\r\n  "role": "integration_composition_plan_do_not_edit",\r\n  "integration_id": "upstream_to_downstream",\r\n  "selection": {\r\n    "upstream_project_id": "upstream",\r\n    "upstream_port_id": "exit",\r\n    "downstream_project_id": "downstream",\r\n    "downstream_port_id": "entry",\r\n    "connection_profile_id": "grounded_tube"\r\n  },\r\n  "resolved_connection": {\r\n    "path": "C:\\\\Users\\\\Liao\\\\AppData\\\\Local\\\\Temp\\\\tmpze6r_5d9\\\\simulation_repo\\\\resolved.json",\r\n    "sha256": "E43DB083BE145B451B7B0DB9F7999AD303EC74850088745727ACB47E45DA8FDE"\r\n  },\r\n  "coupling_mode": "monolithic_joint_solve",\r\n  "execution_steps": []\r\n}\r\n'
_HISTORICAL_PAIR_PLAN_SHA = '9E28385A71770CE50FDC3215953D845DEDCD08040805A0901E6A406CAD08F325'
_HISTORICAL_PAIR_RESOLVED_BYTES = b'{\r\n  "schema_version": 1,\r\n  "role": "resolved_connection_do_not_edit",\r\n  "integration_id": "upstream_to_downstream",\r\n  "selection": {\r\n    "upstream_project_id": "upstream",\r\n    "upstream_port_id": "exit",\r\n    "downstream_project_id": "downstream",\r\n    "downstream_port_id": "entry",\r\n    "connection_profile_id": "grounded_tube"\r\n  },\r\n  "sources": {\r\n    "profile_sha256": "76555BC8C7D5838790BBA90EF15FCC577BD9AF82975A4D096F73957670699557",\r\n    "upstream_port": {\r\n      "path": "src/msplatform/components/upstream/config/interfaces/provided/exit.json",\r\n      "sha256": "C4E65F6BFABA18C2093B3D14D04D7D094FC341E7F6B5941B840EB6D707C2B731"\r\n    },\r\n    "downstream_port": {\r\n      "path": "src/msplatform/components/downstream/config/interfaces/required/entry.json",\r\n      "sha256": "FE55EF4833EF9A07C5CF29472CEFFE394684792F63DABB2DDBA47EAAD1A5659E"\r\n    },\r\n    "upstream_authority": {\r\n      "path": "src/msplatform/components/upstream/config/baseline.json",\r\n      "sha256": "9EFED80A8AE1B07179579DFFE58CDDD137C45C09E2CA27BEC9DDCE75FBF92F25"\r\n    },\r\n    "downstream_authority": {\r\n      "path": "src/msplatform/components/downstream/config/baseline.json",\r\n      "sha256": "9EFED80A8AE1B07179579DFFE58CDDD137C45C09E2CA27BEC9DDCE75FBF92F25"\r\n    },\r\n    "profile_registry": {\r\n      "path": "profiles.json",\r\n      "sha256": "276626B13C059BC11BD16B84C34739917C2B97BA8AEA46A6C82513EC691C08F6"\r\n    }\r\n  },\r\n  "coupling_mode": "monolithic_joint_solve",\r\n  "spatial_registration": {\r\n    "rotation_upstream_to_downstream": [\r\n      [\r\n        1.0,\r\n        0.0,\r\n        0.0\r\n      ],\r\n      [\r\n        0.0,\r\n        1.0,\r\n        0.0\r\n      ],\r\n      [\r\n        0.0,\r\n        0.0,\r\n        1.0\r\n      ]\r\n    ],\r\n    "translation_mm": [\r\n      0.0,\r\n      0.0,\r\n      0.0\r\n    ],\r\n    "expected_gap_mm": 1.0,\r\n    "position_tolerance_mm": 1e-06,\r\n    "angular_tolerance_rad": 1e-06,\r\n    "actual_gap_mm": 1.0,\r\n    "transformed_upstream_normal": [\r\n      0.0,\r\n      0.0,\r\n      1.0\r\n    ]\r\n  },\r\n  "connector": {\r\n    "length_mm": 1.0,\r\n    "cross_section_binding": "upstream_grounded_shield_v1",\r\n    "wall_thickness_mm": 0.5\r\n  },\r\n  "port_geometry": {\r\n    "upstream": {\r\n      "coordinate_frame": {\r\n        "frame_id": "upstream_frame",\r\n        "length_unit": "mm",\r\n        "handedness": "right_handed"\r\n      },\r\n      "mating_surface": {\r\n        "center_mm": [\r\n          0.0,\r\n          0.0,\r\n          0.0\r\n        ],\r\n        "outward_normal": [\r\n          0.0,\r\n          0.0,\r\n          1.0\r\n        ],\r\n        "aperture_radius_mm": 2.5,\r\n        "potential_V": 0.0\r\n      },\r\n      "clock": {\r\n        "time_unit": "s",\r\n        "origin_id": "instrument_trigger"\r\n      }\r\n    },\r\n    "downstream": {\r\n      "coordinate_frame": {\r\n        "frame_id": "downstream_frame",\r\n        "length_unit": "mm",\r\n        "handedness": "right_handed"\r\n      },\r\n      "mating_surface": {\r\n        "center_mm": [\r\n          0.0,\r\n          0.0,\r\n          1.0\r\n        ],\r\n        "outward_normal": [\r\n          0.0,\r\n          0.0,\r\n          -1.0\r\n        ],\r\n        "aperture_radius_mm": 2.5,\r\n        "potential_V": 0.0\r\n      },\r\n      "clock": {\r\n        "time_unit": "s",\r\n        "origin_id": "instrument_trigger"\r\n      }\r\n    }\r\n  },\r\n  "transition_aperture": {\r\n    "shape": "rectangle",\r\n    "coordinate_frame_id": "downstream_frame",\r\n    "center_mm": [\r\n      0.0,\r\n      0.0,\r\n      1.0\r\n    ],\r\n    "surface_normal": [\r\n      0.0,\r\n      0.0,\r\n      -1.0\r\n    ],\r\n    "full_width_mm": 3.0,\r\n    "full_height_mm": 3.2,\r\n    "width_axis": [\r\n      1.0,\r\n      0.0,\r\n      0.0\r\n    ],\r\n    "height_axis": [\r\n      0.0,\r\n      1.0,\r\n      0.0\r\n    ]\r\n  },\r\n  "effective_clear_radius_mm": 1.5,\r\n  "potential_alignment": {\r\n    "mode": "continuous",\r\n    "tolerance_V": 1e-09,\r\n    "actual_step_V": 0.0\r\n  },\r\n  "clock_alignment": {\r\n    "mode": "same_origin",\r\n    "offset_s": 0.0\r\n  },\r\n  "field_ownership_segments": [\r\n    {\r\n      "start_mm": 0.0,\r\n      "end_mm": 1.0,\r\n      "owner": "integration"\r\n    }\r\n  ],\r\n  "compatibility": {\r\n    "status": "pass",\r\n    "checks": [\r\n      "explicit_selection",\r\n      "state_contract",\r\n      "coordinate_units",\r\n      "mating_normals",\r\n      "surface_gap",\r\n      "transition_aperture_geometry",\r\n      "clear_aperture",\r\n      "potential_alignment",\r\n      "clock_alignment",\r\n      "field_responsibility"\r\n    ]\r\n  }\r\n}\r\n'
_HISTORICAL_PAIR_RESOLVED_SHA = 'E43DB083BE145B451B7B0DB9F7999AD303EC74850088745727ACB47E45DA8FDE'

"""The installed SIMION compiler needs geometry, never a flight request/source."""
from __future__ import annotations
from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts

from msplatform.applications.capability_planning import compile_admitted_simion_geometry as compile_assembly_geometry

import copy
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.adapters.simion.model_types import CompiledSimionGeometry
from msplatform.adapters.simion.geometry_compiler import compile_geometry
from msplatform.adapters.simion.resources import gem_template_path


def compiler_inputs(root):
    """Current split geometry inputs; root retained for existing caller signatures."""
    from msplatform import assembly as assembly_api, components, examples
    case = examples.load_example_document('rf_split_oatof_native_small_v1')
    parts = {name: components.resolve_component(request) for name, request in case['component_requests'].items()}
    instrument = assembly_api.assemble(case['composition'], parts)
    snapshot = dict(composition_plan=instrument.composition_plan, components_resolved=instrument.components_resolved)
    compiled = compile_geometry(admit_split_geometry_facts(snapshot), numerics=case['numerics']['geometry'])
    return snapshot, case['numerics']['geometry'], dict(electrode_bindings=compiled.frontend_geometry['electrode_bindings'])


def independent_rf_inputs(request=None):
    """Build two real RF instances from package inputs, without a TOF placeholder."""
    from msplatform import assembly as assembly_api, components as component_api, examples as example_api
    from msplatform.contracts.rigid_transform import RigidTransform
    study = example_api.load_example_document('rf_split_oatof_native_small_v1')
    request = study['component_requests']['multipole'] if request is None else request
    parts = {name: component_api.resolve_component(request) for name in ('first', 'second')}
    registered = assembly_api.mate_ports(parts['first'].port('mechanical_exit'),
        parts['second'].port('mechanical_entrance'),
        rotation=[[1., 0., 0.], [0., 1., 0.], [0., 0., 1.]], gap_mm=1.0)
    first_pose = RigidTransform(parts['first'].assembly_interface['local_frame_id'], 'rf_test_global',
        [[1., 0., 0.], [0., 1., 0.], [0., 0., 1.]], [0., 0., 0.])
    registered = registered.then(first_pose)
    composition = dict(schema_version=5, role='assembly_composition', assembly_definition_id='instrument_assembly',
        assembly_frame_id='rf_test_global',
        position_tolerance_mm=1e-9, angular_tolerance_rad=1e-12,
        instances=[dict(instance_id='first', component_id='rf_multipole_ion_optics',
                        transform=RigidTransform(parts['first'].assembly_interface['local_frame_id'], 'rf_test_global',
                            [[1., 0., 0.], [0., 1., 0.], [0., 0., 1.]], [0., 0., 0.]).to_contract()),
                   dict(instance_id='second', component_id='rf_multipole_ion_optics', transform=registered.to_contract())],
        connections=[], containments=[])
    instrument = assembly_api.assemble(composition, parts)
    numerics = dict(component_domains={name:dict(cell_mm_xyz=dict(x=.2,y=.2,z=.1)) for name in parts})
    return instrument, numerics


class SimionGeometryCompilerTests(unittest.TestCase):
    def test_retired_compound_identity_only_retains_refusal_protection(self):
        from msplatform.adapters.simion.tracing_execution import _guard_complete_tof_flight
        for key in ('component_id', 'project_id'):
            geometry = dict(composition_plan=dict(components={'tof': {
                key: 'single_reflection_oa_tof_mass_analyzer'}}, scope=dict(instance_ids=['tof'])))
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'original births'):
                _guard_complete_tof_flight(geometry, {'scope': 'local_component'})
        current = dict(composition_plan=dict(components={'tof': {
            'component_id': 'single_reflection_tof'}}, scope=dict(instance_ids=['tof'])))
        _guard_complete_tof_flight(current, {'scope': 'local_component'})
        # Historical refusal is not an admission alias for current execution.
        from msplatform.assembly.model import Assembly
        instrument, numerics = independent_rf_inputs()
        plan = copy.deepcopy(instrument.composition_plan)
        plan['components']['first']['project_id'] = plan['components']['first'].pop('component_id')
        with self.assertRaises(ValueError):
            compile_assembly_geometry(Assembly(plan, instrument.components_resolved), numerics=numerics)

    def test_geometry_only_complete_specs_and_split_frontend_exact_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            assembly, numerics, options = compiler_inputs(Path(directory))
            original = copy.deepcopy((assembly, numerics))
            with patch("subprocess.Popen", side_effect=AssertionError("no native process")), \
                    patch.object(Path, "write_text", side_effect=AssertionError("no output writes")), \
                    patch.object(Path, "mkdir", side_effect=AssertionError("no run creation")):
                result = compile_geometry(admit_split_geometry_facts(assembly), numerics=numerics)
            self.assertIsInstance(result, CompiledSimionGeometry)
            self.assertEqual((assembly, numerics), original)
            self.assertEqual(set(result.frontend_gems), {"parent"})
            self.assertIn("pa_define(", result.frontend_gems["parent"])
            self.assertEqual([s["role"] for s in result.downstream_specs], ["flight_tube","reflectron","detector"])
            self.assertTrue(all(s["action"]=="gem2pa_only" for s in result.downstream_specs))
            self.assertTrue(all(s["template_context"]=="SIMION_GEM_Lua_global_var" for s in result.downstream_specs))
            for spec in result.downstream_specs:
                self.assertEqual(spec["template_text"].encode(), gem_template_path(spec["role"]).read_bytes())
                self.assertIn("pa_define(", spec["template_text"])
                self.assertNotIn("refine(", spec["template_text"])
                self.assertNotIn("fly(", spec["template_text"])
            self.assertEqual(set(result.downstream_specs[0]["template_variables"]), {"mmgu_axial","mmgu_radial","component"})
            detector = result.downstream_specs[2]["template_variables"]
            self.assertEqual(detector["radius"], assembly["components_resolved"]["tof"]["geometry_mm"]["detector_radius"])
            # Explicit native labels preserve the canonical split frontend text.
            canonical_gems = copy.deepcopy(result.frontend_gems)
            changed = copy.deepcopy(numerics)
            changed["electrode_group_native_ids"] = options["electrode_bindings"]
            result = compile_geometry(admit_split_geometry_facts(assembly), numerics=changed)
            self.assertEqual(result.frontend_gems, canonical_gems)
            for identity in result.provider_content_identities.values():
                self.assertEqual(set(identity), {"resolved_content_sha256", "component_interface_sha256"})
                self.assertTrue(all(len(value)==64 for value in identity.values()))

    def test_frozen_plan5_payload_decodes_exact_recorded_bytes_without_generator(self):
        import json
        from dataclasses import asdict
        from tests.contracts.test_support.legacy_plan5_geometry import load_legacy_geometry
        assembly, numerics, compiled = load_legacy_geometry()
        payload = dict(assembly=assembly, numerics=numerics, compiled=asdict(compiled))
        raw = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         '9eb2ae1c3dc0d8f9a559f125b0a55aab3a662fe6fc037d30d63feaeb6a04ff77')
        self.assertEqual(compiled.frontend_geometry['composition_plan']['schema_version'], 5)
        compiled.frontend_gems.clear()
        self.assertTrue(load_legacy_geometry()[2].frontend_gems)

    def test_current_template_source_pins(self):
        expected = {
            "flight_tube": "55c4dd8e249ad3af532047f77b235c700eae47e15951a2828f1605dfc9841f1e",
            "reflectron": "6bc686c9a4827827dc45eef13590ea2ccdc578038a05f90d8132afbb00f7b2fb",
            "detector": "7c6212a9161745bc9319ac03a65edba1991109b6d8fb27cbee37823f95b386cd",
        }
        for role, digest in expected.items():
            with self.subTest(role=role):
                self.assertEqual(hashlib.sha256(gem_template_path(role).read_bytes()).hexdigest(), digest)

    def test_expert_native_map_and_geometry_contract_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            assembly, numerics, options = compiler_inputs(Path(directory))
            for bad in ("missing", "extra", "collision", "boolean", "capacity", "old_plan", "source"):
                changed, model = copy.deepcopy(numerics), copy.deepcopy(assembly)
                changed["electrode_group_native_ids"] = copy.deepcopy(options["electrode_bindings"])
                mapping = changed["electrode_group_native_ids"]["multipole"]
                keys = list(mapping)
                if bad == "missing": mapping.pop(keys[0])
                elif bad == "extra": mapping["not_a_scientific_group"] = 999
                elif bad == "collision": mapping[keys[0]] = mapping[keys[1]]
                elif bad == "boolean": mapping[keys[0]] = True
                elif bad == "capacity": mapping[keys[0]] = 1001
                elif bad == "old_plan": model["composition_plan"]["schema_version"] = 3
                else: model["source"] = dict(particle_count=1)
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    compile_geometry(admit_split_geometry_facts(model), numerics=changed)

    def test_numerical_marker_cannot_change_the_physical_detector(self):
        with tempfile.TemporaryDirectory() as directory:
            assembly, numerics, _ = compiler_inputs(Path(directory))
            numerics["detector_marker"]["active_radius_mm"] += 1.
            with self.assertRaisesRegex(ValueError, "physical detector"):
                compile_geometry(admit_split_geometry_facts(assembly), numerics=numerics)

    def test_mechanical_plan_cannot_reauthorize_a_changed_gap_or_check(self):
        with tempfile.TemporaryDirectory() as directory:
            assembly, numerics, _ = compiler_inputs(Path(directory))
            for kind in ("gap", "checks"):
                changed = copy.deepcopy(assembly)
                plan = changed["composition_plan"]
                if kind == "gap":
                    plan["composition"]["connections"][0]["gap_mm"] += 1.
                else:
                    plan["connection_checks"] = []
                before = copy.deepcopy(changed)
                with self.subTest(kind=kind), self.assertRaises(ValueError):
                    compile_geometry(admit_split_geometry_facts(changed), numerics=numerics)
                self.assertEqual(changed, before)


    def test_public_independent_rf_pair_and_local_scope_compile_without_tof_or_native(self):
        from msplatform import assembly as assembly_api
        instrument, numerics = independent_rf_inputs()
        before = copy.deepcopy((instrument, numerics))
        with patch('subprocess.Popen', side_effect=AssertionError('no native process')), \
                patch.object(Path, 'write_text', side_effect=AssertionError('no output writes')), \
                patch.object(Path, 'mkdir', side_effect=AssertionError('no run creation')):
            result = compile_assembly_geometry(instrument, numerics=numerics)
        self.assertEqual(set(result.frontend_gems), {'first', 'second'})
        self.assertEqual(result.downstream_specs, ())
        self.assertEqual(result.frontend_geometry['role'], 'simion_independent_rf_geometry')
        self.assertEqual(set(result.components_resolved), {'first', 'second'})
        self.assertIn('pa_define(', result.frontend_gems['first'])
        self.assertIn('parent_resolved_sha256=' + instrument.components_resolved['first']['resolved_sha256'],
                      result.frontend_gems['first'])
        self.assertNotIn('flight_tube', result.frontend_gems['first'])
        self.assertEqual(result.provider_content_identities.keys(), {'first', 'second'})
        self.assertEqual((instrument, numerics), before)
        local = assembly_api.assemble(instrument.composition_plan['composition'], instrument.components,
            local_scope=dict(instance_ids=['second'], research_scope='second independent RF only',
                             boundary_assumptions='retain complete RF parent'))
        selected = compile_assembly_geometry(local, numerics=dict(component_domains={
            'second': numerics['component_domains']['second']}))
        self.assertEqual(set(selected.frontend_gems), {'second'})
        self.assertEqual(set(selected.components_resolved), {'first', 'second'})

    def test_independent_rf_numerics_mapping_and_native_build_fail_closed(self):
        from msplatform.applications import simion_operations as simion_api
        instrument, numerics = independent_rf_inputs()
        for bad in ({}, {'component_domains': {}},
                    {'component_domains': numerics['component_domains'], 'electrode_group_native_ids': {'unknown': {}}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                compile_assembly_geometry(instrument, numerics=bad)
        changed = copy.deepcopy(numerics)
        mapping = compile_assembly_geometry(instrument, numerics=numerics).frontend_geometry['electrode_bindings']['first']
        group = next(iter(mapping))
        changed['electrode_group_native_ids'] = {'first': dict(mapping, **{group: max(mapping.values()) + 1})}
        remapped = compile_assembly_geometry(instrument, numerics=changed)
        self.assertNotEqual(remapped.frontend_gems['first'],
                            compile_assembly_geometry(instrument, numerics=numerics).frontend_gems['first'])
        with self.assertRaisesRegex(ValueError, 'explicit available SIMION executable'):
            simion_api.build_geometry(remapped, context=None)


    def test_independent_rf_four_six_eight_poles_share_one_compiler(self):
        from msplatform import examples as example_api
        original = example_api.load_example_document('rf_split_oatof_native_small_v1')["component_requests"]['multipole']
        for variant, order, count in (('quadrupole', 2, 4), ('hexapole', 3, 6), ('octupole', 4, 8)):
            with self.subTest(variant=variant):
                request = copy.deepcopy(original)
                request['design']['identity'].update(radial_order_n=order, electrode_count=count)
                instrument, numerics = independent_rf_inputs(request)
                result = compile_assembly_geometry(instrument, numerics=numerics)
                design = result.components_resolved['first']
                self.assertEqual(len(design['geometry_mm']['rod_array']['rods']), count)
                self.assertEqual(design['identity']['radial_order_n'], order)
                self.assertIn('pa_define(', result.frontend_gems['first'])


if __name__ == "__main__":
    unittest.main()

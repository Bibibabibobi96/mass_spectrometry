"""Round-trip existing canonical assembly geometry through the STEP worker."""
import copy
import importlib.util
import json
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.contracts.test_support.cad_projection import inspect_assembly_step
from msplatform.applications.cad_execution import export_worker
from msplatform.compute.cad import CadInspectionRequest, inspect_cad, plan_step_export
from msplatform.contracts.machine_contracts import ContractError
from msplatform.io.manifest_records import file_record
from tests.contracts.test_geometry_members import independent_oa_objects


class CadStepExchangeGeometryTests(unittest.TestCase):
    options = dict(write_pcurves=True, precision_mode=0)

    def test_public_inspection_refuses_mismatched_representation(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / 'report.json'
            report.write_text(json.dumps({'projection': {'representation': 'physical_solids'}}), encoding='utf-8')
            source = SimpleNamespace(kind='cad_geometry', data_path=lambda _: report)
            checks = dict(schema_version=1, kind='exchange_geometry_step_v1', probes=[])
            with patch('msplatform.results.artifacts.open_artifact', return_value=source), \
                    self.assertRaisesRegex(ContractError, 'published representation'):
                inspect_cad(CadInspectionRequest({}, checks))

    def test_explicit_representation_uses_canonical_plan(self):
        _, assembly, snapshot = independent_oa_objects()
        result = plan_step_export(assembly, format='step',
            options=dict(self.options, representation='exchange_geometry'))
        self.assertEqual(result['snapshot'], snapshot)
        with self.assertRaises(ContractError):
            plan_step_export(assembly, format='step',
                options=dict(self.options, representation='simulation_reference'))

    def test_public_plan_for_labeled_current_component_interfaces(self):
        from msplatform import components as component_api, examples as example_api
        parts, _, _ = independent_oa_objects()
        example = example_api.load_example_document('rf_split_oatof_native_small_v1')
        current = component_api.resolve_component(example['component_requests']['oa'])
        for target in [*parts.values(), current]:
            interface = target.assembly_interface
            with self.subTest(component_id=interface['component_id']):
                self.assertEqual(interface['schema_version'], 5)
                plan = plan_step_export(target, format='step', options=dict(self.options, representation='physical_solids'))
                self.assertEqual(plan['snapshot']['cad_target'], 'component')
                self.assertEqual(plan['snapshot']['composition_plan']['scope']['instance_ids'], [interface['component_id']])
        interface = current.assembly_interface
        interface['project_id'] = interface.pop('component_id')
        interface['schema_version'] = 4
        legacy = component_api.ResolvedComponent(current.provider_id, current.resolved_design,
            interface, source_design=current.source_design)
        with self.assertRaisesRegex(ContractError, 'current Component interface'):
            plan_step_export(legacy, format='step', options=dict(self.options, representation='physical_solids'))

    @unittest.skipUnless(importlib.util.find_spec('cadquery'), 'optional CadQuery engine unavailable')
    def test_explicit_component_uses_local_coordinates_and_one_named_step(self):
        from cadquery import Assembly
        from cadquery.occ_impl.importers.assembly import importStep
        components, _, _ = independent_oa_objects()
        plan = plan_step_export(components['three'], format='step',
            options=dict(self.options, representation='exchange_geometry'))
        self.assertEqual(plan['filename'], 'orthogonal_accelerator.step')
        self.assertEqual(plan['snapshot']['cad_target'], 'component')
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            inputs = root / 'inputs'
            inputs.mkdir()
            snap, opt = inputs / 'snapshot.json', inputs / 'options.json'
            snap.write_text(json.dumps(plan['snapshot']), encoding='utf-8')
            opt.write_text(json.dumps(dict(self.options, name='orthogonal_accelerator')), encoding='utf-8')
            step, report = root / 'results' / plan['filename'], root / 'results/cad_export_report.json'
            request = inputs / 'cad_export_request.json'
            request.write_text(json.dumps(dict(schema_version=1, role='assembly_step_export_request',
                snapshot_record=file_record(snap, 'required_evidence'), options_record=file_record(opt, 'required_evidence'),
                representation='exchange_geometry', run_directory=str(root), step_path=str(step), report_path=str(report))),
                encoding='utf-8')
            export_worker(request)
            self.assertEqual(list((root/'results').glob('*.step')), [step])
            receipt = json.loads(report.read_text(encoding='utf-8'))
            self.assertEqual(receipt['projection']['structure'], 'component_member')
            self.assertEqual(receipt['projection']['transform_policy'], 'component_standard_local_frame')
            imported = Assembly()
            importStep(imported, str(step))
            self.assertEqual(imported.name, 'orthogonal_accelerator')
            self.assertTrue(all(not child.children and child.obj is not None for child in imported.children))
            for child in imported.children:
                self.assertEqual(child.loc.wrapped.Transformation().TranslationPart().Coord(), (0.,0.,0.))
            self.assertEqual(inspect_assembly_step(step, assembly=plan['snapshot'], export_report=receipt)['status'], 'consistent')
        inconsistent = copy.deepcopy(plan['snapshot'])
        instance = inconsistent['composition_plan']['scope']['instance_ids'][0]
        inconsistent['composition_plan']['components'][instance]['local_frame_id'] = 'tampered_frame'
        from msplatform.applications.cad_projection import resolve_step_projection
        with self.assertRaises(ValueError):
            resolve_step_projection(inconsistent, representation='exchange_geometry', options=self.options)

    @unittest.skipUnless(importlib.util.find_spec('cadquery'), 'optional CadQuery engine unavailable')
    def test_existing_worker_and_xcaf_round_trip_true_geometry(self):
        _, assembly, _ = independent_oa_objects()
        for representation, physical, sheets in [('exchange_geometry', 25, 5), ('physical_solids', 25, 0)]:
            with self.subTest(representation=representation), tempfile.TemporaryDirectory() as d:
                plan = plan_step_export(assembly, format='step',
                    options=dict(self.options, representation=representation))
                root = Path(d)
                inputs = root / 'inputs'
                inputs.mkdir()
                snapshot, options = inputs / 'snapshot.json', inputs / 'options.json'
                snapshot.write_text(json.dumps(plan['snapshot']), encoding='utf-8')
                options.write_text(json.dumps(self.options), encoding='utf-8')
                step, report = root / 'results/assembly.step', root / 'results/cad_export_report.json'
                request = inputs / 'cad_export_request.json'
                request.write_text(json.dumps(dict(schema_version=1, role='assembly_step_export_request',
                    snapshot_record=file_record(snapshot, 'required_evidence'),
                    options_record=file_record(options, 'required_evidence'), representation=representation,
                    run_directory=str(root), step_path=str(step), report_path=str(report))), encoding='utf-8')
                export_worker(request)
                receipt = json.loads(report.read_text(encoding='utf-8'))
                exported = receipt['projection']['exported_members']
                self.assertEqual(sum(row['representation_role'] == 'physical_solid' for row in exported), physical)
                self.assertEqual(sum(row['representation_role'] == 'ideal_surface' for row in exported), sheets)
                self.assertEqual(len(receipt['projection']['excluded_members']), 5 - sheets)
                result = inspect_assembly_step(step, assembly=plan['snapshot'], export_report=receipt)
                self.assertEqual(result['status'], 'consistent', result['failed_checks'])
                self.assertIn('named_step_product_topology_and_bounds', result['checks_performed'])
                self.assertIn('component_hierarchy', result['checks_performed'])
                from cadquery import Assembly, Location, Workplane, exporters
                from cadquery.occ_impl.importers.assembly import importStep
                actual = Assembly()
                importStep(actual, str(step))
                nodes = {child.name: child for child in actual.children}
                self.assertEqual(set(nodes), {'component.two', 'component.three'})
                for node in nodes.values():
                    self.assertIsNone(node.obj)
                    for child in node.children:
                        self.assertTrue(child.name.startswith(node.name.removeprefix('component.') + '.'))
                one = nodes['component.two'].loc.wrapped.Transformation()
                other = nodes['component.three'].loc.wrapped.Transformation()
                for i, row in enumerate(((0,-1,0),(0,0,1),(-1,0,0)),1):
                    for j, value in enumerate(row,1):
                        self.assertAlmostEqual(other.Value(i,j), value, places=10)
                self.assertAlmostEqual(math.dist(one.TranslationPart().Coord(), other.TranslationPart().Coord()), (2**2+18**2)**0.5)
                # Fail even when the aggregate geometry is unchanged.
                mislabeled = copy.deepcopy(receipt)
                mislabeled['projection']['exported_members'][0]['step_name'] = 'unrelated'
                bad = inspect_assembly_step(step, assembly=plan['snapshot'], export_report=mislabeled)
                self.assertIn('step_name:' + exported[0]['step_name'], bad['failed_checks'])
                missing_structure = copy.deepcopy(receipt)
                missing_structure['projection'].pop('structure')
                with self.assertRaisesRegex(ValueError, 'placement policy'):
                    inspect_assembly_step(step, assembly=plan['snapshot'], export_report=missing_structure)
                if not sheets:
                    generic = root / 'a_valid_but_wrong_part.step'
                    exporters.export(Workplane('XY').box(1, 1, 1), str(generic))
                    wrong_part = inspect_assembly_step(generic, assembly=plan['snapshot'], export_report=receipt)
                    self.assertEqual(wrong_part['status'], 'mismatch')
                    self.assertIn('step_missing_assembly_structure', wrong_part['failed_checks'])
                    self.assertIn('assembly', wrong_part['step_structure_diagnostic'])
                    self.assertAlmostEqual(wrong_part['volume_mm3'], 1.)
                    # Make an independently valid STEP with a wrongly placed
                    # component; do not merely edit the metadata in this check.
                    nodes['component.three'].loc = Location()
                    moved = root / 'moved.step'
                    actual.export(str(moved), exportType='STEP', mode='default')
                    wrong = inspect_assembly_step(moved, assembly=plan['snapshot'], export_report=receipt)
                    self.assertIn('step_named_rigid_transform:three.grounded_shield', wrong['failed_checks'])
                if sheets:
                    altered = copy.deepcopy(receipt)
                    row = next(row for row in altered['projection']['exported_members']
                               if row['representation_role'] == 'ideal_surface')
                    row['electrode_group_id'] = 'unrelated'
                    result = inspect_assembly_step(step, assembly=plan['snapshot'], export_report=altered)
                    self.assertIn('step_identity:' + row['step_name'], result['failed_checks'])

"""Actual MR design and matched OA through the common STEP export path."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from msplatform import assembly as assembly_api, components as components_api
from tests.contracts.test_support.cad_projection import inspect_assembly_step
from msplatform.applications.cad_execution import export_worker
from msplatform.compute.cad import plan_step_export
from msplatform.contracts.rigid_transform import RigidTransform
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.io.manifest_records import file_record
from tests.components.multi_reflection_tof.test_support.mr_geometry_inputs import pure_geometry_inputs

_IDENTITY = ((1, 0, 0), (0, 1, 0), (0, 0, 1))


def real_mr_oa():
    source = Path(__file__).resolve().parents[2] / (
        'src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json')
    contract = read_current_physical_model(source).document
    inputs = pure_geometry_inputs(contract)
    profile = inputs['geometry_profile']
    profile_id = inputs['geometry_profile_id']
    requirements = inputs['accelerator_requirements']
    mr = components_api.resolve_component(dict(provider_id='multi_reflection_tof', geometry_profile_id=profile_id,
        design=dict(contract=contract, accelerator_requirements=requirements, geometry_profile=profile)))
    oa = components_api.resolve_component(dict(provider_id='orthogonal_accelerator', geometry_profile_id=profile_id,
        design=dict(requirements=requirements, geometry_profile=profile)))
    frame = mr.resolved_design['frame_id']
    mr_pose = RigidTransform(frame, frame, _IDENTITY, (0, 0, 0))
    oa_pose = assembly_api.mate_ports(mr.port('accelerator_entry'), oa.port('axial_exit'),
        rotation=_IDENTITY, gap_mm=0)
    composition = dict(schema_version=5, role='assembly_composition', assembly_definition_id='mr_step_geometry',
        assembly_frame_id=frame,
        position_tolerance_mm=1e-8, angular_tolerance_rad=1e-8, instances=[
            dict(instance_id='mr', component_id='multi_reflection_tof', transform=mr_pose.to_contract()),
            dict(instance_id='oa', component_id='orthogonal_accelerator', transform=oa_pose.to_contract()),
        ], connections=[dict(connection_id='oa_mr', upstream=dict(instance_id='oa', port_id='axial_exit'),
            downstream=dict(instance_id='mr', port_id='accelerator_entry'), gap_mm=0.0,
            coupling_mode='monolithic_joint_solve')], containments=[])
    return assembly_api.assemble(composition, {'mr': mr, 'oa': oa}), mr, oa_pose


class MRStepOnlyTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec('cadquery'), 'optional CadQuery dependency unavailable')
    def test_real_mr_and_oa_cold_reopen_with_names_groups_and_pose(self):
        assembly, mr, oa_pose = real_mr_oa()
        options = dict(write_pcurves=True, precision_mode=0)
        for representation in ('physical_solids', 'exchange_geometry'):
            with self.subTest(representation=representation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                plan = plan_step_export(assembly, format='step', options=dict(options, representation=representation))
                inputs = root/'inputs'
                inputs.mkdir()
                snapshot, policy = inputs/'snapshot.json', inputs/'options.json'
                snapshot.write_text(json.dumps(plan['snapshot']), encoding='utf-8')
                policy.write_text(json.dumps(options), encoding='utf-8')
                request = inputs/'cad_export_request.json'
                step, report = root/'results/assembly.step', root/'results/cad_export_report.json'
                request.write_text(json.dumps(dict(schema_version=1, role='assembly_step_export_request',
                    snapshot_record=file_record(snapshot, 'required_evidence'),
                    options_record=file_record(policy, 'required_evidence'), representation=representation,
                    run_directory=str(root), step_path=str(step), report_path=str(report))), encoding='utf-8')
                export_worker(request)
                receipt = json.loads(report.read_text(encoding='utf-8'))
                exported = receipt['projection']['exported_members']
                mr_rows = [row for row in exported if row['instance_id'] == 'mr']
                self.assertEqual(len(mr_rows), 24)
                self.assertEqual({row['electrode_group_id'] for row in mr_rows},
                                 {item['electrode_group_id'] for item in mr.assembly_interface['component_electrodes']})
                self.assertIn('mr.detector', {row['step_name'] for row in mr_rows})
                self.assertTrue(all(row['representation_role'] == 'physical_solid' for row in mr_rows))
                oa_rows = [row for row in exported if row['instance_id'] == 'oa']
                self.assertEqual({tuple(row['transform']['translation_mm']) for row in oa_rows},
                                 {oa_pose.translation_mm})
                self.assertEqual(sum(row['representation_role'] == 'ideal_surface' for row in oa_rows),
                                 2 if representation == 'exchange_geometry' else 0)
                self.assertEqual(len(oa_rows), 21 if representation == 'exchange_geometry' else 19)
                # Named products are checked independently even for the
                # mechanical mode whose general inspector checks a flat BRep.
                import cadquery as cq
                from cadquery.occ_impl.importers.assembly import importStep
                named = cq.Assembly()
                importStep(named, str(step))
                self.assertEqual({node.name for node in named.children}, {'component.mr', 'component.oa'})
                leaves = [leaf for node in named.children for leaf in node.children]
                self.assertEqual(len(leaves), len(exported))
                self.assertEqual({leaf.name for leaf in leaves}, {row['step_name'] for row in exported})
                readback = inspect_assembly_step(step, assembly=plan['snapshot'], export_report=receipt)
                self.assertEqual(readback['status'], 'consistent', readback['failed_checks'])

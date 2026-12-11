"""Pure response-owner boundary tests; no Store or vendor processes."""
import copy
import tempfile
import json
import shutil
import os
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import mr_field_execution as owner
from msplatform.applications.mr_condition_sources import hold_sampled_mirror_response_pair
from msplatform.inputs.mr_operations import MirrorResponseBasisRequest


class MirrorResponseOwnerTests(unittest.TestCase):
    def test_native_authorization_and_tool_fail_before_store(self):
        request = MirrorResponseBasisRequest(request=Path('request.json'), sampling_plan=Path('sampling.json'))
        store = object()
        for approved, tools in ((False, {'simion': Path('missing')}), (True, {})):
            with self.subTest(approved=approved, tools=tools), self.assertRaises(ValueError):
                owner.run_mirror_response_basis(request, context=SimpleNamespace(tools=tools),
                    artifact_store=store, approved_native=approved, committed_new_bytes=1)

    def test_sampling_scope_binds_axis_and_full_slot_and_z(self):
        model = {'mirror': {'beam_slot_width_mm': 30., 'theory_requirements': {
            'real_3d_l0_voltage_family_profile': {'axis_probe_y_mm': 280.}}}}
        grid = {'box_mm': [0., 270., -20., 20., 300., 20.], 'pitch_mm': [.5, .5, .5],
                'dimensions': [41, 61, 81]}
        def ownership(count):
            return [dict(level_label='window_0', count=count)]
        plan = dict(schema_version=2, role='mr_mirror_response_sampling_plan', source_request={}, axis_y_mm=280.,
                    x_grid=dict(start_mm=-15., step_mm=.5, count=61),
                    z_grid=dict(start_mm=-20., step_mm=.5, count=81), regional_ownership=ownership(81))
        owner._validate_mirror_sampling_scope(plan, model, grid)
        decimated = dict(plan, x_grid=dict(start_mm=-15., step_mm=1.5, count=21),
                         z_grid=dict(start_mm=-20., step_mm=1., count=41), regional_ownership=ownership(41))
        owner._validate_mirror_sampling_scope(decimated, model, grid)
        missing_center = dict(plan, x_grid=dict(start_mm=-15., step_mm=2., count=16))
        with self.assertRaisesRegex(ValueError, 'x=0 axis'):
            owner._validate_mirror_sampling_scope(missing_center, model, grid)
        for mutation in ({'schema_version': 1}, {'axis_y_mm': 279.},
                         {'x_grid': dict(start_mm=-14.5, step_mm=.5, count=60)},
                         {'z_grid': dict(start_mm=-20.5, step_mm=.5, count=81)}):
            bad = copy.deepcopy(plan); bad.update(mutation)
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                owner._validate_mirror_sampling_scope(bad, model, grid)

    def test_sampling_validation_is_bound_to_varied_geometry_not_old_dimensions(self):
        new_model = {'mirror': {'beam_slot_width_mm': 24., 'theory_requirements': {
            'real_3d_l0_voltage_family_profile': {'axis_probe_y_mm': 202.}}}}
        new_lattice = {'box_mm': [0., 180., -24., 16., 220., 24.], 'pitch_mm': [.5, 1., 1.],
                       'dimensions': [33, 41, 49]}
        sample = dict(schema_version=2, role='mr_mirror_response_sampling_plan', source_request={},
                      axis_y_mm=202., x_grid=dict(start_mm=-12., step_mm=1., count=25),
                      z_grid=dict(start_mm=-24., step_mm=1., count=49),
                      regional_ownership=[dict(level_label='mirror_turn', count=20),
                                          dict(level_label='parent', count=29)])
        owner._validate_mirror_sampling_scope(sample, new_model, new_lattice)
        self.assertNotEqual(new_model['mirror']['beam_slot_width_mm'], 30.)
        previous_model = copy.deepcopy(new_model)
        previous_model['mirror']['beam_slot_width_mm'] = 30.
        with self.assertRaisesRegex(ValueError, 'exact slot'):
            owner._validate_mirror_sampling_scope(sample, previous_model, new_lattice)

    def test_regional_sampling_binds_priority_exact_seams_and_native_nodes(self):
        from copy import deepcopy

        parent=dict(origin_mm=[0.,10.,0.],pitch_mm=[1.,1.,1.],dimensions=[5,5,16],symmetry='x')
        segments=[]
        for index in range(5):
            start=index*3.
            grid=dict(parent,origin_mm=[0.,10.,start],pitch_mm=[.5]*3,dimensions=[9,9,9])
            segments.append(dict(level_label=f'window_{index}',parent_label='parent',
                active_box_mm=[[-2.,2.],[10.,14.],[start,start+3.]],grid=grid))
        # Inclusive first-match; the higher priority on the right owns the seam.
        windows=list(reversed(segments))
        members={group:dict(parent={'grid':parent},refinement_windows=deepcopy(windows)) for group in 'BCDE'}
        plan=dict(axis_y_mm=12.5,x_grid=dict(start_mm=-2.,step_mm=.5,count=9),
                  z_grid=dict(start_mm=0.,step_mm=.5,count=31))
        expected=[dict(level_label=f'window_{index}',count=6 if index<4 else 7) for index in range(5)]
        owner._validate_mirror_sampling_scope(
            dict(plan, schema_version=2, role='mr_mirror_response_sampling_plan', source_request={},
                 regional_ownership=expected),
            {'mirror': {'beam_slot_width_mm': 4., 'theory_requirements':
                        {'real_3d_l0_voltage_family_profile': {'axis_probe_y_mm': 12.5}}}},
            {'box_mm': [0.,10.,0.,4.,14.,15.], 'pitch_mm': parent['pitch_mm'], 'dimensions':parent['dimensions']},
        )
        result=owner._mirror_regional_segments(members,plan,expected)
        self.assertEqual([level for level,_,_ in result],[f'window_{i}' for i in range(5)])
        self.assertEqual(result[1][2],dict(start=0,step=1,count=6))
        self.assertEqual(result[-1][2],dict(start=0,step=1,count=7))
        bad=deepcopy(members);bad['E']['refinement_windows'].reverse()
        with self.assertRaisesRegex(ValueError,'priority differ'):
            owner._mirror_regional_segments(bad,plan,expected)
        with self.assertRaisesRegex(ValueError,'declared seam'):
            owner._mirror_regional_segments(members,plan,expected[::-1])
        bad=deepcopy(members)
        for member in bad.values():member['refinement_windows'][0]['active_box_mm'][0][1]=1.
        with self.assertRaisesRegex(ValueError,'multiple regional'):
            owner._mirror_regional_segments(bad,plan,expected)
        bad=deepcopy(members)
        for member in bad.values():member['refinement_windows'][0]['grid']['origin_mm'][2]+=.25
        with self.assertRaisesRegex(ValueError,'not a native grid node'):
            owner._mirror_regional_segments(bad,plan,expected)

    def test_sampling_action_uses_one_guarded_operation_and_only_parquet_outputs(self):
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('work', 'inputs', 'results', 'logs'):
                (root/name).mkdir()
            exporter = root/'exporter.lua'; exporter.write_text('exporter', encoding='utf8')
            records = {}
            members = {}
            for group in ('B', 'C', 'D', 'E'):
                path = root/(group+'.pa'); path.write_bytes(group.encode())
                members[group] = dict(parent={}, regional_pa_records={'parent': file_record(path, 'solver_native_binary')})
            class Session:
                input_dir = root/'inputs'; result_dir = root/'results'; log_dir = root/'logs'
                context = SimpleNamespace(tools={'simion': Path('inert')}); writers_stopped = True
                def add_inputs(self, items): list(items)
                def add_input(self, name, value): pass
                def native_work_directory(self): return root/'work'
                def declare_file(self, path, role): return Path(path)
                def canonical_path(self, path): return Path(path)
                def discard_native_work(self): pass
                def run_process(self, operation, **kwargs):
                    self.operation, self.arguments = operation, kwargs
                    (root/'logs/operation_0001.stdout.log').write_text('MIRROR_RESPONSE_SAMPLE=PASS', encoding='utf8')
            session = Session()
            def plan(_members, _plan, *, work_directory, exporter_path):
                spec = work_directory/'spec.lua'; spec.write_text('return {}', encoding='utf8')
                values = dict(origin_mm=[0, 0, 0], pitch_mm=[1, 1, 1],
                              x_grid=dict(start=-1, step=1, count=3), z_grid=dict(start=0, step=1, count=3))
                return dict(spec=values, spec_path=spec, arguments=['inert'], axis_wire=work_directory/'axis.csv',
                            field_wire=work_directory/'field.csv', sample_counts={'axis': 3, 'field': 9})
            def encode(_csv, parquet, *, groups):
                self.assertEqual(groups, ['mirror_B', 'mirror_C', 'mirror_D', 'mirror_E'])
                parquet.write_bytes(b'controlled-test-parquet')
            import numpy as np

            potential = np.arange(36., dtype=float).reshape(3, 3, 4)
            field = np.zeros((3, 3, 4, 3))
            field[..., 2] = -potential
            axis_values = dict(z_mm=np.arange(3), response_v=potential[1].copy(),
                               ez_response_v_per_mm=field[1, :, :, 2].copy())
            field_values = dict(x_mm=np.arange(-1, 2), z_mm=np.arange(3),
                                potential_v=potential, field_v_per_mm=field)
            sampling = dict(regional_ownership=[dict(level_label='parent', count=3)])
            with (patch.object(owner, '_mirror_regional_segments', return_value=[('parent', {}, {})]),
                  patch('msplatform.adapters.simion.mr_static_field.plan_mirror_response_sampling', side_effect=plan),
                  patch('msplatform.io.mirror_axis_response_samples.read_mirror_axis_response_samples', return_value=axis_values),
                  patch('msplatform.io.mirror_field_response_samples.read_mirror_field_response_samples', return_value=field_values),
                  patch('msplatform.io.mirror_axis_response_samples.write_mirror_axis_response_samples', side_effect=encode),
                  patch('msplatform.io.mirror_field_response_samples.write_mirror_field_response_samples', side_effect=encode),
                  patch('msplatform.execution.stage_sources.declare_stage_payload', return_value=[])):
                for name in ('response_v', 'ez_response_v_per_mm'):
                    values = axis_values[name]
                    original = values[-1, -1]
                    values[-1, -1] = -original
                    with self.subTest(mismatch=name), self.assertRaisesRegex(ValueError, 'differs from the x=0 slice'):
                        owner._sample_mirror_responses(session, members=members, sampling_plan=sampling, sources=records,
                                                       exporter=exporter, limits={})
                    self.assertEqual(list(session.result_dir.iterdir()), [])
                    values[-1, -1] = original
                    (session.input_dir / "mirror_sampling_spec_01.lua").unlink()
                    (root / "work/slice_01/spec.lua").unlink()
                    (root / "work/slice_01").rmdir()
                result = owner._sample_mirror_responses(session, members=members, sampling_plan=sampling, sources=records,
                                                        exporter=exporter, limits={})
            self.assertEqual(session.operation, 'sample_mirror_responses_01')
            self.assertEqual(session.arguments['stage'], 'mirror_response_sampling')
            self.assertEqual(len(session.arguments['immutable_input_records']), 6)
            self.assertEqual(result['summary']['qualification_passed'], False)
            self.assertEqual({p.suffix for p in result['required_output_paths']}, {'.parquet'})

    def test_frozen_regional_sampler_uses_actual_lua_and_typed_wire(self):
        from importlib.resources import files
        import subprocess

        from msplatform.adapters.simion.mr_static_field import plan_mirror_response_sampling
        from msplatform.io.mirror_axis_response_samples import read_mirror_axis_response_samples
        from msplatform.io.mirror_field_response_samples import read_mirror_field_response_samples
        from tests.test_support.standalone_lua import standalone_lua

        lua = standalone_lua()
        if lua is None:
            self.skipTest('standalone Lua required')
        exporter = Path(str(files('msplatform').joinpath(owner._MIRROR_RESPONSE_EXPORTER)))
        self.assertTrue(exporter.is_file())
        lua_pa = """
local exporter, spec_path, fault = arg[1], arg[2], arg[3]
local spec = dofile(spec_path)
simion = {pas = {}}
function simion.pas:close() end
function simion.pas:open(path)
  local index = assert(path:match('([BCDE])%.pa$')):byte()-65
  local pa = {symmetry='3dplanar[x]', refinable=false, potential_type='electric'}
  for key,value in pairs(spec.grid) do pa[key] = value end
  if fault=='grid' and index==4 then pa.dx_mm=5 end
  function pa:electrode(x,y,z)
    assert(x>=0 and y==1)
    return x==1 and z==2 and (fault~='mask' or index~=4)
  end
  function pa:potential_vc(x,y,z)
    assert(y==1)
    if fault=='nonfinite' and index==4 then return 0/0 end
    return 100*index+x*x+z
  end
  function pa:field_vc(x,y,z) return -2*x,index,-z end
  return pa
end
arg = {spec_path}
dofile(exporter)
"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            harness = root / 'pa_capability.lua'
            harness.write_text(lua_pa, encoding='utf-8')
            source = {'path': str(root/'author.json'), 'sha256': 'A'*64, 'bytes': 5, 'exists': True}
            groups = [f'mirror_{group}' for group in 'BCDE']
            grid = dict(origin_mm=[0., 10., 100.], pitch_mm=[2., 4., 8.],
                        dimensions=[3, 3, 4], symmetry='x')
            members = {group: dict(schema_version=1, role='mrtof_paired_mirror_response_member',
                response_group=group, active_electrode_ids=[index, index+5], basis_normalization_v=10000.,
                fly_authorized=False, qualification_passed=False, source_records={'source_request': source},
                parent=dict(grid=grid, pa_path=str(root/f'{group}.pa')))
                for index, group in enumerate('BCDE', 2)}
            sampling = dict(schema_version=1, role='mr_mirror_response_sampling_plan', source_request=source,
                axis_y_mm=14., x_grid=dict(start=-1, step=1, count=3), z_grid=dict(start=0, step=1, count=3))
            for fault, error in (('', ''), ('mask', 'electrode geometry differs'),
                                 ('nonfinite', 'nonfinite mirror response'), ('grid', 'lattice differs')):
                with self.subTest(fault=fault):
                    work = root / (fault or 'verified')
                    work.mkdir()
                    plan = plan_mirror_response_sampling(members, sampling, work_directory=work, exporter_path=exporter)
                    result = subprocess.run([lua, harness, *plan['arguments'][-2:], fault], cwd=work,
                                            capture_output=True, encoding='utf-8', timeout=15)
                    if fault:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(error, result.stdout + result.stderr)
                        self.assertNotIn('MIRROR_RESPONSE_SAMPLE=PASS', result.stdout)
                        continue
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn('MIRROR_RESPONSE_SAMPLE=PASS', result.stdout)
                    axis = read_mirror_axis_response_samples(Path(plan['axis_wire']), groups=groups)
                    field = read_mirror_field_response_samples(Path(plan['field_wire']), groups=groups)
                    self.assertEqual(axis['z_mm'].tolist(), [100., 108., 116.])
                    self.assertEqual(field['x_mm'].tolist(), [-2., 0., 2.])
                    self.assertEqual(axis['response_v'].tolist(), field['potential_v'][1].tolist())
                    self.assertEqual(axis['ez_response_v_per_mm'].tolist(), field['field_v_per_mm'][1, :, :, 2].tolist())
                    self.assertEqual(field['field_v_per_mm'][:, 2, 3].tolist(),
                                     [[1., 1., -.25], [0., 1., -.25], [-1., 1., -.25]])
                    self.assertEqual(field['electrode_mask'].tolist(),
                                     [[False, False, True], [False, False, False], [False, False, True]])

    @unittest.skipUnless(os.name == 'nt' and shutil.which('pwsh'), 'Windows Store and PowerShell required')
    def test_inert_four_member_store_retains_screen_source_and_publishes_one_summary(self):
        from dataclasses import replace
        from functools import partial
        import sys

        from msplatform.applications.mr_condition_sources import enter_native_stage, registered_native_manifest_record
        from msplatform.compute.api import calculate
        from msplatform.execution.completion import no_particle_batch_completion_api
        from msplatform.execution.owner import run_managed_stage
        from msplatform.execution.run_session import RunSession
        from msplatform.inputs.mr_operations import SampledMirrorVoltageScreenRequest
        from msplatform.io.manifest_records import file_record
        from msplatform.io.strict_json import load_json_object
        from msplatform.storage import ArtifactStore
        from tests.components.multi_reflection_tof.analysis.test_mr_condition_resume import _software_stage
        from tests.components.multi_reflection_tof.analysis.test_mr_prism_model import context

        # Small inert fixture budgets, not admission values for a native MR run.
        budget = 2 * 1024**2
        limits = dict(wall_clock_seconds=120, transient_run_directory_bytes=budget,
                      process_tree_working_set_bytes=536870912, minimum_system_available_memory_bytes=1,
                      compact_final_retained_bytes=budget, automatic_retry_count=0)
        roles = dict(policy_version=1, **{'class': 'solver_review'}, reason='inert PA ownership fixture')
        cleared = dict.fromkeys(('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN',
            'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID', 'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE'), '')
        with tempfile.TemporaryDirectory(prefix='mr-step1-inert-') as directory, patch.dict(os.environ, cleared):
            root = Path(directory)
            ctx, _ = context(root)
            ctx.workspace.mkdir(parents=True)
            store = ArtifactStore(root / 'store')
            host = load_json_object(ctx.policy_path)
            host['stages']['SIMION/mirror_response_sampling'] = 'ordinary-light'
            host_path, stage_path = root / 'host.json', root / 'stages.json'
            host_path.write_text(json.dumps(host), encoding='utf-8')
            stage_path.write_text(json.dumps(dict(schema_version=1, role='execution_stage_policy', stages={
                'mr_mirror_response_basis': dict(limits=limits, artifact_retention=roles),
                'mr_sampled_mirror_voltage_screen': dict(limits=limits, artifact_retention={'policy_version':1,'class':'compact'}),
            })), encoding='utf-8')
            python = Path(sys.executable)
            ctx = replace(ctx, tools={'simion': python}, policy_path=host_path, stage_policy_path=stage_path)
            exact = _software_stage(ctx, store, 'step1-inert-exact-k', 'analytic_mirror_exact_k_operating_point')
            from msplatform.applications.mr_analysis import _contract
            model_path = _contract(None)
            model = load_json_object(model_path)
            y = model['mirror']['theory_requirements']['real_3d_l0_voltage_family_profile']['axis_probe_y_mm']
            edge = model['mirror']['beam_slot_width_mm'] / 2
            source = dict(physical_model=file_record(model_path, 'required_evidence'), exact_k_manifest=exact)
            for name in ('numerical_contract','oa_component_contract','composition_plan','oa_provider_plan'):
                opaque = root / (name + '.json')
                opaque.write_text(json.dumps(dict(controlled_software_fixture=name)), encoding='utf-8')
                source[name] = file_record(opaque, 'required_evidence')
            source_path = root / 'response-author.json'
            source_path.write_text(json.dumps(source), encoding='utf-8')
            source_record = file_record(source_path, 'required_evidence')
            labels = ('parent', 'window_0')
            spans = [dict(level_label=name, count=3) for name in labels]
            sampling = dict(schema_version=2, role='mr_mirror_response_sampling_plan', source_request=source_record,
                            axis_y_mm=y, x_grid=dict(start_mm=-edge, step_mm=edge, count=3),
                            z_grid=dict(start_mm=0., step_mm=1., count=6), regional_ownership=spans)
            sample_path = root / 'sampling.json'
            sample_path.write_text(json.dumps(sampling), encoding='utf-8')
            field_limits = dict(limits)
            field_limits['wall_clock_seconds_by_solver'] = {'simion': field_limits.pop('wall_clock_seconds')}
            levels = {
                name: dict(box_mm=[0., y, float(z), edge * 2, y + 1, end], pitch_mm=[edge, 1., 1.],
                           dimensions=[3, 2, end - z + 1], resource_limits=field_limits)
                for name,z,end in (('parent',0,5), ('window_0',3,5))
            }
            levels['window_0'].update(name='inert-window', parent_label='parent', active_box_mm=[[-edge,edge],[y,y+1],[3.,5.]])
            plans = {group: dict(levels=levels, window_labels=['window_0'], active_electrode_ids=[i,i+5])
                     for i, group in enumerate('BCDE', 2)}

            def member_action(session, *, group):
                layout = owner._planned_mirror_levels(plans[group])
                session.run_process('software_receipt', executable=python, arguments=['-I','-B','-c','pass'],
                                    role='GATE', stage='software_tests', limits=None)
                manifest = str(session.artifact_run_dir / 'run_manifest.json')
                payloads = []
                for label, node in zip(labels, (layout['parent'], *layout['refinement_windows']), strict=True):
                    path = session.declare_file(session.artifact_run_dir / 'simion' / label /
                        ('c0_static.pa' if label == 'parent' else 'c0_local.pa'), 'solver_native_binary')
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(('INERT_ONLY:' + group + ':' + label).encode())
                    node.update(pa_path=str(path), manifest=manifest)
                    if label != 'parent':
                        node['parent_manifest'] = manifest
                    payloads.append(path)
                target = session.declare_file(session.result_dir/'response_basis.json', 'required_evidence')
                target.write_text(json.dumps(dict(layout, schema_version=2, role='mrtof_paired_mirror_response_member',
                    response_group=group, active_electrode_ids=plans[group]['active_electrode_ids'],
                    basis_normalization_v=10000., fly_authorized=False, qualification_passed=False,
                    source_records=dict(source, source_request=source_record), controlled_software_fixture=True)),
                    encoding='utf-8')
                return dict(status='success', summary={'controlled_software_fixture': True},
                            output_paths=[target,*payloads], required_output_paths=[target,*payloads],
                            retention_preserve_paths=[], manifest_extra_fields={})

            action_record = file_record(Path(__file__), 'required_evidence')
            members = {}
            for group in 'BCDE':
                seeded = run_managed_stage(ctx, artifact_store=store,
                    descriptor=dict(project='multi_reflection_tof',mode='mirror_response_field_provider',software=[]),
                    run_id='20261208_175800__test__python__inert-member-'+group.lower(),
                    payload={'controlled_software_fixture': True}, committed_new_bytes=budget,
                    commitment_inputs=[action_record], retention=roles, expected_operation_ids=('software_receipt',),
                    operation_dependencies={}, action=partial(member_action,group=group), action_record=action_record,
                    completion_api=no_particle_batch_completion_api)
                members[group] = Path(seeded['manifest']['path'])
                self.assertEqual(store.native_run_status(members[group].parent.name)['state'], 'ready')

            # Keep the actual process owner and all immutable records. Swap only the
            # vendor sampler and the separate screening arithmetic, not Store admission.
            real_process = RunSession.run_process
            operations = []
            screen_shim = """
from pathlib import Path
import sys
from msplatform.applications import mr_analysis as a
from msplatform.applications.mr_condition_sources import hold_sampled_mirror_response_pair
def inert(held, store, *, response_manifest, workers):
    assert workers == 4
    _, _, axis, _, transverse = hold_sampled_mirror_response_pair(held, store, response_manifest)
    assert axis.z_mm.tolist() == list(range(6)) and not transverse.electrode_mask.any()
    row = dict(e_slice_index=0,e_voltage_v=52.,mirror_voltages_v=[0.,1.,2.,3.,52.],
               normalized_period_slopes_per_v=[0.,0.,0.],reduced_periods_mm_per_sqrt_v=[2.,2.,2.],
               turning_points_mm=[[-1.,1.]]*3,optimizer_success=True,optimizer_message='INERT_ONLY',
               function_evaluations=1,l0_feasible=True,continuation_branch='inserted_seed_slice',
               continuation_order=0,seed_e_voltage_v=52.,predictor_condition_number=None,
               predictor_status='not_applicable_seed_slice')
    return dict(member_count=1,actual_e_slice_count=1,feasible_member_count=1,members=[row],e_voltage_slices_v=[52.]), dict(
        controlled_software_fixture=True, field_consistent_endpoints=[dict(row,source_index=0,
        field_consistent_endpoint_status='gamma_preflight_failed',gamma_preflight_error='INERT_ONLY')],bracket_count=0)
a.screen_sampled_mirror_voltages = inert
raise SystemExit(a._sampled_mirror_screen_worker(sys.argv[1],sys.argv[2],int(sys.argv[3]),int(sys.argv[4])))
"""
            def observed(session, operation, **kw):
                operations.append(operation)
                if operation.startswith('sample_mirror_responses_'):
                    offset = 0 if operation.endswith('_01') else 3
                    wire = f"""
from pathlib import Path
import csv
d=Path({str(Path(kw['arguments'][-1]).parent)!r})
groups=['mirror_'+x for x in 'BCDE']
for kind in ('axis','field'):
    names=['z_mm'] if kind=='axis' else ['x_mm','z_mm','is_electrode']
    names += [f'{{g}}_{{k}}' for g in groups for k in
              (('potential_v','ez_v_per_mm') if kind=='axis' else ('potential_v','ex_v_per_mm','ey_v_per_mm','ez_v_per_mm'))]
    with (d / (kind+'_wire.csv')).open('x',encoding='utf-8',newline='') as f:
        out=csv.writer(f);out.writerow(names)
        for x in ((0,) if kind=='axis' else {(-edge,0,edge)!r}):
            for z in range({offset},{offset+3}):
                out.writerow([z]+[z,-z]*4 if kind=='axis' else [x,z,0]+[z,0,0,-z]*4)
print('MIRROR_RESPONSE_SAMPLE=PASS')
"""
                    kw['arguments'] = ['-I','-B','-c',wire]
                elif operation == 'screen_sampled_mirror_voltages':
                    kw['arguments'] = ['-I','-B','-c',screen_shim,*kw['arguments'][-4:]]
                else:
                    self.fail(f'unexpected provider or vendor operation: {operation}')
                return real_process(session, operation, **kw)

            with (patch('msplatform.applications.mr_initial_field.compile_mirror_response_request',
                        return_value={'plans':plans}), patch.object(RunSession, 'run_process', observed)):
                sample = calculate(MirrorResponseBasisRequest(source_path,sample_path,members), context=ctx,
                    artifact_store=store, approved_native=True, committed_new_bytes=budget,
                    run_id='20261208_175810__test__python__inert-response')
                response_path = Path(sample['manifest']['path'])
                source_request = load_json_object(response_path.parent / 'inputs/execution_request.json')
                action = source_request['action']
                self.assertEqual(Path(action['source_entrypoint']['path']), Path(owner.__file__).resolve())
                self.assertEqual(action['source_entrypoint']['sha256'], action['entrypoint']['sha256'])
                from msplatform.applications import mr_condition_sources
                shared = Path(mr_condition_sources.__file__).resolve()
                custody, = (record for record in source_request['capacity']['commitment_inputs']
                            if Path(record['path']) == shared)
                self.assertEqual(custody['sha256'], file_record(shared)['sha256'])
                screen_request = SampledMirrorVoltageScreenRequest(response_path)
                screen = calculate(screen_request, context=ctx, artifact_store=store,
                    run_id='20261208_175811__test__python__inert-screen')
                self.assertEqual(operations,['sample_mirror_responses_01','sample_mirror_responses_02',
                                             'screen_sampled_mirror_voltages'])
                with ExitStack() as held:
                    _, manifest, _, summary, _ = enter_native_stage(held,store,screen['manifest'],
                        mode='sampled_mirror_voltage_screen',ready=True)
                    self.assertEqual([Path(f['path']).name for f in manifest['outputs']].count('summary.json'),1)
                    self.assertFalse(any('sampled_mirror_receipt.json' in f['path'] for f in manifest['outputs']))
                    self.assertTrue(summary['transverse_screen']['controlled_software_fixture'])
                    self.assertIs(summary['qualification_passed'],False)
                    self.assertEqual(summary['response_manifest'],registered_native_manifest_record(store,str(response_path)))
                response_asset = store.native_run_status(response_path.parent.name)['asset_id']
                with store._db() as db:
                    self.assertEqual(db.execute('SELECT required FROM refs WHERE run_id=? AND asset_id=?',
                                                (screen['store_run_id'], response_asset)).fetchone()[0],1)
                response_summary = load_json_object(response_path.with_name('summary.json'))
                axis_path = Path(response_summary['outputs']['axis']['path'])
                original = axis_path.read_bytes()
                bad_id = '20261208_175812__test__python__changed-response'
                axis_path.write_bytes(bytes([original[0]^1])+original[1:])
                try:
                    with self.assertRaisesRegex((ValueError, OSError), 'integrity|SHA|sha256|record|changed|published asset is incomplete or modified'):
                        calculate(screen_request,context=ctx,artifact_store=store,run_id=bad_id)
                    self.assertIsNone(store.native_run_status(bad_id))
                    self.assertEqual(len(operations),3)
                finally:
                    axis_path.write_bytes(original)

    def test_regional_action_publishes_one_parquet_pair_and_preserves_seam_order(self):
        import numpy as np
        from msplatform.io.manifest_records import file_record
        from msplatform.io.mirror_axis_response_samples import read_mirror_axis_response_samples
        from msplatform.io.mirror_field_response_samples import read_mirror_field_response_samples

        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            for name in ('work','inputs','results','logs'):(root/name).mkdir()
            exporter=root/'export.lua'; exporter.write_text('inert',encoding='utf-8')
            base=dict(origin_mm=[0,0,0],pitch_mm=[1,1,1],dimensions=[3,3,6],symmetry='x')
            window=dict(level_label='window_0',parent_label='parent',
                grid=dict(base,origin_mm=[0,0,3],dimensions=[3,3,3]),
                active_box_mm=[[-2,2],[0,2],[3,5]])
            ownership=[dict(level_label='parent',count=3),dict(level_label='window_0',count=3)]
            members={}
            for group in 'BCDE':
                records={}
                for label in ('parent','window_0'):
                    path=root/(group+label+'.pa');path.write_text(group+label,encoding='utf-8')
                    records[label]=file_record(path,'solver_native_binary')
                members[group]=dict(parent={'grid':base},refinement_windows=[window],regional_pa_records=records)
            sampling=dict(regional_ownership=ownership,axis_y_mm=1,x_grid=dict(start_mm=-1,step_mm=1,count=3),
                          z_grid=dict(start_mm=0,step_mm=1,count=6))
            ops=[]
            class Session:
                input_dir=root/'inputs'; result_dir=root/'results'; log_dir=root/'logs'
                context=SimpleNamespace(tools={'simion':Path('inert')}); writers_stopped=True
                def add_inputs(self,items): list(items)
                def add_input(self,name,value): pass
                def native_work_directory(self): return root/'work'
                def declare_file(self,path,role): return Path(path)
                def canonical_path(self,path): return Path(path)
                def discard_native_work(self): pass
                def run_process(self,operation,**kwargs):
                    ops.append(operation)
                    (self.log_dir/f'operation_{len(ops):04d}.stdout.log').write_text('MIRROR_RESPONSE_SAMPLE=PASS')
            groups=['mirror_'+group for group in 'BCDE']
            def plan(projected,request,*,work_directory,exporter_path):
                grid=projected['B']['parent']['grid']
                spec=work_directory/'spec.lua'; spec.write_text('return {}',encoding='utf-8')
                return dict(spec=dict(grid,x_grid=request['x_grid'],z_grid=request['z_grid']),
                    spec_path=spec,arguments=[],axis_wire=work_directory/'axis.csv',
                    field_wire=work_directory/'field.csv',sample_counts={'axis':3,'field':9})
            def axis(path,*,groups):
                z=np.arange(3)+(3 if path.parent.name=='slice_02' else 0)
                v=np.repeat(z[:,None],4,axis=1)
                return dict(z_mm=z,response_v=v,ez_response_v_per_mm=-v)
            def field(path,*,groups):
                values=axis(path,groups=groups)
                v=np.repeat(values['response_v'][None,:,:],3,axis=0)
                e=np.zeros((3,3,4,3));e[...,2]=-v
                return dict(x_mm=np.arange(-1,2),z_mm=values['z_mm'],potential_v=v,field_v_per_mm=e,
                            electrode_mask=np.zeros((3,3),dtype=bool))
            with (patch('msplatform.adapters.simion.mr_static_field.plan_mirror_response_sampling',side_effect=plan),
                  patch('msplatform.io.mirror_axis_response_samples.read_mirror_axis_response_samples',side_effect=axis),
                  patch('msplatform.io.mirror_field_response_samples.read_mirror_field_response_samples',side_effect=field),
                  patch('msplatform.execution.stage_sources.declare_stage_payload',return_value=[])):
                result=owner._sample_mirror_responses(Session(),members=members,sampling_plan=sampling,
                    sources={},exporter=exporter,limits={})
            self.assertEqual(ops,['sample_mirror_responses_01','sample_mirror_responses_02'])
            self.assertEqual(result['summary']['regional_ownership'],ownership)
            axis_path,field_path=result['required_output_paths']
            self.assertEqual(read_mirror_axis_response_samples(axis_path,groups=groups)['z_mm'].tolist(),list(range(6)))
            self.assertEqual(read_mirror_field_response_samples(field_path,groups=groups)['z_mm'].tolist(),list(range(6)))
            self.assertEqual({p.suffix for p in (root/'results').iterdir()},{'.parquet'})

    def test_reopens_the_manifest_bound_response_pair_without_csv_fallback(self):
        import numpy as np
        from msplatform.components.multi_reflection_tof.mirror_sampled_axis import GROUPS
        from msplatform.io.manifest_records import file_record
        from msplatform.io.mirror_axis_response_samples import write_mirror_axis_response_samples
        from msplatform.io.mirror_field_response_samples import write_mirror_field_response_samples

        with tempfile.TemporaryDirectory() as directory:
            authored = Path(directory)
            root = authored / "response"
            (root / 'results').mkdir(parents=True)
            manifest_path = root / 'run_manifest.json'
            manifest_path.write_text('{}')
            source_inputs = {}
            ownership = [{'level_label': 'parent', 'count': 2}, {'level_label': 'window_0', 'count': 2}]
            for name in ('sampling_plan', 'physical_model', 'numerical_contract', 'exact_k_manifest'):
                path = authored / (name + '.json')
                if name == "exact_k_manifest":
                    path = authored / "exact-k" / "run_manifest.json"
                    path.parent.mkdir()
                path.write_text(json.dumps({'schema_version': 2, 'regional_ownership': ownership, 'axis_y_mm': 280.,
                                            'x_grid':dict(start_mm=-1., step_mm=1., count=3),
                                            'z_grid':dict(start_mm=-2., step_mm=1., count=4)}))
                source_inputs[name] = file_record(path, 'required_evidence')
            x, z = np.array([-1., 0., 1.]), np.array([-2., -1., 0., 1.])
            axis_responses = np.broadcast_to(z[:, None], (4, 4))
            slice_potentials = np.broadcast_to(axis_responses, (3, 4, 4))
            slice_field = np.zeros((3, 4, 4, 3))
            slice_field[..., 2] = -slice_potentials
            axis_path = root / 'results/mirror_axis_response_basis.parquet'
            field_path = root / 'results/mirror_l1_response_basis.parquet'
            write_mirror_axis_response_samples(dict(z_mm=z, response_v=axis_responses,
                ez_response_v_per_mm=-axis_responses), axis_path, groups=GROUPS)
            write_mirror_field_response_samples(dict(x_mm=x, z_mm=z, potential_v=slice_potentials,
                field_v_per_mm=slice_field, electrode_mask=np.zeros((3, 4), dtype=bool)), field_path, groups=GROUPS)
            manifest_record = file_record(manifest_path, 'required_evidence')
            summary = dict(schema_version=2, role='mrtof_paired_mirror_sampled_response_basis', status='success',
                fly_authorized=False, qualification_passed=False, basis_normalization_v=10000.,
                regional_ownership=ownership, sources=source_inputs, outputs={
                    role: file_record(path, 'required_evidence') for role,path in (('axis', axis_path), ('field', field_path))
                })
            manifest = dict(project='multi_reflection_tof', inputs=source_inputs, outputs=list(summary['outputs'].values()))
            def hold(records, *, outputs_only=False):
                for record in records:
                    self.assertEqual(record, file_record(Path(record['path']), 'required_evidence'))
                    self.assertTrue(outputs_only)
                    self.assertIn(record, manifest["outputs"])

            exact_record = source_inputs["exact_k_manifest"]
            registered = {manifest_record["path"]: manifest_record, exact_record["path"]: exact_record}

            def enter(_, __, record, *, mode, ready):
                self.assertTrue(ready)
                if mode == "analytic_mirror_exact_k_operating_point":
                    self.assertEqual(record, exact_record)
                    return None
                self.assertEqual(mode, "mirror_paired_response_samples")
                return manifest_record, manifest, None, summary, hold

            @contextmanager
            def held_author_inputs(records):
                names = ("sampling_plan", "physical_model", "numerical_contract")
                if "oa_focus_manifest" in source_inputs:
                    names += ("oa_component_contract", "oa_provider_plan", "composition_plan")
                self.assertEqual(records, [source_inputs[key] for key in names])
                for record in records:
                    self.assertEqual(record, file_record(Path(record["path"]), "required_evidence"))
                yield

            with (patch('msplatform.applications.mr_condition_sources.registered_native_manifest_record',
                        side_effect=lambda _, path: registered[path]),
                  patch('msplatform.applications.mr_condition_sources.enter_native_stage', side_effect=enter),
                  patch('msplatform.applications.mr_condition_sources.guarded_input_records', side_effect=held_author_inputs),
                  ExitStack() as held):
                sources, regional, potential, axial, transverse = hold_sampled_mirror_response_pair(
                    held, object(), manifest_path)
                self.assertEqual(sources, source_inputs)
                self.assertEqual(regional, ownership)
                with self.assertRaisesRegex(ValueError, 'sealed OA focus hold'):
                    hold_sampled_mirror_response_pair(held, object(), manifest_path, hold_focus=lambda *args: None)
                focused_store = object()
                source_inputs['oa_focus_manifest'] = manifest_record
                with self.assertRaisesRegex(ValueError, 'sealed OA focus hold'):
                    hold_sampled_mirror_response_pair(held, focused_store, manifest_path)
                focus_names = ('oa_component_contract', 'oa_provider_plan', 'composition_plan')
                for name in focus_names:
                    path = authored / (name + '.json')
                    path.write_text('{}', encoding='utf-8')
                    source_inputs[name] = file_record(path, 'required_evidence')

                def hold_focus(stack, store, records):
                    self.assertIs(stack, held)
                    self.assertIs(store, focused_store)
                    self.assertEqual(records['oa_focus_manifest'], manifest_record)
                    self.assertNotIn('exact_k_manifest', records)
                    return None, manifest_record

                _, focused_regions, *_ = hold_sampled_mirror_response_pair(
                    held, focused_store, manifest_path, hold_focus=hold_focus)
                self.assertEqual(focused_regions, ownership)
                with self.assertRaisesRegex(ValueError, 'differs from the OA focus workpoint'):
                    hold_sampled_mirror_response_pair(held, focused_store, manifest_path,
                                                      hold_focus=lambda *_: (None, exact_record))
                for name in ('oa_focus_manifest', *focus_names):
                    source_inputs.pop(name)
                self.assertEqual(transverse.probe_y_mm, 280.)
                np.testing.assert_array_equal(potential.response_v, transverse.potential_v[1])
                np.testing.assert_array_equal(axial.ez_response_v_per_mm, transverse.field_v_per_mm[1, ..., 2])
                registered[exact_record["path"]] = dict(exact_record, sha256="0" * 64)
                with self.assertRaisesRegex(ValueError, "exact-K Store generation"):
                    hold_sampled_mirror_response_pair(held, object(), manifest_path)
                registered[exact_record["path"]] = exact_record
                old_plan_record = source_inputs["sampling_plan"]
                bound_plan = Path(old_plan_record["path"])
                original = bound_plan.read_bytes()
                misaligned = json.loads(original)
                misaligned["z_grid"]["start_mm"] += .25
                bound_plan.write_text(json.dumps(misaligned), encoding="utf-8")
                source_inputs["sampling_plan"] = file_record(bound_plan, "required_evidence")
                with self.assertRaisesRegex(ValueError, "coordinates differ from the frozen physical lattice"):
                    hold_sampled_mirror_response_pair(held, object(), manifest_path)
                bound_plan.write_bytes(original)
                source_inputs["sampling_plan"] = old_plan_record
                detached = manifest['outputs'].pop()
                with self.assertRaisesRegex(ValueError, 'not uniquely bound'):
                    hold_sampled_mirror_response_pair(held, object(), manifest_path)
                manifest['outputs'].append(detached)
                summary['outputs']['axis'] = summary['outputs']['field']
                with self.assertRaisesRegex(ValueError, 'canonical Parquet'):
                    hold_sampled_mirror_response_pair(held, object(), manifest_path)
                summary.pop('regional_ownership')
                with self.assertRaisesRegex(ValueError, 'explicitly regional'):
                    hold_sampled_mirror_response_pair(held, object(), manifest_path)

    def test_field_native_duration_is_projected_from_the_same_simion_contract(self):
        caps=dict(wall_clock_seconds_by_solver={'simion':45},transient_run_directory_bytes=4,
            process_tree_working_set_bytes=3,minimum_system_available_memory_bytes=2,
            compact_final_retained_bytes=1,automatic_retry_count=0)
        plain=owner._simion_field_process_limits(caps)
        self.assertEqual(plain['wall_clock_seconds'],45)
        self.assertNotIn('wall_clock_seconds_by_solver',plain)
        self.assertEqual(caps['wall_clock_seconds_by_solver'],{'simion':45})
        for bad in (plain,dict(caps,wall_clock_seconds_by_solver={'comsol':45}),
                    dict(caps,wall_clock_seconds_by_solver={'simion':0})):
            with self.assertRaisesRegex(ValueError,'bounded'):
                owner._simion_field_process_limits(bad)

    def test_explicit_member_reuse_runs_only_missing_groups_and_keeps_source_assets(self):
        from msplatform.execution.native_artifact_controls import (
            current_native_artifact_scope,
            protect_native_controls,
        )
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            names = ('physical_model', 'numerical_contract', 'oa_component_contract', 'composition_plan',
                     'oa_provider_plan', 'exact_k_manifest')
            source = {}
            for name in names:
                path = root/(name+'.json'); path.write_text('{}', encoding='utf8')
                source[name] = file_record(path, 'required_evidence')
            request_path = root/'request.json'; request_path.write_text(json.dumps(source), encoding='utf8')
            source_record = file_record(request_path, 'required_evidence')
            sample_path = root/'sample.json'; sample_path.write_text(json.dumps({'source_request': source_record, 'regional_ownership': [{'level_label': 'window_0', 'count': 3}]}), encoding='utf8')
            old_path = root/'old_b.json'; old_path.write_text('{}', encoding='utf8')
            tool = root/'inert.exe'; tool.write_bytes(b'')
            policy_path = root/'host.json'; policy_path.write_text(json.dumps({'stages': {'SIMION/mirror_response_sampling': 'p'},
                'profiles': {'p': {'memory_bytes': 100}}}), encoding='utf8')
            context = SimpleNamespace(tools={'simion': tool}, policy_path=policy_path, workspace=root,
                python_executable=tool, powershell_executable=tool, host_state_path=root/'ledger', execution_root=root)
            stage_limits = dict(wall_clock_seconds=100, transient_run_directory_bytes=10,
                process_tree_working_set_bytes=100, minimum_system_available_memory_bytes=1,
                compact_final_retained_bytes=1, automatic_retry_count=0)
            field_limits = dict(stage_limits)
            field_limits['wall_clock_seconds_by_solver']={'simion':field_limits.pop('wall_clock_seconds')}
            plans = {'plans': {g: {'committed_new_bytes': 20, 'window_labels': ['window_0'],
                                    'levels': {'parent': {'resource_limits': field_limits}}}
                               for g in ('B', 'C', 'D', 'E')}}
            store = SimpleNamespace(native_run_status=lambda run: {'asset_id': 'asset-'+run})
            captures = {'children': [], 'admitted': []}
            @contextmanager
            def scope(_store, *, task_key, budget, required_assets):
                captures['required_assets'] = required_assets
                with protect_native_controls(_store, run_id='parent', claim_ids=(),
                        reservation_ids=(), work_directory=root):
                    yield {'parent_run_id': 'parent', 'reported_status': 'success'}
            def admit(_held, _store, record, *, group, **_kwargs):
                captures['admitted'].append(group)
                if group == 'B' and 'wrong' in record['path']:
                    raise ValueError('wrong member')
                return {'group': group}, {'path': record['path'], 'exists': True, 'bytes': 1, 'sha256': 'A'*64}
            def run_child(_context, *, arguments, **_kwargs):
                group = arguments['RunId'].rsplit('__', 1)[-1].upper()
                request_path = Path(arguments['RequestPath'])
                self.assertEqual(request_path.parent, current_native_artifact_scope()['work_directory'])
                self.assertEqual(json.loads(request_path.read_bytes())['response_group'], group)
                captures['children'].append(group)
                return {'status': 'success', 'writers_confirmed': True,
                        'manifest': {'path': str(root/(group+'.json'))}}
            def run_sample(_context, **kwargs):
                captures['operations'] = kwargs['expected_operation_ids']
                captures['sample_action'] = kwargs['action']
                return {'status': 'success'}
            request = MirrorResponseBasisRequest(request=request_path, sampling_plan=sample_path, members={'B': old_path})
            cleared = dict.fromkeys(('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN',
                'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID', 'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE'), '')
            with (patch.dict(os.environ, cleared),
                  patch('msplatform.execution.stage_policy.read_stage_policy', return_value=({'limits': stage_limits, 'artifact_retention': {}}, {})),
                  patch('msplatform.applications.mr_condition_sources.registered_native_manifest_record', side_effect=lambda _s, p: {'path': str(p)}),
                  patch('msplatform.applications.mr_condition_sources.enter_native_stage', return_value=(None, {'outputs': []}, None, None, lambda *a, **k: None)),
                  patch('msplatform.applications.mr_initial_field.compile_mirror_response_request', return_value=plans),
                  patch('msplatform.inputs.mr_physical_model.read_current_physical_model', return_value=SimpleNamespace(document={})),
                  patch.object(owner, '_validate_mirror_sampling_scope'),
                  patch.object(owner, '_planned_mirror_levels'), patch.object(owner, '_mirror_regional_segments'),
                  patch.object(owner, '_admit_mirror_response_member', side_effect=admit),
                  patch('msplatform.execution.owner.standalone_native_store', side_effect=scope),
                  patch.object(owner, 'run_provider', side_effect=run_child), patch.object(owner, 'run_managed_stage', side_effect=run_sample)):
                with patch.dict(os.environ, MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='outer-fixture-token'):
                    with self.assertRaisesRegex(ValueError, 'cannot inherit an outer host resource token'):
                        owner.run_mirror_response_basis(request, context=context, artifact_store=store,
                            approved_native=True, committed_new_bytes=70, run_id='20261208_120000__sim__simion__sample')
                self.assertEqual(captures, {'children': [], 'admitted': []})
                result = owner.run_mirror_response_basis(request, context=context, artifact_store=store,
                    approved_native=True, committed_new_bytes=70, run_id='20261208_120000__sim__simion__sample')
                self.assertEqual(result['status'], 'success')
                self.assertEqual(captures['children'], ['C', 'D', 'E'])
                self.assertEqual(captures['admitted'], ['B', 'C', 'D', 'E'])
                self.assertEqual(captures['operations'], ['sample_mirror_responses_01'])
                self.assertEqual(captures['sample_action'].keywords['reused_groups'], ('B',))
                self.assertEqual(captures['sample_action'].keywords['new_groups'], ('C', 'D', 'E'))
                self.assertEqual(len(captures['required_assets']), 2)
                wrong = root/'wrong.json'; wrong.write_text('{}', encoding='utf8')
                with self.assertRaisesRegex(ValueError, 'wrong member'):
                    owner.run_mirror_response_basis(MirrorResponseBasisRequest(request=request_path,
                        sampling_plan=sample_path, members={'B': wrong}), context=context, artifact_store=store,
                        approved_native=True, committed_new_bytes=70, run_id='20261208_120000__sim__simion__sample')

    def test_member_admission_rejects_wrong_group_and_holds_ordinary_pa(self):
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pa = root/'basis.pa'; pa.write_bytes(b'controlled')
            record = file_record(pa, 'solver_native_binary')
            source = {'physical_model': {'identity': 'physical'}, 'numerical_contract': {'identity': 'numeric'}}
            source_request = {'identity': 'request'}
            member = dict(schema_version=1,role='mrtof_paired_mirror_response_member', response_group='B',
                active_electrode_ids=[2, 7], basis_normalization_v=10000., fly_authorized=False,
                qualification_passed=False, source_records=dict(source, source_request=source_request),
                parent=dict(pa_path=str(pa), grid=dict(origin_mm=[0, 0, 0], pitch_mm=[1, 1, 1], dimensions=[2, 2, 2],symmetry='x')))
            expected = dict(active_electrode_ids=[2, 7], levels={'parent': dict(box_mm=[0, 0, 0, 1, 1, 1],
                pitch_mm=[1, 1, 1], dimensions=[2, 2, 2])})
            held = []
            with (patch('msplatform.applications.mr_condition_sources.enter_native_stage',
                        return_value=(None, {'outputs': [record]}, None, None, lambda rows, **kw: held.extend(rows))),
                  patch('msplatform.applications.mr_condition_sources.stage_output', return_value=({}, member))):
                got, _ = owner._admit_mirror_response_member(None, object(), {'path': str(root/'run_manifest.json')},
                    group='B', expected=expected, source=source, source_record=source_request)
                self.assertEqual(got['pa_record'], record)
                self.assertEqual(held, [record])
                member['response_group'] = 'C'
                with self.assertRaisesRegex(ValueError, 'member identity'):
                    owner._admit_mirror_response_member(None, object(), {'path': str(root/'run_manifest.json')},
                        group='B', expected=expected, source=source, source_record=source_request)


class _Array(list):
    def tolist(self): return list(self)

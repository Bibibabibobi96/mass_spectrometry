"""Preparation must bind replacement fields and preserve OA builder behavior."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import json

from msplatform.analysis.mr_field_audit import audit_field_coverage
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.execution.retention import file_record
from msplatform.io.file_identity import file_sha256

from msplatform.adapters.simion.field_audit_queries import _lua
from msplatform.applications.mr_field_audit_preparation import (
    freeze_field_reference,
    prepare_interface_field_audit,
)
from msplatform.analysis.mr_field_audit import (
    summarize_interface_field_audit, summarize_event_field_audit,
)

PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof"


class JointPreparationTests(unittest.TestCase):
    def test_provider_voltage_projection_freezes_injected_public_waveforms(self):
        """The current native-drive kernel remains the only 15-electrode math owner."""
        import math
        from tests.components.ion_processor.test_functional import load_config
        from msplatform.adapters.simion.lua_serialization import lua_value
        from msplatform.io.manifest_records import freeze_file
        from msplatform.execution.lua_process import run_lua_program
        from msplatform.io.manifest_records import verify_record
        lua = shutil.which('lua') or shutil.which('lua5.1') or 'C:/Program Files/SIMION-2020/lua.exe'
        if not Path(lua).is_file():
            self.skipTest('plain Lua unavailable')
        with tempfile.TemporaryDirectory() as directory:
            inputs = Path(directory)
            source = load_config()
            config = {name: source[name] for name in ('baseline','native_operating_point','native_timing')}
            original = json.dumps(config,sort_keys=True)
            schedule = freeze_file(native_resource_path('native_drive.lua'),inputs/'native_drive.lua')
            waveforms = freeze_file(native_resource_path('voltage_waveforms.lua'),inputs/'voltage_waveforms.lua')
            when = max(source['baseline']['schedule']['lift_end_us'],source['native_timing']['pulse_start_us'])
            program = inputs/'evaluate_current_drive.lua'
            program.write_text('local w=assert(loadfile('+lua_value(waveforms['path'])+'))()\n'
                'local d=assert(loadfile('+lua_value(schedule['path'])+'))(w)\n'
                'local v=d.voltages('+lua_value(config)+','+lua_value(when)+',0)\n'
                'assert(#v==15);local out={} for i=1,15 do out[i]=string.format("%.17g",assert(v[i])) end;print(table.concat(out,","))\n',encoding='utf-8')
            values = [float(token) for token in run_lua_program(Path(lua),program,inputs).strip().split(',')]
            self.assertEqual(values,[0,0,5,5,3100,4900,3100,4900,25,4005,3999,0,4050,3100,5])
            self.assertTrue(all(math.isfinite(value) for value in values))
            self.assertGreaterEqual(when,source['native_timing']['pulse_start_us'])
            self.assertEqual(json.dumps(config,sort_keys=True),original)
            for name, record in (('native_drive.lua',schedule),('voltage_waveforms.lua',waveforms)):
                self.assertEqual(Path(record['path']).read_bytes(),native_resource_path(name).read_bytes())
                verify_record(name,record)
            saved = Path(waveforms['path']).read_bytes()
            Path(waveforms['path']).write_text('return {}',encoding='utf-8')
            with self.assertRaises(AssertionError):
                verify_record('injected waveform',waveforms)
            with self.assertRaises(subprocess.CalledProcessError) as refused:
                run_lua_program(Path(lua),program,inputs)
            self.assertIn('voltage_waveforms must provide cubic_transition',refused.exception.stderr)
            Path(waveforms['path']).write_bytes(saved)
            verify_record('restored original waveform',waveforms)
            self.assertFalse((inputs/'provider_voltage_projection.json').exists())

    def test_old_provider_projection_publisher_is_not_an_active_authority(self):
        import importlib.util
        try:
            old_spec=importlib.util.find_spec('msplatform.backends.simion.provider_voltage_projection')
        except ModuleNotFoundError:
            old_spec=None
        self.assertIsNone(old_spec)


    def test_accelerator_interface_has_no_private_powershell_run_id_owner(self):
        entry = PROJECT.parents[3] / 'src/msplatform/workflows/resources/accelerator_interface.ps1'
        self.assertFalse(entry.exists())

    def test_reference_json_binds_real_compiler_and_derives_timeout_without_lua_numerics(self):
        import copy
        from msplatform.components.multi_reflection_tof.bunch_timing import _full_path_timeout_us
        from msplatform.contracts.drift_phase_contract import OPPOSITE_MIRROR_TURN
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = root / "reference"
            (reference / "simion").mkdir(parents=True)
            (reference / "results").mkdir()
            contract = dict(simion=dict(full_path_timeout_axial_path_multiplier=2,
                default_trajectory_profile_id="reference", trajectory_profiles=dict(reference=dict(
                    trajectory_quality=3,maximum_step_us=.004,purpose="synthetic compiler profile"))),
                nominal=dict(target_drift_period_ratio=2.5,fast_path_symmetry=OPPOSITE_MIRROR_TURN),
                particle_source=dict(species=dict(mass_th=524,charge_e=1),
                    mirror_internal_diagnostic=dict(axial_kinetic_energy_ev=1000)),
                mirror=dict(inner_face_z_mm=10,grounded_inner_shield=dict(thickness_z_mm=2),
                    electrode_thicknesses_mm=[2]*5,inter_electrode_gaps_mm=[1]*4))
            compiler = root/"compiler_contract.json"
            compiler.write_text(json.dumps(contract))
            record = file_record(compiler)
            original = dict(inputs=dict(contract_sha256=record["sha256"],trajectory_contract_sha256="B"*64),
                trajectory_profile=dict(trajectory_quality=3,maximum_step_us=.004),target_drift_period_ratio=2.5,
                field_binding=dict(refinement_windows=[]))
            (reference/"simion/mrtof_three_component_candidate.operating_point.lua").write_text(
                "return {static_field={analyzer_voltages_v={"+",".join(["0"]*20)+"}}}")
            authority = reference/"authority.json"
            authority.write_text("{}")
            binding = dict(parent=dict(manifest=str(reference/"run_manifest.json"),
                **{name+"_path":str(authority) for name in ("geometry_authority","voltage_authority","numerical_plan")}),
                refinement_windows=[])
            (reference/"simion/static_field_binding.json").write_text(json.dumps(binding))
            for case in ("valid", "wrong_contract", "wrong_profile", "wrong_phase", "invalid_timeout"):
                with self.subTest(case=case):
                    materialization = copy.deepcopy(original)
                    current = copy.deepcopy(contract)
                    if case == "wrong_contract":
                        materialization["inputs"]["contract_sha256"] = "C"*64
                    elif case == "wrong_profile":
                        materialization["trajectory_profile"]["maximum_step_us"] = .002
                    elif case == "wrong_phase":
                        materialization["target_drift_period_ratio"] = 3.5
                    elif case == "invalid_timeout":
                        current["simion"]["full_path_timeout_axial_path_multiplier"] = 1
                    compiler.write_text(json.dumps(current))
                    current_record = file_record(compiler)
                    if case != "wrong_contract":
                        materialization["inputs"]["contract_sha256"] = current_record["sha256"]
                    (reference/"results/two_prism_trial_materialization.json").write_text(json.dumps(materialization))
                    inputs = root/case
                    inputs.mkdir()
                    with patch("msplatform.applications.mr_field_audit_preparation.verified_reference",
                               side_effect=lambda owner,relative:owner/relative):
                        if case != "valid":
                            with self.assertRaises(ValueError):
                                freeze_field_reference(reference,inputs,compiler_contract=current_record)
                            continue
                        result = freeze_field_reference(reference,inputs,compiler_contract=current_record)
                    self.assertEqual(result["numerics"],dict(trajectory_quality=3,maximum_step_us=.004,
                        full_path_timeout_us=_full_path_timeout_us(contract,contract["particle_source"],2.5)))
                    self.assertEqual(Path(result["reference_materialization"]["path"]).read_bytes(),
                                     (reference/"results/two_prism_trial_materialization.json").read_bytes())

    def test_default_oa_builder_preserves_four_roles_and_voltage_guards(self):
        lua = shutil.which('lua') or shutil.which('lua5.1') or 'C:/Program Files/SIMION-2020/lua.exe'
        if not Path(lua).is_file() and shutil.which(lua) is None:
            self.skipTest('plain Lua unavailable; no solver fallback')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('program.lua', 'program.mirror_cycle_counter.lua', 'program.voltage_waveforms.lua', 'source.fly2'):
                (root / name).write_text('-- test companion\n', encoding='utf-8')
            point = dict(mirror_voltages_v=[0, -10, 20, 30, 50], stripe_biases_v=[-4, 6],
                         prism_voltages_v=[100, -100], accelerator_voltages_v=[40, 30, 0],
                         accelerator_ring_voltages_v=[25, 20, 15, 10, 5], nonaccelerator_scale=1)
            fixture = r"""
local root,builder,mapper,priority_path,bad_priority=unpack(arg)
local instances={}
for i=1,4 do
  instances[i]={x=0,y=0,z=0,scale=1,pa={nx=11,ny=11,nz=11,
    dx_mm=1,dy_mm=1,dz_mm=1,symmetry='3dplanar[x]'}}
  instances[i].pa.load=function(self,path) self.path=path end
  instances[i]._debug_update_size=function() end
end
local saves,probes,loads=0,0,0
simion={wb={instances=instances,load=function(self,path)
  if loads>0 then assert(saves==1 and path==self.saved,'reopen must consume the saved output') end
  self.filename=path;loads=loads+1
end,save=function(self,path)
  assert(loads==1 and saves==0,'save must follow input load and precede output reopen')
  self.saved=path;saves=saves+1
end}}
function simion.wb:find_at() probes=probes+1;return 0,probes+1 end
local original_dofile=dofile
dofile=function(path)
  local result=original_dofile(path)
  if path==priority_path then
    if bad_priority=='priority' then result.instances[3].role='detector' end
    if bad_priority=='groups' or bad_priority=='static' then result.corridor_voltage_groups=nil end
    if bad_priority=='unequal' then result.corridor_voltage_groups[1]={2,3} end
  end
  return result
end
arg={'4_instance_seed.iob','global.pa0','corridor.pa0','accelerator.pa0','detector.pa',
  root..'/result.iob',root..'/program.lua',root..'/source.fly2',root..'/operating.lua',mapper,priority_path,
  '0','0','0','0','0','0','0','0','0','0','0','0'}
local ok,err=pcall(original_dofile,builder)
if not ok then
  assert(loads==0 and saves==0,'invalid voltages must fail before Workbench load/save')
  error(err)
end
assert(instances[1].pa.path=='global.pa0' and instances[2].pa.path=='corridor.pa0'
  and instances[3].pa.path=='accelerator.pa0' and instances[4].pa.path=='detector.pa')
assert(saves==1 and loads==2 and probes==3,'four-role OA save/reload and all overlaps required')
print('OA_BUILDER_MOCK=PASS')
"""
            (root / 'priority.lua').write_text("return {schema_version=1,role='mrtof_native_corridor_iob_priority_contract',\n  instances={{role='global_fallback',priority_number=1},{role='native_corridor',priority_number=2},\n    {role='accelerator',priority_number=3},{role='detector',priority_number=4}},\n  corridor_voltage_groups={{2,7},{3,8},{4,9},{5,10},{11,12},{13,14},{16},{17}}}", encoding='utf-8')
            (root / 'fixture.lua').write_text(fixture, encoding='utf-8')
            for invalid in ('none', 'static', 'rings', 'priority', 'groups', 'unequal'):
                scenario = dict(point)
                if invalid == 'static':
                    scenario['static_field'] = {}
                if invalid == 'rings':
                    scenario['accelerator_ring_voltages_v'] = []
                (root / 'operating.lua').write_text('return ' + _lua(scenario), encoding='utf-8')
                result = subprocess.run(
                    [lua, str(root / 'fixture.lua'), str(root), str(native_resource_path("build_native_corridor_iob.lua")),
                     str(PROJECT.parents[3] / 'src/msplatform/adapters/simion/resources/mr_electrode_voltages.lua'), str(root / 'priority.lua'),
                     invalid],
                    cwd=root, capture_output=True, text=True, timeout=30, check=False)
                if invalid in ('none', 'static'):
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn('OA_BUILDER_MOCK=PASS', result.stdout)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    expected_error = {'rings': 'ring voltages must be nonempty',
                                      'priority': 'must be accelerator',
                                      'groups': 'exactly eight voltage groups',
                                      'unequal': 'physical voltages differ'}[invalid]
                    self.assertIn(expected_error, result.stderr)



    def test_interface_audit_consumes_sealed_inputs_and_outputs_and_rejects_conflicts(self):
        """Manifest placement does not change control identity or PA size policy."""
        from msplatform.contracts.rigid_transform import RigidTransform
        cases = ('outputs_only', 'inputs_only', 'split', 'identical', 'relative', 'missing_control',
                 'tampered_control', 'conflicting_control', 'conflicting_basis', 'missing_basis',
                 'fresh_declared', 'reused', 'reused_missing_consumption', 'reused_declaration_conflict',
                 'reused_manifest_drift', 'reused_basis_conflict', 'reused_missing_basis', 'reused_wrong_directory')
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source, output, runtime, states = [root / name for name in ('source', 'output', 'runtime', 'states')]
                controls = source / 'simion'
                for folder in (controls, source / 'inputs', output, runtime, states):
                    folder.mkdir(parents=True)
                transform = RigidTransform.identity('frame').to_contract()
                (source / 'inputs/resolved_model.json').write_text(json.dumps(dict(coordinate_transform=transform)))
                control_names = ('frozen_config.lua', 'native_drive.lua', 'simion_rf_drive.lua', 'voltage_waveforms.lua')
                for name in (*control_names, *(f'processor.pa{i}' for i in range(16))):
                    (controls / name).write_bytes(b'fixture')
                records = [file_record(path) for path in controls.iterdir()]
                input_records = {Path(record['path']).name: record for record in records
                                 if case == 'inputs_only' or case == 'split' and Path(record['path']).name in control_names}
                outputs = [record for record in records if Path(record['path']).name not in input_records]
                if case in ('identical', 'conflicting_control', 'conflicting_basis', 'relative'):
                    name = 'processor.pa0' if case == 'conflicting_basis' else 'frozen_config.lua'
                    duplicate = dict(next(record for record in records if Path(record['path']).name == name))
                    if case.startswith('conflicting'):
                        duplicate['sha256'] = '0' * 64
                    elif case == 'relative':
                        duplicate['path'] = 'simion/frozen_config.lua'
                    input_records['duplicate'] = duplicate
                if case.startswith('missing'):
                    name = 'frozen_config.lua' if case == 'missing_control' else 'processor.pa0'
                    outputs = [record for record in outputs if Path(record['path']).name != name]
                if case == 'fresh_declared':
                    (source / 'inputs/resolved_model.json').write_text(json.dumps(dict(
                        coordinate_transform=transform,
                        native_field=dict(directory=str(controls), source_manifest=None))))
                if case.startswith('reused'):
                    producer = root / 'field_producer'
                    (producer / 'simion').mkdir(parents=True)
                    producer_records = []
                    for index in range(16):
                        path = controls / f'processor.pa{index}'
                        target = producer / 'simion' / path.name
                        path.rename(target)
                        producer_records.append(file_record(target))
                    # Deliberately different producer drive must never be selected.
                    (producer / 'simion/native_drive.lua').write_text('old field producer drive')
                    producer_manifest = producer / 'run_manifest.json'
                    producer_manifest.write_text(json.dumps(dict(
                        project='ion_processor', status='success',
                        outputs=producer_records)))
                    producer_identity = file_record(producer_manifest)
                    declaration = dict(directory=str(producer / 'simion'), source_manifest=str(producer_manifest),
                        source_manifest_sha256=producer_identity['sha256'],
                        consumer_projection_id='ion_processor_native_field_v1')
                    consumption = source / 'inputs/native_field_consumption.json'
                    consumption.write_text(json.dumps(dict(declaration,
                        verification='RUN_MANIFEST_VERIFY=PASS SCOPE=consumer_projection PROJECTION=ion_processor_native_field_v1')))
                    input_records.update(field_manifest=producer_identity,
                                         consumption=file_record(consumption))
                    input_records.update({f'basis_{i}': dict(record) for i, record in enumerate(producer_records)})
                    outputs = [record for record in outputs if Path(record['path']).name in control_names]
                    if case == 'reused_missing_consumption':
                        del input_records['consumption']
                    elif case == 'reused_declaration_conflict':
                        declaration['source_manifest_sha256'] = '0' * 64
                    elif case == 'reused_manifest_drift':
                        producer_manifest.write_text('{}')
                    elif case == 'reused_basis_conflict':
                        input_records['basis_0']['sha256'] = '0' * 64
                    elif case == 'reused_missing_basis':
                        (producer / 'simion/processor.pa0').unlink()
                    elif case == 'reused_wrong_directory':
                        declaration['directory'] = str(controls)
                    (source / 'inputs/resolved_model.json').write_text(json.dumps(dict(
                        coordinate_transform=transform, native_field=declaration)))
                (source / 'run_manifest.json').write_text(json.dumps(dict(inputs=input_records, outputs=outputs)))
                if case == 'tampered_control':
                    (controls / 'frozen_config.lua').write_bytes(b'changed')
                (output / 'static_field_binding.json').write_bytes(b'{}')
                (runtime / 'mrtof_candidate.scalar_field_adapter.lua').write_bytes(b'fixture')
                (states / 'component_particle_state.csv').write_text(
                    'particle_id,mass_amu,charge_state,instrument_time_us,position_x_mm,position_y_mm,position_z_mm,velocity_x_m_s,velocity_y_m_s,velocity_z_m_s\n1,524,1,11,0,0,0,0,10,0\n')
                grid = dict(origin_mm=[0,-2,-2], pitch_mm=[.1,.1,.1], dimensions=[21,41,41], symmetry='x')
                arguments = dict(source_run=source, handoff=dict(rigid_transform=transform), source_directory=states,
                    binding=dict(refinement_windows=[dict(name='ion_processor_local', grid=grid,
                        active_box_mm=[[-1,1],[-1,1],[-1,1]])]),
                    native=dict(refinement_windows=[dict(mode='native_static_pa', scalar_pa='fine.pa', **grid)]),
                    runtime=runtime, output=output)
                if case in ('outputs_only', 'inputs_only', 'split', 'identical', 'relative', 'fresh_declared', 'reused'):
                    with patch('msplatform.io.manifest_records.file_sha256', wraps=file_sha256) as hash_file:
                        result = prepare_interface_field_audit(**arguments)
                    self.assertFalse(any(Path(call.args[0]).name.startswith('processor.pa')
                                         for call in hash_file.call_args_list))
                    request = json.loads(Path(result['request']['path']).read_text())
                    # One original particle plus its centroid query; this is not population N.
                    self.assertEqual(request['coverage']['sample_count'], 2)
                    self.assertEqual(request['schema_version'], 2)
                    self.assertEqual(set(request['implementations']), {'application', 'native_queries', 'analysis'})
                    self.assertEqual(len(result['guard_paths']), 16)
                    self.assertEqual(set(request['inputs']['source_controls']), set(control_names))
                    self.assertEqual(Path(result['guard_paths'][0]).name, 'processor.pa0')
                    if case == 'reused':
                        self.assertEqual(Path(result['guard_paths'][0]).parent, producer / 'simion')
                        self.assertFalse((controls / 'processor.pa0').exists())
                        frozen_drive = Path(request['inputs']['source_controls']['native_drive.lua']['path'])
                        self.assertEqual(frozen_drive.read_bytes(), b'fixture')
                        self.assertEqual(request['inputs']['source_field_authority']['producer_manifest'], producer_identity)
                else:
                    with self.assertRaises((ValueError, AssertionError)):
                        prepare_interface_field_audit(**arguments)

    def test_interface_field_audit_uses_actual_clock_basis_route_and_centroid_ledger(self):
        import csv
        from msplatform.contracts.rigid_transform import RigidTransform
        lua = shutil.which('lua') or shutil.which('lua5.1') or 'C:/Program Files/SIMION-2020/lua.exe'
        if not Path(lua).is_file():
            self.skipTest('plain Lua unavailable')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output, runtime = root / 'source', root / 'output', root / 'runtime'
            controls, states = source / 'simion', output / 'measured_source'
            for folder in (controls, source / 'inputs', runtime, states):
                folder.mkdir(parents=True)
            # Source local x maps to MR y; free vectors must rotate as well.
            transform = RigidTransform('local', 'project', ((0,0,1),(1,0,0),(0,1,0)), (0,0,0))
            handoff = dict(rigid_transform=RigidTransform.identity('project').to_contract())
            (source / 'inputs/resolved_model.json').write_text(json.dumps(dict(coordinate_transform=transform.to_contract())))
            (controls / 'frozen_config.lua').write_text('return {baseline={clock={epoch_us=10},electric={rf_frequency_hz=1,rf_peak_to_peak_v=2}},numerics={rf_steps_per_period=27},native_projection={origin_mm={-2,-2,-2},maximum_mm={2,2,2},grid_mm=.1}}')
            (controls / 'native_drive.lua').write_text('local w=...;assert(w.producer_marker==731);return {voltages=function(c,t,rf) assert(rf==t+10);local v={t};for id=2,15 do v[id]=0 end;return v end}')
            (controls / 'simion_rf_drive.lua').write_text('return {new=function() return {differential_at=function(t) return t end} end}')
            (controls / 'voltage_waveforms.lua').write_text('return {producer_marker=731}')
            for index in range(16):
                (controls / f'processor.pa{index}').write_text('mock basis')
            (source / 'run_manifest.json').write_text(json.dumps(dict(outputs=[file_record(p) for p in controls.iterdir()])))
            (output / 'static_field_binding.json').write_text('{}')
            (states / 'component_particle_state.csv').write_text('particle_id,mass_amu,charge_state,instrument_time_us,position_x_mm,position_y_mm,position_z_mm,velocity_x_m_s,velocity_y_m_s,velocity_z_m_s\n1,524,1,11,0,0,0,0,10,0\n7,524,1,13,0,0,0,0,20,0\n')
            grid = dict(origin_mm=[0,-2,-2],pitch_mm=[.1,.1,.1],dimensions=[21,41,41],symmetry='x')
            window = dict(name='ion_processor_local',grid=grid,active_box_mm=[[-1,1],[-1,1],[-1,1]])
            native = dict(refinement_windows=[dict(mode='native_static_pa',scalar_pa='fine.pa',**grid)])
            # Stub adapter proves the production query passes raw_sample and only
            # one fine level, rather than loading a full routed five-level field.
            (runtime / 'mrtof_candidate.scalar_field_adapter.lua').write_text("return function(level,mode) assert(mode=='raw_sample' and level.scalar_pa=='fine.pa' and level.refinement_windows==nil);return function() return 101,0,10,0 end end")
            result = prepare_interface_field_audit(source_run=source, handoff=handoff, source_directory=states,
                binding=dict(refinement_windows=[window]), native=native, runtime=runtime, output=output)
            request = json.loads(Path(result['request']['path']).read_text())
            self.assertEqual(len(result['guard_paths']),16)
            self.assertEqual([p['instrument_time_us'] for p in request['points']], [11,13,12])
            fixture = root / 'mock.lua'
            fixture.write_text("simion={pas={open=function() return {nx=41,ny=41,nz=41,inside_vc=function()return true end,potential_vc=function(self,x,y,z,v)return v[1] end,field_vc=function(self,x,y,z,v)return 1,0,0 end} end}};local program,request=unpack(arg);arg={'--',request};dofile(program)")
            completed = subprocess.run([lua,str(fixture),result['program'],result['lua_request']],cwd=root,timeout=30,capture_output=True,text=True,check=False)
            self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
            raw = Path(result['raw_output']).read_bytes()
            report = summarize_interface_field_audit(Path(result['raw_output']).parent)
            self.assertEqual(request['schema_version'], 2)
            self.assertEqual(set(request['implementations']), {'application', 'native_queries', 'analysis'})
            from msplatform.applications import mr_field_audit_preparation
            self.assertEqual((Path(result['raw_output']).parent / 'joint_flight_preparation.py').read_bytes(),
                             Path(mr_field_audit_preparation.__file__).read_bytes())
            self.assertEqual(report['particle_count'],2)
            self.assertEqual(report['mean_delta_phi_constant_v'],99)
            self.assertEqual(report['max_abs_delta_phi_without_constant_v'],1)
            self.assertEqual(report['max_delta_field_norm_v_mm'],0)
            self.assertEqual(report['samples'][0]['source_field_mr_v_mm'],[0,10,0])
            self.assertLess(report['centroid']['kinetic_energy_of_mean_velocity_ev_per_q'], report['centroid']['mean_particle_kinetic_energy_ev_per_q'])
            self.assertFalse(report['physical_matching_qualified'])
            self.assertIsNone(report['tolerance'])
            self.assertEqual(raw,Path(result['raw_output']).read_bytes())
            with Path(result['raw_output']).open(newline='') as handle:
                self.assertEqual([r['source_phi_v'] for r in csv.DictReader(handle)],['1','3','2'])

    def test_coverage_preserves_all_frozen_first_match_and_halo_vectors(self):
        path = Path(__file__).parents[1] / "fixtures/mr_interface_coverage_vectors.json"
        frozen = path.read_bytes()
        vectors = json.loads(frozen)["cases"]
        self.assertEqual(len(vectors), 11)
        for case in vectors:
            with self.subTest(case=case["case"]):
                try:
                    actual = dict(return_value=audit_field_coverage(case["points"], case["windows"]))
                except ValueError as error:
                    actual = dict(exception_type="builtins.ValueError", exception_message=str(error))
                expected = dict(case["expected"])
                if "return" in expected:
                    expected["return_value"] = expected.pop("return")
                self.assertEqual(actual, expected)
        self.assertEqual(path.read_bytes(), frozen)

    def test_audit_cold_requests_require_current_sources_without_legacy_fallback(self):
        import copy
        from msplatform.applications import mr_field_audit_preparation as app
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sources = app._freeze_implementations(root)
            for filename, role, reader in (
                ("request.json", "mrtof_interface_field_audit_request", summarize_interface_field_audit),
                ("event_audit_request.json", "mrtof_actual_probe_event_field_audit_request", summarize_event_field_audit),
            ):
                request = dict(schema_version=2, role=role, implementations=sources)
                path = root / filename
                incomplete = copy.deepcopy(request)
                del incomplete["implementations"]["native_queries"]
                path.write_text(json.dumps(incomplete))
                with self.assertRaisesRegex(ValueError, "all three actual implementation"):
                    reader(root)
                wrong_version = dict(request, schema_version=3)
                path.write_text(json.dumps(wrong_version))
                with self.assertRaisesRegex(ValueError, "unsupported MR field audit request"):
                    reader(root)
                frozen = Path(sources["native_queries"]["path"])
                original = frozen.read_bytes()
                frozen.write_bytes(original + b"# changed source\n")
                path.write_text(json.dumps(request))
                with self.assertRaisesRegex(AssertionError, "changed|mismatch"):
                    reader(root)
                frozen.write_bytes(original)
                # Exact v1 is a separate cold-reader arm, never v2 fallback.
                legacy = dict(schema_version=1, role=role)
                from msplatform.analysis.mr_field_audit import _verify_preparation_implementations
                before = json.dumps(legacy).encode()
                _verify_preparation_implementations(legacy, role)
                self.assertEqual(json.dumps(legacy).encode(), before)

    def test_interface_audit_rejects_shadowed_route_or_missing_gradient_halo(self):
        grid = dict(origin_mm=[0,-2,-2],pitch_mm=[.1,.1,.1],dimensions=[21,41,41],symmetry='x')
        window = dict(name='ion_processor_local',grid=grid,active_box_mm=[[-1,1],[-1,1],[-1,1]])
        points = [dict(position_mm=[0,0,0])]
        self.assertEqual(audit_field_coverage(points,[window])['first_match_rank_zero_based'],0)
        with self.assertRaisesRegex(ValueError,'not entirely routed'):
            audit_field_coverage(points,[dict(window,name='covered_local'),window])
        with self.assertRaisesRegex(ValueError,'gradient halo'):
            audit_field_coverage([dict(position_mm=[0,-2,0])],[dict(window,active_box_mm=[[-1,1],[-2,1],[-1,1]])])

    def test_actual_event_audit_binds_original_6d_queries_selected_fields_and_retains_nonzero_phi(self):
        import csv
        from msplatform.analysis.mr_field_audit import event_audit_points
        from msplatform.adapters.simion.field_audit_queries import route_event_field_queries, write_event_field_queries
        from msplatform.analysis.event_energy import sampled_event_energy
        from msplatform.applications import mr_field_audit_preparation
        self.assertFalse(hasattr(mr_field_audit_preparation,"prepare_event_field_audit"))
        lua = shutil.which('lua') or shutil.which('lua5.1') or 'C:/Program Files/SIMION-2020/lua.exe'
        if not Path(lua).is_file():
            self.skipTest('plain Lua unavailable')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            canonical=root/'state.csv'
            canonical.write_text('particle_id,mass_amu,charge_state,instrument_time_us,position_x_mm,position_y_mm,position_z_mm,velocity_x_m_s,velocity_y_m_s,velocity_z_m_s\n1,524,1,7500.5,0,0,0,0,0,-10000\n')
            adapter=root/'adapter.lua'
            adapter.write_text("return function(level,mode) assert(mode=='raw_sample' and level.refinement_windows==nil);local phi=level.scalar_pa=='ip.pa' and 11 or (level.scalar_pa=='mirror.pa' and 17 or 13);return function() return phi,1,2,3 end end")
            events=[dict(kind=kind,t_us=7501+i,x_mm=0,y_mm=0,z_mm=z,vx_mm_us=0,vy_mm_us=.1,vz_mm_us=-10)
                    for i,(kind,z) in enumerate((('clean',0),('p2_low_field_crossing',3),('mirror_turn',6)))]
            csv_path=root/'probe_event_states.csv'
            with csv_path.open('w',newline='') as handle:
                keys=['event','instrument_time_us','x_mm','y_mm','z_mm','vx_mm_us','vy_mm_us','vz_mm_us']
                writer=csv.DictWriter(handle,fieldnames=keys);writer.writeheader()
                for e in events:
                    writer.writerow(dict(event=e['kind'],instrument_time_us=e['t_us'],**{k:e[k] for k in keys[2:]}))
            source_state=dict(position_mm=[0,0,0],velocity_mm_per_us=[0,0,-10],instrument_time_us=7500.5,mass_amu=524,charge_state=1)
            grid=dict(origin_mm=[0,-2,-2],pitch_mm=[.1,.1,.1],dimensions=[21,41,101],symmetry='x')
            def level(name,path,box):
                return dict(name=name,mode='native_static_pa',grid=grid,active_box_mm=box,
                            sources=dict(scalar_pa=path),records=dict(scalar_pa=dict(path=path,sha256='sealed',bytes=10)))
            binding=dict(level('global','global.pa',[[-1,1],[-1,1],[-1,7]]),refinement_windows=[
                level('ion_processor_local','ip.pa',[[-1,1],[-1,1],[-1,1]]),
                level('positive_integer_grid_a','mirror.pa',[[-1,1],[-1,1],[5,7]]),
                level('covered_local','covered.pa',[[-1,1],[-1,1],[-1,7]])])
            target=root/'audit'
            with csv_path.open(newline='') as handle:rows=list(csv.DictReader(handle))
            with canonical.open(newline='') as handle:canonical_rows=list(csv.DictReader(handle))
            mass,charge,points=event_audit_points(rows,events,source_state,canonical_rows)
            jobs=route_event_field_queries(points,binding,mass=mass,charge=charge)
            target.mkdir()
            plan=dict(points=points,jobs=write_event_field_queries(jobs,target,scalar_adapter_path=str(adapter)))
            self.assertEqual([j['rank_zero_based'] for j in plan['jobs']],[0,2,1])
            self.assertEqual([p['event'] for p in plan['points']],['source_centroid','clean','p2_low_field_crossing','mirror_turn'])
            fixture=root/'mock.lua';fixture.write_text("local program,request=unpack(arg);arg={'--',request};dofile(program)")
            for job in plan['jobs']:
                completed=subprocess.run([lua,str(fixture),job['program'],job['request']['path']],cwd=root,timeout=30,capture_output=True,text=True,check=False)
                self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
            actual={}
            for job in plan['jobs']:
                with Path(job['raw_output']).open(newline='') as handle:
                    for row in csv.DictReader(handle):actual[row['sample_id']]={key:float(value) for key,value in row.items() if key!='sample_id'}
            samples,baseline=sampled_event_energy(points,actual)
            self.assertEqual([p['phi_v'] for p in samples],[11,11,13,17])
            self.assertEqual(samples[2]['velocity_mm_per_us'],[0,.1,-10])
            self.assertEqual(samples[2]['instrument_time_us'],7502)
            self.assertEqual(samples[2]['field_name'],'covered_local')
            self.assertAlmostEqual(samples[2]['k_over_q_plus_phi_v'],samples[2]['kinetic_energy_per_charge_ev']+13)
            self.assertNotEqual(samples[2]['delta_h_from_source_centroid_v'],0)
            self.assertEqual(baseline,samples[0]['k_over_q_plus_phi_v'])
            changed=[dict(event) for event in events];changed[1]['z_mm']=3.5
            with self.assertRaisesRegex(ValueError,'actual observed 6D'):
                event_audit_points(rows,changed,source_state,canonical_rows)


if __name__ == '__main__':
    unittest.main()

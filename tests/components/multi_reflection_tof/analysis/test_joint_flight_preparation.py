"""Preparation must bind replacement fields and preserve OA builder behavior."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import json

from msplatform.analysis.mr_field_audit import audit_field_coverage
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.execution.retention import file_record

from msplatform.adapters.simion.field_audit_queries import _lua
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



    def test_retired_audit_preparation_cannot_be_loaded_as_an_application(self):
        from importlib.util import find_spec

        from msplatform.applications import mr_interface_proposal

        self.assertIsNone(find_spec("msplatform.applications.mr_field_audit_preparation"))
        self.assertFalse(hasattr(mr_interface_proposal, "preflight_joint_analysis"))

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
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # Cold audit requests bind the recorded implementations, not live entry points.
            sources = {}
            for name in ("application", "native_queries", "analysis"):
                path = root / (name + ".py")
                path.write_bytes(b"# Original frozen implementation\n")
                sources[name] = file_record(path)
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

    def test_recorded_interface_audit_preserves_gauge_vector_and_centroid_ledger(self):
        import csv
        from msplatform.contracts.rigid_transform import RigidTransform

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            implementations = {}
            for name in ("application", "native_queries", "analysis"):
                recorded = root / (name + ".py")
                recorded.write_text("# recorded implementation", encoding="utf-8")
                implementations[name] = file_record(recorded)
            rotation = RigidTransform("local", "project", ((0, 0, 1), (1, 0, 0), (0, 1, 0)), (0, 0, 0))
            samples = [("1", 11, 1, 2), ("7", 13, 3, 8), ("center", 12, 2, 4)]
            points = [dict(sample_id=i, instrument_time_us=t, kinetic_energy_per_charge_ev=k)
                      for i, t, _, k in samples]
            (root / "request.json").write_text(json.dumps(dict(
                role="mrtof_interface_field_audit_request", schema_version=2, implementations=implementations,
                local_to_mr=rotation.to_contract(), points=points, coverage={}, centroid_definition="mean velocity"
            )), encoding="utf-8")
            raw = root / "raw_field_samples.csv"
            rows = [dict(sample_id=i, source_phi_v=phi, joint_phi_v=101, source_elapsed_us=t-10,
                         source_rf_differential_v=t, source_ex_local_v_mm=10, source_ey_local_v_mm=0,
                         source_ez_local_v_mm=0, joint_ex_v_mm=0, joint_ey_v_mm=10, joint_ez_v_mm=0,
                         **{f"source_electrode_{n}_v": 0 for n in range(1, 16)}) for i, t, phi, _ in samples]
            with raw.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            original = raw.read_bytes()
            result = summarize_interface_field_audit(root)
            self.assertEqual((result["particle_count"], result["mean_delta_phi_constant_v"],
                              result["max_abs_delta_phi_without_constant_v"], result["max_delta_field_norm_v_mm"]),
                             (2, 99, 1, 0))
            self.assertEqual(result["samples"][0]["source_field_mr_v_mm"], [0, 10, 0])
            self.assertEqual([row["source_elapsed_us"] for row in result["samples"]], [1, 3])
            self.assertEqual(result["centroid"]["velocity_spread_energy_ev_per_q"], 1)
            self.assertFalse(result["physical_matching_qualified"])
            self.assertIsNone(result["tolerance"])
            self.assertEqual(raw.read_bytes(), original)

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

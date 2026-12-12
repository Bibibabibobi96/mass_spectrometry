"""Actual Program behavior on explicit current inputs and recorded legacy witnesses."""
from __future__ import annotations
from tests.test_support.retirement import module_is_retired
from msplatform.applications.assembly_fields import admit_split_field_facts
from msplatform.applications.prepared_model_admission import rebuild_split_tracing_model
from tests.contracts.test_support.split_rf_fixture import compiled_split_facts, model_split_facts

import copy
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import shutil
import tempfile
import unittest
from unittest.mock import patch

from msplatform.execution.resources import resource_path
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.adapters.simion.field_bank import (
    STANDALONE_DYNAMIC_FIELD_BANK_SCHEMA_VERSION,
    STANDALONE_DYNAMIC_FIELD_BANK_ROLE,
    STANDALONE_DYNAMIC_FIELD_RUNTIME_REPRESENTATION,
)
from msplatform.adapters.simion.tracing_program import (
    build_successor_program, validate_native_flight,
    DOWNSTREAM_STATIC_ASSET_ROLE, DOWNSTREAM_STATIC_ASSET_REPRESENTATION,
)
from msplatform.adapters.simion.lua_serialization import lua_value as _lua_value
from tests.assembly.single_reflection.test_support.legacy_transport import load_transport_case

ROOT = Path(__file__).resolve().parents[3]
LUA = Path(shutil.which("lua") or shutil.which("lua5.1") or "C:/Program Files/SIMION-2020/lua.exe")


def response_paths(bank, directory):
    return {row['role']: dict(
        rf_differential_pa_paths=[(directory/name).as_posix()
            for name in row.get('rf_differential_pa_basenames', [])],
        **({'pulse_delta_pa_path': (directory/row['pulse_delta_pa_basename']).as_posix()}
           if row.get('pulse_delta_pa_basename') else {}))
        for row in bank['dynamic_roles']}


def instance_rows(geometry, metadata, carriers):
    downstream = {"flight_tube" if row["role"] == "flight_tube_shield" else row["role"]: row
                  for row in geometry["downstream_pa_instances"]}
    result = []
    slots = dict(flight_tube=1, reflectron=2, accelerator=3, detector=4)
    if "entrance_refinement" in geometry["numerical_domains"]:
        slots["entrance_refinement"] = 5
    for role, index in slots.items():
        if role in {"accelerator", "entrance_refinement"}:
            domain = geometry["numerical_domains"]["parent" if role == "accelerator" else role]
            grid = dict(domain["dimensions"])
            grid.update({f"d{axis}_mm": domain["cell_mm_xyz"][axis] for axis in "xyz"})
            placement = dict(**{f"{axis}_mm": domain["instance_origin_mm"][axis] for axis in "xyz"},
                             az_deg=0., el_deg=0., rt_deg=0., scale=1.)
        else:
            row = downstream[role]
            grid = {key: row[key] for key in ("nx", "ny", "nz")}
            numerics = row["grid_numerics"]
            pitches = ([row["cell_mm"]] * 3 if role == "detector" and "cell_xy_mm" not in numerics
                       else [numerics["cell_xy_mm"], numerics["cell_xy_mm"], numerics["cell_z_mm"]]
                       if role == "detector" else
                       [numerics["cell_axial_mm"], numerics["cell_radial_mm"], numerics["cell_radial_mm"]])
            grid.update(dict(zip(("dx_mm", "dy_mm", "dz_mm"), pitches, strict=True)))
            placement = metadata["provider_placements"][role]
        result.append(dict(role=role, instance_index=index, priority_number=index,
                           path=Path(carriers[role]["path"]).as_posix(), grid=grid, placement=placement))
    return result


def field_observation_spec(*, anchor=11, clock='test-clock', source_instance='multipole'):
    from msplatform.adapters.simion.tracing_program import FIELD_OBSERVATION_BUCKETS
    windows = ((-5.,-4.,-4.5,None),(-3.,-2.,-2.5,0.),(-1.,0.,-.5,math.pi/2),
               (1.,2.,1.5,math.pi),(9.,10.,10.,None),(10.,11.,10.,None),
               (12.,13.,13.,None),(13.,14.,13.,None))
    return dict(schema_version=1,role='single_reflection_applied_field_observation',
        source_instance_id=source_instance,domain_id='parent',clock_epoch_id=clock,
        eligible_batch_anchor_particle_id=anchor,deadline_us=20.,max_rows=16,rows_per_bucket=2,max_output_bytes=1048576,
        buckets=[dict(bucket_id=name,time_min_us=lo,time_max_us=hi,target_time_us=target,target_rf_phase_rad=phase)
                 for name,(lo,hi,target,phase) in zip(FIELD_OBSERVATION_BUCKETS,windows,strict=True)])


class SingleReflectionProgramTests(unittest.TestCase):
    def test_versioned_event_reader_accepts_current_and_historical_markers(self):
        from msplatform.adapters.simion.tracing_collection import _versioned_event_payload
        current = "TRACING_OBSERVATION_INCOMPLETE_V1:"
        historical = "SFI_OBSERVATION_INCOMPLETE_V1:"
        for marker in (current, historical):
            with self.subTest(marker=marker):
                self.assertEqual(_versioned_event_payload("TRACE: " + marker + " ion=1",
                    current=current, historical=historical), " ion=1")
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            _versioned_event_payload(current + historical, current=current, historical=historical)

    def test_installed_serializers_and_neutral_lua_validator_keep_exact_legacy_protocol(self):
        from msplatform.adapters.simion.lua_serialization import lua_number, lua_value
        from msplatform.adapters.simion.particle_source_wire import canonical_clock_lua, render_restart_fly2
        from msplatform.adapters.simion.tracing_program import BoundaryContractError, validate_pure_lua_component_source
        self.assertTrue(module_is_retired("msplatform.backends.simion.source"))
        self.assertEqual(render_restart_fly2([]), "particles {\n  coordinates = 0,\n}\n")
        self.assertEqual(lua_value({"a": [True, False, None, 1.25], "name": "中文"}), '{a={true,false,nil,1.25},name="\\u4e2d\\u6587"}')
        self.assertEqual(lua_number(0.001), "0.001")
        self.assertIn("return origin+ion_time_of_flight", canonical_clock_lua())
        pure = "return {apply_at=function(t) return t end}"
        self.assertEqual(validate_pure_lua_component_source(pure, "pure"), pure)
        for token in ("simion.workbench_program", "segment.initialize", "adj_elect", "ion_time_of_birth", "ion_time_of_flight", "simion.wb", "os.clock"):
            with self.subTest(token=token), self.assertRaises(BoundaryContractError):
                validate_pure_lua_component_source(token, "bad")
        for source, name in (("", "pure"), (pure, "")):
            with self.assertRaises(BoundaryContractError):
                validate_pure_lua_component_source(source, name)
    @unittest.skipUnless(LUA.is_file(), "plain Lua interpreter unavailable")
    def test_plane_wire_keeps_directions_occurrences_nonmonotonic_guard_and_cap(self):
        from msplatform.adapters.simion.tracing_program import _instrument_plane_observations
        from msplatform.adapters.simion.tracing_observations import read_plane_observations
        geometry = dict(native_frame_id="world", composition_plan=dict(scope=dict(instance_ids=["rf"]),
            components=dict(rf=dict(local_frame_id="world", ports=dict(exit=dict(center_mm=[0,0,0], outward_normal=[1,0,0])))),
            composition=dict(instances=[dict(instance_id="rf", transform=dict(schema_version=1, role="rigid_transform", from_frame_id="world", to_frame_id="world", rotation=[[1,0,0],[0,1,0],[0,0,1]], translation_mm=[0,0,0]))])))
        definition = dict(schema_version=1, observation_id="rf_exit", source_instance_id="rf", port_id="exit", max_records=4)
        skeleton = """segment={}
local single_flight_reported={}
local function single_flight_canonical_particle_id() return 1009 end
local function single_flight_write_trace(line) print(line) end
function segment.other_actions()
 local p=previous
 local time=now
  local reported=single_flight_reported[ion_number] or {}
end
"""
        program = _instrument_plane_observations(skeleton, [definition], geometry)
        tail = """ion_number=1
local function cross(t,sign)
 previous={t=t,x=-sign,y=2,z=3,vx=sign,vy=0,vz=0}
 now=t+2;ion_px_mm=sign;ion_py_mm=2;ion_pz_mm=3;ion_vx_mm=sign;ion_vy_mm=0;ion_vz_mm=0
 segment.other_actions()
end
cross(1,1);cross(3,-1);cross(5,1)
previous={t=20,x=-1,y=2,z=3,vx=1,vy=0,vz=0};now=19;segment.other_actions()
cross(7,-1);cross(9,1)
"""
        script = self.root / "plane_wire.lua"
        script.write_text(program + tail, encoding="utf-8", newline="\n")
        result = subprocess.run([str(LUA), str(script)], cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.root / "plane_wire.log"
        log.write_text(result.stdout, encoding="utf-8")
        observed = read_plane_observations([log], [1009], [1], [definition])
        self.assertEqual([(row["direction"], row["occurrence"]) for row in observed["rows"]], [("outward",1),("inward",1),("outward",2),("inward",2)])
        self.assertEqual(observed["status"], "incomplete")
        self.assertEqual([row["instrument_time_us"] for row in observed["rows"]], [2,4,6,8])
        self.assertEqual(len(observed["incomplete"]), 1)
        for bad in (dict(definition, schema_version=True), dict(definition, port_id="missing"), dict(definition, max_records=0)):
            with self.assertRaises(ValueError):
                _instrument_plane_observations(skeleton, [bad], geometry)
    @unittest.skipUnless(LUA.is_file(), "plain Lua interpreter unavailable")
    def test_explicit_cut_stop_only_stops_unsplatted_current_ion_at_endpoint(self):
        from msplatform.adapters.simion.rf_tracing_program import render_rf_controls
        from msplatform.applications.simion_tracing_plan import _split_tracing_contract, plan_tracing_execution
        from msplatform.adapters.simion.tracing_program import validate_propagation_stop
        from msplatform.contracts.particle_physics import kinetic_energy_ev
        from msplatform.contracts.rigid_transform import PlaneSurface, RigidTransform
        from tests.contracts.test_simion_rf_tracing import rf_tracing_case

        compiled, model, packet, clocks, propagation, numerics = rf_tracing_case()
        plan = compiled.frontend_geometry['composition_plan']
        interface = plan['components']['first']
        pose = RigidTransform.from_contract(next(row['transform'] for row in plan['composition']['instances']
                                                if row['instance_id'] == 'first'))
        port = interface['ports']['mechanical_exit']
        center, outward = port['center_mm'], port['outward_normal']
        world = pose.transform_plane(PlaneSurface(interface['local_frame_id'], tuple(center), tuple(outward)))
        definition = dict(schema_version=1, observation_id='cut', source_instance_id='first',
                          port_id='mechanical_exit', max_records=10)
        policy = dict(schema_version=1, scope='segmented_upstream', observation_id='cut', direction='outward', occurrence=1)
        for change in (dict(scope='continuous_assembly'), dict(direction='inward'), dict(occurrence=2),
                       dict(occurrence=True), dict(observation_id='missing')):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_propagation_stop(dict(policy, **change), [definition])
        for row in packet['rows']:
            row.update(source_component_id='first', target_component_id='first', frame_id=interface['local_frame_id'])
            for index, axis in enumerate('xyz'):
                row['position_'+axis+'_mm'] = center[index] - outward[index]
                row['velocity_'+axis+'_m_s'] = outward[index] * 1000
            row['kinetic_energy_eV'] = kinetic_energy_ev(row['mass_amu'], *(row['velocity_'+a+'_m_s'] for a in 'xyz'))
            packet['mother']['records'][row['particle_id']] = dict(row, source_component_entry_time_us=1.25)
        segmented = dict(propagation, scope='segmented_upstream', stop=policy)
        admitted = plan_tracing_execution(model, particles=packet, clock_records=clocks, propagation=segmented,
            observations=dict(plane_observations=[definition]), numerics=numerics)
        controls = render_rf_controls(model, admitted, assets={}, native_sources={})
        self.assertEqual(controls['build_metadata']['propagation_stop'], policy)
        target = self.root / 'rf-cut.lua'
        initial = [world.center_mm[i] - world.normal[i] for i in range(3)]
        actual = [world.center_mm[i] + world.normal[i] for i in range(3)]
        setup = "simion={workbench_program=function() segment={} end};sim_grouped=1;adj_elect={};ion_instance=1;ion_time_step=.5;\n"
        source = setup + controls['program'] + """
local x0, x1, n = """ + ','.join(_lua_value(value) for value in (initial, actual, list(world.normal))) + """
segment.initialize_run()
ion_number=1;ion_time_of_flight=0;ion_splat=0;ion_mass=100;ion_charge=1
ion_px_mm=x0[1];ion_py_mm=x0[2];ion_pz_mm=x0[3]
ion_vx_mm=n[1];ion_vy_mm=n[2];ion_vz_mm=n[3]
segment.initialize()
local native=tonumber(arg[1])
ion_time_of_flight=.5;ion_splat=native
ion_px_mm=x1[1];ion_py_mm=x1[2];ion_pz_mm=x1[3]
segment.other_actions()
assert(ion_splat==(native==0 and 1 or native),'cut overwrote native termination')
assert(ion_px_mm==x1[1] and ion_py_mm==x1[2] and ion_pz_mm==x1[3],'cut moved accepted endpoint')
ion_time_of_flight=0
ion_px_mm=x0[1];ion_py_mm=x0[2];ion_pz_mm=x0[3]
segment.terminate()
"""
        target.write_text(source, encoding='utf-8')
        for native in (0,-1,2):
            with self.subTest(native_splat=native):
                result = subprocess.run([str(LUA), str(target), str(native)], cwd=self.root, capture_output=True,
                                        text=True, timeout=30, check=False)
                self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
                if native == 0:
                    self.assertIn('HANDOFF_ACCEPTED_ENDPOINT_V1:', result.stdout)
                    self.assertIn('event_instrument_time_us=1.5 endpoint_instrument_time_us=1.75', result.stdout)
                    self.assertIn('HANDOFF_CUT_STOP_V2:', result.stdout)
                    self.assertIn('event_instrument_time_us=1.5 endpoint_instrument_time_us=1.25', result.stdout)
                else:
                    self.assertNotIn('HANDOFF_ACCEPTED_ENDPOINT_V1:', result.stdout)
                    self.assertNotIn('HANDOFF_CUT_STOP_V2:', result.stdout)
        self.use_current_program()
        with self.assertRaisesRegex(ValueError, 'original-birth continuous flight'):
            _split_tracing_contract(self.geometry, segmented, dict(plane_observations=[definition]))
    def test_split_detector_wire_uses_actual_bound_face_and_rejects_inexact_native_ids(self):
        from msplatform.applications.simion_tracing_plan import _split_tracing_contract

        self.use_current_program()
        face = self.geometry["detector_active_face"]
        definition = dict(schema_version=2, observation_id="detector_face",
                          source_instance_id=face["instance_id"], surface_id=face["surface_id"], max_records=1000)
        continuous = dict(scope="continuous_assembly", stop=None, consumed_plane_events=[])
        expected_detector = self.geometry["downstream_pa_instances"][-1]
        self.assertEqual(expected_detector["role"], "detector")
        self.assertEqual(_split_tracing_contract(self.geometry, continuous, dict(plane_observations=[definition])),
                         expected_detector["workbench_index"])
        unsupported = dict(schema_version=1, observation_id="rf_exit", source_instance_id=self.rf_instance,
                           port_id="mechanical_exit", max_records=1000)
        for definitions in ([unsupported], [definition, unsupported]):
            with self.subTest(definitions=definitions), self.assertRaisesRegex(ValueError, "exactly one observation"):
                _split_tracing_contract(self.geometry, continuous, dict(plane_observations=definitions))
        metadata = {}
        program = self.build(plane_observations=[definition], build_metadata=metadata)
        self.assertIn("PLANE_OBSERVATION_V1:", program)
        self.assertEqual(metadata["plane_observations"], [definition])
        authority = metadata["plane_observation_authority"]["detector_face"]
        self.assertEqual(authority["frame_id"], face["native_frame_id"])
        self.assertEqual(authority["center_mm"], face["native"]["center_mm"])
        self.assertEqual(authority["normal"], face["native"]["normal"])
        self.assertEqual(authority["radius_mm"], face["native"]["radius_mm"])
        with self.assertRaisesRegex(ValueError, "particle-ID ABI"):
            self.build(particle_ids=[11,2**53+1])
    @unittest.skipUnless(LUA.is_file(), "plain Lua interpreter unavailable")
    def test_absolute_deadline_uses_each_arrival_once_and_preserves_birth_authority(self):
        self.use_current_program()
        from msplatform.adapters.simion.lua_serialization import lua_value
        from msplatform.adapters.simion.particle_source_wire import canonical_clock_lua
        metadata = {}
        program = self.build(birth_times_us=[2.,5.],original_birth_times_us=[.25,.75],
            absolute_deadlines_us=[200.25,200.75],build_metadata=metadata)
        match = re.search(r"function segment.tstep_adjust\(\)\n(.*?)  local analyzer_dt=nil",program,re.S)
        self.assertIsNotNone(match)
        prefix = match.group(1)
        self.assertIn("time>=single_flight_absolute_deadline_us[single_flight_source_row_index()]",program)
        self.assertIn("local single_flight_original_birth_us={0.25,0.75}",program)
        self.assertIn("PROGRAMMATIC_AGE_STOP_V1:",program)
        self.assertIn("deadline_instrument_time_us=",program)
        self.assertIn("terminal_instrument_time_us=",program)
        script = self.root / "absolute_deadline.lua"
        code = "local single_flight_time_origin_us="+lua_value([2.,5.])+"\nlocal single_flight_source_particle_id={11,77}\nlocal single_flight_particle_id_offset=0\n"
        code += "local single_flight_absolute_deadline_us="+lua_value([200.25,200.75])+"\n"+canonical_clock_lua()
        code += "local function cap()\n"+prefix+"end\n"
        code += """for _,row in ipairs({{1,198.24975},{2,0},{1,0},{2,195.74975}}) do
 ion_number=row[1];ion_time_of_flight=row[2];ion_time_step=1
 cap()
 if row[2]==0 then assert(ion_time_step<=0.002 and single_flight_instrument_time_us()==(row[1]==1 and 2 or 5))
 else
  assert(math.abs(ion_time_step-0.00025)<1e-12,'absolute deadline was reset at arrival')
  local original_birth=(row[1]==1 and .25 or .75)
  assert(math.abs((single_flight_instrument_time_us()+ion_time_step)-original_birth-200)<1e-12,'original birth authority lost')
 end
end
print('absolute_deadline_oracle_ok')
"""
        script.write_text(code,encoding="utf-8",newline="\n")
        result = subprocess.run([str(LUA),str(script)],cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn("absolute_deadline_oracle_ok",result.stdout)
        self.assertEqual(metadata["source_clock"]["original_birth_times_us"],[.25,.75])
        for updates in (dict(absolute_deadlines_us=[2.,10.]),dict(absolute_deadlines_us=[1.,10.]),
                        dict(original_birth_times_us=[3.,.75]),dict(absolute_deadlines_us=[200.25]),dict(original_birth_times_us=None)):
            kwargs=dict(birth_times_us=[2.,5.],original_birth_times_us=[.25,.75],absolute_deadlines_us=[200.25,200.75]);kwargs.update(updates)
            with self.subTest(updates=updates),self.assertRaises(ValueError): self.build(**kwargs)
    @unittest.skipUnless(LUA.is_file(), "plain Lua interpreter unavailable")
    def test_consumed_boundary_never_hides_reverse_or_relabels_initial_state_as_crossing(self):
        from msplatform.adapters.simion.tracing_program import _instrument_plane_observations
        from msplatform.adapters.simion.tracing_observations import read_plane_observations
        geometry = dict(native_frame_id="world",composition_plan=dict(scope=dict(instance_ids=["rf"]),
            components=dict(rf=dict(local_frame_id="world",ports=dict(exit=dict(center_mm=[10,0,0],outward_normal=[1,0,0])))),
            composition=dict(instances=[dict(instance_id="rf",transform=dict(schema_version=1,role="rigid_transform",from_frame_id="world",to_frame_id="world",rotation=[[1,0,0],[0,1,0],[0,0,1]],translation_mm=[0,0,0]))])))
        definition=dict(schema_version=1,observation_id="exit",source_instance_id="rf",port_id="exit",max_records=10)
        skeleton="""segment={}
local single_flight_reported={}
local function single_flight_canonical_particle_id() return 1009 end
local function single_flight_write_trace(line) print(line) end
function segment.initialize()
 local time=now
  single_flight_reported[ion_number]={}
end
function segment.other_actions()
 local p=previous
 local time=now
  local reported=single_flight_reported[ion_number] or {}
end
"""
        for scenario in ("outward_roundoff","reverse","unconsumed"):
            start=10-2**-49 if scenario=="outward_roundoff" else 10.
            consumed=[] if scenario=="unconsumed" else [dict(particle_id=1009,observation_id="exit",direction="outward",occurrence=1,instrument_time_us=2.,position_mm=[start,0.,0.])]
            program=_instrument_plane_observations(skeleton,[definition],geometry,consumed_plane_events=consumed,particle_ids=[1009],start_times_us=[2.])
            tail="ion_number=1;now=2;ion_px_mm="+format(start,".17g")+";ion_py_mm=0;ion_pz_mm=0;segment.initialize()\n"
            tail+="""local function step(t,x,vx,next_t,next_x,next_vx)
 previous={t=t,x=x,y=0,z=0,vx=vx,vy=0,vz=0};now=next_t;ion_px_mm=next_x;ion_py_mm=0;ion_pz_mm=0;ion_vx_mm=next_vx;ion_vy_mm=0;ion_vz_mm=0
 segment.other_actions()
end
"""
            if scenario=="reverse": tail+="step(2,10,1,4,9,-1);step(4,9,-1,6,11,1);step(6,11,1,8,9,-1)\n"
            elif scenario=="unconsumed": tail+="step(2,10,1,4,11,1)\n"
            else: tail+="step(2,"+format(start,".17g")+",1,4,11,1);step(4,11,1,6,9,-1);step(6,9,-1,8,11,1)\n"
            script=self.root/(scenario+".lua");script.write_text(program+tail,encoding="utf-8",newline="\n")
            result=subprocess.run([str(LUA),str(script)],cwd=self.root,capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr)
            log=self.root/(scenario+".log");log.write_text(result.stdout,encoding="utf-8")
            evidence=read_plane_observations([log],[1009],[1],[definition],consumed_plane_events=consumed)
            if scenario=="reverse":
                self.assertEqual(evidence["status"],"incomplete")
                fact=evidence["unlocalized_boundary_returns"][0]
                self.assertEqual((fact["interval_start_us"],fact["interval_end_us"]),(2.,4.))
                self.assertEqual((fact["step_start_vx_mm_per_us"],fact["step_end_vx_mm_per_us"]),(1.,-1.))
                self.assertNotIn("instrument_time_us",fact)
                self.assertEqual([(r["direction"],r["occurrence"]) for r in evidence["rows"]],[("outward",2),("inward",1)])
            elif scenario=="unconsumed": self.assertEqual(evidence["rows"],[])
            else: self.assertEqual([(r["direction"],r["occurrence"]) for r in evidence["rows"]],[("inward",1),("outward",2)])
        valid=dict(particle_id=1009,observation_id="exit",direction="outward",occurrence=1,instrument_time_us=2.,position_mm=[10.,0.,0.])
        for bad in (dict(valid,observation_id="other"),dict(valid,particle_id=11),dict(valid,occurrence=0),dict(valid,instrument_time_us=3.),dict(valid,position_mm=[11.,0.,0.])):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                _instrument_plane_observations(skeleton,[definition],geometry,consumed_plane_events=[bad],particle_ids=[1009],start_times_us=[2.])
    def test_default_program_and_metadata_are_deterministic_and_keep_canonical_controls(self):
        self.use_current_program()
        metadata = {}
        program = self.build(native_path_projection=False,build_metadata=metadata,
            standalone_dynamic_field_paths={'accelerator_main':dict(rf_differential_pa_paths=[(self.root/'rf.pa').as_posix()],
                                                                   pulse_delta_pa_path=(self.root/'delta.pa').as_posix())})
        # Terminal reconciliation intentionally changed the old Program bytes.
        # Identical scientific inputs must still render deterministically, and a
        # changed original identity must reach the actual generated Program.
        repeat_metadata = {}
        repeated = self.build(native_path_projection=False,build_metadata=repeat_metadata,
            standalone_dynamic_field_paths={'accelerator_main':dict(rf_differential_pa_paths=[(self.root/'rf.pa').as_posix()],
                                                                   pulse_delta_pa_path=(self.root/'delta.pa').as_posix())})
        self.assertEqual(program,repeated)
        self.assertEqual(metadata,repeat_metadata)
        changed = self.build(native_path_projection=False,particle_ids=[11,1009],
            standalone_dynamic_field_paths={'accelerator_main':dict(rf_differential_pa_paths=[(self.root/'rf.pa').as_posix()],
                                                                   pulse_delta_pa_path=(self.root/'delta.pa').as_posix())})
        self.assertNotEqual(program,changed)
        self.assertIn('single_flight_source_particle_id={[1]=11,[2]=1009}',changed)
        self.assertIn('single_flight_observation_pending',program)
        self.assertIn('single_flight_commit_observation',program)
        self.assertIn('PROGRAMMATIC_AGE_STOP_V1:',program)
        self.assertNotIn('applied_field_observation_header',program)
        self.assertNotIn("single_flight_pre_pulse_time_series", program)
        self.assertNotIn("pre_pulse_screening_terminal", program)
        self.assertIn("pre_pulse_frontend_accelerator", program)
        self.assertIn("single_flight_continuous_rf_next_sample", program)
        self.assertEqual(hashlib.sha256((json.dumps(metadata,sort_keys=True,indent=2)+'\n').encode()).hexdigest(),
                         '3ce2a71d41922e17ac1e6c527fcd79f2ce491ce7e3c9a4b457fdf54d2cc920f8')
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        recorded = load_transport_case('program_octupole')
        self.upstream = recorded['providers']['multipole']
        self.oatof, self.geometry, self.design = recorded['oatof'], recorded['geometry'], recorded['design']
        self.flight = dict(pulse=dict(mode="timed", time_us=10., width_us=3.), maximum_flight_us=200.,
                           maximum_step_us=.001, trajectory_quality=17, rf_steps_per_period=80)
        self.dynamic = dict(schema_version=STANDALONE_DYNAMIC_FIELD_BANK_SCHEMA_VERSION,role=STANDALONE_DYNAMIC_FIELD_BANK_ROLE,
            runtime_representation=STANDALONE_DYNAMIC_FIELD_RUNTIME_REPRESENTATION,
            dynamic_roles=[dict(role="accelerator_main",instance_index=3,carrier_pa_basename="front.pa",
                rf_differential_pa_basenames=["rf.pa"],pulse_delta_pa_basename="delta.pa",
                rf_reference_voltage_v=self.design["rf_reference_voltage_v"])])
        self.static = dict(schema_version=1,role=DOWNSTREAM_STATIC_ASSET_ROLE,
            runtime_representation=DOWNSTREAM_STATIC_ASSET_REPRESENTATION,
            receipt=dict(path="downstream_assets.json",bytes=123,sha256="A"*64),
            static_roles=[dict(role=name,instance_index=index,
                representation="standalone_voltageized_static_pa" if name=="reflectron" else "run_private_native_static_family",
                carrier_pa_basename=name+(".pa" if name=="reflectron" else ".pa0"),
                **({} if name=="reflectron" else dict(family_members=[name+suffix for suffix in (".pa#", ".pa0", ".pa1", ".pa-surf")])))
                for index,name in ((1,"flight_tube"),(2,"reflectron"),(4,"detector"))])
        self.sources = dict(
            analyzer_component_source=native_resource_path("oatof_analyzer_component.lua").read_bytes().decode("utf-8-sig"),
            pulse_hook_source=native_resource_path("pulse_timing_hook.lua").read_bytes().decode("utf-8-sig"),
            voltage_waveforms_source=native_resource_path("voltage_waveforms.lua").read_bytes().decode("utf-8-sig"),
            frontend_hook_source=native_resource_path("rf_oatof_frontend_hook.lua").read_bytes().decode("utf-8-sig"),
            rf_drive_kernel_source=native_resource_path("rf_drive.lua").read_bytes().decode("utf-8-sig"))
    def test_current_program_rejects_missing_bound_detector_face(self):
        self.use_current_program()
        damaged = dict(self.geometry)
        damaged.pop("detector_active_face")
        with self.assertRaisesRegex(ValueError, "geometry differ"):
            self.build(frontend_geometry=damaged)
        with self.assertRaisesRegex(ValueError, "requires an authenticated independent OA and TOF model"):
            self.build(prepared_model=None)

    def test_frozen_aggregate_is_cold_read_only_even_with_current_model(self):
        # Keep the exact historical fixture readable, never executable.
        archived = self.geometry
        self.use_current_program()
        self.assertNotEqual(archived.get("role"), self.geometry["role"])
        for model in (None, self.prepared_model):
            with self.subTest(bound_model=model is not None):
                with self.assertRaisesRegex(ValueError, "requires an authenticated independent OA and TOF model"):
                    self.build(frontend_geometry=archived, prepared_model=model)

    def test_prepared_model_real_public_example_is_the_only_tracing_drive(self):
        from msplatform.adapters.simion.prepared_model import PHYSICS, model_geometry
        from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
        from msplatform.adapters.simion.native_plans import plan_solve_fields
        from msplatform.adapters.simion import tracing_program
        from msplatform.adapters.simion.tracing_program import build_successor_program as canonical_build
        from msplatform.adapters.simion.model_types import CompiledPreparedModel
        from msplatform.io.file_identity import canonical_json_sha256

        from tests.contracts.test_support.split_rf_fixture import split_case
        from msplatform.assembly.models.oa_tof.frontend import split_frontend_instances
        case, _, compiled, projected = split_case(
            dict(clock_epoch_id='tracking_model_test',authority_sha256='A'*64,phase_reference_instrument_time_us=0.),
            self.flight['pulse'])
        components = compiled.components_resolved
        drive = copy.deepcopy(projected.document['drive'])
        for groups in drive['groups'].values():
            for row in groups.values():
                if row['kind']=='rf':
                    row.update(waveform='cosine',frequency_hz=1700000.,phase_rad=.625,rf_amplitude_v=3210.,common_mode_v=7.)
                elif row['kind']=='pulse' and row['on_voltage_v']!=0:
                    row['on_voltage_v']+=123.
        model = compile_admitted_prepared_model(compiled,components,drive=drive,physics=PHYSICS,split_facts=compiled_split_facts(compiled))
        actual = model_geometry(model,downstream_drive=True)
        domains = copy.deepcopy(case['numerics']['geometry']['frontend_domains'])
        for domain in domains.values(): domain['refine_convergence_v']=dict(carrier_off=.001,rf_reference=.001,pulse_delta=.001)
        design = plan_solve_fields(model,numerics=dict(frontend_domains=domains,rf_reference_voltage_v=10000.), field_facts=admit_split_field_facts(model, rf_reference_voltage_v=(dict(frontend_domains=domains,rf_reference_voltage_v=10000.)).get("rf_reference_voltage_v")))['field_design']
        rf_ids,oa,tof = split_frontend_instances(actual.frontend_geometry['composition_plan'])
        providers = {key:components[key] for key in rf_ids}
        self.assertEqual(actual.frontend_geometry['composition_plan']['components'][oa]['component_id'], 'orthogonal_accelerator')
        self.assertEqual(actual.frontend_geometry['composition_plan']['components'][tof]['component_id'], 'single_reflection_tof')
        metadata = {}
        kwargs = dict(frontend_geometry=actual.frontend_geometry,flight=self.flight,
            birth_times_us=[.25,2.5],particle_ids=[11,77],initial_velocities_mm_per_us=[[0.,0.,1.],[0.,0.,1.]],
            standalone_dynamic_field_bank=self.dynamic,standalone_dynamic_field_paths=response_paths(self.dynamic,self.root),
            downstream_static_fields=self.static,**self.sources,build_metadata=metadata,
            native_path_source=resource_path('native_run_path.lua').read_text(encoding='utf-8'),prepared_model=model,rebuild_split_model=rebuild_split_tracing_model,split_facts=model_split_facts(model),field_facts=admit_split_field_facts(model,rf_reference_voltage_v=design.get("rf_reference_voltage_v")))
        before = copy.deepcopy((components,drive,model.document,design))
        self.assertFalse(hasattr(tracing_program, 'derive_simion_geometry'))
        with self.assertRaisesRegex(ValueError, "explicit application model verification"):
            canonical_build(providers,design,components[tof],**dict(kwargs,rebuild_split_model=None))
        program = canonical_build(providers,design,components[tof],**kwargs)
        self.assertIn('frequency_hz=1700000',program)
        self.assertIn('phase_rad=0.625',program)
        self.assertIn('rf_amplitude_v=3210',program)
        self.assertEqual(metadata['prepared_model_identity_sha256'],model.document['model_identity_sha256'])
        self.assertEqual(metadata['drive_authority'],'compiler_bound_prepared_model')
        self.assertEqual((components,drive,model.document,design),before)
        if LUA.is_file():
            probe = self.root/'bound_model_probe.lua'
            tail = r"""
single_flight_initialize_rf_drives()
local pulse=single_flight_pulse_component.new{canonical_clock=function() return 0 end,
 voltage_waveforms=single_flight_voltage_waveforms,pulse_time_us=handoff_pulse_time_us,
 pulse_width_us=handoff_pulse_width_us,pulse_mode=function() return handoff_pulse_mode end}
for _,t in ipairs({0,.137,9,10,12,13,10.5,.25}) do
 print(string.format('MODEL_DRIVE_PROBE %.17g %.17g %.17g %s',t,
 single_flight_rf_drives[1].phase_at(t),single_flight_rf_drives[1].differential_at(t),tostring(pulse.state_at(t).active)))
end
"""
            probe.write_text('simion={workbench_program=function() end,early_access=function() end};segment={}\n'+
                re.sub(r'\badjustable\s+','',program)+tail,encoding='utf-8',newline='\n')
            result=subprocess.run([str(LUA),str(probe)],cwd=self.root,capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            rows=[line.split()[1:] for line in result.stdout.splitlines() if line.startswith('MODEL_DRIVE_PROBE ')]
            self.assertEqual(len(rows),8)
            from msplatform.contracts.particle_state import binary64_serialization_close
            for t,phase,value,active in rows:
                t=float(t)
                expected=t*(1700000.*1e-6*2*math.pi)+.625
                self.assertTrue(binary64_serialization_close(float(phase),expected))
                self.assertTrue(binary64_serialization_close(float(value),3210.*math.cos(expected)))
                self.assertEqual(active=='true',10.<=t<13.)

        changed = dict(kwargs,birth_times_us=[3.,4.],particle_ids=[101,901])
        self.assertNotEqual(canonical_build(providers,design,components[tof],**changed),program)
        self.assertEqual(model.document,before[2])
        for change in ('projection','native_map','schema','duplicate','missing','extra'):
            document = model.document
            if change=='projection': document['electrical_projection']['accelerator_on']['999']=1.
            elif change=='native_map': document['native_drive_rows'][0]['native_targets'][0]['electrode_id']=999
            elif change=='schema': document['schema_version']=2
            elif change=='duplicate': document['native_drive_rows'].append(copy.deepcopy(document['native_drive_rows'][0]))
            elif change=='missing': document['native_drive_rows'].pop()
            else:
                extra=copy.deepcopy(document['native_drive_rows'][0]);extra['electrode_group_id']='unbound_extra'
                document['native_drive_rows'].append(extra)
            document.pop('model_identity_sha256')
            document['model_identity_sha256']=canonical_json_sha256(document).lower()
            forged=CompiledPreparedModel(json.dumps(document))
            with self.subTest(change=change),self.assertRaisesRegex(ValueError,'compiler-bound'):
                canonical_build(providers,design,components[tof],**dict(kwargs,prepared_model=forged))
        with self.assertRaisesRegex(ValueError,'pulse differs'):
            canonical_build(providers,design,components[tof],**dict(kwargs,flight=dict(self.flight,pulse=dict(mode='held_off'))))
        wrong = copy.deepcopy(actual.frontend_geometry)
        wrong['electrode_bindings'][rf_ids[0]][next(iter(wrong['electrode_bindings'][rf_ids[0]]))]=999
        with self.assertRaisesRegex(ValueError,'geometry differ'):
            canonical_build(providers,design,components[tof],**dict(kwargs,frontend_geometry=wrong))
    def build(self, **updates):
        kwargs = dict(frontend_geometry=self.geometry,birth_times_us=[.25,2.5],particle_ids=[11,77],
            flight=self.flight,initial_velocities_mm_per_us=[[0.,0.,1.],[0.,0.,1.]],
            standalone_dynamic_field_bank=self.dynamic,downstream_static_fields=self.static,
            **self.sources)
        kwargs.update(updates)
        if 'standalone_dynamic_field_paths' not in kwargs:
            bank = kwargs['standalone_dynamic_field_bank']
            kwargs['standalone_dynamic_field_paths'] = response_paths(
                bank if isinstance(bank, dict) else self.dynamic, self.root)
        kwargs.setdefault("prepared_model", self.prepared_model)
        kwargs["rebuild_split_model"] = rebuild_split_tracing_model
        kwargs["split_facts"] = model_split_facts(self.prepared_model)
        kwargs["field_facts"] = admit_split_field_facts(self.prepared_model,
            rf_reference_voltage_v=self.field_reference_voltage_v)
        return build_successor_program(
            {self.rf_instance: self.upstream}, self.design, self.oatof, **kwargs,
            native_path_source=resource_path('native_run_path.lua').read_text(encoding='utf-8-sig'))

    def use_current_program(self, *, pulse=None, change_author=None, fine=False, rf_reference_voltage_v=10000.):
        """Prepare real current geometry, electrical drive and workpoints."""
        if pulse is not None:
            self.flight = {**self.flight, "pulse": pulse}
        providers, self.design, self.oatof, self.geometry, self.prepared_model = self.bound_observation_inputs(change_author=change_author, fine=fine, rf_reference_voltage_v=rf_reference_voltage_v)
        self.rf_instance, self.upstream = next(iter(providers.items()))
        self.field_reference_voltage_v = self.design["rf_reference_voltage_v"]
        row = self.dynamic['dynamic_roles'][0]
        row['rf_reference_voltage_v'] = self.field_reference_voltage_v
        if any(point["kind"] == "pulse_delta" for point in self.design["working_points"]):
            row['pulse_delta_pa_basename'] = 'delta.pa'
        else:
            row.pop("pulse_delta_pa_basename", None)
        if fine:
            self.dynamic['dynamic_roles'].append(dict(row, role='entrance_refinement', instance_index=5,
                carrier_pa_basename='frontend_entrance_refinement.carrier_off.pa',
                rf_differential_pa_basenames=['frontend_entrance_refinement.rf_reference.pa'],
                **({'pulse_delta_pa_basename': 'frontend_entrance_refinement.pulse_delta.pa'}
                   if 'pulse_delta_pa_basename' in row else {})))


    def bound_observation_inputs(self, *, change_author=None, fine=False, rf_count=1, rf_reference_voltage_v=10000.):
        from msplatform.adapters.simion.native_plans import plan_solve_fields
        from msplatform.adapters.simion.prepared_model import model_geometry
        from msplatform.assembly.models.oa_tof.frontend import split_frontend_instances
        from tests.contracts.test_support.split_rf_fixture import split_case

        clock = dict(clock_epoch_id='test-clock', authority_sha256='A' * 64, phase_reference_instrument_time_us=0.)
        case, _, compiled, model = split_case(clock, self.flight['pulse'])

        geometry_numerics = case['numerics']['geometry']
        if fine or rf_count != 1:
            from msplatform.adapters.simion.geometry_compiler import compile_geometry
            from msplatform.adapters.simion.prepared_model import PHYSICS
            from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
            from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
            from msplatform.components.rf_multipole.drive import scientific_multipole_drive
            from tests.contracts.test_retained_split_geometry import retained_inputs

            assembly, geometry_numerics = retained_inputs(self.root, count=rf_count, fine=fine)
            facts = admit_split_geometry_facts(assembly)
            compiled = compile_geometry(facts, numerics=geometry_numerics)
            drive = model.document['drive']
            drive['groups'].pop('multipole')
            for index in range(1, rf_count+1):
                instance = f'rf_{index}'
                groups = scientific_multipole_drive(assembly['components_resolved'][instance])
                if rf_count > 1:
                    # Independent nonzero DC carrier per provider, never added by the callback.
                    for row in groups.values():
                        if row['kind'] == 'rf':
                            row['dc_v'] = row['polarity']*index - row['common_mode_v']
                drive['groups'][instance] = groups
            model = compile_admitted_prepared_model(compiled, assembly['components_resolved'], drive=drive,
                                           physics=PHYSICS, split_facts=facts)
        if change_author is not None:
            from msplatform import assembly, components
            from msplatform.adapters.simion.prepared_model import PHYSICS
            from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
            from msplatform.applications.capability_planning import compile_admitted_simion_geometry
            from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts

            composition = case['composition']
            parts = {key: components.resolve_component(request) for key, request in case['component_requests'].items()}
            drive = copy.deepcopy(model.document['drive'])
            local_scope = change_author(composition, parts, drive)
            authored = assembly.assemble(composition, parts, local_scope=local_scope)
            facts = admit_split_geometry_facts(authored)
            compiled = compile_admitted_simion_geometry(authored, split_facts=facts,
                                                         numerics=case['numerics']['geometry'])
            selected = facts.document['plan']['scope']['instance_ids']
            model = compile_admitted_prepared_model(compiled, {name: compiled.components_resolved[name] for name in selected},
                                           drive=drive, physics=PHYSICS, split_facts=facts)
        geometry = model_geometry(model, downstream_drive=True).frontend_geometry
        rf_ids, _, tof_id = split_frontend_instances(geometry['composition_plan'])
        components = compiled.components_resolved
        domains = copy.deepcopy(geometry_numerics['frontend_domains'])
        for domain in domains.values():
            domain['refine_convergence_v'] = dict(carrier_off=.001, rf_reference=.001, pulse_delta=.001)
        numerics = dict(frontend_domains=domains, rf_reference_voltage_v=rf_reference_voltage_v)
        design = plan_solve_fields(model, numerics=numerics, field_facts=admit_split_field_facts(model, rf_reference_voltage_v=(numerics).get("rf_reference_voltage_v")))['field_design']
        return ({name: components[name] for name in rf_ids}, design, components[tof_id], geometry, model)

    def build_bound_observation_program(self, inputs, **updates):
        providers, design, tof, geometry, model = inputs
        dynamic = copy.deepcopy(self.dynamic)
        dynamic['dynamic_roles'][0]['rf_reference_voltage_v'] = design['rf_reference_voltage_v']
        return build_successor_program(
            providers, design, tof, frontend_geometry=geometry, prepared_model=model, rebuild_split_model=rebuild_split_tracing_model, split_facts=model_split_facts(model),field_facts=admit_split_field_facts(model,rf_reference_voltage_v=design.get("rf_reference_voltage_v")),
            birth_times_us=[.25, 2.5], particle_ids=[11, 77], flight=self.flight,
            initial_velocities_mm_per_us=[[0., 0., 1.], [0., 0., 1.]],
            standalone_dynamic_field_bank=dynamic, standalone_dynamic_field_paths=response_paths(dynamic, self.root),
            downstream_static_fields=self.static,
            native_path_source=resource_path('native_run_path.lua').read_text(encoding='utf-8-sig'),
            **self.sources, **updates,
        )
    @unittest.skipUnless(LUA.is_file(), 'plain Lua interpreter unavailable')
    def test_plan5_two_and_three_actual_rf_callbacks_keep_independent_provider_drives(self):
        original = self.multiple_provider_inputs
        def current_inputs(count):
            return original(count)
        # Reuse the complete existing real-Lua response/phase/edge oracle,
        # replacing only its author-side geometry/field inputs with plan5.
        with patch.object(self,'multiple_provider_inputs',side_effect=current_inputs):
            self.test_two_and_three_independent_rf_programs_weight_real_ordered_responses()
    def test_numerical_controls_ignore_path_projection_but_keep_physical_changes(self):
        self.use_current_program()
        numeric = self.build(native_path_projection=False)
        native = self.build()
        helper = resource_path('native_run_path.lua')
        original_read = Path.read_text

        def changed_transport(path, *args, **kwargs):
            text = original_read(path, *args, **kwargs)
            return text + '\n-- transport-only development fixture\n' if path == helper else text

        with patch.object(Path, 'read_text', changed_transport):
            self.assertNotEqual(self.build(), native)
            self.assertEqual(self.build(native_path_projection=False), numeric)
        self.assertNotEqual(native, numeric)
        unit = copy.deepcopy(self.dynamic)
        unit['dynamic_roles'][0]['pulse_delta_scale'] = 1.
        self.assertEqual(self.build(standalone_dynamic_field_bank=unit, native_path_projection=False), numeric)
        unit['dynamic_roles'][0]['pulse_delta_scale'] = 2.
        self.assertNotEqual(self.build(standalone_dynamic_field_bank=unit, native_path_projection=False), numeric)
        changed = dict(self.sources, frontend_hook_source=self.sources['frontend_hook_source']+'\n-- changed callback implementation\n')
        self.assertNotEqual(self.build(native_path_projection=False, **changed), numeric)
    def test_native_requires_complete_finite_explicit_source_velocity(self):
        self.use_current_program()
        for velocities in (None, [], [[1.,2.,3.]], [[1.,2.],[3.,4.,5.]],
                           [[float('nan'),0.,0.],[0.,0.,0.]], [[True,0.,0.],[0.,0.,0.]],
                           [[float('inf'),0.,0.],[0.,0.,0.]], [["1",0.,0.],[0.,0.,0.]]):
            with self.subTest(velocities=velocities),self.assertRaisesRegex(ValueError,"finite initial velocity vector"):
                self.build(initial_velocities_mm_per_us=velocities)
    def test_public_voltage_math_source_is_required_and_validated(self):
        self.use_current_program()
        for source in ('', 'simion.workbench_program()\nreturn {}'):
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.build(voltage_waveforms_source=source)
        kwargs = dict(frontend_geometry=self.geometry, flight=self.flight, birth_times_us=[0.],
            initial_velocities_mm_per_us=[[1., 0., 0.]], standalone_dynamic_field_bank=self.dynamic,
            standalone_dynamic_field_paths=response_paths(self.dynamic, self.root),
            downstream_static_fields=self.static,
            **{key: value for key, value in self.sources.items() if key!='voltage_waveforms_source'})
        with self.assertRaisesRegex(TypeError, 'voltage_waveforms_source'):
            build_successor_program({self.rf_instance: self.upstream}, self.design, self.oatof, **kwargs, native_path_source=resource_path('native_run_path.lua').read_text(encoding='utf-8-sig'))
    @unittest.skipUnless(LUA.is_file(), 'plain Lua interpreter unavailable')
    def test_pulse_hook_delegates_edge_caps_to_injected_public_math(self):
        """Pure hooks and math only; no solver callbacks or native PA fields."""
        script = self.root/'pulse_edge.lua'
        script.write_text("""
local public=assert(dofile(arg[1]))
local pulse=assert(dofile(arg[2]))
local calls=0
local shared={cap_before_edge=function(time,dt,edge)
 calls=calls+1;return public.cap_before_edge(time,dt,edge)
end,rectangular_gate=public.rectangular_gate}
local mode,time=1,-2
local cfg={canonical_clock=function() return time end,voltage_waveforms=shared,
 pulse_mode=function() return mode end,pulse_time_us=-1,pulse_width_us=2}
local hook=pulse.new(cfg)
for _,row in ipairs({{-2,1,false,-1},{-1,2,true,1},{0,1,true,1},
                    {1,3,false},{2,3,false}}) do
 time=row[1]
 local state=hook.state_at(time)
 assert(state.active==row[3] and state.next_edge_us==row[4])
 assert(hook.cap_timestep_at(time,3)==row[2])
 assert(hook.instrument_time_us()==time)
end
assert(calls==3,'timed hook did not delegate only its actual future edges')
time=-1-1e-12
assert(hook.cap_timestep_at(time,3)==-1-time,'edge cap gained a numerical cutoff')
assert(calls==4)
for _,selected in ipairs({0,2}) do
 mode=selected
 assert(hook.is_active_at(-100)==(mode==0))
 assert(hook.cap_timestep_at(-100,3)==3 and calls==4,'held mode requested a fictitious edge')
end
local off=pulse.new{canonical_clock=function() return -100 end,voltage_waveforms=shared,
 pulse_mode=function() return mode end}
assert(not off.is_active_at(-100) and off.cap_timestep_at(-100,3)==3)
mode=1;assert(not pcall(off.state_at,-100),'timing-free pulse left held OFF')
cfg.voltage_waveforms=nil
assert(not pcall(pulse.new,cfg),'missing mandatory public module accepted')
cfg.voltage_waveforms={}
assert(not pcall(pulse.new,cfg),'module without cap_before_edge accepted')
cfg.voltage_waveforms=shared;cfg.other=true
assert(not pcall(pulse.new,cfg),'unknown hook input accepted')
assert(not pcall(hook.cap_timestep_at,0,-1),'negative native step accepted')
print('INJECTED_PUBLIC_EDGE_CAP=PASS')
""", encoding='utf-8', newline='\n')
        result = subprocess.run([str(LUA),str(script),str(ROOT/'src/msplatform/adapters/simion/resources/voltage_waveforms.lua'),
            str(ROOT/'src/msplatform/adapters/simion/resources/pulse_timing_hook.lua')], cwd=self.root,
            capture_output=True, text=True, timeout=20, check=False)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('INJECTED_PUBLIC_EDGE_CAP=PASS',result.stdout)
    def test_independent_response_paths_preserve_scientific_bank_and_validation(self):
        self.use_current_program()
        before = copy.deepcopy(self.dynamic)
        paths = response_paths(self.dynamic, self.root)
        paths['accelerator_main']['rf_differential_pa_paths'] = [(self.root/'rf_generation'/'rf.pa').as_posix()]
        paths['accelerator_main']['pulse_delta_pa_path'] = (self.root/'pulse_generation'/'delta.pa').as_posix()
        program = self.build(standalone_dynamic_field_paths=paths)
        self.assertEqual(self.dynamic, before)
        for path in (*paths['accelerator_main']['rf_differential_pa_paths'], paths['accelerator_main']['pulse_delta_pa_path']):
            self.assertIn(json.dumps(path), program)
        self.assertNotIn('response_directory', program)
        self.assertIn("standalone dynamic field carrier path differs", program)
        self.assertIn("label..' symmetry differs from carrier'", program)
        invalid = [{}, {'other': paths['accelerator_main']}, {'accelerator_main': 'relative'},
                   {'accelerator_main': None}]
        for change in ({'rf_differential_pa_paths': []}, {'rf_differential_pa_paths': ['relative/rf.pa']},
                       {'rf_differential_pa_paths': [(self.root/'wrong.pa').as_posix()]},
                       {'pulse_delta_pa_path': 'relative/delta.pa'}, {'extra': 'unused'}):
            invalid.append({'accelerator_main': {**paths['accelerator_main'], **change}})
        for mapping in invalid:
            with self.subTest(mapping=mapping), self.assertRaises(ValueError):
                self.build(standalone_dynamic_field_paths=mapping)
    def test_author_instance_rename_and_order_preserve_physics_and_change_identity(self):
        self.use_current_program()
        before = {}
        original = self.build(build_metadata=before)
        names = dict(multipole='guide_a', oa='accelerator_b', tof='reflector_c')

        def rename(composition, parts, drive):
            for row in composition['instances']:
                row['instance_id'] = names[row['instance_id']]
            composition['instances'].reverse()
            for row in composition['connections']:
                for endpoint in ('upstream', 'downstream'):
                    row[endpoint]['instance_id'] = names[row[endpoint]['instance_id']]
            for row in composition['containments']:
                for key in ('container_instance_id', 'contained_instance_id'):
                    row[key] = names[row[key]]
            for original_id, renamed_id in names.items():
                parts[renamed_id] = parts.pop(original_id)
                drive['groups'][renamed_id] = drive['groups'].pop(original_id)

        design = self.design
        self.use_current_program(change_author=rename)
        after = {}
        renamed = self.build(build_metadata=after)
        remapped = copy.deepcopy(self.design)
        for domain in remapped['domains']:
            for sample in domain['physical_samples']:
                if sample['label'].startswith('guide_a:'):
                    sample['label'] = 'multipole:' + sample['label'].split(':', 1)[1]
        self.assertEqual(remapped, design)
        self.assertEqual(after['rf_instance_order'], ['guide_a'])
        self.assertNotEqual(after['prepared_model_identity_sha256'], before['prepared_model_identity_sha256'])
        self.assertEqual(after['provider_placements'], before['provider_placements'])
        self.assertEqual(renamed.replace('"guide_a"', '"multipole"'), original)

    def test_unselected_parent_connection_before_native_edge_does_not_change_physics(self):
        self.use_current_program()
        before = {}
        original = self.build(build_metadata=before)
        design = self.design

        def add_unselected_guide(composition, parts, drive):
            del drive  # The explicitly unselected parts never receive an electrical drive.
            selected = [row['instance_id'] for row in composition['instances']]
            guide = next(row for row in composition['instances'] if row['instance_id'] == 'multipole')
            ports = parts['multipole'].assembly_interface['ports']
            guide_span = ports['mechanical_exit']['center_mm'][2] - ports['mechanical_entrance']['center_mm'][2]
            extra = copy.deepcopy(guide)
            extra['instance_id'] = 'spare_guide'
            extra['transform']['translation_mm'][0] -= guide_span + 1.
            composition['instances'].insert(0, extra)
            parts['spare_guide'] = parts['multipole']
            composition['connections'].insert(0, dict(connection_id='a_unselected_parent_connection',
                upstream=dict(instance_id='spare_guide', port_id='mechanical_exit'),
                downstream=dict(instance_id='multipole', port_id='mechanical_entrance'),
                gap_mm=1., coupling_mode='monolithic_joint_solve'))
            return dict(instance_ids=selected, research_scope='original native frontend',
                        boundary_assumptions='physically connected spare guide is outside local model')

        self.use_current_program(change_author=add_unselected_guide)
        self.assertEqual(self.geometry['composition_plan']['connection_checks'][0]['connection_id'],
                         'a_unselected_parent_connection')
        after = {}
        self.assertEqual(self.build(build_metadata=after), original)
        self.assertEqual(self.design, design)
        self.assertNotEqual(after['prepared_model_identity_sha256'], before['prepared_model_identity_sha256'])
        self.assertEqual(after['provider_placements'], before['provider_placements'])
    def test_actual_design_no_legacy_namespace_or_position_overwrite(self):
        self.use_current_program()
        before = copy.deepcopy((self.upstream,self.design,self.geometry,self.oatof))
        metadata = {}
        program = self.build(build_metadata=metadata)
        self.assertEqual((self.upstream,self.design,self.geometry,self.oatof),before)
        self.assertEqual(metadata["physical_frontend_topology_id"],"three_zone_frontend_contract_derived_v1")
        self.assertEqual(metadata["instance_roles"],dict(flight_tube=1,reflectron=2,accelerator=3,detector=4))
        self.assertIn("sim_segment_global=1",program)
        self.assertNotIn("single_flight_apply_placement",program)
        self.assertNotIn("ai.x,ai.y,ai.z=",program)
        self.assertNotIn("entrance_reference_sleeve",program)
        self.assertIn("single_flight_source_particle_id={[1]=11,[2]=77}",program)
        self.assertIn("single_flight_time_origin_us={[1]=0.25,[2]=2.5}",program)
        carrier = self.design['working_points'][0]['electrode_voltages_v']
        binding = self.geometry['electrode_bindings']
        native_binding = binding[self.rf_instance]
        self.assertEqual(native_binding, {f"segment_{segment:04d}_rf_group_{group}": 24 + 2 * segment + group - 1
                                          for segment in range(1, 5) for group in (1, 2)})
        shield = binding[self.geometry['oa_instance_id']]['grounded_shield']
        self.assertEqual(carrier[str(shield)],0.)
        self.assertNotIn('single_flight_rf.apply_static', program)
        drive = [row for row in self.prepared_model.document['native_drive_rows'] if row['instance_id'] == self.rf_instance]
        self.assertEqual(len(drive), 8)
        self.assertEqual([row['polarity'] for row in drive], [1, -1] * 4)
        self.assertEqual([row['native_targets'] for row in drive],
                         [[dict(domain='parent', electrode_id=native_binding[row['electrode_group_id']])] for row in drive])
        self.assertEqual(program.count("function segment.initialize_run()"),1)
        self.assertNotIn("single_flight_pa_plus_", program)
        self.assertIn("adjustable trajectory_quality=17", program)
        self.assertIn("adjustable handoff_pulse_time_us=10", program)
        self.assertIn("adjustable handoff_pulse_width_us=3", program)
        self.assertNotIn("adjustable diagnostic_post_pulse_window_us=", program)
        self.assertNotIn("local observation_remaining=", program)
        self.assertIn("diagnostics={post_pulse_observation_window_us=false", program)
        for transport in ("OATOF_SINGLE_FLIGHT_PARTICLE_ID_OFFSET", "OATOF_ACCELERATOR_PA_OVERRIDE",
                          "OATOF_PRE_PULSE_RAW_TRACE_PATH", "OATOF_SIMION_PROGRAM_LOAD_REPORT"):
            self.assertNotIn(transport,program)
    def multiple_provider_inputs(self, count):
        """Read recorded multi-RF inputs for actual callback/render assertions."""
        providers, design, oatof, geometry, model = self.bound_observation_inputs(rf_count=count)
        names = list(providers)
        dynamic = copy.deepcopy(self.dynamic)
        dynamic['dynamic_roles'][0]['rf_differential_pa_basenames'] = [
            'rf_z.pa', 'rf_a.pa', 'rf_m.pa'][:count]
        dynamic['dynamic_roles'][0]['rf_reference_voltage_v'] = design['rf_reference_voltage_v']
        kwargs = dict(frontend_geometry=geometry, prepared_model=model, rebuild_split_model=rebuild_split_tracing_model, split_facts=model_split_facts(model),
            field_facts=admit_split_field_facts(model, rf_reference_voltage_v=design["rf_reference_voltage_v"]), birth_times_us=[-8.125, 2.5],
            particle_ids=[11, 77], initial_velocities_mm_per_us=[[1., 0., 0.]]*2,
            flight={**self.flight, 'maximum_step_us': .1},
            standalone_dynamic_field_bank=dynamic, downstream_static_fields=self.static, **self.sources)
        paths = response_paths(dynamic, self.root)['accelerator_main']
        paths['rf_differential_pa_paths'] = [(self.root/f'rf_generation_{index}'/name).as_posix()
            for index, name in enumerate(dynamic['dynamic_roles'][0]['rf_differential_pa_basenames'])]
        paths['pulse_delta_pa_path'] = (self.root/'pulse_generation'/'delta.pa').as_posix()
        kwargs['standalone_dynamic_field_paths'] = {'accelerator_main': paths}
        return providers, design, oatof, kwargs, names
    @unittest.skipUnless(LUA.is_file(), 'plain Lua interpreter unavailable')
    def test_two_and_three_independent_rf_programs_weight_real_ordered_responses(self):
        """Fake PA vectors test actual generated callbacks, not fields or Fly."""
        for count in (2, 3):
            with self.subTest(multipoles=count):
                providers, design, oatof, kwargs, names = self.multiple_provider_inputs(count)
                metadata = {}
                program = build_successor_program(providers, design, oatof, **kwargs, build_metadata=metadata, native_path_source=resource_path('native_run_path.lua').read_text(encoding='utf-8-sig'))
                self.assertEqual(metadata['rf_instance_order'], names)
                self.assertEqual(program, build_successor_program(dict(reversed(list(providers.items()))),
                    design, oatof, **kwargs, native_path_source=resource_path('native_run_path.lua').read_text(encoding='utf-8-sig')))
                geometry = kwargs['frontend_geometry']
                for index, name in enumerate(names, 1):
                    ids = geometry['electrode_bindings'][name].values()
                    values = {design['working_points'][0]['electrode_voltages_v'][str(eid)] for eid in ids}
                    self.assertTrue({float(index), -float(index)} <= values)
                carrier_names = dict(flight_tube='flight_tube.pa0', reflectron='reflectron.pa',
                                     accelerator='front.pa', detector='detector.pa0')
                rows = instance_rows(geometry, metadata,
                    {role: dict(path='/inert/'+name) for role, name in carrier_names.items()})
                instances = []
                for row in rows:
                    place = row['placement']
                    instances.append(dict(filename=Path(row['path']).name,
                        **{axis: place[axis+'_mm'] for axis in 'xyz'}, az=place['az_deg'],
                        el=place['el_deg'], rt=place['rt_deg'], scale=place['scale'],
                        pa=dict(row['grid'], path=row['path'], symmetry='test', potential_type='electrostatic')))
                inspect = """
segment.inspect_drives=function() return single_flight_rf_drives end
segment.inspect_field=function(time)
  single_flight_apply_standalone_dynamic_field(simion.wb.instances[3],time)
end
segment.inspect_clock=function() return single_flight_instrument_time_us() end
"""
                program_path = self.root/f'multiple_{count}.lua'
                program_path.write_text(re.sub(r'\badjustable\s+', '', program+inspect),
                                        encoding='utf-8', newline='\n')
                script = self.root/f'check_multiple_{count}.lua'
                expected = [providers[name]['drive'] for name in names]
                basenames = kwargs['standalone_dynamic_field_bank']['dynamic_roles'][0]['rf_differential_pa_basenames']
                script.write_text("""segment={}
simion={workbench_program=function() end,early_access=function() end,pas={},wb={}}
simion.wb.instances="""+_lua_value(instances)+"""
local expected="""+_lua_value(expected)+"""
local basenames="""+_lua_value(basenames)+"""
local expected_paths="""+_lua_value([*kwargs['standalone_dynamic_field_paths']['accelerator_main']['rf_differential_pa_paths'],
                    kwargs['standalone_dynamic_field_paths']['accelerator_main']['pulse_delta_pa_path']])+"""
local vectors={{1,2,3},{5,-7,11},{-2,13,-17}}
local reference=10000
for _,instance in ipairs(simion.wb.instances) do
 function instance:wb_to_pa_coords(x,y,z) return x,y,z end
 function instance:inside_wc() return false end
 function instance.pa:fast_adjust() error('DC/carrier must not be adjusted twice') end
end
local opens={}
function simion.pas:open(path)
 local name=assert(path:match('([^/]+)$'))
 opens[#opens+1]=path
 local ordinal
 for index,value in ipairs(basenames) do if value==name then ordinal=index end end
 assert(ordinal or name=='delta.pa','unexpected response path '..path)
 local pa={};for key,value in pairs(simion.wb.instances[3].pa) do pa[key]=value end
 function pa:field_vc()
  if not ordinal then return 4,5,6 end
  local v=vectors[ordinal];return reference*v[1],reference*v[2],reference*v[3]
 end
 return pa
end
dofile(arg[1]);segment.load();segment.initialize_run()
assert(segment.fast_adjust==nil,'full ordinary fields must not expose a voltage setter')
assert(#opens==#expected+1)
for index,path in ipairs(expected_paths) do
 assert(opens[index]==path,'response generation path or RF ordering changed')
end
local drives=segment.inspect_drives();assert(#drives==#expected)
ion_number=1;ion_instance=3;ion_time_of_flight=0;ion_splat=0
ion_px_mm=0;ion_py_mm=0;ion_pz_mm=-340
ion_vx_mm=1;ion_vy_mm=0;ion_vz_mm=0;ion_mass=100;ion_charge=1;ion_ke=2
segment.initialize()
local minimum_cap=math.huge
for index,drive in ipairs(drives) do
 assert(drive.apply_static==nil and drive.apply_at==nil and drive.apply_differential_at==nil)
 local cap=1e6/expected[index].frequency_Hz/80
 assert(drive.timestep_cap_us==cap)
 minimum_cap=math.min(minimum_cap,cap)
end
for _,time in ipairs({-5.125,-.5,0,10,12.5,13,17.25}) do
 ion_time_of_flight=time+8.125
 assert(segment.inspect_clock()==time,'birth epoch was reapplied or lost')
 local target={10,20,30}
 for index,drive in ipairs(drives) do
  local p=expected[index]
  local phase=2*math.pi*p.frequency_Hz*time*1e-6+p.phase_rad
  local voltage=p.rf_amplitude_V_zero_to_peak_per_group*math.cos(phase)
  assert(math.abs(drive.differential_at(time)-voltage)<1e-8,'instance frequency/phase changed')
  for axis=1,3 do target[axis]=target[axis]-voltage*vectors[index][axis] end
 end
 if time>=10 and time<13 then for axis=1,3 do target[axis]=target[axis]-(axis+3) end end
 ion_dvoltsx_gu=10;ion_dvoltsy_gu=20;ion_dvoltsz_gu=30
 segment.inspect_field(segment.inspect_clock())
 for axis,value in ipairs({ion_dvoltsx_gu,ion_dvoltsy_gu,ion_dvoltsz_gu}) do
  assert(math.abs(value-target[axis])<1e-8,'RF response weight/pulse/DC double addition differs axis '..axis)
 end
end
for _,probe in ipairs({{17.25,minimum_cap},{12.9998,13-12.9998}}) do
 ion_time_of_flight=probe[1]+8.125;ion_time_step=1;segment.tstep_adjust()
 assert(math.abs(ion_time_step-probe[2])<1e-10,'multi-drive/edge timestep cap changed: '..ion_time_step)
end
print('MULTIPLE_INDEPENDENT_RF_PROGRAM=PASS COUNT='..#drives)
""", encoding='utf-8', newline='\n')
                result = subprocess.run([str(LUA), str(script), str(program_path)], cwd=self.root,
                                        capture_output=True, text=True, timeout=30, check=False)
                self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
                self.assertIn(f'MULTIPLE_INDEPENDENT_RF_PROGRAM=PASS COUNT={count}', result.stdout)
    def test_multiple_rf_program_rejects_missing_extra_and_unreferenced_responses(self):
        providers, design, oatof, kwargs, _ = self.multiple_provider_inputs(3)
        self.assertIn("function segment.initialize_run()", build_successor_program(
            providers, design, oatof, **kwargs,
            native_path_source=resource_path('native_run_path.lua').read_text(encoding='utf-8-sig')))
        for mutation in ('missing', 'extra', 'duplicate', 'missing_pulse', 'missing_reference'):
            with self.subTest(mutation=mutation):
                actual = copy.deepcopy(kwargs)
                row = actual['standalone_dynamic_field_bank']['dynamic_roles'][0]
                if mutation=='missing': row['rf_differential_pa_basenames'].pop()
                elif mutation=='extra': row['rf_differential_pa_basenames'].append('extra.pa')
                elif mutation=='duplicate': row['rf_differential_pa_basenames'][1]=row['rf_differential_pa_basenames'][0]
                elif mutation=='missing_pulse': row.pop('pulse_delta_pa_basename')
                else: row.pop('rf_reference_voltage_v')
                with self.assertRaises(ValueError):
                    build_successor_program(providers, design, oatof, **actual, native_path_source=resource_path('native_run_path.lua').read_text(encoding='utf-8-sig'))
    def test_discovery_is_explicit_author_only_and_candidates_are_finite_increasing(self):
        self.use_current_program()
        author = {**self.flight, "pulse":dict(mode="discover", width_us=.25, candidate_times_us=[-3.,-2.,2.5,3.])}
        self.assertEqual(validate_native_flight(author,allow_discovery=True),author)
        with self.assertRaises(ValueError): self.build(flight=author)
        with self.assertRaisesRegex(ValueError,"derived observation"):
            validate_native_flight({**self.flight,'observation_times_us':[1.]},allow_discovery=True)
        for times in ([],[-2.,-2.],[-1.,-2.],[True],[float('nan')],[float('inf')],[1e300]):
            with self.subTest(times=times), self.assertRaises(ValueError):
                validate_native_flight({**author,"pulse":{**author['pulse'],'candidate_times_us':times}},allow_discovery=True)
        for times in ([],[False],[2.,1.],[float('nan')]):
            with self.subTest(times=times), self.assertRaises(ValueError):
                self.build(flight={**self.flight,'observation_times_us':times})
    @unittest.skipUnless(LUA.is_file(), "plain Lua interpreter unavailable")
    def test_documented_program_quality_range_load_readback(self):
        self.use_current_program()
        for quality in (0,-500,-1,1,500):
            with self.subTest(quality=quality):
                program=self.build(flight={**self.flight,"trajectory_quality":quality})
                self.assertIn("adjustable trajectory_quality="+str(quality),program)
                stub="simion={workbench_program=function() segment={} end,early_access=function() end};\n"
                code=stub+re.sub(r"\badjustable\s+","",program)+"\nsegment.load();assert(sim_trajectory_quality=="+str(quality)+");print('QUALITY_READBACK='..sim_trajectory_quality)"
                path=self.root/("quality_"+str(quality)+".lua");path.write_text(code,encoding="utf-8",newline="\n")
                completed=subprocess.run([str(LUA),str(path)],cwd=self.root,capture_output=True,text=True,timeout=30)
                self.assertEqual(completed.returncode,0,completed.stderr)
                self.assertIn("QUALITY_READBACK="+str(quality),completed.stdout)
        for quality in (True,False,-501,501,0.0,"0",None):
            with self.subTest(invalid=quality),self.assertRaises(ValueError):
                self.build(flight={**self.flight,"trajectory_quality":quality})
    def test_native_flight_requires_each_explicit_value_without_rf_dual_authority(self):
        self.use_current_program()
        with self.assertRaises(ValueError): self.build(flight=None)
        for key in self.flight:
            for value in (None, True, float("nan"), float("inf"), "1"):
                with self.subTest(key=key, value=value):
                    flight = dict(self.flight)
                    if value is None: flight.pop(key)
                    else: flight[key] = value
                    with self.assertRaises(ValueError): self.build(flight=flight)
        for key in set(self.flight)-{"pulse","trajectory_quality"}:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.build(flight={**self.flight, key:0})
        with self.assertRaises(ValueError): self.build(flight={**self.flight, "trajectory_quality":501})
        # Negative absolute clocks and births after the pulse are valid; age
        # remains solver elapsed time, with no additional epoch adjustment.
        self.use_current_program(pulse=dict(mode="timed", time_us=-3., width_us=3.))
        program = self.build(birth_times_us=[-5., 20.])
        self.assertIn("single_flight_time_origin_us={[1]=-5,[2]=20}", program)
        self.assertIn("adjustable handoff_pulse_time_us=-3", program)
    def test_native_pulse_object_rejects_stale_or_invalid_timing(self):
        self.use_current_program()
        for pulse in ({"mode":"held_off", "time_us":0}, {"mode":"timed"},
                      {"mode":"other"}, {"mode":"timed","time_us":True,"width_us":1},
                      {"mode":"timed","time_us":0,"width_us":0},
                      {"mode":"timed","time_us":float("nan"),"width_us":1},
                      {"mode":"timed","time_us":1e300,"width_us":1},
                      {"mode":"timed","time_us":1e308,"width_us":1e308}):
            with self.subTest(pulse=pulse), self.assertRaises(ValueError):
                self.build(flight={**self.flight,"pulse":pulse})
        with self.assertRaisesRegex(ValueError, "pulse differs from bound model"):
            self.build(flight={**self.flight,"pulse":{"mode":"held_off"}})
        self.use_current_program(pulse={"mode":"held_off"})
        held = self.build()
        self.assertNotIn("handoff_pulse_time_us", held)
        self.assertNotIn("handoff_pulse_width_us", held)
        self.assertNotIn("instrument_time_us=%.12g tof_since_pulse_us=", held)
        self.assertNotIn("TRACE: handoff_pulse_on ", held)
        self.assertNotIn("TRACE: pre_pulse_state ", held)
        self.assertIn("pulse_elapsed_us=false", held)
    def test_native_reference_and_working_voltage_contract_is_explicit(self):
        self.use_current_program()
        original_design = copy.deepcopy(self.design)
        original_bank = copy.deepcopy(self.dynamic)
        for mutation in ("old_schema", "missing_reference", "zero_reference", "wrong_reference",
                         "infinite_reference", "missing_pulse", "missing_group", "wrong_rf", "wrong_carrier", "wrong_delta"):
            with self.subTest(mutation=mutation):
                self.design = copy.deepcopy(original_design)
                self.dynamic = copy.deepcopy(original_bank)
                row = self.dynamic["dynamic_roles"][0]
                if mutation == "old_schema": self.design["schema_version"] = 1
                elif mutation == "missing_reference": row.pop("rf_reference_voltage_v")
                elif mutation == "zero_reference": row["rf_reference_voltage_v"] = 0.
                elif mutation == "wrong_reference": row["rf_reference_voltage_v"] *= 2
                elif mutation == "infinite_reference": row["rf_reference_voltage_v"] = float("inf")
                elif mutation == "missing_pulse": row.pop("pulse_delta_pa_basename")
                else:
                    index = {"missing_group": 1, "wrong_rf": 1, "wrong_carrier": 0, "wrong_delta": 2}[mutation]
                    voltages = self.design["working_points"][index]["electrode_voltages_v"]
                    native = str(next(iter(self.geometry['electrode_bindings'][self.rf_instance].values())))
                    if mutation == "missing_group": voltages.pop(native)
                    else: voltages[native] += 1.
                with self.assertRaises(ValueError):
                    self.build()
        self.design, self.dynamic = original_design, original_bank
    def test_native_scope_and_real_inputs_reject_incompatible_contracts(self):
        self.use_current_program()
        with self.assertRaisesRegex(ValueError, "explicit frontend and downstream"):
            self.build(standalone_dynamic_field_bank=None)
        for label in ("rod", "unknown_native_electrode", "placement", "voltage"):
            with self.subTest(label=label):
                upstream,design,geometry=copy.deepcopy(self.upstream),copy.deepcopy(self.design),copy.deepcopy(self.geometry)
                if label=="rod": self.upstream["segmentation"]["segmented_rod_array"]["electrodes"].pop()
                elif label=="unknown_native_electrode":
                    bindings = self.geometry['electrode_bindings'][self.rf_instance]
                    bindings[next(iter(bindings))] = 999
                elif label=="placement": self.geometry["downstream_pa_instances"][0]["x_mm"]+=1
                else:
                    native = next(iter(self.design["accelerator_voltage_states"]["operating_voltages_v"]))
                    self.design["accelerator_voltage_states"]["operating_voltages_v"][native]+=1
                with self.assertRaises(ValueError): self.build()
                self.upstream,self.design,self.geometry=upstream,design,geometry
    def test_native_static_assets_require_receipt_and_complete_surface_families(self):
        self.use_current_program()
        for mutation in ("receipt", "surface", "basis", "origin", "reflectron", "slot", "ordinary_role"):
            with self.subTest(mutation=mutation):
                contract=copy.deepcopy(self.static)
                if mutation=="receipt": contract.pop("receipt")
                elif mutation=="surface": contract["static_roles"][0]["family_members"].pop()
                elif mutation=="basis": contract["static_roles"][0]["family_members"][2]="foreign.pa1"
                elif mutation=="origin": contract["static_roles"][0]["representation"]="published_cache_family_copy"
                elif mutation=="reflectron": contract["static_roles"][1]["carrier_pa_basename"]="reflectron.pa0"
                elif mutation=="slot": contract["static_roles"][2]["instance_index"]=2
                else: contract["role"]="unrelated_static_assets"
                with self.assertRaises(ValueError): self.build(downstream_static_fields=contract)
        metadata={}
        self.build(build_metadata=metadata)
        self.assertEqual(metadata["downstream_static_asset_receipt"],self.static["receipt"])
        self.assertEqual(metadata["downstream_static_runtime_representation"],DOWNSTREAM_STATIC_ASSET_REPRESENTATION)
    @unittest.skipUnless(LUA.is_file(),"plain Lua interpreter unavailable")
    def test_plain_lua_callbacks_preserve_provider_pose_ids_birth_and_rf(self):
        self.check_plain_lua_callbacks()
    @unittest.skipUnless(LUA.is_file(),"plain Lua interpreter unavailable")
    def test_fine_domain_callbacks_select_one_field_and_preserve_clock(self):
        self.use_current_program(fine=True)
        bounds = self.geometry['numerical_domains']['entrance_refinement']['active_bounds_mm']
        metadata = {}
        program = self.build(build_metadata=metadata) + """
segment.inspect=function()
 return single_flight_instrument_time_us(),single_flight_canonical_particle_id(),
  single_flight_rf_drives[1].differential_at(single_flight_instrument_time_us())
end
"""
        script = "local limits=" + _lua_value(bounds) + """
local x=(limits.x_min+limits.x_max)/2
local y=(limits.y_min+limits.y_max)/2
local z=(limits.z_min+limits.z_max)/2
ion_number=2;ion_instance=5;ion_time_of_flight=0;ion_splat=0;ion_mass=100;ion_ke=2
ion_px_mm=x;ion_py_mm=y;ion_pz_mm=z
segment.initialize()
segment.instance_adjust()
assert(ion_instance==5,'inside the active refined domain')
ion_time_of_flight=.125
local t,id,rf=segment.inspect()
assert(t==2.625 and id==77,'wrong clock or canonical identity')
ion_dvoltsx_gu=10;ion_dvoltsy_gu=20;ion_dvoltsz_gu=30
segment.efield_adjust()
assert(math.abs(ion_dvoltsx_gu-(10-rf))<1e-8,'fine selected a different RF drive')
assert(query_counts[3]==nil and query_counts[5]==1,'parent and fine fields were both queried')
ion_px_mm=limits.x_min;ion_instance=5;segment.instance_adjust()
assert(ion_instance==0,'guard boundary did not yield to parent')
ion_px_mm=x;ion_instance=5
simion.wb.instances[4].inside_override=true
segment.instance_adjust()
assert(ion_instance==0,'fine PA hid the physical detector')
simion.wb.instances[5].x=simion.wb.instances[5].x+1
local ok,err=pcall(segment.initialize_run)
assert(not ok and tostring(err):find('native refinement placement differs'),'wrong fine placement accepted')
print('CURRENT_FINE_EXCLUSIVE_FIELD=PASS')
"""
        witness = self.run_compiled_lua(program, metadata, script)
        self.assertIn('CURRENT_FINE_EXCLUSIVE_FIELD=PASS', witness.stdout)
    def test_terminal_reconciled_plane_observations(self):
        for case in ('before', 'straddle', 'deferred', 'age', 'contact', 'coincident', 'collision', 'unknown', 'cached_same', 'cached_different', 'duplicate', 'equal_conflict', 'rollback', 'unrecoverable', 'age_contact_conflict', 'terminal_nil', 'terminal_raises'):
            with self.subTest(case=case):
                self.assert_reconciliation(case, self.run_current_detector_reconciliation(case), split_detector=True)
    def test_generated_full_program_installs_terminal_recorder(self):
        result = self.run_current_detector_reconciliation("before", record_terminal=True).stdout
        from msplatform.adapters.simion.terminal_recording import parse_terminal_wire
        evidence = parse_terminal_wire(result.splitlines(), native_run="split-detector-software-test", ion=2, particle_id=77)
        self.assertEqual(evidence["status"], "recorded_v1")
        self.assertTrue(evidence["callback_pair_complete"])
        terminal = next(row for row in evidence["records"] if row["event"] == "terminate")
        self.assertEqual((terminal["ion"], terminal["particle_id"], terminal["ion_run"]), (2, 77, 1))
        self.assertEqual(terminal["instrument_time_us"], terminal["source_origin_us"] + terminal["raw_tof_us"])
        self.assertTrue(all(terminal[k] is not None for k in ("x_mm", "y_mm", "z_mm", "vx_mm_per_us", "vy_mm_per_us", "vz_mm_per_us")))
        self.assertIn("UNKNOWN_TERMINATION_V1:", result)
        self.assertNotIn("PLANE_OBSERVATION_V1:", result)
        self.assertNotIn("TRACE: single_flight_handoff ", result)

    def run_current_detector_reconciliation(self, scenario, *, record_terminal=False):
        self.use_current_program()
        terminal_age = {"age": 5.5, "contact": 5.5, "coincident": 5.5,
                        "collision": 7.5, "age_contact_conflict": 5.5}
        self.flight["maximum_flight_us"] = terminal_age.get(scenario, 200.)
        face = self.geometry["detector_active_face"]
        declaration = dict(schema_version=2, observation_id="replay_detector", source_instance_id=face["instance_id"],
                           surface_id=face["surface_id"], max_records=10)
        metadata = {}
        program = self.build(plane_observations=[declaration], build_metadata=metadata)
        if record_terminal:
            from msplatform.adapters.simion.terminal_recording import append_terminal_recorder
            recorder = native_resource_path("native_terminal_recording.lua").read_text(encoding="utf-8")
            program = append_terminal_recorder(program, recorder_source=recorder, native_run="split-detector-software-test")
        return self.run_compiled_lua(program, metadata,
            self.reconciliation_driver(face["native"]["center_mm"], face["native"]["normal"]),
            "reconciled_" + scenario)

    def run_compiled_lua(self, program, metadata, driver_script, *driver_args):
        """Controlled callbacks using setup values from actual compiled geometry."""
        target = self.root / "current-program.lua"
        target.write_text(re.sub(r"\badjustable\s+", "", program), encoding="utf-8")
        names = dict(flight_tube="flight_tube.pa0", reflectron="reflectron.pa", accelerator="front.pa", detector="detector.pa0")
        if "entrance_refinement" in self.geometry["numerical_domains"]:
            names["entrance_refinement"] = "frontend_entrance_refinement.carrier_off.pa"
        rows = instance_rows(self.geometry, metadata, {role: dict(path=str(self.root / name)) for role, name in names.items()})
        instances = []
        for row in rows:
            place = row["placement"]
            instances.append(dict(filename=names[row["role"]], x=place["x_mm"], y=place["y_mm"], z=place["z_mm"],
                az=place["az_deg"], el=place["el_deg"], rt=place["rt_deg"], scale=place["scale"],
                pa=dict(row["grid"], path=row["path"], symmetry="test", potential_type="electrostatic")))
        setup = """
segment={}
simion={workbench_program=function() end,early_access=function() end,pas={},wb={}}
simion.wb.instances=""" + _lua_value(instances) + """
for _,instance in ipairs(simion.wb.instances) do
 function instance:wb_to_pa_coords(x,y,z) return x,y,z end
 function instance:inside_wc() return self.inside_override==true end
 function instance.pa:fast_adjust() error("static asset was Fast Adjusted") end
end
local query_counts={}
function simion.pas:open(path)
 local slot=path:find('frontend_entrance_refinement',1,true) and 5 or 3
 local p={};for k,v in pairs(simion.wb.instances[slot].pa) do p[k]=v end
 p.path=path
 function p:field_vc()
  query_counts[slot]=(query_counts[slot] or 0)+1
  local reference=path:find('rf.pa',1,true) or path:find('rf_reference.pa',1,true)
  local scale=reference and 10000 or 1
  return scale,2*scale,3*scale
 end
 return p
end
ion_run=1;ion_time_of_birth=0
assert(dofile(arg[1])==nil)
segment.load();segment.initialize_run()
"""
        driver = self.root / "current-bindings.lua"
        driver.write_text(setup + driver_script, encoding="utf-8")
        result = subprocess.run([str(LUA), str(driver), str(target), *driver_args],
                                cwd=self.root, capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def assert_reconciliation(self, reconciliation, replay, *, split_detector=False):
        """Keep one chronology/cause oracle for each exercised native callback."""
        if reconciliation in ('cut','cut_contact','cut_unknown'):
            self.assertEqual(replay.returncode,0,replay.stdout+replay.stderr)
            self.assertNotIn('PLANE_OBSERVATION_V1:',replay.stdout)
            if reconciliation=='cut':
                self.assertIn('PLANE_CUT_PROJECTION_V1:',replay.stdout)
                self.assertIn('HANDOFF_ACCEPTED_ENDPOINT_V1:',replay.stdout)
                self.assertIn('HANDOFF_CUT_STOP_V2:',replay.stdout)
                self.assertIn('event_instrument_time_us=4.75 endpoint_instrument_time_us=4.5',replay.stdout)
            else:
                self.assertNotIn('HANDOFF_CUT_STOP_V2:',replay.stdout)
                self.assertNotIn('PLANE_CUT_PROJECTION_V1:',replay.stdout)
                if reconciliation=='cut_contact':
                    self.assertIn('NATIVE_PREACTION_CONTACT_V1:',replay.stdout)
                    self.assertIn('TRACE: non_detector_splat ',replay.stdout)
                else:
                    self.assertIn('UNKNOWN_TERMINATION_V1:',replay.stdout)
            return
        if reconciliation in ('terminal_nil','terminal_raises'):
            self.assertEqual(replay.returncode,0,replay.stdout+replay.stderr)
            self.assertIn('terminal_splat=unavailable',replay.stdout)
            self.assertIn('NATIVE_PREACTION_CONTACT_V1:',replay.stdout)
            self.assertIn('UNKNOWN_TERMINATION_V1:',replay.stdout)
            self.assertNotIn('TRACE: non_detector_splat ',replay.stdout)
            return
        if reconciliation=='age_contact_conflict':
            self.assertEqual(replay.returncode,0,replay.stdout+replay.stderr)
            self.assertIn('TRACING_AGE_STOP_CONFLICT_V1:',replay.stdout)
            self.assertIn('NATIVE_PREACTION_CONTACT_V1:',replay.stdout)
            self.assertIn('UNKNOWN_TERMINATION_V1:',replay.stdout)
            self.assertIn('request_kind=age_limit',replay.stdout)
            self.assertNotIn('PROGRAMMATIC_AGE_STOP_V1:',replay.stdout)
            self.assertNotIn('TRACE: non_detector_splat ',replay.stdout)
            return
        if reconciliation in ('cached_same','cached_different','duplicate','equal_conflict','rollback','unrecoverable'):
            self.assertEqual(replay.returncode,0,replay.stdout+replay.stderr)
            if reconciliation.startswith('cached_'):
                self.assertIn('NATIVE_PREACTION_CONTACT_V1:',replay.stdout)
                if reconciliation=='cached_same':
                    self.assertIn('TRACE: non_detector_splat ',replay.stdout)
                    self.assertNotIn('UNKNOWN_TERMINATION_V1:',replay.stdout)
                else:
                    self.assertIn('UNKNOWN_TERMINATION_V1:',replay.stdout)
                    self.assertNotIn('TRACE: non_detector_splat ',replay.stdout)
            if reconciliation=='duplicate':
                self.assertNotIn('PLANE_OBSERVATION_V1:',replay.stdout)
                self.assertNotIn('TRACING_OBSERVATION_INCOMPLETE_V1:',replay.stdout)
            if reconciliation=='equal_conflict':
                diagnostic=[line.split('TRACING_EQUAL_TIME_DIAGNOSTIC_V1:',1)[1].strip() for line in replay.stdout.splitlines() if 'TRACING_EQUAL_TIME_DIAGNOSTIC_V1:' in line]
                self.assertEqual(len(diagnostic),2)
                rows=[dict(field.split('=',1) for field in line.split()) for line in diagnostic]
                self.assertEqual([row['phase'] for row in rows],['previous_observation_stage','current_other_actions_entry'])
                self.assertEqual(rows[0]['ion'],rows[1]['ion'])
                self.assertEqual(rows[0]['particle_id'],rows[1]['particle_id'])
                self.assertEqual(rows[0]['particle_id'],'77')
                for key in ('time_us','elapsed_us','y','z','vx','vy','vz','instance','splat'):
                    self.assertEqual(rows[0][key],rows[1][key],key)
                self.assertAlmostEqual(float(rows[1]['x'])-float(rows[0]['x']),.1,places=12)
                self.assertEqual(replay.stdout.count('TRACING_OBSERVATION_INCOMPLETE_V1:'),1)
                self.assertEqual(replay.stdout.count('UNKNOWN_TERMINATION_V1:'),1)
                self.assertNotIn('PLANE_OBSERVATION_V1:',replay.stdout)
            if reconciliation in ('equal_conflict','unrecoverable'):
                self.assertIn('TRACING_OBSERVATION_INCOMPLETE_V1:',replay.stdout)
                self.assertIn('UNKNOWN_TERMINATION_V1:',replay.stdout)
            if reconciliation=='rollback':
                self.assertNotIn('PLANE_OBSERVATION_V1:',replay.stdout)
                self.assertIn('reason=frontend_control_history_unavailable',replay.stdout)
            return
        if reconciliation=='unknown':
            self.assertEqual(replay.returncode,0,replay.stdout+replay.stderr)
            self.assertIn('UNKNOWN_TERMINATION_V1:',replay.stdout)
            self.assertNotIn('TRACE: non_detector_splat ',replay.stdout)
            return
        if reconciliation in ('age','contact','coincident','collision'):
            self.assertEqual(replay.returncode,0,replay.stdout+replay.stderr)
            if reconciliation=='age':
                self.assertIn('PROGRAMMATIC_AGE_STOP_V1:',replay.stdout)
                self.assertIn('preaction_splat=0',replay.stdout)
                self.assertIn('callback_instrument_time_us=8',replay.stdout)
                self.assertIn('deadline_instrument_time_us=8',replay.stdout)
                self.assertIn('terminal_instrument_time_us=7.5',replay.stdout)
            else:
                self.assertIn('TRACE: non_detector_splat ',replay.stdout)
                self.assertIn('NATIVE_PREACTION_CONTACT_V1:',replay.stdout)
                self.assertIn('splat=-1',replay.stdout)
                self.assertNotIn('PROGRAMMATIC_AGE_STOP_V1:',replay.stdout)
            self.assertNotIn('TRACE: timeout_splat ',replay.stdout)
            return
        self.assertEqual(replay.returncode,0,replay.stdout+replay.stderr)
        self.assertIn('UNKNOWN_TERMINATION_V1:',replay.stdout)
        rows=[line for line in replay.stdout.splitlines() if line.startswith('PLANE_OBSERVATION_V1:')]
        handoffs=[line for line in replay.stdout.splitlines() if line.startswith('TRACE: single_flight_handoff ')]
        if reconciliation=='before':
            self.assertEqual(rows,[])
            self.assertEqual(handoffs,[])
        else:
            self.assertEqual(len(rows),1)
            self.assertEqual(len(handoffs),0 if split_detector else 1)
            if split_detector:
                self.assertIn('observation_id=replay_detector', rows[0])
                self.assertIn('direction=outward occurrence=1', rows[0])
            values=dict(re.findall(r"(\w+)=([-+0-9.eE]+)",rows[0]))
            self.assertEqual(int(values['particle_id']),77)
            self.assertAlmostEqual(float(values['instrument_time_us']),4.75)
            self.assertAlmostEqual(float(values['step_end_instrument_time_us']),5.0 if reconciliation=='deferred' else 4.9)
        return

    @staticmethod
    def reconciliation_driver(center, normal):
        """Controlled callbacks using exact coordinates from the chosen physical surface."""
        return """
 local c,n=""" + _lua_value(center) + "," + _lua_value(normal) + """
 ion_number=2;ion_instance=3;ion_time_of_flight=2;ion_splat=0;ion_mass=100;ion_ke=2;ion_time_step=.5
 ion_px_mm=c[1]-.25*n[1];ion_py_mm=c[2]-.25*n[2];ion_pz_mm=c[3]-.25*n[3]
 ion_vx_mm=n[1];ion_vy_mm=n[2];ion_vz_mm=n[3];segment.initialize()
 if arg[2]=='reconciled_contact' or arg[2]=='reconciled_coincident' or arg[2]=='reconciled_collision' or arg[2]=='reconciled_cut_contact' or arg[2]=='reconciled_cached_same' or arg[2]=='reconciled_cached_different' or arg[2]=='reconciled_terminal_nil' or arg[2]=='reconciled_terminal_raises' then ion_splat=-1 elseif arg[2]=='reconciled_unknown' or arg[2]=='reconciled_cut_unknown' then ion_splat=2 end
 ion_time_of_flight=((arg[2]=='reconciled_age' or arg[2]=='reconciled_coincident' or arg[2]=='reconciled_age_contact_conflict') and 5.5 or (arg[2]=='reconciled_collision' and 7.500000953674316 or (arg[2]=='reconciled_contact' and 5.6 or 2.5)));ion_px_mm=c[1]+.25*n[1];ion_py_mm=c[2]+.25*n[2];ion_pz_mm=c[3]+.25*n[3];ion_vx_mm=n[1];ion_vy_mm=n[2];ion_vz_mm=n[3];segment.other_actions()
 if arg[2]=='reconciled_age_contact_conflict' then
  assert(ion_splat==1,'age request absent');ion_splat=-1;ion_time_of_flight=5.6;ion_px_mm=c[1]+.5*n[1];ion_py_mm=c[2]+.5*n[2];ion_pz_mm=c[3]+.5*n[3];segment.other_actions()
 end
 if arg[2]=='reconciled_duplicate' then
  segment.other_actions()
 elseif arg[2]=='reconciled_equal_conflict' then
  ion_px_mm=ion_px_mm+.1;segment.other_actions()
 elseif arg[2]=='reconciled_rollback' then
  ion_time_of_flight=2.25;ion_px_mm=c[1]-.1*n[1];ion_py_mm=c[2]-.1*n[2];ion_pz_mm=c[3]-.1*n[3];segment.other_actions()
 elseif arg[2]=='reconciled_unrecoverable' then
  ion_time_of_flight=3;ion_px_mm=c[1]+.5*n[1];ion_py_mm=c[2]+.5*n[2];ion_pz_mm=c[3]+.5*n[3];segment.other_actions()
 end
 if arg[2]=='reconciled_deferred' then
  ion_time_of_flight=3;ion_px_mm=c[1]+.5*n[1];ion_py_mm=c[2]+.5*n[2];ion_pz_mm=c[3]+.5*n[3];segment.other_actions()
 end
 if arg[2]=='reconciled_cut' or arg[2]=='reconciled_cut_contact' or arg[2]=='reconciled_cut_unknown' then
  if arg[2]=='reconciled_cut' then assert(ion_splat==1,'cut stop was delayed')
  elseif arg[2]=='reconciled_cut_contact' then assert(ion_splat==-1,'contact overwritten')
  else assert(ion_splat==2,'unknown pre-action overwritten') end
  ion_time_of_flight=2;ion_px_mm=c[1]-.25*n[1];ion_py_mm=c[2]-.25*n[2];ion_pz_mm=c[3]-.25*n[3]
  ion_vx_mm=0;ion_vy_mm=0;ion_vz_mm=1;segment.terminate();return
 end
 if arg[2]=='reconciled_age_contact_conflict' then
  ion_time_of_flight=5;ion_px_mm=c[1]-.25*n[1];ion_py_mm=c[2]-.25*n[2];ion_pz_mm=c[3]-.25*n[3];ion_splat=1
 elseif arg[2]=='reconciled_cached_same' then
  assert(ion_splat==-1);ion_splat=1
 elseif arg[2]=='reconciled_cached_different' or arg[2]=='reconciled_terminal_nil' or arg[2]=='reconciled_terminal_raises' then
  assert(ion_splat==-1);ion_splat=1;ion_time_of_flight=2;ion_px_mm=c[1]-.25*n[1];ion_py_mm=c[2]-.25*n[2];ion_pz_mm=c[3]-.25*n[3]
 elseif arg[2]=='reconciled_duplicate' or arg[2]=='reconciled_equal_conflict' or arg[2]=='reconciled_unrecoverable' then
  ion_time_of_flight=2;ion_px_mm=c[1]-.25*n[1];ion_py_mm=c[2]-.25*n[2];ion_pz_mm=c[3]-.25*n[3]
 elseif arg[2]=='reconciled_rollback' then
  ion_time_of_flight=2.4;ion_px_mm=c[1]+.15*n[1];ion_py_mm=c[2]+.15*n[2];ion_pz_mm=c[3]+.15*n[3]
 elseif arg[2]=='reconciled_before' then
  ion_time_of_flight=2;ion_px_mm=c[1]-.25*n[1];ion_py_mm=c[2]-.25*n[2];ion_pz_mm=c[3]-.25*n[3]
 elseif arg[2]=='reconciled_deferred' then
  ion_time_of_flight=2.5;ion_px_mm=c[1]+.25*n[1];ion_py_mm=c[2]+.25*n[2];ion_pz_mm=c[3]+.25*n[3]
 elseif arg[2]=='reconciled_straddle' then
  ion_time_of_flight=2.4;ion_px_mm=c[1]+.15*n[1];ion_py_mm=c[2]+.15*n[2];ion_pz_mm=c[3]+.15*n[3]
 elseif arg[2]=='reconciled_age' then
  assert(ion_splat==1,'age stop was delayed');ion_time_of_flight=5;ion_px_mm=c[1]-.25*n[1];ion_py_mm=c[2]-.25*n[2];ion_pz_mm=c[3]-.25*n[3]
 elseif arg[2]=='reconciled_unknown' then
  assert(ion_splat==2,'unknown native state overwritten');ion_time_of_flight=2.4
 else
  assert(ion_splat==-1,'native contact overwritten');ion_time_of_flight=(arg[2]=='reconciled_contact' and 5.4 or (arg[2]=='reconciled_collision' and 7.5 or 5.5));ion_px_mm=c[1]-.25*n[1];ion_py_mm=c[2]-.25*n[2];ion_pz_mm=c[3]-.25*n[3]
 end
 if arg[2]~='reconciled_contact' and arg[2]~='reconciled_coincident' and arg[2]~='reconciled_collision' and arg[2]~='reconciled_unknown' then ion_splat=1 end
 if arg[2]=='reconciled_terminal_nil' or arg[2]=='reconciled_terminal_raises' then
  ion_splat=nil
  if arg[2]=='reconciled_terminal_raises' then setmetatable(_G,{__index=function(_,key) if key=='ion_splat' then error('reserved unavailable') end end}) end
 end
 segment.terminate();return
"""

    def test_equal_time_diagnostic_observes_conflicting_pair(self):
        self.assert_reconciliation("equal_conflict", self.run_current_detector_reconciliation("equal_conflict"))
    def check_plain_lua_callbacks(self):
        self.use_current_program()
        self.assertEqual(self.upstream["drive"]["rf_amplitude_V_zero_to_peak_per_group"], 139.81792)
        metadata = {}
        program = self.build(build_metadata=metadata)
        for provider in self.geometry['downstream_pa_instances']:
            role = {'flight_tube_shield':'flight_tube'}.get(provider['role'], provider['role'])
            for axis in 'xyz':
                self.assertEqual(metadata["provider_placements"][role][axis+'_mm'], provider[axis+'_mm'])
        inspect = "\nsegment.inspect=function() return single_flight_instrument_time_us(),single_flight_canonical_particle_id(),single_flight_rf_drives[1].differential_at(single_flight_instrument_time_us()) end\n"
        inspect += "segment.inspect_lifecycle=function() return single_flight_particle_state,single_flight_analyzer_initialized,single_flight_previous,single_flight_reported,single_flight_standalone_dynamic_by_instance end\n"
        program += inspect
        path = self.root/"program.lua"
        path.write_text(re.sub(r"\badjustable\s+","",program),encoding="utf-8")
        filenames = dict(flight_tube="flight_tube.pa0", reflectron="reflectron.pa", accelerator="front.pa", detector="detector.pa0")
        rows = instance_rows(self.geometry, metadata, {role: dict(path='/test/'+name) for role, name in filenames.items()})
        instances = []
        for row in rows:
            place = row["placement"]
            instances.append(dict(filename=filenames[row["role"]], x=place["x_mm"], y=place["y_mm"], z=place["z_mm"],
                az=place["az_deg"], el=place["el_deg"], rt=place["rt_deg"], scale=place["scale"],
                pa=dict(row["grid"], path=row["path"], symmetry="test", potential_type="electrostatic")))
        detector_position = self.geometry['detector_active_face']['native']['center_mm']
        script = self.root/"test.lua"
        script.write_text("""segment={}
simion={workbench_program=function() end,early_access=function() end,pas={},wb={}}
simion.wb.instances="""+_lua_value(instances)+"""
for _,instance in ipairs(simion.wb.instances) do
 function instance:wb_to_pa_coords(x,y,z) return x,y,z end
 function instance:inside_wc() return self.inside_override==true end
 function instance.pa:fast_adjust() error("static asset was Fast Adjusted") end
end
local query_counts={}
local opened={}
function simion.pas:open(path)
 assert(not path:find('/unexpected/'),'native Program replaced its frozen field path')
 local carrier=path:find('frontend_entrance_refinement',1,true) and 5 or 3
 local p={};for k,v in pairs(simion.wb.instances[carrier].pa) do p[k]=v end
 opened[#opened+1]=p
 function p:field_vc()
  query_counts[carrier]=(query_counts[carrier] or 0)+1
  local scale=(path:match('/rf.pa$') or path:match('%.rf_reference.pa$')) and tonumber(arg[3]) or 1
  return scale,2*scale,3*scale
 end
 return p
end
local legacy_env={
 OATOF_SINGLE_FLIGHT_PARTICLE_ID_OFFSET='999',
 OATOF_ACCELERATOR_PA_OVERRIDE='/unexpected/external.pa',
 OATOF_PRE_PULSE_RAW_TRACE_PATH='/unexpected/external_trace.txt',
 OATOF_SIMION_PROGRAM_LOAD_REPORT='/unexpected/load_report.txt'}
local getenv=os.getenv
os.getenv=function(key) return legacy_env[key] or getenv(key) end
local original_open=io.open
io.open=function(path,...)
 assert(not tostring(path):find('/unexpected/'),'native Program wrote a legacy environment output')
 return original_open(path,...)
end
ion_run=1;ion_time_of_birth=0
assert(dofile(arg[1])==nil)
segment.load()
assert(sim_trajectory_quality==17)
if arg[2]=='held' or arg[2]=='planes' or arg[2]=='precision' or arg[2]=='snapshots' then
 assert(handoff_pulse_time_us==nil and handoff_pulse_width_us==nil)
elseif arg[2]=='precision_timed' then assert(handoff_pulse_time_us==42.48966792789)
else assert(handoff_pulse_time_us==10 and handoff_pulse_width_us==3) end
if arg[2]=='wrong' then
 simion.wb.instances[2].x=simion.wb.instances[2].x+1
 local ok,err=pcall(segment.initialize_run)
 assert(not ok and tostring(err):find('native provider placement differs'),'wrong placement was silently repaired: '..tostring(err))
 print('WRONG_PLACEMENT_REJECTED=PASS')
 return
end
-- SIMION can select the physical detector before the analyzer exists.
ion_instance=4;segment.instance_adjust();assert(ion_instance==4,'physical detector suppressed before initialize_run')
segment.initialize_run()
assert(segment.fast_adjust==nil)
if arg[2]=='velocity' then
 local expected={{1.959568200662977,-0.12345678901234567,1.2345678901234567},{-4.25,5.125,-6.0625}}
 for index,vector in ipairs(expected) do
  ion_number=index;ion_instance=3;ion_time_of_flight=0;ion_splat=0
  ion_px_mm=0;ion_py_mm=0;ion_pz_mm=-340;ion_mass=100;ion_ke=2
  ion_vx_mm=vector[1]*.99999999998;ion_vy_mm=vector[2]*.99999999998;ion_vz_mm=vector[3]*.99999999998
  segment.initialize()
  assert(ion_vx_mm==vector[1] and ion_vy_mm==vector[2] and ion_vz_mm==vector[3],'explicit source velocity lost precision')
  ion_vx_mm=7;ion_vy_mm=8;ion_vz_mm=9;ion_time_step=.001
  segment.tstep_adjust();assert(segment.fast_adjust==nil)
  ion_dvoltsx_gu=10;ion_dvoltsy_gu=20;ion_dvoltsz_gu=30
  segment.efield_adjust();segment.other_actions();segment.initialize()
  assert(ion_vx_mm==7 and ion_vy_mm==8 and ion_vz_mm==9,'later callback reset integrated velocity')
 end
 print('NATIVE_SOURCE_VELOCITY=PASS')
 return
end
if arg[2]=='births' then
 local births={9,10,11,14}
 local events={}
 local original_print=print
 print=function(line)
  local id,t,x,vx=tostring(line):match('TRACE: handoff_pulse_on ion=(%d+) instrument_time_us=([^ ]+) x_mm=([^ ]+).* vx_mm_per_us=([^ ]+)')
  if id then
   id=tonumber(id);t=tonumber(t)
   assert(t>=births[id],'pulse event predates the actual birth')
   assert(events[id]==nil,'duplicate pulse observation')
   events[id]={t=t,x=tonumber(x),vx=tonumber(vx)}
  end
  original_print(line)
 end
 for index,birth in ipairs(births) do
  ion_number=index;ion_instance=3;ion_time_of_flight=0;ion_splat=0
  ion_px_mm=100*index;ion_py_mm=0;ion_pz_mm=-340
  ion_vx_mm=2;ion_vy_mm=0;ion_vz_mm=1;ion_ke=2;ion_mass=100
  segment.initialize()
  local function check_field()
   local t,_,rf=segment.inspect()
   assert(t==birth+ion_time_of_flight,'birth clock was reset for pulse observation')
   local delta=(t>=10 and t<13) and 1 or 0
   ion_dvoltsx_gu=10;ion_dvoltsy_gu=20;ion_dvoltsz_gu=30
   segment.efield_adjust()
   assert(math.abs(ion_dvoltsx_gu-(10-rf-delta))<1e-8,'late birth changed the actual pulse/RF drive')
  end
  check_field()
  ion_time_of_flight=index==1 and 1.5 or .5
  ion_px_mm=100*index+3;ion_vx_mm=8
  check_field();segment.other_actions()
  ion_time_of_flight=ion_time_of_flight+.5;ion_px_mm=ion_px_mm+1
  check_field();segment.other_actions()
 end
 assert(events[1] and events[1].t==10 and math.abs(events[1].x-102)<1e-10,'pre-pulse birth lost its actual bracket')
 assert(events[2] and events[2].t==10 and events[2].x==200 and events[2].vx==2,'equal-time birth used a later step state')
 assert(events[3]==nil and events[4]==nil,'late birth invented a pre-birth pulse observation')
 print('CAUSAL_PULSE_BIRTH_OBSERVATIONS=PASS')
 return
end
if arg[2]=='snapshots' then
 local snapshots={}
 local original_print=print
 print=function(line)
  if tostring(line):find('TRACE: native_shared_time ',1,true) then snapshots[#snapshots+1]=line end
  original_print(line)
 end
 ion_number=1;ion_instance=3;ion_time_of_flight=0;ion_splat=0;ion_mass=100;ion_ke=2
 ion_px_mm=101;ion_py_mm=-7;ion_pz_mm=-340;ion_vx_mm=2;ion_vy_mm=3;ion_vz_mm=4
 segment.initialize()
 assert(#snapshots==1 and snapshots[1]:find('candidate_time_us=-2 instrument_time_us=-2',1,true))
 ion_number=2;ion_instance=3;ion_time_of_flight=0
 ion_px_mm=111;ion_py_mm=-8;ion_pz_mm=-339;ion_vx_mm=5;ion_vy_mm=6;ion_vz_mm=7
 segment.initialize()
 assert(#snapshots==2 and snapshots[2]:find('candidate_time_us=2.5 instrument_time_us=2.5',1,true))
 ion_time_step=1;segment.tstep_adjust()
 assert(math.abs(ion_time_step-.001)<1e-12,'candidate did not cap the native step')
 ion_instance=2;ion_time_of_flight=.001-1e-15
 ion_px_mm=112;ion_py_mm=-9;ion_pz_mm=-338;ion_vx_mm=8;ion_vy_mm=9;ion_vz_mm=10
 segment.other_actions()
 assert(#snapshots==2,'unconfirmed native sample was emitted')
 segment.other_actions();assert(#snapshots==2,'duplicate callback prematurely committed a candidate')
 ion_instance=1;ion_time_of_flight=.5
 ion_px_mm=113;ion_py_mm=-10;ion_pz_mm=-337;ion_vx_mm=11;ion_vy_mm=12;ion_vz_mm=13
 segment.other_actions();assert(#snapshots==3,'unconfirmed downstream sample was emitted')
 assert(ion_splat==0,'passive snapshot changed terminal state')
 ion_time_of_flight=2;segment.other_actions()
 assert(ion_splat==0 and #snapshots==4,'a skipped candidate aborted flight or invented a state')
 ion_time_of_flight=200;segment.other_actions();assert(ion_splat==1)
 segment.terminate()
 assert(#snapshots==4,'terminal callback fabricated a missing candidate')
 print('NATIVE_ACTUAL_SNAPSHOTS=PASS')
 return
end

ion_number=2;ion_instance=3;ion_time_of_flight=.125
ion_px_mm=0;ion_py_mm=0;ion_pz_mm=-340
ion_vx_mm=0;ion_vy_mm=0;ion_vz_mm=1;ion_ke=2;ion_mass=100;ion_splat=0
segment.initialize()
if arg[2]=='precision' or arg[2]=='precision_timed' then
 local terminal=42.48966792789
 assert(tonumber(string.format('%.12g',terminal))>terminal,'regression vector no longer exposes rounding')
 local planes="""+_lua_value([
            dict(event=event,z=self.geometry['accelerator_projection'][key]) for event,key in (
                ('accelerator_grid1_forward','grid1_z_mm'),
                ('accelerator_intermediate2_forward','intermediate2_z_mm'),
                ('local_accelerator_exit','grid2_z_mm'))])+"""
 local captured={};local original_print=print
 print=function(line) captured[#captured+1]=tostring(line);original_print(line) end
 for _,plane in ipairs(planes) do
  captured={}
  ion_number=2;ion_instance=3;ion_time_of_flight=0;ion_pz_mm=plane.z-1;ion_splat=0
  segment.initialize()
  ion_time_of_flight=terminal-2.5;ion_pz_mm=plane.z;ion_splat=-1
  segment.other_actions();segment.terminate()
  local seen={}
  for _,line in ipairs(captured) do
   local event=line:match('TRACE: ([^ ]+) ')
   if event==plane.event or event=='handoff_terminal_raw' or event=='non_detector_splat'
      or event=='pre_pulse_state' or event=='handoff_pulse_on' then
    local value=line:match('instrument_time_us=([^ ]+)') or line:match(' t=([^ ]+)')
    assert(tonumber(value)==terminal,'serialized observation/terminal changed time: '..line)
    seen[event]=true
   end
  end
  assert(seen[plane.event] and seen.handoff_terminal_raw and seen.non_detector_splat,'missing real plane/terminal')
  if arg[2]=='precision_timed' then assert(seen.pre_pulse_state and seen.handoff_pulse_on) end
 end
 print('NATIVE_TERMINAL_TIME_ROUNDTRIP=PASS')
 return
end
if arg[2]=='planes' then
 local outer,axis="""+",".join(str(v) for v in (self.geometry["composition_plan"]["connection_checks"][0]["upstream_center_mm"][0],self.geometry["accelerator_projection"]["axis_x_mm"]))+"""
 local start_x,end_x=outer-1,axis+1
 local captured={}
 local base_print=print
 print=function(line) captured[#captured+1]=tostring(line);base_print(line) end
 ion_instance=3;ion_time_of_flight=0;ion_px_mm=start_x;ion_py_mm=2;ion_pz_mm=-340
 ion_vx_mm=4;ion_vy_mm=6;ion_vz_mm=8;ion_splat=0
 segment.initialize()
 ion_time_of_flight=200;ion_splat=1;ion_px_mm=end_x;ion_py_mm=12;ion_pz_mm=-320
 ion_vx_mm=14;ion_vy_mm=16;ion_vz_mm=18
 segment.other_actions()
 assert(ion_splat==1,'X observation replaced a native terminal at the age deadline')
 -- Repeat and reverse accepted steps cannot duplicate first-forward events.
 segment.other_actions()
 ion_time_of_flight=201;ion_px_mm=start_x;ion_vx_mm=-2;segment.other_actions()
 ion_time_of_flight=202;ion_px_mm=end_x;ion_vx_mm=3;segment.other_actions()
 -- An independently born particle already downstream gets no invented arrival.
 ion_number=1;ion_time_of_flight=0;ion_px_mm=end_x;ion_vx_mm=3;ion_splat=0
 segment.initialize()
 ion_time_of_flight=1;ion_px_mm=end_x+1;segment.other_actions()
 for _,event in ipairs({'single_flight_handoff','accelerator_axis_forward'}) do
  local count=0
  for _,line in ipairs(captured) do if line:find('TRACE: '..event..' ',1,true) then
   count=count+1;assert(line:find('ion=2 particle_id=77 ',1,true),'invented downstream-birth crossing')
  end end
  assert(count==1,'duplicate or missing X plane '..event..': '..count)
 end
 print('NATIVE_X_PLANES=PASS')
 return
end
if arg[2]=='held' then
 for _,age in ipairs({.125,7.5,8,10.5,11.5,100}) do
  ion_time_of_flight=age
  local time,id,rf=segment.inspect()
  assert(time==2.5+age and id==77)
  ion_dvoltsx_gu=10;ion_dvoltsy_gu=20;ion_dvoltsz_gu=30
  segment.efield_adjust()
  assert(math.abs(ion_dvoltsx_gu-(10-rf))<1e-8,'held OFF applied pulse delta or changed RF')
  ion_time_step=1;segment.tstep_adjust()
  assert(ion_time_step>0 and ion_time_step<=.001)
  segment.other_actions();assert(ion_splat==0)
 end
 for _,slot in ipairs({1,2,3,4}) do
  ion_instance=slot;ion_time_of_flight=199.9997;ion_time_step=1
  segment.tstep_adjust();assert(math.abs(ion_time_step-.0003)<1e-10)
 end
 ion_time_of_flight=200;segment.other_actions();assert(ion_splat==1)
 segment.terminate()
 print('GENUINE_HELD_OFF=PASS')
 return
end
if arg[2]=='outbound_detector' then
 ion_instance=4;ion_time_of_flight=.5;ion_px_mm,ion_py_mm,ion_pz_mm=""" + ",".join(str(v) for v in detector_position) + """;ion_vz_mm=1;ion_splat=-1
 segment.instance_adjust();assert(ion_instance==4,'physical detector suppressed before mirror')
 segment.terminate()
 return
end
if arg[2]=='detector' then
 ion_time_of_flight=1;ion_pz_mm=700
 segment.other_actions()
 ion_instance=4;ion_time_of_flight=200;ion_px_mm,ion_py_mm,ion_pz_mm=""" + ",".join(str(v) for v in detector_position) + """;ion_vz_mm=-1;ion_splat=-1
 segment.other_actions()
 segment.terminate()
 print('EXISTING_DETECTOR_TERMINAL=PASS')
 return
end
local t,id,rf=segment.inspect()
assert(t==2.625 and id==77,'original ID/birth plus elapsed changed')
assert(math.abs(rf-"""+str(self.upstream["drive"]["rf_amplitude_V_zero_to_peak_per_group"])+"""*math.cos(2*math.pi*"""+str(self.upstream["drive"]["frequency_Hz"])+"""*t*1e-6+"""+str(self.upstream["drive"]["phase_rad"])+"""))<1e-8,'RF canonical clock changed')
ion_dvoltsx_gu=10;ion_dvoltsy_gu=20;ion_dvoltsz_gu=30
segment.efield_adjust()
assert(math.abs(ion_dvoltsx_gu-(10-rf))<1e-8,'OFF RF response was not applied')
ion_time_of_flight=8
local on_t,on_id,on_rf=segment.inspect()
assert(on_t==10.5 and on_id==77)
ion_dvoltsx_gu=10;ion_dvoltsy_gu=20;ion_dvoltsz_gu=30
segment.efield_adjust()
assert(math.abs(ion_dvoltsx_gu-(10-on_rf-1))<1e-8,'ON pulse delta was not applied')
if #simion.wb.instances==5 then
 ion_instance=5;ion_dvoltsx_gu=10;ion_dvoltsy_gu=20;ion_dvoltsz_gu=30
 segment.efield_adjust()
 assert(math.abs(ion_dvoltsx_gu-(10-on_rf-1))<1e-8,'fine pulse/RF response differs')
 ion_instance=3
end
assert(math.abs(ion_dvoltsy_gu-(20-2*on_rf-2))<1e-8,'field vector axis changed')
ion_time_of_flight=11.5
local after_t,after_id,after_rf=segment.inspect()
assert(after_t==14 and after_id==77)
ion_dvoltsx_gu=10;ion_dvoltsy_gu=20;ion_dvoltsz_gu=30
segment.efield_adjust()
assert(math.abs(ion_dvoltsx_gu-(10-after_rf))<1e-8,'pulse delta remained active after the explicit end')
for _,probe in ipairs({{elapsed=7.49975,expected=.00025},{elapsed=8,expected=.001},
                        {elapsed=10.4998,expected=.0002},{elapsed=199.9997,expected=.0003}}) do
 ion_time_of_flight=probe.elapsed;ion_time_step=1
 segment.tstep_adjust()
 assert(math.abs(ion_time_step-probe.expected)<1e-10,'explicit step/edge/age cap differs: '..ion_time_step)
end
ion_time_of_flight=100
segment.other_actions()
assert(ion_splat==0,'legacy post-pulse window pre-empted the explicit maximum age')
for index=1,#simion.wb.instances do
 ion_instance=index;ion_time_of_flight=199.9997;ion_time_step=.5
 segment.tstep_adjust()
 assert(math.abs(ion_time_step-.0003)<1e-10,'downstream instance lost its remaining-age cap')
 local switched_time,switched_id=segment.inspect()
 assert(math.abs(switched_time-202.4997)<1e-10 and switched_id==77,'instance switch reset the original birth clock')
end
ion_instance=2
ion_time_of_flight=200;ion_time_step=.5
segment.tstep_adjust()
assert(ion_time_step>0,'expired age produced a nonpositive native step')
segment.other_actions()
assert(ion_splat==1,'maximum particle age did not terminate the flight')
segment.terminate()
segment.terminate()
if arg[2]=='repeat' then
 local before={segment.inspect_lifecycle()}
 assert(next(before[1]) and next(before[2]) and next(before[3]) and next(before[4]),'first run did not populate lifecycle state')
 local count=#opened
 segment.initialize_run()
 local after={segment.inspect_lifecycle()}
 assert(#opened==count,'repeat initialize reopened response PAs')
 for i=1,4 do assert(after[i]~=before[i] and next(after[i])==nil,'per-run particle/diagnostic state was retained') end
 for index,spec in pairs(before[5]) do
  assert(after[5][index]==spec,'response spec changed between runs')
  for _,pa in ipairs(spec.rf_differential_pas) do
   local found=false;for _,original in ipairs(opened) do if pa==original then found=true end end
   assert(found,'RF PA reference was replaced')
  end
  local found=false;for _,original in ipairs(opened) do if spec.pulse_delta_pa==original then found=true end end
  assert(found,'pulse PA reference was replaced')
 end
 ion_number=2;ion_instance=3;ion_time_of_flight=0;ion_splat=0
 ion_px_mm=0;ion_py_mm=0;ion_pz_mm=-340;ion_vx_mm=7;ion_vy_mm=8;ion_vz_mm=9
 segment.initialize()
 local t,id,rf=segment.inspect()
 assert(t==2.5 and id==77,'repeat run changed original ID or instrument birth clock')
 assert(ion_vx_mm==0 and ion_vy_mm==0 and ion_vz_mm==1,'repeat run did not restore the original source velocity')
 ion_dvoltsx_gu=10;ion_dvoltsy_gu=20;ion_dvoltsz_gu=30
 segment.efield_adjust()
 assert(math.abs(ion_dvoltsx_gu-(10-rf))<1e-8,'repeat run changed RF drive')
 ion_time_of_flight=200;segment.other_actions();segment.terminate();segment.terminate()
 assert(ion_splat==1,'repeat run retained a terminal gate or lost its age limit')
 opened[1].nx=opened[1].nx+1
 local okay,reason=pcall(segment.initialize_run)
 assert(not okay and tostring(reason):find('dimensions differ'),'cached response skipped RAM shape validation')
 assert(#opened==count,'invalid cached response triggered a new open')
 print('NATIVE_REPEAT_INITIALIZE=PASS')
end
print('NATIVE_FULL_PROGRAM=PASS')
""",encoding="utf-8")
        reference = self.design["rf_reference_voltage_v"]
        self.assertEqual(reference, 10000.)
        result=subprocess.run([str(LUA),str(script),str(path),"good",str(reference)],cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn("NATIVE_FULL_PROGRAM=PASS",result.stdout)
        self.assertEqual(result.stdout.count("PROGRAMMATIC_AGE_STOP_V1:"), 1)
        self.assertIn("instrument_time_us=202.5", result.stdout)
        self.assertIn("particle_id=77 preaction_splat=0", result.stdout)
        self.assertIn("deadline_instrument_time_us=202.5", result.stdout)
        self.assertNotIn("TRACE: detector_crossing ", result.stdout)
        repeated=subprocess.run([str(LUA),str(script),str(path),"repeat",str(reference)],cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(repeated.returncode,0,repeated.stdout+repeated.stderr)
        self.assertIn("NATIVE_REPEAT_INITIALIZE=PASS",repeated.stdout)
        self.assertEqual(repeated.stdout.count("PROGRAMMATIC_AGE_STOP_V1:"),2)
        refused=subprocess.run([str(LUA),str(script),str(path),"wrong",str(reference)],cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(refused.returncode,0,refused.stdout+refused.stderr)
        self.assertIn("WRONG_PLACEMENT_REJECTED=PASS",refused.stdout)
        outbound = subprocess.run([str(LUA),str(script),str(path),"outbound_detector",str(reference)],
                                  cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(outbound.returncode,0,outbound.stdout+outbound.stderr)
        self.assertIn("TRACE: non_detector_splat ", outbound.stdout)
        self.assertNotIn("TRACE: detector_crossing ", outbound.stdout)
        detected = subprocess.run([str(LUA),str(script),str(path),"detector",str(reference)],
                                  cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(detected.returncode,0,detected.stdout+detected.stderr)
        self.assertIn("TRACE: detector_crossing ", detected.stdout)
        self.assertIn("TRACE: diagnostic_return_plane ", detected.stdout)
        self.assertNotIn("TRACE: timeout_splat ", detected.stdout)
        velocity_path=self.root/'source_velocity.lua'
        velocity_program=self.build(initial_velocities_mm_per_us=[
            [1.959568200662977,-.12345678901234567,1.2345678901234567],[-4.25,5.125,-6.0625]])+inspect
        velocity_path.write_text(re.sub(r"\badjustable\s+", "", velocity_program),encoding='utf-8',newline='\n')
        velocity=subprocess.run([str(LUA),str(script),str(velocity_path),"velocity",str(reference)],
                                cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(velocity.returncode,0,velocity.stdout+velocity.stderr)
        self.assertIn("NATIVE_SOURCE_VELOCITY=PASS",velocity.stdout)
        cohort_path = self.root / "birth_cohort.lua"
        cohort_program = self.build(birth_times_us=[9.,10.,11.,14.],particle_ids=[11,22,33,44],initial_velocities_mm_per_us=[[2.,0.,1.]]*4)+inspect
        cohort_path.write_text(re.sub(r"\badjustable\s+", "", cohort_program), encoding="utf-8", newline="\n")
        cohort = subprocess.run([str(LUA),str(script),str(cohort_path),"births",str(reference)],
                                cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(cohort.returncode,0,cohort.stdout+cohort.stderr)
        self.assertIn("CAUSAL_PULSE_BIRTH_OBSERVATIONS=PASS",cohort.stdout)
        self.assertEqual(cohort.stdout.count("TRACE: handoff_pulse_on "),2)
        for row, time in re.findall(r"TRACE: \S+ ion=(\d+).*?instrument_time_us=([-+0-9.eE]+)", cohort.stdout):
            self.assertGreaterEqual(float(time), [9.,10.,11.,14.][int(row)-1])
        held_path = self.root / "held.lua"
        self.use_current_program(pulse={"mode":"held_off"})
        held_program = self.build()+inspect
        held_path.write_text(re.sub(r"\badjustable\s+", "", held_program),encoding="utf-8",newline="\n")
        held = subprocess.run([str(LUA),str(script),str(held_path),"held",str(reference)],
                              cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(held.returncode,0,held.stdout+held.stderr)
        self.assertIn("GENUINE_HELD_OFF=PASS",held.stdout)
        self.assertNotIn("handoff_pulse_on",held.stdout)
        self.assertNotIn("pre_pulse_state",held.stdout)
        self.assertNotIn("tof_since_pulse_us",held.stdout)
        self.assertEqual(held.stdout.count("PROGRAMMATIC_AGE_STOP_V1:"),1)
        snapshot_path = self.root / "snapshots.lua"
        snapshot_program = self.build(birth_times_us=[-2.,2.5],initial_velocities_mm_per_us=[[2.,3.,4.],[5.,6.,7.]],flight={**self.flight,
            "pulse":{"mode":"held_off"},"observation_times_us":[-3.,-2.,2.5,2.501,3.,4.]}) + inspect
        snapshot_path.write_text(re.sub(r"\badjustable\s+", "", snapshot_program),encoding="utf-8",newline="\n")
        snapshots = subprocess.run([str(LUA),str(script),str(snapshot_path),"snapshots",str(reference)],
                                   cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(snapshots.returncode,0,snapshots.stdout+snapshots.stderr)
        self.assertIn("NATIVE_ACTUAL_SNAPSHOTS=PASS",snapshots.stdout)
        lines=[line for line in snapshots.stdout.splitlines() if line.startswith('TRACE: native_shared_time ')]
        self.assertEqual(len(lines),4)
        values=[dict(re.findall(r"(\w+)=([-+0-9.eE]+)",line)) for line in lines]
        self.assertEqual([int(v['particle_id']) for v in values],[11,77,77,77])
        self.assertEqual([float(v['x_mm']) for v in values],[101,111,112,113])
        self.assertNotEqual(values[2]['instrument_time_us'],values[2]['candidate_time_us'])
        self.assertEqual([int(v['instance']) for v in values],[3,3,2,1])
        self.assertAlmostEqual(float(values[2]['kinetic_energy_eV']),.0051821348263402529*100*(8**2+9**2+10**2))
        self.assertNotIn('handoff_pulse_on',snapshots.stdout)
        self.assertIn('DIAG: native_shared_time_missing particle_id=77 candidate_time_us=4 actual_instrument_time_us=4.5',snapshots.stdout)
        self.assertEqual(snapshots.stdout.count('PROGRAMMATIC_AGE_STOP_V1:'),1)
        planes = subprocess.run([str(LUA),str(script),str(held_path),"planes",str(reference)],
                                cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(planes.returncode,0,planes.stdout+planes.stderr)
        self.assertIn("NATIVE_X_PLANES=PASS",planes.stdout)
        self.assertNotIn("TRACE: timeout_splat ",planes.stdout)
        precise_timed_path = self.root / 'precise_timed.lua'
        self.use_current_program(pulse=dict(mode='timed',time_us=42.48966792789,width_us=3.))
        precise_timed = self.build()+inspect
        precise_timed_path.write_text(re.sub(r"\badjustable\s+", "", precise_timed),encoding='utf-8',newline='\n')
        for mode, program_path in [('precision',held_path),('precision_timed',precise_timed_path)]:
            precise = subprocess.run([str(LUA),str(script),str(program_path),mode,str(reference)],
                                     cwd=self.root,capture_output=True,text=True,timeout=30)
            self.assertEqual(precise.returncode,0,precise.stdout+precise.stderr)
            self.assertIn('NATIVE_TERMINAL_TIME_ROUNDTRIP=PASS',precise.stdout)
        expected_planes = dict(single_flight_handoff=self.geometry["composition_plan"]["connection_checks"][0]["upstream_center_mm"][0],
            accelerator_axis_forward=self.geometry["accelerator_projection"]["axis_x_mm"])
        start, end = expected_planes["single_flight_handoff"]-1,expected_planes["accelerator_axis_forward"]+1
        times = []
        for line in planes.stdout.splitlines():
            event = line.split()[1] if line.startswith("TRACE: ") else None
            if event not in expected_planes: continue
            values = dict(re.findall(r"(\w+)=([-+0-9.eE]+)",line))
            f = (expected_planes[event]-start)/(end-start)
            self.assertEqual(float(values["x_mm"]),expected_planes[event])
            for key, value in dict(instrument_time_us=2.5+200*f,y_mm=2+10*f,z_mm=-340+20*f,
                    vx_mm_per_us=4+10*f,vy_mm_per_us=6+10*f,vz_mm_per_us=8+10*f,
                    step_start_instrument_time_us=2.5,step_end_instrument_time_us=202.5,
                    step_start_x_mm=start,step_end_x_mm=end).items():
                self.assertAlmostEqual(float(values[key]),value,places=11)
            expected_energy = .0051821348263402529*100*sum((v+10*f)**2 for v in (4,6,8))
            self.assertAlmostEqual(float(values["kinetic_energy_eV"]),expected_energy,places=9)
            times.append(float(values["instrument_time_us"]))
        self.assertEqual(len(times),2)
        self.assertNotIn("TRACE: accelerator_sidewall_inner_forward ", planes.stdout)
        self.assertEqual(times,sorted(times))
        # The same actual callback must give the same RF, DC base and pulse
        # result for a 1-V response and a 10000-V reference response.
        self.use_current_program(pulse=dict(mode='timed', time_us=10., width_us=3.), rf_reference_voltage_v=1.)
        unit_path = self.root / "unit.lua"
        unit_path.write_text(re.sub(r"\badjustable\s+", "", self.build()+inspect), encoding="utf-8", newline="\n")
        unit = subprocess.run([str(LUA),str(script),str(unit_path),"good","1"],
                              cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(unit.returncode,0,unit.stdout+unit.stderr)
        self.assertIn("NATIVE_FULL_PROGRAM=PASS",unit.stdout)
        self.assertEqual(unit.stdout.count("PROGRAMMATIC_AGE_STOP_V1:"), 1)
    def test_held_off_optional_pulse_bank_and_armed_missing_pulse_fails_closed(self):
        timed = self.flight['pulse']
        self.use_current_program(pulse={'mode':'held_off'})
        self.assertFalse(any(point['kind'] == 'pulse_delta' for point in self.design['working_points']))
        held = self.build()
        self.assertNotIn((self.root/'delta.pa').as_posix(), held)
        self.assertIn('local handoff_pulse_mode=2',held)
        with self.assertRaisesRegex(ValueError,'armed native flight requires'):
            self.build(flight={**self.flight, 'pulse': timed})
        # The discovery pilot is held off but derives from the first armed candidate.
        self.use_current_program(pulse=timed)
        discovery = dict(phase='discovery',
                         author=dict(mode='discover', width_us=timed['width_us'],
                                     candidate_times_us=[timed['time_us'], timed['time_us'] + 5.]))
        retained = self.build(flight={**self.flight, 'pulse': {'mode': 'held_off'}}, pulse_discovery=discovery)
        self.assertIn((self.root/'delta.pa').as_posix(), retained)
    @unittest.skipUnless(LUA.is_file(),'plain Lua interpreter unavailable')
    def test_actual_dynamic_glue_held_off_opens_only_rf_or_no_responses(self):
        # Synthetic PA vectors exercise emitted callbacks, not a numerical field.
        from msplatform.adapters.simion.tracing_program import (
            _resolve_standalone_dynamic_field_bank,_bind_standalone_dynamic_field_paths,_standalone_dynamic_field_lua)
        for count in (0,2,3):
            row=dict(role='accelerator_main',instance_index=3,carrier_pa_basename='carrier.pa')
            if count:row.update(rf_differential_pa_basenames=[f'rf_{i}.pa' for i in range(1,count+1)],rf_reference_voltage_v=100.)
            bank={**self.dynamic,'dynamic_roles':[row]}
            specs=_resolve_standalone_dynamic_field_bank(bank,{'accelerator_main':3},requires_rf=bool(count))
            _bind_standalone_dynamic_field_paths(specs,response_paths(bank,self.root))
            fixture=r'''local opened=0
local carrier={pa={path='carrier.pa',nx=3,ny=4,nz=5,dx_mm=1,dy_mm=1,dz_mm=1,symmetry='planar',potential_type='electric'},filename='carrier.pa'}
function carrier:wb_to_pa_coords() return 0,0,0 end
simion={wb={instances={[3]=carrier}},pas={}}
function simion.pas:open(path)
 assert(not path:find('pulse') and not path:find('delta'),'held-off opened unused pulse')
 opened=opened+1;local index=assert(tonumber(path:match('rf_(%d+)%.pa$')))
 local pa={};for k,v in pairs(carrier.pa) do pa[k]=v end
 function pa:field_vc() return index,0,0 end
 return pa
end
local single_flight_rf_drives={}
for i=1,3 do local k=i;single_flight_rf_drives[i]={differential_at=function() return k end} end
local single_flight_pulse={is_active_at=function() error('held-off queried pulse response') end}
ion_instance=3;ion_px_mm=0;ion_py_mm=0;ion_pz_mm=0
''' + _standalone_dynamic_field_lua(specs, native_path_source=resource_path('native_run_path.lua').read_text(encoding='utf-8-sig')) + f'''
single_flight_initialize_standalone_dynamic_fields()
assert(opened=={count})
ion_dvoltsx_gu=10;ion_dvoltsy_gu=0;ion_dvoltsz_gu=0
single_flight_apply_standalone_dynamic_field(carrier,60)
assert(math.abs(ion_dvoltsx_gu-(10-{sum(i*i for i in range(1,count+1))}/100))<1e-12)
single_flight_standalone_dynamic_by_instance={{}};single_flight_initialize_standalone_dynamic_fields()
assert(opened=={count},'repeat Fly reopened cached RF fields')
print('HELD_OFF_RESPONSE_FIXTURE=PASS')
'''
            path=self.root/f'held_off_{count}.lua';path.write_text(fixture)
            result=subprocess.run([str(LUA),str(path)],cwd=self.root,capture_output=True,text=True,timeout=20,check=False)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('HELD_OFF_RESPONSE_FIXTURE=PASS',result.stdout)


    @unittest.skipUnless(LUA.is_file(), 'plain Lua interpreter unavailable')
    def test_static_detector_observer_records_entry_without_extra_query(self):
        self.use_current_program()
        spec = field_observation_spec()
        spec['domain_id'] = 'detector'
        observation = dict(specification=spec, evidence_context=dict(
            phase='full_instrument', clock_epoch_id='test-clock', mother_particle_ids=[11,77],
            observation_basis='native_entry_gradient_no_extra_query',
            static_carrier_record=dict(path='C:/inert/detector.pa0',bytes=123,sha256='A'*64)))
        tail = r'''
segment.observation_test_setup=function()
  single_flight_standalone_dynamic_by_instance={}
  single_flight_initialize_rf_drives()
  single_flight_pulse=single_flight_pulse_component.new{canonical_clock=single_flight_instrument_time_us,
    voltage_waveforms=single_flight_voltage_waveforms,pulse_time_us=10,pulse_width_us=3,
    pulse_mode=function() return 1 end}
  single_flight_analyzer={efield_adjust=function() body_calls=body_calls+1;return nil end}
  single_flight_region_field={apply=function(base) return base end}
  if single_flight_field_observer then single_flight_field_observer.start_run() end
end
segment.observation_test_end=function()
  if single_flight_field_observer then single_flight_field_observer.summary() end
end
'''
        script = self.root / 'static_observe.lua'
        script.write_text(r'''
segment={};body_calls=0;carrier_reads=0
simion={workbench_program=function() end,early_access=function() end,wb={instances={}}}
local carrier={path='C:/inert/detector.pa0',dx_mm=.3,dy_mm=.25,dz_mm=.1,
 field_vc=function() carrier_reads=carrier_reads+1;error('STATIC_EXTRA_QUERY') end}
simion.wb.instances[4]={pa=carrier,scale=1,az=0,el=0,rt=0}
dofile(arg[1]);segment.observation_test_setup()
ion_instance=4;ion_px_mm=4;ion_py_mm=5;ion_pz_mm=6;ion_number=1;ion_time_of_flight=9.25
ion_dvoltsx_gu=10;ion_dvoltsy_gu=20;ion_dvoltsz_gu=30
segment.efield_adjust();segment.observation_test_end()
print('RESULT '..body_calls..' '..carrier_reads..' '..ion_dvoltsx_gu..' '..ion_dvoltsy_gu..' '..ion_dvoltsz_gu)
''', encoding='utf-8', newline='\n')
        outputs = {}
        for enabled in (False, True):
            program = self.build(native_path_projection=False, **({'field_observation':observation} if enabled else {}))
            target = self.root / f'static_{enabled}.lua'
            target.write_text(re.sub(r'\badjustable\s+', '', program) + tail, encoding='utf-8', newline='\n')
            result = subprocess.run([str(LUA), str(script), str(target)], cwd=self.root,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            outputs[enabled] = result.stdout
            self.assertIn('RESULT 1 0 10 20 30', result.stdout)
        self.assertNotIn('applied_field_observation_header', outputs[False])
        rows = [json.loads(line.split(' ',2)[2]) for line in outputs[True].splitlines()
                if line.startswith('TRACE: applied_field_observation ')]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row['basis'], 'native_entry_gradient_no_extra_query')
        self.assertEqual(row['entry_gradient_gu'], [10,20,30])
        self.assertEqual(row['final_gradient_gu'], [10,20,30])
        self.assertNotIn('pa_gu', row)
        self.assertNotIn('rf_members', row)
        self.assertNotIn('carrier_native_field_gu', row)
        from msplatform.adapters.simion.tracing_field_observation import _validate_field_observation_row
        context = dict(eligible_batch_particle_ids=[11,77], instance_index=4, world_frame_id=self.geometry['native_frame_id'],
            observation_basis='native_entry_gradient_no_extra_query', static_carrier_record=observation['evidence_context']['static_carrier_record'])
        def validate(value, selected_context=context):
            _validate_field_observation_row(value, spec, selected_context,
                dict(record_seq=0,callback_seq=0), {item['bucket_id']:0 for item in spec['buckets']})
        validate(row)
        for key, value in [('basis','efield_adjust_query_only'),('instance_index',3),
                           ('carrier_native_path','C:/inert/wrong.pa0'),('rf_members',[]),
                           ('carrier_native_field_gu',[0,0,0]),('pulse_active_used',True)]:
            bad = dict(row, **{key:value})
            with self.subTest(key=key), self.assertRaises(ValueError): validate(bad)
        for key,value in [('instance_index',3),('observation_basis','wrong'),
                          ('static_carrier_record',dict(path='C:/inert/wrong.pa0'))]:
            with self.subTest(context=key), self.assertRaises(ValueError): validate(row,dict(context,**{key:value}))
        summary = next(json.loads(line.split(' ',2)[2]) for line in outputs[True].splitlines()
                       if line.startswith('TRACE: applied_field_observation_summary '))
        self.assertFalse(summary['coverage_complete'])
        from msplatform.adapters.simion.tracing_field_observation import collect_native_field_observations
        header = next(json.loads(line.split(' ',2)[2]) for line in outputs[True].splitlines()
                      if line.startswith('TRACE: applied_field_observation_header '))
        log = self.root / 'static-observation.log'
        case = dict(expected_particle_ids=[11,77], build_metadata={})
        sources = {11:dict(instrument_time_us=.25),77:dict(instrument_time_us=2.5)}
        log.write_text(outputs[True], encoding='utf-8')
        collect = lambda: collect_native_field_observations([log],[case],sources,spec,lambda _:header['context'])
        result = collect()
        self.assertEqual(result['status'],'INCONCLUSIVE')
        self.assertEqual(result['queries'],[row])
        bad = dict(row,solver_elapsed_us=row['solver_elapsed_us']+1)
        lines = [('TRACE: applied_field_observation '+json.dumps(bad))
                 if line.startswith('TRACE: applied_field_observation ') else line for line in outputs[True].splitlines()]
        log.write_text('\n'.join(lines)+'\n',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'clock differs'): collect()
        log.write_text('\n'.join(line for line in outputs[True].splitlines()
                         if line.startswith('TRACE: applied_field_observation_header '))+'\n',encoding='utf-8')
        self.assertEqual(collect()['status'],'INCONCLUSIVE')

    @unittest.skipUnless(LUA.is_file(),'plain Lua interpreter unavailable')
    def test_bounded_field_observer_preserves_actual_callback_math_and_records_final_overrides(self):
        observation = dict(specification=field_observation_spec(),evidence_context=dict(
            phase='full_instrument',clock_epoch_id='test-clock',mother_particle_ids=[11,77],
            input_records={'fixture':'controlled two-ID software callback, not native evidence'}))
        tail = r'''
segment.observation_test_setup=function()
  local instance=simion.wb.instances[3]
  local rf={path='C:/inert/rf.pa',field_vc=function() rf_reads=rf_reads+1;return 2,-3,5 end}
  local pulse={path='C:/inert/delta.pa',field_vc=function() pulse_reads=pulse_reads+1;return 7,11,-13 end}
  single_flight_standalone_dynamic_by_instance={[3]={role='accelerator_main',
    rf_differential_pas={rf},pulse_delta_pa=pulse,rf_reference_voltage_v=10000}}
  single_flight_initialize_rf_drives()
  single_flight_pulse=single_flight_pulse_component.new{canonical_clock=single_flight_instrument_time_us,
    voltage_waveforms=single_flight_voltage_waveforms,pulse_time_us=10,pulse_width_us=3,
    pulse_mode=function() return 1 end}
  single_flight_analyzer={efield_adjust=function() return {} end}
  single_flight_region_field={apply=function()
    if test_override then return {replace_all=true,dvoltsy_gu=5} end
  end}
  if single_flight_field_observer then single_flight_field_observer.start_run() end
end
segment.observation_test_end=function()
  if single_flight_field_observer then single_flight_field_observer.summary() end
end
'''
        script = self.root/'observe.lua'
        script.write_text(r'''
segment={};carrier_reads=0;rf_reads=0;pulse_reads=0
simion={workbench_program=function() end,early_access=function() end,wb={instances={}}}
local carrier={path='C:/inert/front.pa',dx_mm=.3,dy_mm=.25,dz_mm=.1,
 field_vc=function() carrier_reads=carrier_reads+1;return -10,-20,-30 end}
simion.wb.instances[3]={pa=carrier,scale=1,az=0,el=0,rt=0,
 wb_to_pa_coords=function(self,x,y,z) return x+1,y+2,z+3 end}
dofile(arg[1])
if arg[2]=='io_failure' then
 io.stdout={write=function() return nil,'FORCED_OBSERVATION_IO' end,flush=function() return true end}
 local ok,err=pcall(segment.observation_test_setup)
 assert(not ok and tostring(err):find('FORCED_OBSERVATION_IO',1,true))
 print('OBSERVER_IO_FAILURE_RETAINED');return
end
segment.observation_test_setup()
ion_instance=3;ion_px_mm=4;ion_py_mm=5;ion_pz_mm=6
local times=arg[2]=='deadline' and {21,9.5} or
 {-4.5,-4.25,-2.5,-2.25,-.5,-.25,1.5,1.25,9.5,9.75,10,10.5,12.5,12.75,13,13.5,9.5,21,9.75}
for index,time in ipairs(times) do
 ion_number=index%2+1
 ion_time_of_flight=time-(ion_number==1 and .25 or 2.5)
 ion_dvoltsx_gu=10;ion_dvoltsy_gu=20;ion_dvoltsz_gu=30
 test_override=index==16
 segment.efield_adjust()
 print(string.format('OBSERVATION_NUMERICS %.17g %.17g %.17g',ion_dvoltsx_gu,ion_dvoltsy_gu,ion_dvoltsz_gu))
end
segment.observation_test_end()
print('OBSERVATION_READ_COUNTS '..carrier_reads..' '..rf_reads..' '..pulse_reads)
''',encoding='utf-8',newline='\n')
        outputs = {}
        program_inputs = self.bound_observation_inputs()
        for enabled,mode in ((False,'normal'),(True,'normal'),(True,'deadline'),(True,'io_failure')):
            program = self.build_bound_observation_program(
                program_inputs, native_path_projection=False,
                **({'field_observation': observation} if enabled else {}),
            )
            target = self.root/f'observed_{enabled}_{mode}.lua'
            target.write_text(re.sub(r'\badjustable\s+','',program)+tail,encoding='utf-8',newline='\n')
            result = subprocess.run([str(LUA),str(script),str(target),mode],cwd=self.root,
                                    capture_output=True,text=True,timeout=30,check=False)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            outputs[enabled,mode] = result.stdout
        numeric = lambda text:[line for line in text.splitlines() if line.startswith('OBSERVATION_NUMERICS ')]
        self.assertEqual(numeric(outputs[False,'normal']),numeric(outputs[True,'normal']))
        text = outputs[True,'normal']
        rows = [json.loads(line.split(' ',2)[2]) for line in text.splitlines()
                if line.startswith('TRACE: applied_field_observation ')]
        self.assertEqual(len(rows),16)
        from msplatform.adapters.simion.tracing_field_observation import _validate_field_observation_row
        parser_context = dict(eligible_batch_particle_ids=[11,77],instance_index=3,
            world_frame_id='sectioned_accelerator_cartesian',
            rf_sources=[{'instance_id':'multipole'}],field_records={'parent':{
                'carrier_off':{'path':'C:/inert/front.pa'},'rf_reference':{'path':'C:/inert/rf.pa'},
                'pulse_delta':{'path':'C:/inert/delta.pa'}}})
        previous = dict(record_seq=0,callback_seq=0)
        counts = {bucket['bucket_id']:0 for bucket in observation['specification']['buckets']}
        for row in rows:
            _validate_field_observation_row(row,observation['specification'],parser_context,previous,counts)
        self.assertTrue(all(count==2 for count in counts.values()))
        self.assertEqual({row['particle_id'] for row in rows},{11,77})
        self.assertGreater(rows[6]['instrument_time_us'],rows[7]['instrument_time_us'])
        self.assertEqual(rows[-1]['final_gradient_gu'],[0,5,0])
        self.assertNotEqual(rows[-1]['after_dynamic_gradient_gu'],rows[-1]['final_gradient_gu'])
        self.assertEqual(rows[10]['pulse_active_used'],True)
        self.assertEqual(rows[14]['pulse_active_used'],False)
        self.assertEqual(rows[0]['pa_gu'],[5,7,9])
        drive = program_inputs[0]['multipole']['drive']
        for row in rows:
            self.assertEqual(row['rf_phase_basis'],'unwrapped_kernel_phase_at')
            self.assertEqual(row['actual_rf_phase_rad'],
                row['instrument_time_us']*(drive['frequency_Hz']*1e-6*2*math.pi)+drive['phase_rad'])
        self.assertIn('OBSERVATION_READ_COUNTS 16 19 4',text)
        self.assertIn('OBSERVATION_READ_COUNTS 1 2 0',outputs[True,'deadline'])
        self.assertIn('OBSERVER_IO_FAILURE_RETAINED',outputs[True,'io_failure'])
        summaries = [json.loads(line.split(' ',2)[2]) for line in outputs[True,'deadline'].splitlines()
                     if line.startswith('TRACE: applied_field_observation_summary ')]
        self.assertEqual(summaries[0]['rows'],1)
        self.assertTrue(summaries[0]['deadline_seen'])
        self.assertFalse(summaries[0]['coverage_complete'])

    @unittest.skipUnless(LUA.is_file(), 'plain Lua interpreter unavailable')
    def test_instance_candidate_observer_preserves_callback_and_bounds_trace(self):
        self.use_current_program()
        # Controlled Lua callbacks only: no native SIMION or field selection claim.
        observation = dict(specification=field_observation_spec(),evidence_context=dict(
            phase='full_instrument',clock_epoch_id='test-clock',mother_particle_ids=[11,77]))
        tail = "\nsegment.candidate_test_start=function() single_flight_field_observer.start_run() end\n"
        script = self.root/'candidate_observer_test.lua'
        script.write_text(r"""
segment={}; simion={workbench_program=function() end,early_access=function() end,wb={instances={}}}
simion.wb.instances[4]={inside_wc=function() return false end}
dofile(arg[1])
ion_instance=3;ion_number=1;ion_time_of_flight=0;ion_px_mm=4;ion_py_mm=5;ion_pz_mm=6
segment.instance_adjust();assert(ion_instance==3)
segment.candidate_test_start()
ion_number=2;ion_instance=3;segment.instance_adjust();assert(ion_instance==3)
ion_number=1;ion_instance=3;segment.instance_adjust();assert(ion_instance==3)
segment.instance_adjust();assert(ion_instance==3)
ion_instance=2;segment.instance_adjust();assert(ion_instance==2)
ion_instance=3;segment.instance_adjust();assert(ion_instance==3)
for index=1,30 do ion_instance=index+5;segment.instance_adjust();assert(ion_instance==index+5) end
""",encoding='utf-8',newline='\n')
        program=self.build(native_path_projection=False,field_observation=observation)
        target=self.root/'candidate_observed.lua'
        target.write_text(re.sub(r'\badjustable\s+','',program)+tail,encoding='utf-8',newline='\n')
        result=subprocess.run([str(LUA),str(script),str(target)],cwd=self.root,
                              capture_output=True,text=True,timeout=30,check=False)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        headers=[json.loads(line.split(' ',2)[2]) for line in result.stdout.splitlines()
                 if line.startswith('TRACE: instance_adjust_observation_header ')]
        rows=[json.loads(line.split(' ',2)[2]) for line in result.stdout.splitlines()
              if line.startswith('TRACE: instance_adjust_observation ')]
        self.assertEqual(len(headers),1)
        self.assertEqual((headers[0]['max_rows'],headers[0]['max_output_bytes']),(16,65536))
        self.assertEqual(len(rows),16)
        self.assertTrue(all(row['particle_id']==11 and row['ion_number']==1 for row in rows))
        self.assertEqual(rows[0]['world_position_mm'],[4,5,6])
        self.assertEqual((rows[0]['candidate_instance'],rows[0]['output_instance']),(3,3))
        self.assertEqual([row['candidate_instance'] for row in rows[:3]],[3,2,6])
        self.assertEqual(rows[0]['instrument_time_us'],.25)
        self.assertEqual([row['record_seq'] for row in rows],list(range(1,17)))
        self.assertTrue(all(row['semantics']=='candidate_callback_not_accepted_field_selection' for row in rows))

    @unittest.skipUnless(LUA.is_file(), 'plain Lua interpreter unavailable')
    def test_instance_candidate_observer_keeps_actual_fine_suppression(self):
        self.use_current_program(fine=True)
        fine=self.geometry['numerical_domains']['entrance_refinement']['active_bounds_mm']
        midpoint=[(fine[axis+'_min']+fine[axis+'_max'])/2 for axis in 'xyz']
        dynamic=copy.deepcopy(self.dynamic)
        spec=field_observation_spec(source_instance=self.rf_instance);spec['domain_id']='entrance_refinement'
        observation=dict(specification=spec,evidence_context=dict(
            phase='full_instrument',clock_epoch_id='test-clock',mother_particle_ids=[11,77]))
        program=self.build(native_path_projection=False,standalone_dynamic_field_bank=dynamic,field_observation=observation)
        target=self.root/'fine_observed.lua'
        target.write_text(re.sub(r'\badjustable\s+','',program)+
            "\nsegment.candidate_test_start=function() single_flight_field_observer.start_run() end\n",encoding='utf-8',newline='\n')
        script=self.root/'fine_candidate.lua'
        script.write_text(r"""
segment={};simion={workbench_program=function() end,early_access=function() end,wb={instances={}}}
simion.wb.instances[4]={inside_wc=function() return false end}
dofile(arg[1]); segment.candidate_test_start()
ion_number=1;ion_time_of_flight=0;ion_px_mm=tonumber(arg[2]);ion_py_mm=tonumber(arg[3]);ion_pz_mm=tonumber(arg[4])
ion_instance=5;segment.instance_adjust();assert(ion_instance==5,'inside fine changed')
ion_px_mm=tonumber(arg[5]);ion_instance=5;segment.instance_adjust();assert(ion_instance==0,'fine boundary not suppressed')
""",encoding='utf-8',newline='\n')
        args=[str(LUA),str(script),str(target),*(str(value) for value in midpoint),str(fine['x_min'])]
        result=subprocess.run(args,cwd=self.root,capture_output=True,text=True,timeout=30,check=False)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        rows=[json.loads(line.split(' ',2)[2]) for line in result.stdout.splitlines()
              if line.startswith('TRACE: instance_adjust_observation ')]
        self.assertEqual([(row['candidate_instance'],row['output_instance']) for row in rows],[(5,5),(5,0)])
        self.assertTrue(all(row['particle_id']==11 for row in rows))

class TracingProgramImportBoundaryTests(unittest.TestCase):
    def test_cold_canonical_renderer_requires_selected_module_and_helper(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "src"
            shutil.copytree(ROOT / "src/msplatform", source / "msplatform")
            helper = root / "native_run_path.lua"
            helper.write_bytes(resource_path("native_run_path.lua").read_bytes())
            code = """import sys, pathlib
sys.path.insert(0, sys.argv[1])
from msplatform.adapters.simion import tracing_program as renderer
assert pathlib.Path(renderer.__file__).is_relative_to(pathlib.Path(sys.argv[1]))
assert not any(k.split('.')[0] in ('common','projects','integrations') for k in sys.modules)
helper=pathlib.Path(sys.argv[2]).read_text(encoding='utf-8-sig')
plain=renderer._standalone_dynamic_field_lua([], native_path_projection=False)
projected=renderer._standalone_dynamic_field_lua([], native_path_source=helper)
assert projected==renderer.project_program_paths(plain,helper)
try:renderer._standalone_dynamic_field_lua([])
except ValueError:pass
else:raise AssertionError('missing explicit frozen helper accepted')
"""
            command = [sys.executable, "-I", "-B", "-c", code, str(source), str(helper)]
            positive = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(positive.returncode, 0, positive.stdout + positive.stderr)
            helper.unlink()
            missing_helper = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(missing_helper.returncode, 0)
            self.assertIn("FileNotFoundError", missing_helper.stderr)
            helper.write_bytes(resource_path("native_run_path.lua").read_bytes())
            (source / "msplatform/adapters/simion/tracing_program.py").unlink()
            missing_module = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(missing_module.returncode, 0)
            self.assertIn("ImportError", missing_module.stderr)

if __name__ == "__main__":
    unittest.main()

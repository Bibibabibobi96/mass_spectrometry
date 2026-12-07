"""OA pulse materialization and actual Lua callbacks, without native fields/Fly."""
from __future__ import annotations

from msplatform.adapters.simion.native_completion import retention_api as _manifest_retention_api

import copy
import csv
import io
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import shutil
import unittest
from unittest.mock import patch

from msplatform.adapters.simion.paired_pulse import (
    ROW_PREFIX, collect_simion_batches,
)

from msplatform.applications.paired_accelerator_pulse import (
    load_completed_pulse_stages, materialize_batches, materialize_simion_continuation,
    materialize_simion_batches, prepare_dispatch_request, plan_simion_replay_continuation,
)
from msplatform.adapters.comsol.paired_pulse import materialize_comsol_task

from msplatform.contracts.paired_pulse_identity import (
    pulse_source_identity, record_fingerprint, simion_case_identity,
    simion_field_identity, simion_numerical_identity,
)
from msplatform.contracts.particle_physics import AMU_KG
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.io.paired_pulse_observation_table import COLUMNS, read_observations
from msplatform.execution.manifest_publication import build_run_manifest
from msplatform.execution.retention import file_record
from msplatform.execution.partitioning import plan_single_wave_batches
from msplatform.execution.simion_dispatch import plan_simion_dispatch

ROOT=Path(__file__).resolve().parents[3]
LUA=Path(shutil.which("lua") or shutil.which("lua5.1") or "C:/Program Files/SIMION-2020/lua.exe")
ADAPTER=ROOT/"src/msplatform/adapters/simion/resources/paired_accelerator_pulse.lua"


def _fixture_trajectory_records(root, write, record):
    from msplatform.io.simion_single_flight_facts import ROLE, write_single_flight_facts

    mother = [7, 41]
    clocks = {key: record(write(key+".json", dict(inert_record_role=key)))
              for key in ("clock_authority", "instrument_epoch")}
    provenance = dict(
        schema_version=2, role="single_reflection_canonical_source_provenance",
        state_kind="source_birth", consumed_plane_events=[], particle_count=len(mother),
        execution_particle_ids=mother, mother_particle_ids=mother,
        mother_records=[dict(particle_id=pid, particle_birth_time_us=time)
                        for pid, time in ((7, .007), (41, .041))],
        mother_fates=[dict(particle_id=pid) for pid in mother], clock_records=clocks,
        clock_authority_sha256=clocks["instrument_epoch"]["sha256"])

    def state(pid, time):
        return dict(particle_id=pid, instrument_time_us=time, x_mm=0., y_mm=0., z_mm=0.,
                    vx_mm_per_us=1.25, vy_mm_per_us=-.5, vz_mm_per_us=2.)

    def raw_facts(prefix, sample_time, **metadata):
        provenance_record = record(write(prefix+"_source_provenance.json", provenance))
        value = dict(schema_version=2, role="simion_tracing_collection",
            source_provenance_record=provenance_record, canonical_events=[], native_pulse_states=[],
            native_terminals=[dict(state(pid, 14.), instance=1., raw_line_number=i)
                              for i, pid in enumerate(mother, 1)],
            native_shared_states=[dict(state(pid, sample_time), event="native_shared_time", instance=1,
                                       raw_line_number=i, kinetic_energy_eV=1., candidate_time_us=sample_time)
                                  for i, pid in enumerate((41, 7), 1)],
            **metadata)
        compact, facts = write_single_flight_facts(root/(prefix+"_"+ROLE+".parquet"), value, mother)
        return {prefix+"_collection": record(write(prefix+"_collection.json", compact)),
                prefix+"_source_provenance": provenance_record, prefix+"_"+ROLE: facts}

    frozen = raw_facts("trajectory", 10.,
        discovery_resolution=dict(decision=dict(selection=dict(selected=dict(eligible_ids=[41,7])))))
    frozen.update(raw_facts("discovery_pilot", 9.))
    # Independent byte bindings; these files stand in for unrelated producer records.
    for key in ('trajectory_manifest','trajectory_canonical_source_states','trajectory_compiled_model',
                'trajectory_clock_authority','trajectory_instrument_epoch','trajectory_observations',
                'discovery_pilot_manifest','discovery_pilot_observations','discovery_pilot_compiled_model'):
        frozen[key]=record(write(f'{key}.json',dict(inert_record_role=key)))
    return frozen


def fixture(root: Path, *, selected_trajectory: Path | None = None) -> tuple[Path, Path, Path]:
    def write(name, value):
        p=root/name;p.write_text(json.dumps(value),encoding="utf-8");return p
    def record(path):
        return file_record(path)
    if selected_trajectory is None:
        frozen = _fixture_trajectory_records(root, write, record)
    else:
        # Prepare freezes the exact selected producer bytes into each new run.
        # Re-authoring JSON would change its embedded provenance FileRecords.
        from msplatform.applications.paired_accelerator_pulse_inputs import _freeze
        selected = json.loads(selected_trajectory.read_text(encoding="utf-8"))["input_records"]
        frozen = {
            key: _freeze(value, root / Path(value["path"]).name, selected_trajectory.parent,
                         retention_role=value.get("retention_role"))
            for key, value in selected.items()
            if key.startswith(("trajectory_", "discovery_pilot_"))
        }
    grid=dict(dimensions=dict(nx=10,ny=11,nz=12),cell_mm_xyz=dict(x=.5,y=1.,z=.05),instance_origin_mm=dict(x=-1.,y=-5.,z=-2.))
    static=write("static.json",dict(native_geometry_compilation=dict(grid=grid)))
    (root/"published").mkdir()
    field=root/"published/paired_static_on.pa"
    field.write_bytes(b"INERT current PA identity, not a native field")
    proof=write("published/verification.json",dict(schema_version=1,role="paired_static_pa_sample_verification"))
    publication=write("field_source.json",dict(status="success",asset_id="inert-current-field",cache_key="fixture_key",
        field_record=file_record(field,"solver_native_binary"),cache_verification_record=record(proof)))
    model=root/"inert_static.mph";model.write_bytes(b"INERT IDENTITY ONLY, NOT A NATIVE MODEL")
    from msplatform.io.paired_pulse_source_table import write_source_table
    source=root/"source.parquet"
    source_rows=[dict(particle_id=pid,mass_amu=100.,charge_state=1,x_mm=0.,y_mm=0.,z_mm=0.,
        vx_m_per_s=1250.,vy_m_per_s=-500.,vz_m_per_s=2000.,kinetic_energy_eV=1.) for pid in (41,7)]
    source_record=write_source_table(source,source_rows,frame_id='fixture_frame',clock_epoch_id='fixture_epoch',source_time_us=10.)
    plan=write("paired_accelerator_pulse_plan.json",dict(schema_version=3,role="paired_accelerator_pulse_plan",static_plan=record(static),
        model=record(model),source_table=source_record,mass_kg=100*AMU_KG,frame_id="fixture_frame",source_instance_id="oatof",
        uncontinued_mother_particle_ids=[],selection_basis="verified_discovery_eligible_actual_pulse_time_observations",selected_particle_ids=[41,7],particle_count=2,mass_amu=100,charge_state=1,
        source_time_us=10.,pulse=dict(on_us=10.,off_us=12.),off_electrode_voltages_v={"1":0},
        observation_times_us=[10.,11.,12.,13.],numerics=dict(maximum_step_us=.1,simion_trajectory_quality=19,relative_tolerance=1e-5,absolute_tolerance=1e-6),
        original_mother_particle_ids=[7,41],original_birth_times_us={"7":.007,"41":.041},clock_epoch_id="fixture_epoch",instrument_epoch_us=0.,
        input_records=dict(frozen,simion_field_source=record(publication))))
    return plan,root/"published/paired_static_on.pa",ROOT/"src/msplatform/adapters/simion/resources/1_instance_seed.iob"


class PairedPulseRuntimeTests(unittest.TestCase):
    def test_prepared_pulse_requires_current_sealed_trajectory_collection(self):
        from msplatform.applications.paired_accelerator_pulse import _read_pulse_source

        with tempfile.TemporaryDirectory() as directory:
            plan_path, _, _ = fixture(Path(directory))
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            _, states = _read_pulse_source(plan)
            self.assertEqual(list(states), plan["selected_particle_ids"])
            records = plan["input_records"]
            path = Path(records["trajectory_collection"]["path"])
            collection = json.loads(path.read_text(encoding="utf-8"))
            collection["schema_version"] = 1
            path.write_text(json.dumps(collection), encoding="utf-8")
            records["trajectory_collection"] = file_record(path)
            with self.assertRaisesRegex(ValueError, "current published tracing collection required"):
                _read_pulse_source(plan)

    def test_current_receipt_identity_is_shared_without_changing_pulse_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan_path,pa,_=fixture(root)
            plan=json.loads(plan_path.read_bytes())
            receipt_record=plan["input_records"]["simion_field_source"]
            receipt=Path(receipt_record["path"])
            source=pulse_source_identity(plan)
            self.assertEqual(source["selected_particle_ids"],[41,7])
            self.assertEqual(source["source_table"],{key:plan["source_table"][key] for key in ("bytes","sha256","rows","content_sha256")})
            self.assertEqual(set(source["trajectory"]),set(plan["input_records"])-{"simion_field_source"})
            numerics=simion_numerical_identity(plan)
            self.assertEqual(numerics,{"maximum_step_us":.1,"simion_trajectory_quality":19})
            field=simion_field_identity(plan)
            self.assertEqual(field,{key:file_record(pa)[key] for key in ("bytes","sha256")})
            self.assertEqual(simion_case_identity(plan),canonical_json_sha256(
                dict(physics=source,simion_numerics=numerics,simion_field=field)))

            original=receipt.read_bytes()
            changed=original.replace(b"inert-current-field",b"forged-field-source")
            self.assertNotEqual(changed,original)
            self.assertEqual(len(changed),len(original))
            receipt.write_bytes(changed)
            for reader in (simion_case_identity,
                           lambda _:prepare_dispatch_request(root,plan_path,ROOT,pa)):
                with self.assertRaisesRegex(AssertionError,"pulse current SIMION field receipt.*SHA-256"):
                    reader(plan)
            plan["input_records"].pop("simion_field_source")
            with self.assertRaisesRegex(ValueError,"current Store static field source required"):
                simion_case_identity(plan)
            for invalid in (dict(bytes=True,sha256="0"*64),dict(bytes=1,sha256="0"*63)):
                with self.assertRaisesRegex(ValueError,"lacks complete byte identity"):
                    record_fingerprint(invalid)

    def test_current_source_identity_rejects_old_and_ambiguous_plan(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan_path,_,_=fixture(root)
            plan=json.loads(plan_path.read_text())
            for change in (dict(schema_version=2),dict(source_csv={'path':'historical.csv'})):
                with self.subTest(change=change),self.assertRaisesRegex(ValueError,'current paired pulse source identity'):
                    pulse_source_identity({**plan,**change})

    def test_provisional_observation_completion_reuses_first_and_replans_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,pa,seed=fixture(root)
            work=self.saved_simion(root,plan,pa,seed,completed=(1,),baseline=False,replay=False)
            initial=plan_simion_dispatch(dict(solver='SIMION',field_kind='electrostatic',particle_count=2,
                independent_particles=True,trajectory_quality=8),[],available_memory_bytes=10*1024**3,
                total_physical_memory_bytes=20*1024**3,logical_processors=8)
            self.assertEqual(initial['waves'][0]['batches'][0]['count'],work['batches'][0]['count'])
            work['coverage']='initial_observation_only';work['batches']=work['batches'][:1]
            (root/'results/pulse_workbench.json').write_text(json.dumps(work))
            (root/'results/pulse.dispatch_plan.json').write_text(json.dumps(initial))
            (root/'results/pulse.provisional_dispatch_plan.json').write_text(json.dumps(initial))
            receipt=root/'results/frontend_batch_completion/pulse'/f"{work['batches'][0]['case_id']}.json"
            fact=json.loads(receipt.read_text());fact['resource_observation']=dict(peak_bytes=1024**3,process_cpu_percent=10,background_cpu_percent=0)
            receipt.write_text(json.dumps(fact))
            manifest,snapshot=self.publish(root,plan)
            stages=load_completed_pulse_stages(plan,manifest,snapshot)
            self.assertEqual([row['is_complete'] for row in stages['partial_units']],[True,False])
            child=root/'child';child.mkdir()
            continuation=materialize_simion_continuation(plan,child,stages,code_root=ROOT,field_pa=pa,seed_iob=seed)
            self.assertEqual([u['action'] for u in json.loads(Path(continuation['continuation_plan_path']).read_text())['units']],['reuse','replay'])
            fact.pop('resource_observation');receipt.write_text(json.dumps(fact))
            manifest,snapshot=self.publish(root,plan)
            stages=load_completed_pulse_stages(plan,manifest,snapshot)
            self.assertTrue(stages['recovered_dispatch']['estimation']['recovered_missing_observation'])
            second=root/'second';second.mkdir()
            continuation=materialize_simion_continuation(plan,second,stages,code_root=ROOT,field_pa=pa,seed_iob=seed)
            self.assertEqual([u['action'] for u in json.loads(Path(continuation['continuation_plan_path']).read_text())['units']],['reuse','replay'])

    def test_partial_replay_uses_manifest_bound_original_partition(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,pa,seed=fixture(root)
            work=self.saved_simion(root,plan,pa,seed,replay=True)
            missing=work['batches'][1]
            Path(missing['default_replay_stdout']).unlink()
            (root/'results/frontend_batch_completion/pulse_replay'/f"{missing['case_id']}.json").unlink()
            # A partial replay cannot claim a completed comparison.
            (root/'results/simion_pulse_replay_comparison.json').unlink()
            manifest,snapshot=self.publish(root,plan)
            stages=load_completed_pulse_stages(plan,manifest,snapshot)
            self.assertEqual([u['is_complete'] for u in stages['replay_partial_units']],[True,False])
            child=root/'child';child.mkdir()
            replay=plan_simion_replay_continuation(stages,child)
            self.assertEqual([u['action'] for u in replay['plan']['units']],['reuse','replay'])
            self.assertEqual(replay['plan']['units'][0]['key'],work['batches'][0]['case_id'])
            receipt=root/'results/frontend_batch_completion/pulse_replay'/f"{work['batches'][0]['case_id']}.json"
            damaged=json.loads(receipt.read_text());damaged['source_row_range']=[2,2]
            receipt.write_text(json.dumps(damaged))
            manifest,snapshot=self.publish(root,plan)
            with self.assertRaisesRegex(ValueError,'differs'):
                load_completed_pulse_stages(plan,manifest,snapshot)

    def test_replay_all_units_reuse_without_comparison(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,pa,seed=fixture(root)
            self.saved_simion(root,plan,pa,seed,replay=True)
            (root/'results/simion_pulse_replay_comparison.json').unlink()
            manifest,snapshot=self.publish(root,plan)
            stages=load_completed_pulse_stages(plan,manifest,snapshot)
            child=root/'child';child.mkdir()
            replay=plan_simion_replay_continuation(stages,child)
            self.assertEqual([u['action'] for u in replay['plan']['units']],['reuse','reuse'])

    def test_replay_second_generation_requires_parent_rebinding(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);first=root/'first';first.mkdir()
            plan,pa,seed=fixture(first);work=self.saved_simion(first,plan,pa,seed,replay=True)
            ancestor=work['batches'][0];old_log=Path(ancestor['default_replay_stdout'])
            old_fact=first/'results/frontend_batch_completion/pulse_replay'/f"{ancestor['case_id']}.json"
            second=root/'second';second.mkdir();second_plan,pa2,seed2=fixture(second)
            current=self.saved_simion(second,second_plan,pa2,seed2,replay=True)
            first_case=current['batches'][0]
            Path(first_case['default_replay_stdout']).unlink()
            (second/'results/frontend_batch_completion/pulse_replay'/f"{first_case['case_id']}.json").unlink()
            first_case['default_replay_stdout']=str(old_log)
            (second/'results/pulse_workbench.json').write_text(json.dumps(current))
            (second/'results/simion_pulse_replay_comparison.json').unlink()
            manifest,snapshot=self.publish(second,second_plan,extra_inputs={'borrowed_log':str(old_log),'borrowed_fact':str(old_fact)})
            stages=load_completed_pulse_stages(second_plan,manifest,snapshot)
            self.assertEqual([u['is_complete'] for u in stages['replay_partial_units']],[True,True])
            child=root/'third';child.mkdir()
            replay=plan_simion_replay_continuation(stages,child)
            self.assertEqual([u['action'] for u in replay['plan']['units']],['reuse','reuse'])
            manifest,snapshot=self.publish(second,second_plan,extra_inputs={'borrowed_log':str(old_log)})
            stages=load_completed_pulse_stages(second_plan,manifest,snapshot)
            self.assertEqual([u['is_complete'] for u in stages['replay_partial_units']],[False,True])
    def test_materializes_disjoint_original_id_batches_without_native_payload_reads(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,pa,seed=fixture(root)
            original=Path.open
            def no_pa(path,*args,**kwargs):
                if path.suffix.lower() in (".pa",".pa0",".iob"):
                    raise AssertionError("materializer accessed a native payload")
                return original(path,*args,**kwargs)
            with patch.object(Path,"open",no_pa):
                tasks=materialize_simion_batches(plan,root/"batches",[[7],[41]],field_pa=pa,code_root=ROOT,seed_iob=seed)
            self.assertEqual([a["particle_ids"] for a in tasks],[[7],[41]])
            self.assertEqual(tasks[0]["original_mother_particle_ids"],[7,41])
            for task in tasks:
                self.assertEqual(task["field_pa"],str(pa.resolve()))
                self.assertFalse(Path(task["paths"]["paired_pulse.iob"]).exists())
                text=Path(task["paths"]["paired_pulse.lua"]).read_text()
                self.assertIn("single_flight_time_origin_us={10}",text)
                self.assertIn("single_flight_restore_source_velocity",text)
                self.assertNotIn("fast_adjust",text.lower())
                self.assertEqual(Path(task["paths"]["paired_pulse.fly2"]).read_text().count("standard_beam"),1)
                self.assertEqual(task["clock_epoch_id"],"fixture_epoch")
            with self.assertRaisesRegex(ValueError,"disjoint"):
                materialize_simion_batches(plan,root/"bad",[[7],[7]],field_pa=pa,code_root=ROOT,seed_iob=seed)
            with self.assertRaisesRegex(ValueError,"baseline"):
                materialize_simion_batches(plan,root/"wrong",[[7]],field_pa=root/"other.pa",code_root=ROOT,seed_iob=seed)

    def test_materializes_only_the_explicit_frozen_native_path_helper_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plan, pa, seed = fixture(root)
            code = root/"frozen"
            shared = Path("src/msplatform/execution/resources/native_run_path.lua")
            adapters = Path("src/msplatform/adapters/simion/resources")
            for name in ("voltage_waveforms.lua", "pulse_timing_hook.lua", "paired_accelerator_pulse.lua"):
                target = code/adapters/name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT/adapters/name).read_bytes())
            (code/adapters/shared.name).write_bytes((ROOT/shared).read_bytes())
            with self.assertRaisesRegex(FileNotFoundError, "frozen native run path helper"):
                materialize_simion_batches(plan, root/"reject", [[7]], field_pa=pa, code_root=code, seed_iob=seed)
            self.assertFalse((root/"reject").exists())

            helper = code/shared
            helper.parent.mkdir(parents=True)
            helper.write_bytes((ROOT/shared).read_bytes() + b"\n-- frozen native path authority\n")
            tasks = materialize_simion_batches(plan, root/"accept", [[7]], field_pa=pa, code_root=code, seed_iob=seed)
            wrapper = Path(tasks[0]["paths"]["build_iob.lua"]).read_bytes()
            embedded = helper.read_text(encoding="utf-8-sig").encode("utf-8")
            self.assertTrue(wrapper.startswith(b"local native_path=(function()\n" + embedded + b"\nend)()\n"))

    def test_changed_source6d_is_rejected_without_adjusting_or_recropping(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,pa,seed=fixture(root)
            from msplatform.io.paired_pulse_source_table import read_source_table, write_source_table
            contents=json.loads(plan.read_text());record=contents['source_table']
            scope=dict(frame_id=contents['frame_id'],clock_epoch_id=contents['clock_epoch_id'],source_time_us=contents['source_time_us'])
            rows=read_source_table(record,expected_particle_ids=contents['selected_particle_ids'],**scope)
            source=root/'source.parquet';original=source.read_bytes();source.write_bytes(original+b'x')
            with self.assertRaises(AssertionError):
                materialize_simion_batches(plan,root/"batch",[[7]],field_pa=pa,code_root=ROOT,seed_iob=seed)
            source.unlink();rows[0]['vx_m_per_s']=1251.
            contents['source_table']=write_source_table(source,rows,**scope)
            plan.write_text(json.dumps(contents),encoding='utf8')
            with self.assertRaisesRegex(ValueError,"source 6D"):
                materialize_simion_batches(plan,root/"batch",[[7]],field_pa=pa,code_root=ROOT,seed_iob=seed)

    @unittest.skipUnless(LUA.is_file(),"standalone Lua unavailable")
    def test_real_lua_adapter_callbacks_keep_edges_clock_identity_and_raw_terminals(self):
        result=subprocess.run([str(LUA),str(ROOT/"tests/components/single_reflection_oa_tof_mass_analyzer/simion/test_paired_accelerator_pulse.lua"),
            str(ADAPTER),str(ROOT/"src/msplatform/adapters/simion/resources/voltage_waveforms.lua"),str(ROOT/"src/msplatform/adapters/simion/resources/pulse_timing_hook.lua")],
            cwd=ROOT,capture_output=True,text=True,check=False,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn("PAIRED_ACCELERATOR_PULSE_CALLBACK_FIXTURE=PASS",result.stdout)

    @unittest.skipUnless(LUA.is_file(),"standalone Lua unavailable")
    def test_generated_program_emits_two_fly_evidence_without_overwriting_assets(self):
        for quality in (19,-500,-1,0,1,500):
            with self.subTest(quality=quality):
                with tempfile.TemporaryDirectory() as temp:
                    root=Path(temp);plan,pa,seed=fixture(root)
                    document=json.loads(plan.read_text());document["numerics"]["simion_trajectory_quality"]=quality;plan.write_text(json.dumps(document))
                    task=materialize_simion_batches(plan,root/"batch",[[41,7]],field_pa=pa,code_root=ROOT,seed_iob=seed)[0]
                    harness=root/"program_harness.lua"
                    harness.write_text(r'''simion={wb={instances={}}};segment={}
        function simion.workbench_program() end
        local pa={path=arg[2],potential_type='electric',nx=10,ny=11,nz=12,dx_mm=.5,dy_mm=1,dz_mm=.05}
        function pa:inside_vc() return true end
        function pa:field_vc() return 2,-3,4 end
        local item={pa=pa,x=-1,y=-5,z=-2,az=0,el=0,rt=0,scale=1}
        function item:wb_to_pa_coords(x,y,z) return (x+1)/.5,y+5,(z+2)/.05 end
        simion.wb.instances[1]=item
        dofile(arg[1]);sim_trajectory_quality=-1;segment.load();assert(sim_trajectory_quality==tonumber(arg[3]))
        for fly=1,2 do
        sim_trajectory_quality=-1;segment.initialize_run();assert(sim_trajectory_quality==tonumber(arg[3]))
        for i=1,2 do
         ion_number=i;ion_instance=1;ion_time_of_flight=0;ion_splat=0
         ion_px_mm,ion_py_mm,ion_pz_mm=0,0,0;ion_vx_mm,ion_vy_mm,ion_vz_mm=0,0,0
         segment.initialize();assert(ion_vx_mm==1.25 and ion_vy_mm==-.5 and ion_vz_mm==2)
         segment.efield_adjust();assert(ion_dvoltsx_gu==-2)
         for elapsed=1,3 do ion_time_of_flight=elapsed;segment.other_actions() end
         assert(ion_splat==1)
         ion_splat=nil
         setmetatable(_G,{__index=function(_,key) if key=='ion_splat' then error('terminate must not read ion_splat') end end})
         segment.terminate()
         setmetatable(_G,nil)
        end
        segment.terminate_run()
        end
        print('GENERATED_PULSE_PROGRAM_FIXTURE=PASS')
        ''',encoding="utf-8")
                    result=subprocess.run([str(LUA),str(harness),task["paths"]["paired_pulse.lua"],str(pa),str(quality)],cwd=root,capture_output=True,text=True,timeout=20,check=False)
                    self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                    payloads=[line[len(ROW_PREFIX):] for line in result.stdout.splitlines() if line.startswith(ROW_PREFIX)]
                    rows=list(csv.DictReader(io.StringIO(",".join(COLUMNS)+"\n"+"\n".join(payloads))))
                    self.assertEqual(rows[:len(rows)//2],rows[len(rows)//2:])
                    self.assertFalse(list(root.rglob("paired_pulse_particles.csv")))
                    sources=[a for a in rows if a["event"]=="source_state"]
                    self.assertEqual([int(a["particle_id"]) for a in sources],[41,7,41,7])
                    self.assertEqual([float(a["instrument_time_us"]) for a in sources],[10.,10.,10.,10.])
                    self.assertEqual([float(a["original_birth_time_us"]) for a in sources],[.041,.007,.041,.007])
                    self.assertEqual(len([a for a in rows if a["event"]=="observation"]),16)
                    self.assertTrue(all(a["terminal_reason"]=="observation_window_complete" for a in rows if a["event"]=="terminal"))
                    self.assertTrue(all(a["solver_raw_status"]=="" for a in rows if a["event"]=="terminal"))

    @unittest.skipUnless(LUA.is_file(),"standalone Lua unavailable")
    def test_materialized_iob_task_builds_and_reopens_one_slot_preserving_companions(self):
        for quality in (19,-500,-1,0,1,500):
            with self.subTest(quality=quality):
                with tempfile.TemporaryDirectory() as temp:
                    root=Path(temp);plan,pa,seed=fixture(root)
                    document=json.loads(plan.read_text());document["numerics"]["simion_trajectory_quality"]=quality;plan.write_text(json.dumps(document))
                    task=materialize_simion_batches(plan,root/"batch",[[41,7]],field_pa=pa,code_root=ROOT,seed_iob=seed)[0]
                    program=Path(task["paths"]["paired_pulse.lua"]);fly=Path(task["paths"]["paired_pulse.fly2"])
                    before=[program.read_bytes(),fly.read_bytes()]
                    harness=root/"iob_harness.lua"
                    harness.write_text(r'''-- Simulated API object behavior only; no native IOB/PA data.
        local original_args=arg
        local s=dofile(original_args[2])
        local pa={path=s.field_pa,nx=10,ny=11,nz=12,dx_mm=.5,dy_mm=1,dz_mm=.05}
        function pa:load() self.path=self.filename end
        local item={pa=pa}
        function item:_debug_update_size() end
        simion={wb={instances={item}}}
        function simion.command() end
        function simion.wb:load_particles(path) assert(path==s.fly2) end
        function simion.wb:save(path)
         local f=assert(io.open(path,'w'));f:write('INERT IOB API FIXTURE');f:close()
         for _,companion in ipairs({s.program,s.fly2}) do
          f=assert(io.open(companion,'w'));f:write('seed overwritten companion');f:close()
         end
        end
        -- A separate command context has no Program reserved-variable value.
        assert(sim_trajectory_quality==nil)
        arg={original_args[2],'build'};dofile(original_args[1])
        assert(sim_trajectory_quality==nil,'builder wrote a command-context quality')
        arg={original_args[2],'verify'};dofile(original_args[1])
        assert(sim_trajectory_quality==nil,'verifier covered a missing saved quality by writing it')
        ''',encoding="utf-8")
                    result=subprocess.run([str(LUA),str(harness),task["paths"]["build_iob.lua"],task["paths"]["build_spec.lua"]],
                                          cwd=ROOT,capture_output=True,text=True,check=False,timeout=20)
                    self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                    self.assertIn("PAIRED_ACCELERATOR_PULSE_IOB_VERIFY=PASS",result.stdout)
                    self.assertEqual([program.read_bytes(),fly.read_bytes()],before)
                    # Wrong frozen Program quality is refused even though command-global Q is absent.
                    program.write_text(program.read_text().replace(f"trajectory_quality={quality},maximum_step_us", f"trajectory_quality={quality+1},maximum_step_us"))
                    rejected=subprocess.run([str(LUA),str(harness),task["paths"]["build_iob.lua"],task["paths"]["build_spec.lua"]],
                        cwd=ROOT,capture_output=True,text=True,check=False,timeout=20)
                    self.assertNotEqual(rejected.returncode,0)
                    self.assertIn("frozen OA Program trajectory quality differs",rejected.stderr)

    def test_public_dispatch_and_retained_observed_case_reuse_exact_controls(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,pa,seed=fixture(root)
            request=prepare_dispatch_request(root,plan,ROOT,pa)["request"]
            dispatch=plan_simion_dispatch(request,[],available_memory_bytes=40*1024**3,total_physical_memory_bytes=48*1024**3,logical_processors=16)
            self.assertEqual(dispatch["role"],"simion_repository_dispatch_plan")
            self.assertEqual(request["field_kind"],"electrostatic")
            full=plan_single_wave_batches(2,2)
            partial={**full,"batch_count":1,"batches":full["batches"][:1],"coverage":"initial_observation_only"}
            first=materialize_batches(root,plan,partial,code_root=ROOT,field_pa=pa,seed_iob=seed)
            control=Path(first["batches"][0]["paths"]["paired_pulse.lua"])
            before=control.read_bytes()
            complete=materialize_batches(root,plan,full,code_root=ROOT,field_pa=pa,seed_iob=seed)
            self.assertEqual([c["expected_particle_ids"] for c in complete["batches"]],[[41],[7]])
            self.assertEqual(complete["pending_particle_ids"],[])
            self.assertIsNone(complete["gui_case"])
            self.assertEqual(control.read_bytes(),before)
            self.assertEqual(complete["batches"][0]["fly_arguments"][:3],["--nogui","--noprompt","fly"])
            control.write_text("tampered prepared Program")
            with self.assertRaisesRegex(AssertionError,"byte count|SHA-256"):
                materialize_batches(root,plan,full,code_root=ROOT,field_pa=pa,seed_iob=seed)

    def test_comsol_task_canonical_saved_model_branch_is_export_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,_,_=fixture(root)
            saved=root/"saved particle.mph"
            with tempfile.TemporaryDirectory() as work:
                tasks=materialize_comsol_task(plan,root/"comsol",ROOT,saved_particle_model=saved,
                    private_work=Path(work).resolve())
            text=Path(tasks["matlab"]).read_text()
            self.assertIn(saved.resolve().as_posix(),text)
            self.assertIn("run_paired_accelerator_pulse(",text)
            self.assertIn((ROOT/"src/msplatform/adapters/comsol/matlab").as_posix(),text)
            self.assertNotIn(".run",text)
            self.assertFalse(saved.exists())

    @staticmethod
    def native_protocol_log(path: Path, ids: list[int], *, changed: bool=False) -> None:
        """Inert protocol fixture, never a native particle or field assertion."""
        lines=[]
        for index,pid in enumerate(ids,1):
            for event,time in [("source_state",10.),("observation",10.),("observation",11.),("observation",12.),("observation",13.),("terminal",13.)]:
                row=dict(particle_id=pid,native_particle_index=index,event=event,instrument_time_us=time,
                    requested_time_us="" if event=="terminal" else time,x_mm=.5 if changed and event=="observation" else 0.,y_mm=0.,z_mm=0.,
                    vx_m_per_s=1250.,vy_m_per_s=-500.,vz_m_per_s=2000.,state_present=1,
                    solver_raw_status="" if event=="terminal" else 0,original_birth_time_us=.041 if pid==41 else .007,
                    terminal_reason="observation_window_complete" if event=="terminal" else "")
                lines.append(ROW_PREFIX+",".join(str(row[k]) for k in COLUMNS))
        lines.extend([f"PAIRED_ACCELERATOR_PULSE_CALLBACKS_COMPLETE particles={len(ids)}",f"status,Fly completed. {len(ids)} splats, 1.25 seconds"])
        path.parent.mkdir(parents=True,exist_ok=True);path.write_text("\n".join(lines)+"\n")

    def test_stdout_collector_preserves_baseline_and_rejects_changed_replay(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,pa,seed=fixture(root)
            work=materialize_batches(root,plan,plan_single_wave_batches(2,2),code_root=ROOT,field_pa=pa,seed_iob=seed)
            for case in work["batches"]:
                self.native_protocol_log(Path(case["stdout"]),case["expected_particle_ids"])
                case["default_replay_stdout"]=str(root/f"logs/replay.{case['index']}.log")
                self.native_protocol_log(Path(case["default_replay_stdout"]),case["expected_particle_ids"])
            receipt=root/"workbench.json";receipt.write_text(json.dumps(work))
            log=Path(work["batches"][0]["stdout"]);valid=log.read_text()
            for invalid in (valid.replace("Fly completed. 1 splats", "Fly completed. 2 splats"),
                            valid.replace("CALLBACKS_COMPLETE particles=1", "CALLBACKS_COMPLETE particles=2")):
                log.write_text(invalid)
                with self.assertRaisesRegex(ValueError,"completion does not cover the explicit batch"):
                    collect_simion_batches(plan,receipt,root)
                self.assertFalse((root/"results/simion_pulse_baseline.parquet").exists())
            log.write_text(valid)
            baseline=collect_simion_batches(plan,receipt,root)
            self.assertFalse((root/'results/simion_pulse_baseline.csv').exists())
            original=Path(baseline["samples"]["path"]).read_bytes()
            replay=collect_simion_batches(plan,receipt,root,phase="default_replay")
            self.assertTrue(replay["passed"])
            self.assertEqual(Path(baseline["samples"]["path"]).read_bytes(),original)
            # A second run uses fresh output ownership; changed physics cannot pass parity.
            other=root/"changed";other.mkdir();(other/"results").mkdir()
            shutil.copyfile(root/"results/simion_pulse_baseline.parquet",other/"results/simion_pulse_baseline.parquet")
            shutil.copyfile(root/"results/simion_pulse_baseline.json",other/"results/simion_pulse_baseline.json")
            for case in work["batches"]:
                self.native_protocol_log(Path(case["default_replay_stdout"]),case["expected_particle_ids"],changed=True)
            with self.assertRaisesRegex(ValueError,"replay differs"):
                collect_simion_batches(plan,receipt,other,phase="default_replay")
            self.assertTrue((other/"results/simion_pulse_replay_comparison.json").is_file())

    @staticmethod
    def publish(root: Path, plan: Path, *, status="failed",extra_inputs=None) -> tuple[Path,Path]:
        config=root/"run_config.json"
        config.write_text(json.dumps(dict(schema_version=1,project="instrument_assembly",mode="paired_accelerator_pulse",
            run_id="20261026_060000__test__python__pulse-recovery",inputs=dict(plan=str(plan),source=str(root/"source.parquet"),static=str(root/"static.json"),**(extra_inputs or {})))))
        outputs=[p for folder in ("results","logs","simion","comsol") for p in (root/folder).rglob("*") if p.is_file()]
        manifest=root/"run_manifest.json";manifest.write_text(json.dumps(build_run_manifest(config,status,output_paths=outputs, retention_api=_manifest_retention_api)))
        snapshot=root/"snapshot.json";shutil.copyfile(manifest,snapshot)
        return manifest,snapshot

    @staticmethod
    def saved_particle(root: Path,plan: Path) -> Path:
        (root/"comsol").mkdir()
        model=root/"comsol/paired_accelerator_pulse.mph";model.write_bytes(b"INERT MODEL IDENTITY NOT A NATIVE SOLUTION")
        (root/"comsol/paired_pulse_solution.json").write_text(json.dumps(dict(schema_version=1,role="paired_accelerator_pulse_solution",status="solved_saved",solution_tag="sol_pulse",plan_path=str(plan),model_path=str(model))))
        return model

    def saved_simion(self,root: Path,plan: Path,pa: Path,seed: Path, *, completed=(1,2),baseline=True,replay=True) -> dict:
        # Inert public fixed-dispatch and native protocol fixtures; no native solve.
        partition=plan_single_wave_batches(2,2)
        dispatch=dict(schema_version=3,role="simion_repository_dispatch_plan",particle_count=2,
            waves=[dict(coverage="complete_population",batches=partition["batches"])])
        work=materialize_batches(root,plan,dispatch,code_root=ROOT,field_pa=pa,seed_iob=seed)
        (root/"results").mkdir(exist_ok=True)
        (root/"results/pulse.dispatch_plan.json").write_text(json.dumps(dispatch))
        for case in work["batches"]:
            if case["index"] not in completed:
                continue
            iob=Path(case["iob_path"]);iob.write_bytes(b"INERT SAVED IOB PROTOCOL FIXTURE")
            case["control_records"].append(file_record(iob))
            reopened=root/f"logs/reopen.{case['index']}.log";reopened.parent.mkdir(exist_ok=True)
            reopened.write_text("PAIRED_ACCELERATOR_PULSE_IOB_VERIFY=PASS fixture-only\n")
            case["iob_reopen_record"]=file_record(reopened)
            self.native_protocol_log(Path(case["stdout"]),case["expected_particle_ids"])
            completion=root/'results/frontend_batch_completion/pulse'/f"{case['case_id']}.json"
            completion.parent.mkdir(parents=True,exist_ok=True)
            completion.write_text(json.dumps(dict(schema_version=1,role='frontend_batch_natural_completion',
                phase='pulse',case_id=case['case_id'],exit_code=0,natural_exit=True,stdout_relative_path=str(Path(case['stdout']).relative_to(root)),
                count=case['count'],source_row_range=case['source_row_range'])))
            case["default_replay_stdout"]=str(root/f"logs/replay.{case['index']}.log")
            if replay:
                self.native_protocol_log(Path(case["default_replay_stdout"]),case["expected_particle_ids"])
                completion=root/'results/frontend_batch_completion/pulse_replay'/f"{case['case_id']}.json"
                completion.parent.mkdir(parents=True,exist_ok=True)
                completion.write_text(json.dumps(dict(schema_version=1,role='frontend_batch_natural_completion',
                    phase='pulse_replay',case_id=case['case_id'],exit_code=0,natural_exit=True,
                    stdout_relative_path=str(Path(case['default_replay_stdout']).relative_to(root)),count=case['count'],source_row_range=case['source_row_range'])))
        receipt=root/"results/pulse_workbench.json";receipt.write_text(json.dumps(work))
        if baseline:
            collect_simion_batches(plan,receipt,root)
        if replay:
            collect_simion_batches(plan,receipt,root,phase="default_replay")
        return work

    def test_recorded_csv_observations_do_not_become_a_current_table(self):
        from msplatform.results.paired_pulse_observations import read_historical_csv

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan, pa, seed = fixture(root)
            self.saved_simion(root, plan, pa, seed, replay=False)
            receipt = root / 'results/simion_pulse_baseline.json'
            record = json.loads(receipt.read_text())
            observations = read_observations(record['samples'])
            legacy = root / 'results/simion_pulse_baseline.csv'
            with legacy.open('x', encoding='utf8', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=COLUMNS)
                writer.writeheader()
                writer.writerows(observations)
            original = legacy.read_bytes()
            record.update(schema_version=1, samples=file_record(legacy))
            receipt.write_text(json.dumps(record), encoding='utf8')
            manifest, snapshot = self.publish(root, plan)
            recovered = load_completed_pulse_stages(plan, manifest, snapshot)
            self.assertIsNone(recovered['simion_baseline'])
            self.assertEqual(len(recovered['partial_units']), 2)
            self.assertTrue(all(unit['is_complete'] for unit in recovered['partial_units']))
            self.assertEqual(len(read_historical_csv(record['samples'])), len(observations))
            self.assertEqual(legacy.read_bytes(), original)

    def test_saved_particle_stage_is_metadata_only_and_dependency_projected(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,_,_=fixture(root)
            model=self.saved_particle(root,plan)
            manifest,snapshot=self.publish(root,plan)
            original=Path.open
            def no_native(path,*args,**kwargs):
                if path.suffix.lower() in (".mph",".pa"):
                    raise AssertionError("metadata loader opened a native payload")
                return original(path,*args,**kwargs)
            with patch.object(Path,"open",no_native):
                result=load_completed_pulse_stages(plan,manifest,snapshot)
            self.assertEqual(result["particle_model"]["path"],str(model))
            self.assertIsNone(result["simion_baseline"]);self.assertIsNone(result["simion_replay"])
            # A changed solve tolerance invalidates only CPT, while TQual is unrelated.
            document=json.loads(plan.read_text());document["numerics"]["maximum_step_us"]*=2
            changed=root/"changed_plan.json";changed.write_text(json.dumps(document))
            self.assertIsNone(load_completed_pulse_stages(changed,manifest,snapshot)["particle_model"])
            document=json.loads(plan.read_text());document["numerics"]["simion_trajectory_quality"]=20
            changed.write_text(json.dumps(document))
            self.assertEqual(load_completed_pulse_stages(changed,manifest,snapshot)["particle_model"]["path"],str(model))
            # ES model is authoritative; SIMION raster/audit metadata does not re-solve CPT.
            static=root/"changed_static.json";static.write_text(json.dumps(dict(audit_label="changed",raster_cell_mm=.25)))
            document["static_plan"]=file_record(static);changed.write_text(json.dumps(document))
            self.assertIsNotNone(load_completed_pulse_stages(changed,manifest,snapshot)["particle_model"])
            tampered=json.loads(snapshot.read_text());tampered["status"]="success";snapshot.write_text(json.dumps(tampered))
            with self.assertRaisesRegex(ValueError,"snapshot identity"):
                load_completed_pulse_stages(plan,manifest,snapshot)

    def test_independent_completed_stages_and_backend_dependencies(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,pa,seed=fixture(root)
            self.saved_simion(root,plan,pa,seed,replay=False)
            manifest,snapshot=self.publish(root,plan)
            baseline=load_completed_pulse_stages(plan,manifest,snapshot)
            self.assertIsNotNone(baseline["simion_baseline"])
            self.assertIsNone(baseline["simion_replay"]);self.assertIsNone(baseline["particle_model"])
            self.assertEqual(baseline["simion_baseline"]["field"]["path"],str(pa))
            # Only replay remains: append its actual protocol fixture and collection.
            work=json.loads((root/"results/pulse_workbench.json").read_text())
            for case in work["batches"]:
                self.native_protocol_log(Path(case["default_replay_stdout"]),case["expected_particle_ids"])
                completion=root/'results/frontend_batch_completion/pulse_replay'/f"{case['case_id']}.json"
                completion.parent.mkdir(parents=True,exist_ok=True)
                completion.write_text(json.dumps(dict(schema_version=1,role='frontend_batch_natural_completion',
                    phase='pulse_replay',case_id=case['case_id'],exit_code=0,natural_exit=True,
                    stdout_relative_path=str(Path(case['default_replay_stdout']).relative_to(root)),
                    count=case['count'],source_row_range=case['source_row_range'])))
            collect_simion_batches(plan,root/"results/pulse_workbench.json",root,phase="default_replay")
            manifest,snapshot=self.publish(root,plan)
            both=load_completed_pulse_stages(plan,manifest,snapshot)
            self.assertIsNotNone(both["simion_replay"]);self.assertIsNone(both["particle_model"])
            model=self.saved_particle(root,plan);manifest,snapshot=self.publish(root,plan,status="success")
            self.assertEqual(load_completed_pulse_stages(plan,manifest,snapshot)["particle_model"]["path"],str(model))
            newer=root/"new_current_asset";newer.mkdir()
            new_pa=newer/"paired_static_on.pa";new_pa.write_bytes(b"DIFFERENT INERT PA IDENTITY")
            new_proof=newer/"verification.json";new_proof.write_text('{}')
            publication=root/"new_field_source.json";publication.write_text(json.dumps(dict(status="success",asset_id="different-current-asset",cache_key="different-key",
                field_record=file_record(new_pa,"solver_native_binary"),cache_verification_record=file_record(new_proof))))
            updated=json.loads(plan.read_text());updated["input_records"]["simion_field_source"]=file_record(publication)
            changed=root/"new_field_plan.json";changed.write_text(json.dumps(updated))
            reused=load_completed_pulse_stages(changed,manifest,snapshot)
            self.assertIsNone(reused["simion_baseline"]);self.assertIsNone(reused["simion_replay"])
            self.assertEqual(reused["particle_model"]["path"],str(model))
            updated=json.loads(plan.read_text());updated["numerics"]["relative_tolerance"]*=.1;changed.write_text(json.dumps(updated))
            reused=load_completed_pulse_stages(changed,manifest,snapshot)
            self.assertIsNone(reused["particle_model"]);self.assertIsNotNone(reused["simion_replay"])
            updated=json.loads(plan.read_text());updated["numerics"]["simion_trajectory_quality"]=20;changed.write_text(json.dumps(updated))
            reused=load_completed_pulse_stages(changed,manifest,snapshot)
            self.assertIsNotNone(reused["particle_model"]);self.assertIsNone(reused["simion_baseline"])
            broken=json.loads(manifest.read_text());broken["outputs"]=[r for r in broken["outputs"] if Path(r["path"]).name!="simion_pulse_baseline.parquet"]
            manifest.write_text(json.dumps(broken));shutil.copyfile(manifest,snapshot)
            with self.assertRaisesRegex(ValueError,"not manifest-bound"):
                load_completed_pulse_stages(plan,manifest,snapshot)

    def test_partial_units_use_existing_public_whole_unit_continuation(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,pa,seed=fixture(root)
            work=self.saved_simion(root,plan,pa,seed,completed=(2,),baseline=False,replay=False)
            manifest,snapshot=self.publish(root,plan)
            stages=load_completed_pulse_stages(plan,manifest,snapshot)
            self.assertEqual([r["is_complete"] for r in stages["partial_units"]],[False,True])
            new=root/"new_run";new.mkdir()
            resumed=materialize_simion_continuation(plan,new,stages,code_root=ROOT,field_pa=pa,seed_iob=seed)
            continuation=json.loads(Path(resumed["continuation_plan_path"]).read_text())
            self.assertEqual([r["action"] for r in continuation["units"]],["replay","reuse"])
            reused=resumed['workbench']['batches'][1]
            self.assertEqual({k:v for k,v in reused.items() if k!='continuation_source'},work['batches'][1])
            self.assertEqual(reused['continuation_source'],continuation['units'][1])
            self.assertTrue(Path(resumed["workbench"]["batches"][0]["paths"]["paired_pulse.lua"]).is_relative_to(new))
            self.assertFalse((new/"simion/pulse/batch_0002").exists())
            # Completed native proof may not silently become an incomplete unit.
            Path(work["batches"][1]["iob_reopen_record"]["path"]).write_text("tampered proof")
            with self.assertRaises((AssertionError,ValueError)):
                load_completed_pulse_stages(plan,manifest,snapshot)

    def test_original_particle_source_is_flat_across_export_consumer_and_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);producer=root/"producer";producer.mkdir()
            plan,_,_=fixture(producer);model=self.saved_particle(producer,plan)
            manifest,snapshot=self.publish(producer,plan)
            first=load_completed_pulse_stages(plan,manifest,snapshot)
            consumer=root/"export_consumer";consumer.mkdir();current,_,_=fixture(consumer, selected_trajectory=plan)
            # Equal field/source science, different owned plan and result paths.
            (consumer/"inputs").mkdir()
            receipt=consumer/"inputs/completed_pulse_stages.json";receipt.write_text(json.dumps(first))
            (consumer/"comsol").mkdir()
            particles=consumer/"comsol/paired_pulse_particles.csv";particles.write_text("INERT EXPORT PROTOCOL FIXTURE\n")
            initial=consumer/"comsol/paired_pulse_initial.csv";initial.write_text("INERT INITIAL PROTOCOL FIXTURE\n")
            facts=consumer/"comsol/paired_pulse_native_facts.json"
            facts.write_text(json.dumps(dict(schema_version=1,role="paired_accelerator_pulse_native_facts",plan_path=str(current),model_path=str(model),initial_complete=True,particle_count=2,observation_count=4,actual_observation_times_us=[10.,11.,12.,13.])))
            next_manifest,next_snapshot=self.publish(consumer,current,extra_inputs=dict(completed_stages=str(receipt)))
            original=Path.open
            def no_native(path,*args,**kwargs):
                if path.suffix.lower() in (".mph",".pa"):
                    raise AssertionError("recovery opened a native payload")
                return original(path,*args,**kwargs)
            with patch.object(Path,"open",no_native):
                restored=load_completed_pulse_stages(current,next_manifest,next_snapshot)
            self.assertEqual(restored["particle_model"]["path"],str(model))
            self.assertEqual(restored["particle_source"],first["particle_source"])
            self.assertEqual(restored["particle_exports"]["particles"]["path"],str(particles))
            # Another analysis-only consumer carries the original producer directly.
            analysis=root/"analysis_consumer";analysis.mkdir();third,_,_=fixture(analysis, selected_trajectory=plan)
            (analysis/"inputs").mkdir();carried=analysis/"inputs/completed_pulse_stages.json";carried.write_text(json.dumps(restored))
            (analysis/"comsol").mkdir()
            for item in (particles,initial,facts):shutil.copyfile(item,analysis/"comsol"/item.name)
            third_manifest,third_snapshot=self.publish(analysis,third,extra_inputs=dict(completed_stages=str(carried),export_plan=str(current)))
            with patch.object(Path,"open",no_native):
                final=load_completed_pulse_stages(third,third_manifest,third_snapshot)
            self.assertEqual(final["particle_source"]["producer_manifest"]["path"],str(manifest))
            self.assertIsNotNone(final["particle_exports"])
            # A declared completed export with lost binding must fail, not Compute.
            broken=json.loads(third_manifest.read_text());broken["outputs"]=[r for r in broken["outputs"] if Path(r["path"]).name!="paired_pulse_initial.csv"]
            third_manifest.write_text(json.dumps(broken));shutil.copyfile(third_manifest,third_snapshot)
            with self.assertRaisesRegex(ValueError,"not manifest-bound"):
                load_completed_pulse_stages(third,third_manifest,third_snapshot)

    def test_current_typed_comsol_export_reopens_without_initial_duplicate(self):
        from msplatform.adapters.comsol.paired_pulse import publish_comsol_observations
        from msplatform.io.paired_pulse_comsol_table import COLUMNS, FILENAME

        with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryDirectory() as work:
            root = Path(temp)
            plan_path, _, _ = fixture(root)
            plan = json.loads(plan_path.read_text())
            model = self.saved_particle(root, plan_path)
            (root/'logs').mkdir(exist_ok=True)
            output=root/'comsol'
            scratch=Path(work).resolve()
            materialize_comsol_task(plan_path, output, ROOT, saved_particle_model=model, private_work=scratch)
            wire = scratch/'pulse-cpt-wire.csv'
            with wire.open('w', newline='', encoding='utf-8') as stream:
                writer = csv.writer(stream)
                writer.writerow(COLUMNS)
                for idx,pid in enumerate(plan['selected_particle_ids'], 1):
                    for time in plan['observation_times_us']:
                        writer.writerow([pid,idx,time,0,0,0,1250,-500,2000,1,1,'NaN'])
            facts_path = output/'paired_pulse_native_facts.json'
            facts_path.write_text(json.dumps(dict(schema_version=1, role='paired_accelerator_pulse_native_facts',
                plan_path=str(plan_path), model_path=str(model), initial_complete=True, particle_count=2,
                observation_count=4, actual_observation_times_us=plan['observation_times_us'])), encoding='utf-8')
            completion=root/'launcher.json'
            receipt=dict(role='comsol_launcher_completion',schema_version=1,run_id='case',
                operations=[dict(operation_id='launcher-attempt-1',observation=dict(exit_confirmed=False,
                    returncode=0,process_id=321,process_started_at_utc_ticks=12345678))],
                host_release=dict(inherited=False,token='lease',result=dict(status='released',token='lease'),error=None))
            completion.write_text(json.dumps(receipt), encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'observation lacks'):
                publish_comsol_observations(plan_path,scratch,output,completion,'case')
            self.assertTrue(wire.is_file())
            self.assertFalse((output/FILENAME).exists())
            receipt['operations'][0]['observation']['exit_confirmed']=True
            completion.write_text(json.dumps(receipt), encoding='utf-8')
            published = publish_comsol_observations(plan_path,scratch,output,completion,'case')
            self.assertTrue(wire.is_file())  # Store, not the native leaf, owns disposal.
            self.assertEqual(Path(published['path']).name, FILENAME)
            self.assertEqual(list((root/'comsol').glob('*.csv')), [])
            manifest,snapshot = self.publish(root,plan_path)
            restored = load_completed_pulse_stages(plan_path,manifest,snapshot)
            self.assertEqual(restored['particle_exports']['format'], 'parquet')
            self.assertEqual(restored['particle_exports']['particles']['sha256'], published['sha256'])
            self.assertNotIn('initial', restored['particle_exports'])
            from msplatform.applications.paired_accelerator_pulse import adopt_phase
            for release in ('current', 'historical'):
                consumer = root/release
                (consumer/'inputs').mkdir(parents=True)
                (consumer/'run_config.json').write_text('{"inputs":{}}',encoding='utf-8')
                carried = copy.deepcopy(restored)
                if release=='historical':
                    historical = root/'historical-input'
                    historical.mkdir()
                    full, initial = historical/'full.csv', historical/'initial.csv'
                    for file, times in ((full,plan['observation_times_us']), (initial,[plan['source_time_us']])):
                        with file.open('w',newline='',encoding='utf-8') as stream:
                            writer=csv.writer(stream);writer.writerow(COLUMNS)
                            for idx,pid in enumerate(plan['selected_particle_ids'],1):
                                for time in times: writer.writerow([pid,idx,time,0,0,0,1250,-500,2000,1,1,'NaN'])
                    historical_facts=historical/'facts.json'
                    document=json.loads(facts_path.read_text())
                    del document['observation_table']
                    document['schema_version']=1
                    historical_facts.write_text(json.dumps(document),encoding='utf-8')
                    from msplatform.io.paired_pulse_source_table import read_source_table
                    source_rows=read_source_table(plan['source_table'],frame_id=plan['frame_id'],clock_epoch_id=plan['clock_epoch_id'],source_time_us=plan['source_time_us'],expected_particle_ids=plan['selected_particle_ids'])
                    historical_source=historical/'source.csv'
                    with historical_source.open('w',newline='',encoding='utf8') as stream:
                        writer=csv.DictWriter(stream,fieldnames=list(source_rows[0]));writer.writeheader();writer.writerows(source_rows)
                    historical_plan=historical/'plan.json'; old_plan=copy.deepcopy(plan)
                    old_plan['schema_version']=2;old_plan.pop('source_table');old_plan['source_csv']=file_record(historical_source)
                    historical_plan.write_text(json.dumps(old_plan),encoding='utf8')
                    carried['particle_exports']=dict(format='historical_csv', particles=file_record(full),
                        initial=file_record(initial), native_facts=file_record(historical_facts), plan=file_record(historical_plan))
                    input_before={path:path.read_bytes() for path in (full,initial,historical_facts)}
                (consumer/'inputs/completed_pulse_stages.json').write_text(json.dumps(carried),encoding='utf-8')
                authority=dict(adopt=True,phase='comsol',run_directory=str(consumer))
                with patch.dict(os.environ,{'MASS_SPECTROMETRY_PAIRED_PULSE_PHASE_SPEC': str(consumer/'spec.json')}), \
                     patch('msplatform.execution.paired_pulse_worker.authenticate_phase',return_value=authority):
                    self.assertFalse(adopt_phase(consumer,'comsol')['native_executed'])
                copied=consumer/'comsol'/FILENAME
                self.assertEqual(copied.read_bytes(), Path(published['path']).read_bytes())
                self.assertEqual(list((consumer/'comsol').glob('*.csv')), [])
                if release=='historical':
                    self.assertEqual({p:p.read_bytes() for p in input_before}, input_before)
            facts = json.loads(facts_path.read_text())
            facts['observation_table']['sha256'] = '0'*64
            facts_path.write_text(json.dumps(facts),encoding='utf-8')
            manifest,snapshot = self.publish(root,plan_path)
            with self.assertRaisesRegex(ValueError,'bytes differ from native facts'):
                load_completed_pulse_stages(plan_path,manifest,snapshot)

    def test_completed_exports_allow_binary64_time_readback_and_reject_changed_times(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,_,_=fixture(root)
            document=json.loads(plan.read_text());document["observation_times_us"]=[10.,60.]
            plan.write_text(json.dumps(document))
            model=self.saved_particle(root,plan)
            for name in ("paired_pulse_particles.csv","paired_pulse_initial.csv"):
                (root/"comsol"/name).write_text("INERT EXPORT PROTOCOL FIXTURE\n")
            readback=60*1e-6*1e6
            self.assertNotEqual(readback,60.)
            facts=dict(schema_version=1,role="paired_accelerator_pulse_native_facts",plan_path=str(plan),model_path=str(model),
                initial_complete=True,particle_count=2,observation_count=2,actual_observation_times_us=[10.,readback])
            fact_path=root/"comsol/paired_pulse_native_facts.json";fact_path.write_text(json.dumps(facts))
            manifest,snapshot=self.publish(root,plan)
            self.assertIsNotNone(load_completed_pulse_stages(plan,manifest,snapshot)["particle_exports"])
            for times in ([10.,60.+64*math.ulp(60.)],[readback,10.],[10.]):
                with self.subTest(times=times):
                    facts["actual_observation_times_us"]=times;fact_path.write_text(json.dumps(facts))
                    manifest,snapshot=self.publish(root,plan)
                    with self.assertRaisesRegex(ValueError,"completed particle export fact is invalid"):
                        load_completed_pulse_stages(plan,manifest,snapshot)

    def test_stale_replay_log_transport_path_projects_only_unique_published_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,pa,seed=fixture(root)
            work=self.saved_simion(root,plan,pa,seed)
            comparison=root/"results/simion_pulse_replay_comparison.json"
            document=json.loads(comparison.read_text())
            # Add a non-scientific line to distinguish this replay log's identity.
            log=Path(work["batches"][0]["default_replay_stdout"])
            log.write_text(log.read_text()+"alias projection protocol fixture\n")
            identity=file_record(log);identity["path"]=str(root/"removed_execution_alias/logs/replay.log")
            document["logs"][0]=identity;comparison.write_text(json.dumps(document))
            manifest,snapshot=self.publish(root,plan)
            restored=load_completed_pulse_stages(plan,manifest,snapshot)
            self.assertEqual(restored["simion_replay"]["logs"][0]["path"],str(log))
            duplicate=root/"logs/duplicate.log";shutil.copyfile(log,duplicate)
            manifest,snapshot=self.publish(root,plan)
            with self.assertRaisesRegex(ValueError,"exactly one canonical output"):
                load_completed_pulse_stages(plan,manifest,snapshot)
            duplicate.unlink();log.write_text("changed canonical log")
            manifest,snapshot=self.publish(root,plan)
            with self.assertRaisesRegex(ValueError,"exactly one canonical output|exactly one SIMION native Fly completion"):
                load_completed_pulse_stages(plan,manifest,snapshot)

    def test_borrowed_canonical_logs_preserve_original_owner_across_consumer_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);producer=root/"producer";producer.mkdir()
            plan,pa,seed=fixture(producer);work=self.saved_simion(producer,plan,pa,seed)
            comparison=producer/"results/simion_pulse_replay_comparison.json"
            document=json.loads(comparison.read_text())
            log=Path(work["batches"][0]["default_replay_stdout"])
            log.write_text(log.read_text()+"borrowed original log fixture\n")
            identity=file_record(log);identity["path"]=str(producer/"removed_alias/replay.log")
            document["logs"][0]=identity;comparison.write_text(json.dumps(document))
            manifest,snapshot=self.publish(producer,plan)
            first=load_completed_pulse_stages(plan,manifest,snapshot)
            independent = root/"independently_authored"
            independent.mkdir()
            unrelated, _, _ = fixture(independent)
            # Equal nominal science must not reuse a different sealed producer.
            refused = load_completed_pulse_stages(unrelated, manifest, snapshot)
            self.assertIsNone(refused["simion_baseline"])
            self.assertIsNone(refused["simion_replay"])
            consumer=root/"consumer";consumer.mkdir();current,_,_=fixture(consumer, selected_trajectory=plan)
            (consumer/"results").mkdir()
            for item in (producer/"results").iterdir():
                if item.is_file():shutil.copyfile(item,consumer/"results"/item.name)
            borrowed={}
            for index,item in enumerate((producer/"results").rglob('*')):
                if item.is_file():borrowed[f"completed_parent_{index}"]=str(item)
            for index,item in enumerate((producer/"logs").iterdir()):borrowed[f"completed_parent_log_{index}"]=str(item)
            for index,item in enumerate((producer/"simion").rglob("*")):
                if item.is_file():borrowed[f"borrowed_control_{index}"]=str(item)
            borrowed["completed_parent_duplicate_same_path"]=str(log)
            next_manifest,next_snapshot=self.publish(consumer,current,extra_inputs=borrowed)
            restored=load_completed_pulse_stages(current,next_manifest,next_snapshot)
            self.assertEqual(restored["simion_replay"]["logs"],first["simion_replay"]["logs"])
            self.assertIsNotNone(restored["simion_baseline"])
            self.assertTrue(all(Path(r["path"]).is_relative_to(producer) for r in restored["simion_replay"]["logs"]))
            self.assertFalse((consumer/"logs").exists())
            # An arbitrary input key cannot grant the narrow borrowed-log authority.
            config=json.loads((consumer/"run_config.json").read_text())
            config["inputs"]={key if value!=str(log) else "unrelated_log":value for key,value in config["inputs"].items()}
            (consumer/"run_config.json").write_text(json.dumps(config))
            broken=build_run_manifest(consumer/"run_config.json","failed",output_paths=list((consumer/"results").iterdir()), retention_api=_manifest_retention_api)
            next_manifest.write_text(json.dumps(broken));shutil.copyfile(next_manifest,next_snapshot)
            with self.assertRaisesRegex(ValueError,"exactly one canonical output or borrowed log"):
                load_completed_pulse_stages(current,next_manifest,next_snapshot)

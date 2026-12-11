"""Actual public release/model tracing projections; no native process starts."""
from msplatform.io.component_particle_state_table import read_component_particle_states
from msplatform.applications.assembly_fields import admit_split_field_facts
from msplatform.applications.prepared_model_admission import rebuild_split_tracing_model
from tests.contracts.test_support.split_rf_fixture import model_split_facts
import copy
from msplatform.applications.tracing_recovery import tracing_applicability, prepare_tracing_recovery_for_session
import unittest

from msplatform import examples as example_api
from msplatform import particle_release as particle_release_api
from msplatform.applications import simion_operations as simion_api
from msplatform.contracts.clock import ClockIdentity
from msplatform.applications.simion_tracing_plan import plan_tracing_execution


def tracing_action_fixture(self, root):
    """One real model/field protocol fixture shared by pure and inert-owner tests."""
    import json
    import shutil
    import sys
    from pathlib import Path
    from types import SimpleNamespace
    from importlib.resources import files
    from msplatform.adapters.simion.field_bank import field_bank
    from msplatform.adapters.simion.field_identity import working_point_member_id
    from msplatform.adapters.simion.native_plans import plan_solve_fields
    from msplatform.results.artifacts import OpenedArtifact
    from msplatform.io.manifest_records import file_record,verify_record
    native=root/'inert-native/simion.exe';native.parent.mkdir()
    shutil.copyfile(sys.executable,native)  # Identity-only binary; Session.run_process never executes it.
    producer=root/'producer';producer.mkdir()
    records={}
    def put(key,name,*,value=None,raw=None):
        path=producer/name;path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(raw if raw is not None else (json.dumps(value,allow_nan=False)+'\n').encode())
        records[key]=file_record(path,'required_evidence' if path.suffix=='.json' else 'solver_native_binary')
    put('compiled_model','model.json',raw=self.model.document_json.encode() if hasattr(self.model,'document_json') else json.dumps(self.model.document).encode())
    put('clock_authority','clock_authority.json',raw=files('msplatform.examples').joinpath('instrument_clock_authority_v1.json').read_bytes())
    put('instrument_epoch','instrument_epoch_v1.json',raw=files('msplatform.examples').joinpath('instrument_epoch_v1.json').read_bytes())
    numerical=copy.deepcopy(self.case['numerics']['fields']);numerical.pop('downstream_convergence_v')
    design=plan_solve_fields(self.model,numerics=numerical, field_facts=admit_split_field_facts(self.model, rf_reference_voltage_v=(numerical).get("rf_reference_voltage_v")))['field_design']
    domains=[row['domain_id'] for row in design['domains']]
    put('field_design','design.json',value=design);put('field_bank','bank.json',value=field_bank(design,domains))
    put('workbench','fields.iob',raw=b'INERT_NOT_NATIVE_IOB');put('downstream_audit','audit.json',value={'fixture':'INERT'})
    put('zero_particle_format_control','fields.fly2',raw=b'particles { coordinates = 0 }\n')
    bindings={}
    for domain in domains:
        bindings[domain]={}
        for point in design['working_points']:
            member=working_point_member_id(point);key=domain+'_'+member
            put(key,('frontend' if domain=='parent' else 'frontend_entrance_refinement')+'.'+member+'.pa',raw=b'INERT_NOT_PA')
            bindings[domain][member]={'data_key':key,'cache_key':'provenance_only','generation_directory':'FORBIDDEN_RUNTIME_LOOKUP'}
    # Two inert, owner-bound products exercise provenance authentication only.
    # Their bytes are deliberately not SIMION PA files and prove no native result.
    from msplatform.execution.terminal_publication import publish_terminal_state
    from msplatform.adapters.simion.resources import native_resource_path
    assets={}
    for role in ('flight_tube','reflectron','detector'):
        family=[]
        for suffix in (('.pa',) if role=='reflectron' else ('.pa#','.pa0','.pa1','.pa-surf')):
            key=role+suffix;put(key,role+suffix,raw=b'INERT_NOT_PA')
            if role!='reflectron':family.append(key)
        assets[role]=dict(carrier=role+('.pa' if role=='reflectron' else '.pa0'),family=family)
    builders={}
    for name in ('build_flight_tube_variant.lua','build_detector_variant.lua','gem2pa_geometry.lua'):
        record=file_record(native_resource_path(name),'required_evidence')
        records['resource_'+name]=record
        builders[name]=record['sha256']
    identity={'builder_identities':builders}
    origin_meta=dict(backend='simion',field_status='available',source_status='not_requested',
        model_identity_sha256=self.model.document['model_identity_sha256'],clock=self.model.document['drive']['clock'],
        frontend_members=bindings,native_assets=copy.deepcopy(assets),downstream_identity=identity)
    origin_records=copy.deepcopy(records)
    origin_manifest=dict(schema_version=1,role='simulation_run_manifest',run_id='inert-field-origin',
        project='instrument_assembly',mode='inert',status='success',inputs=origin_records,outputs=[],
        products={'fields':dict(schema_version=1,kind='field_bundle',status='complete',metadata=origin_meta,data=origin_records)})
    publish_terminal_state(producer,{'status':'success'},origin_manifest)
    origin_ref={'manifest':file_record(producer/'run_manifest.json'),'product_id':'fields'}
    for role in ('flight_tube','detector'):
        carrier='analytic_'+role;surface=carrier+'_surface'
        put(carrier,'analytic_'+role+'.pa',raw=b'INERT_NOT_PA')
        put(surface,'analytic_'+role+'.pa-surf',raw=b'INERT_NOT_PA')
        assets[role]=dict(carrier=carrier,family=[surface])
    metadata=dict(origin_meta,ground_representation='analytic_zero_on_native_geometry',
        ground_boundary_condition='ground_dirichlet_zero_outer_homogeneous_neumann',
        ground_refine_calls=0,ground_fly_calls=0,ground_source_reference=origin_ref,native_assets=assets)
    artifact=OpenedArtifact(kind='field_bundle',product_id='fields',reference={'manifest':{'path':str(producer/'derived_manifest.json'),'bytes':123,'sha256':'D'*64},'product_id':'fields'},
        metadata=metadata,records=records,paths={key:Path(row['path']) for key,row in records.items()},producer={})
    class Session:
        run_dir=root/'run'
        input_dir=run_dir/'inputs';result_dir=run_dir/'results';log_dir=run_dir/'logs'
        expected_operation_ids=('build_tracing_iob','verify_tracing_iob','tracing_fly')
        operation_dependencies=dict(verify_tracing_iob=['build_tracing_iob'],tracing_fly=['verify_tracing_iob'])
        context=SimpleNamespace(tools={'simion':native})
        inputs={};calls=[]
        def __init__(inner,run=None,fault=None):
            inner.run_dir=run or root/'run'
            inner.input_dir=inner.run_dir/'inputs';inner.result_dir=inner.run_dir/'results';inner.log_dir=inner.run_dir/'logs'
            inner.inputs={};inner.calls=[];inner.fault=fault
        def declare_file(inner,path,role):return Path(path)
        def canonical_path(inner,path):return Path(path).resolve()
        def add_input(inner,name,record):verify_record(name,record);inner.inputs[name]=record
        def run_process(inner,operation_id,*,immutable_input_records,**kwargs):
            # Actual identities are checked, but no process is launched.
            for record in immutable_input_records:verify_record('inert protocol input',record)
            paths={Path(row['path']) for row in immutable_input_records}
            program=inner.run_dir/'simion/tracing/instrument.lua'
            self.assertEqual(inner.canonical_path(program) in paths,operation_id!='build_tracing_iob')
            self.assertFalse(any('FORBIDDEN_RUNTIME_LOOKUP' in str(path) for path in paths))
            self.assertIn(producer/'fields.iob',paths)
            self.assertIn(producer/'fields.fly2',paths)
            inner.calls.append(dict(id=operation_id,inputs=copy.deepcopy(immutable_input_records),kwargs=kwargs))
            ordinal=inner.expected_operation_ids.index(operation_id)+1
            inner.log_dir.mkdir(parents=True,exist_ok=True)
            if operation_id=='build_tracing_iob':
                program.with_suffix('.iob').write_bytes(b'INERT_NOT_NATIVE_IOB')
                text='SINGLE_REFLECTION_IOB=PASS\n'
            elif operation_id=='verify_tracing_iob':text='MISSING_MARKER\n' if inner.fault=='verify_marker' else 'SINGLE_REFLECTION_IOB_REOPEN=PASS\n'
            else:
                rows=read_component_particle_states(inner.input_dir/'canonical_source_states.parquet')
                from tests.contracts.test_support.terminal_evidence_fixture import native_run_from_program, terminal_wire_lines
                token=native_run_from_program(program)
                lines=[]
                for ion,row in enumerate(rows,1):
                    pid,t=row['particle_id'],row['instrument_time_us']
                    state=' '.join(f'{a}_mm={row["position_"+a+"_mm"]:.17g}' for a in 'xyz')+' '+' '.join(f'v{a}_mm_per_us={row["velocity_"+a+"_m_s"]/1000:.17g}' for a in 'xyz')
                    xyz=' '.join(f'{a}={row["position_"+a+"_mm"]:.17g}' for a in 'xyz')
                    lines.extend(terminal_wire_lines(row,ion,token,t+1,3))
                    lines.extend((f'TRACE: source_release ion={ion} particle_id={pid} instrument_time_us={t:.17g} {state}',
                        f'TRACE: handoff_terminal_raw ion={ion} instance=3 instrument_time_us={t+1:.17g} {state}',
                        f'TRACE: non_detector_splat ion={ion} instance=3 t={t+1:.17g} {xyz} zmax=0'))
                text='\n'.join(lines)+(f'\nstatus,Fly completed. {len(rows)} splats\n' if inner.fault!='completion' else '\n')
            (inner.log_dir/f'operation_{ordinal:04d}.stdout.log').write_text(text,encoding='utf-8')
            # Explicit protocol double; actual OS ownership is covered by
            # the separate original-owner inert integration fixture.
            receipt=dict(observation=dict(exit_code=0,root_process_id=123,
                root_process_started_at_utc_ticks=456),error=None,
                host_release=dict(inherited=False,token='INERT_PROTOCOL',
                    result=dict(status='released',token='INERT_PROTOCOL'),error=None))
            (inner.log_dir/f'operation_{ordinal:04d}.process.json').write_text(json.dumps(receipt),encoding='utf-8')
            return receipt
    return artifact,Session,producer


class TracingExecutionPlanTests(unittest.TestCase):
    def test_public_trace_binds_recorded_birth_producer_and_rejects_tamper(self):
        self.assertFalse(hasattr(simion_api, 'track'))
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from msplatform.execution.terminal_publication import publish_terminal_state
        from msplatform.results.artifacts import open_artifact as actual_open_artifact
        from msplatform.io.manifest_records import file_record
        from msplatform.particle_release.authoring import load_recorded_release
        from msplatform.io.release_state_table import write_release_state_table

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fields, Session, _ = tracing_action_fixture(self, root)
            producer = root / 'birth-producer'
            producer.mkdir()
            source, evidence = producer/'source.parquet', producer/'request.json'
            ids = [11, 1009, 2001]
            original = copy.deepcopy(self.packet['realization']['generator_rows'][:3])
            for row, pid in zip(original, ids, strict=True):
                row['particle_id'] = pid
            write_release_state_table(source, original)
            evidence.write_text('{}', encoding='utf-8')
            records = {'source': file_record(source), 'request': file_record(evidence)}
            manifest = dict(schema_version=2, role='simulation_run_manifest', run_id='birth-fixture',
                project='instrument_assembly', mode='source', status='success', inputs=records, outputs=[])
            publish_terminal_state(producer, {'status': 'success'}, manifest)
            authority = {'manifest': file_record(producer/'run_manifest.json'), 'records': records}
            packet = load_recorded_release(records['source'], clock=ClockIdentity(**self.packet['clock']),
                frame_id=self.case['release']['release_spec']['frame_id'], source_component_id='multipole',
                species_id='explicit', species_kind='ion', relative_weights=None, instrument_origin_us=0., expected_particle_ids=ids)
            session = Session()
            from contextlib import ExitStack, nullcontext
            from msplatform.execution.owner import managed_native_store
            from msplatform.storage import ArtifactStore
            store = ArtifactStore(root / 'store')
            session.context.workspace = root
            limits = {'transient_run_directory_bytes': 1}
            stage = {'limits': limits, 'artifact_retention': {}}
            # Inert routing fixture: native managed-ground authentication is covered separately.
            inert_origin=actual_open_artifact(fields.metadata['ground_source_reference'],expected_kind='field_bundle')
            with ExitStack() as lifetime, managed_native_store(store, task_key='recorded-birth-fixture', lifetime=lifetime, account=lambda _: None),\
                 patch('msplatform.execution.native_source_guard.guard_native_source', side_effect=lambda *args, **kwargs: nullcontext()),\
                 patch('msplatform.applications.analytic_ground.verified_ground_origin',return_value=inert_origin),\
                 patch('msplatform.execution.stage_policy.read_stage_policy', return_value=(stage, {})),\
                 patch('msplatform.execution.owner.run_managed_stage', return_value={'manifest': {}}) as owner,\
                 patch('msplatform.results.artifacts.open_artifact', return_value='published'):
                self.assertEqual(simion_api.trace_particles(fields, packet, propagation=self.policy,
                    observations=self.observations, numerics=self.numerics, context=session.context,
                    birth_source_authority=authority), 'published')
                call = owner.call_args.kwargs
                self.assertIn({'manifest_record': authority['manifest']}, call['source_references'])
                self.assertEqual(call['payload']['birth_source_authority'], authority)
                self.assertEqual(call['action'].keywords['birth_source_authority'], authority)
            evidence.write_text('tampered', encoding='utf-8')
            with patch('msplatform.execution.owner.run_managed_stage') as owner, self.assertRaises(AssertionError):
                simion_api.trace_particles(fields, packet, propagation=self.policy, observations=self.observations,
                    numerics=self.numerics, context=session.context, birth_source_authority=authority)
            owner.assert_not_called()

    def test_recorded_birth_owner_freezes_bytes_before_recovery_and_native(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from msplatform.applications.simion_tracing_execution import execute_tracing
        from msplatform.io.manifest_records import file_record
        from msplatform.execution.terminal_publication import publish_terminal_state
        from msplatform.particle_release.authoring import load_recorded_release
        from msplatform.io.release_state_table import write_release_state_table
        from msplatform.applications.field_admission import require_downstream_reuse
        from msplatform.applications.native_tracing_admission import resolve_discovery_selection, validate_birth_authority

        admissions = dict(birth_authority_validator=validate_birth_authority,
                          discovery_resolver=resolve_discovery_selection,
                          downstream_reuse_validator=require_downstream_reuse)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact, Session, _ = tracing_action_fixture(self, root)
            producer = root / 'recorded-producer'
            producer.mkdir()
            source = producer / 'recorded.parquet'
            ids = [11, 1009, 2001]
            original = copy.deepcopy(self.packet['realization']['generator_rows'][:3])
            for row, pid in zip(original, ids, strict=True):
                row['particle_id'] = pid
            write_release_state_table(source, original)
            selected = file_record(source)
            metadata = producer / 'source_metadata.json'
            metadata.write_text('{}', encoding='utf-8')
            authority_records = {'source': selected, 'metadata': file_record(metadata)}
            manifest = dict(schema_version=2, role='simulation_run_manifest', run_id='source-fixture',
                project='instrument_assembly', mode='source', status='success', inputs=authority_records, outputs=[])
            publish_terminal_state(producer, {'status': 'success'}, manifest)
            authority = {'manifest': file_record(producer/'run_manifest.json'), 'records': authority_records}
            packet = load_recorded_release(selected, clock=ClockIdentity(**self.packet['clock']),
                frame_id=self.case['release']['release_spec']['frame_id'], source_component_id='multipole',
                species_id='declared', species_kind='ion', relative_weights={11: .5, 1009: 2., 2001: 3.},
                instrument_origin_us=12.5, expected_particle_ids=ids)
            from msplatform.io.manifest_records import freeze_file
            manifest_path = producer/'run_manifest.json'
            manifest_bytes = manifest_path.read_bytes()
            changing = Session(root/'changing')
            with patch('msplatform.applications.simion_model_execution._protected_source'), \
                 self.assertRaisesRegex(ValueError, 'downstream field requires its explicit application admission callback'):
                execute_tracing(changing,tracing_identity=tracing_applicability,recovery_preparer=prepare_tracing_recovery_for_session, fields_reference=artifact, particles=packet, propagation=self.policy,
                                observations=self.observations, numerics=self.numerics, limits={},
                                birth_source_authority=authority)
            self.assertEqual(changing.calls, [])
            def mutate_at_copy(source_path, destination, **kwargs):
                if Path(destination).name == 'manifest.json' and Path(destination).parent.name == 'birth_authority':
                    manifest_path.write_bytes(manifest_bytes + b' ')
                return freeze_file(source_path, destination, **kwargs)
            try:
                with patch('msplatform.applications.simion_model_execution._protected_source'),\
                     patch('msplatform.io.manifest_records.freeze_file', side_effect=mutate_at_copy),\
                     self.assertRaisesRegex(ValueError, 'frozen birth authority manifest differs'):
                    execute_tracing(changing,tracing_identity=tracing_applicability,recovery_preparer=prepare_tracing_recovery_for_session, fields_reference=artifact, particles=packet, propagation=self.policy,
                        observations=self.observations, numerics=self.numerics, limits={},
                        birth_source_authority=authority, **admissions)
            finally:
                manifest_path.write_bytes(manifest_bytes)
            self.assertEqual(changing.calls, [])
            session = Session(root/'recorded')
            def stop_at_recovery(*args, **kwargs):
                frozen = session.inputs['recorded_birth_source']
                self.assertEqual(Path(frozen['path']).read_bytes(), source.read_bytes())
                self.assertEqual((frozen['bytes'], frozen['sha256']), (selected['bytes'], selected['sha256']))
                self.assertEqual(Path(session.inputs['birth_authority_0002']['path']).read_bytes(), metadata.read_bytes())
                self.assertEqual(Path(session.inputs['birth_authority_manifest']['path']).read_bytes(),
                                 (producer/'run_manifest.json').read_bytes())
                self.assertEqual(session.calls, [])
                raise RuntimeError('recovery boundary reached')
            with patch('msplatform.applications.simion_model_execution._protected_source'),\
                 patch('msplatform.applications.tracing_recovery.prepare_tracing_recovery', side_effect=stop_at_recovery),\
                 self.assertRaisesRegex(RuntimeError, 'recovery boundary reached'):
                execute_tracing(session,tracing_identity=tracing_applicability,recovery_preparer=prepare_tracing_recovery_for_session, fields_reference=artifact, particles=packet, propagation=self.policy,
                    observations=self.observations, numerics=self.numerics, limits={},
                    recovery_reference={'path': 'explicit-fixture'}, birth_source_authority=authority, **admissions)
            self.assertEqual(session.calls, [])
            successful = Session(root/'successful')
            with patch('msplatform.applications.simion_model_execution._protected_source'):
                result = execute_tracing(successful,tracing_identity=tracing_applicability,recovery_preparer=prepare_tracing_recovery_for_session, fields_reference=artifact, particles=packet, propagation=self.policy,
                    observations=self.observations, numerics=self.numerics, limits={},
                    birth_source_authority=authority, **admissions)
            data = result['manifest_extra_fields']['products']['trajectory']['data']
            retained_source = Path(data['recorded_birth_source']['path'])
            self.assertEqual(retained_source.suffix, '.parquet')
            self.assertEqual(retained_source.read_bytes(), source.read_bytes())
            self.assertEqual(data['recorded_birth_source']['sha256'], selected['sha256'])
            self.assertEqual([row['id'] for row in successful.calls], list(successful.expected_operation_ids))
            source.write_bytes(b'changed before freeze')
            rejected = Session(root/'rejected')
            with patch('msplatform.applications.simion_model_execution._protected_source'), self.assertRaises(AssertionError):
                execute_tracing(rejected,tracing_identity=tracing_applicability,recovery_preparer=prepare_tracing_recovery_for_session, fields_reference=artifact, particles=packet, propagation=self.policy,
                    observations=self.observations, numerics=self.numerics, limits={},
                    birth_source_authority=authority, **admissions)
            self.assertEqual(rejected.calls, [])

    def setUp(self):
        from tests.contracts.test_support.split_rf_fixture import split_case
        document=copy.deepcopy(example_api.load_example_document('rf_split_oatof_native_small_v1'))
        document['release']['release_spec']['particle_count']=100
        document['release']['particle_ids']=[1000003+17*index for index in range(100)]
        self.case=document
        self.packet=particle_release_api.sample_release(self.case['release']).to_dict()
        _, self.split_recipe, self.compiled, self.model=split_case(
            dict(self.packet['clock'],phase_reference_instrument_time_us=0.),
            dict(mode='timed',time_us=10.,width_us=2.))
        self.drive=self.model.document['drive']
        self.observations=dict(plane_observations=[dict(schema_version=2, observation_id='detector', source_instance_id='tof', surface_id='detector_active_face', max_records=1000)])
        # Explicit metadata doubles only: action must verify the real files.
        self.clocks={key:dict(path='C:/pure-test/'+key+'.json',exists=True,bytes=32,
            sha256=self.packet['clock']['authority_sha256'] if key=='instrument_epoch' else 'A'*64)
            for key in ('clock_authority','instrument_epoch')}
        self.policy=dict(schema_version=1,scope='continuous_assembly',end_policy=dict(maximum_particle_age_us=200.),consumed_plane_events=[],stop=None)
        self.numerics=dict(maximum_step_us=.001,trajectory_quality=17,rf_steps_per_period=80)
    def plan(self,**kwargs):
        return plan_tracing_execution(self.model,particles=kwargs.pop('particles',self.packet),clock_records=self.clocks,
            propagation=kwargs.pop('propagation',self.policy),observations=self.observations,
            numerics=kwargs.pop('numerics',self.numerics),**kwargs)
    def test_discovery_pilot_binds_author_and_preserves_complete_births(self):
        from pathlib import Path
        from msplatform.applications.tracing_recovery import tracing_applicability
        normal = self.plan()
        self.observations['pulse_discovery'] = dict(phase='discovery', author=dict(
            mode='discover', width_us=2., candidate_times_us=[10., 11.]))
        self.observations['observation_times_us'] = [10., 11.]
        pilot = self.plan()
        self.assertEqual(pilot['flight']['pulse'], {'mode': 'held_off'})
        self.assertEqual(pilot['source_provenance'], normal['source_provenance'])
        self.assertEqual(pilot['native_source_rows'], normal['native_source_rows'])
        self.assertNotEqual(tracing_applicability(pilot), tracing_applicability(normal))
        before_selector_change = tracing_applicability(pilot)
        normal_key = tracing_applicability(normal)
        original = Path.read_bytes
        def changed_selector(path):
            data = original(path)
            return data + b'\n# changed selector\n' if path.name == 'pulse_selection.py' else data
        with patch.object(Path, 'read_bytes', new=changed_selector):
            self.assertNotEqual(tracing_applicability(pilot), before_selector_change)
            self.assertEqual(tracing_applicability(normal), normal_key)
        self.observations['observation_times_us'] = [10.]
        with self.assertRaises(ValueError):
            self.plan()
        self.observations['observation_times_us'] = [10., 11.]
        self.observations['pulse_discovery']['phase'] = 'selected'
        with self.assertRaises(ValueError):
            self.plan()
    def test_real_sparse_births_fullmother_clock_and_independent_cyclic_pose_oracle(self):
        before=copy.deepcopy(self.packet)
        plan=self.plan()
        self.assertEqual(self.packet,before)
        self.assertEqual(len(plan['rows']),100)
        self.assertEqual([row['particle_id'] for row in plan['rows']],self.case['release']['particle_ids'])
        self.assertEqual(plan['source_provenance']['mother_particle_ids'],self.case['release']['particle_ids'])
        poses={row['instance_id']:row['transform'] for row in self.split_recipe['instances']}
        self.assertEqual(poses['multipole']['rotation'],[[0,0,1],[1,0,0],[0,1,0]])
        translation=poses['multipole']['translation_mm']
        self.assertEqual(poses['oa']['rotation'],[[1,0,0],[0,1,0],[0,0,1]])
        self.assertEqual(poses['oa']['translation_mm'],[0,0,0])
        for original,row,native in zip(self.packet['rows'],plan['rows'],plan['native_source_rows'],strict=True):
            expected=[original['position_z_mm']+translation[0],original['position_x_mm']+translation[1],original['position_y_mm']+translation[2]]
            self.assertEqual([row['position_'+a+'_mm'] for a in 'xyz'],expected)
            self.assertEqual([row['velocity_'+a+'_m_s'] for a in 'xyz'],[original['velocity_z_m_s'],original['velocity_x_m_s'],original['velocity_y_m_s']])
            self.assertEqual(row['particle_birth_time_us'],original['particle_birth_time_us'])
            self.assertEqual(row['particle_age_us'],0.)
            self.assertEqual(plan['absolute_deadlines_us_by_particle_id'][row['particle_id']],original['particle_birth_time_us']+200.)
            self.assertEqual(float(native['instrument_time_us']),original['instrument_time_us'])
        self.assertGreater(len({row['instrument_time_us'] for row in plan['rows']}),1)
        self.assertEqual(plan['expected_operation_ids'],['build_tracing_iob','verify_tracing_iob','tracing_fly'])
        self.assertEqual(plan['role'], 'simion_tracing_plan')
        self.assertEqual(plan['flight']['tracing_kind'], 'split_oa_tof')
    def test_snapshot_and_empty_state_relaunch_are_rejected(self):
        handoff={'role':'retired_state_handoff','rows':[{'particle_id':7,'state_event':'snapshot'}]}
        policy=dict(self.policy,scope='state_relaunch')
        with self.assertRaisesRegex(ValueError, 'continuous assembly'):
            self.plan(particles=handoff,propagation=policy)
        empty={'role':'retired_state_handoff','rows':[]}
        with self.assertRaisesRegex(ValueError, 'continuous assembly'):
            self.plan(particles=empty,propagation=policy)
    def test_workbench_transport_uses_structural_seed_and_solved_projection_without_refine(self):
        from tests.contracts.test_simion_field_workbench import case
        from tests.contracts.test_simion_native_plans import NATIVE_PATH
        from msplatform.adapters.simion.tracing_execution import plan_tracing_workbench
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            assembly,compiled,design,carriers,responses,field_facts=case(root)
            before=copy.deepcopy((compiled,design,carriers,responses))
            source=self.plan()['native_source_rows']
            fields=dict(path=str(root/'published/fields.iob'),bytes=123,sha256='B'*64)
            plan=plan_tracing_workbench(compiled,field_design=design,field_facts=field_facts,components_resolved=assembly['components_resolved'],
                carriers=carriers,response_fields=responses,field_workbench_record=fields,run_directory=root/'run',
                program='-- inert transport-only Program fixture\n',native_source_rows=source,native_path_resource=NATIVE_PATH)
            self.assertEqual((compiled,design,carriers,responses),before)
            from msplatform.adapters.simion.resources import structural_seed_path
            self.assertEqual(len(plan.input_copies),1)
            seed=plan.input_copies[0]
            self.assertEqual(Path(seed['source_record']['path']), structural_seed_path(4))
            self.assertEqual(Path(seed['destination']), root/'run/simion/geometry/iob_seed/4_instance_seed.iob')
            self.assertEqual([row['operation_id'] for row in plan.operations],['build_tracing_iob','verify_tracing_iob'])
            self.assertEqual([row['arguments'][-2] for row in plan.operations],['build','verify'])
            self.assertEqual(len(plan.materializations),3)
            self.assertFalse((root/'run').exists())
            spec=plan.materializations[str(root/'run/inputs/tracing_iob.lua')]
            self.assertIn('4_instance_seed.iob',spec)
            self.assertNotIn('spec.seed_iob=',spec)
            self.assertNotIn(str(root/'published/fields.iob'),spec)
            self.assertIn('response_fields',spec)
            self.assertIn('native_priority_occupancy_probes',spec)
            self.assertIn('interface_field_probes',spec)
            for operation in plan.operations:
                self.assertNotIn('refine',operation['arguments'])
                self.assertNotIn('gem2pa',operation['arguments'])
            with self.assertRaisesRegex(ValueError,'empty birth cohort'):
                plan_tracing_workbench(compiled,field_design=design,field_facts=field_facts,components_resolved=assembly['components_resolved'],
                    carriers=carriers,response_fields=responses,field_workbench_record=fields,run_directory=root/'run',
                    program='-- unused',native_source_rows=[],native_path_resource=NATIVE_PATH)

    def test_explicit_end_numerics_clock_and_source_bindings_fail_before_native(self):
        for end in ({},{'maximum_particle_age_us':0},{'maximum_particle_age_us':True},
                    {'maximum_particle_age_us':float('inf')},{'absolute_instrument_end_us':.01},
                    {'maximum_particle_age_us':200,'absolute_instrument_end_us':200}):
            with self.subTest(end=end),self.assertRaises(ValueError): self.plan(propagation=dict(self.policy,end_policy=end))
        with self.assertRaises(ValueError): self.plan(numerics=dict(self.numerics,rf_frequency_hz=1.))
        changed=copy.deepcopy(self.packet);changed['clock']['authority_sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'clock'): self.plan(particles=changed)
        changed=copy.deepcopy(self.packet);changed['rows'][0]['source_component_id']='unbound'
        with self.assertRaisesRegex(ValueError,'source component'): self.plan(particles=changed)

    def test_render_uses_real_model_bank_and_owned_records_without_cache_paths(self):
        from pathlib import Path
        import tempfile
        from msplatform.adapters.simion.native_plans import plan_solve_fields
        from msplatform.adapters.simion.field_bank import field_bank
        from msplatform.adapters.simion.field_identity import working_point_member_id
        from msplatform.adapters.simion.resources import native_resource_path
        from msplatform.execution.resources import resource_path
        from msplatform.adapters.simion.tracing_execution import _render_tracing_controls
        numerical=copy.deepcopy(self.case['numerics']['fields'])
        numerical.pop('downstream_convergence_v')
        design=plan_solve_fields(self.model,numerics=numerical, field_facts=admit_split_field_facts(self.model, rf_reference_voltage_v=(numerical).get("rf_reference_voltage_v")))['field_design']
        domains=[row['domain_id'] for row in design['domains']]
        names=dict(analyzer_component_source='oatof_analyzer_component.lua',pulse_hook_source='pulse_timing_hook.lua',
            frontend_hook_source='rf_oatof_frontend_hook.lua',rf_drive_kernel_source='rf_drive.lua',voltage_waveforms_source='voltage_waveforms.lua')
        sources={key:native_resource_path(value).read_text(encoding='utf-8') for key,value in names.items()}
        sources['native_path_source']=resource_path('native_run_path.lua').read_text(encoding='utf-8')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            record=lambda name:dict(path=str(root/name),exists=True,bytes=123,sha256='A'*64)
            frontend={domain:{working_point_member_id(point):record(('frontend' if domain=='parent' else 'frontend_entrance_refinement')+'.'+working_point_member_id(point)+'.pa')
                for point in design['working_points']} for domain in domains}
            downstream={}
            for role in ('flight_tube','reflectron','detector'):
                family=[record(role+suffix) for suffix in ('.pa#','.pa0','.pa1','.pa-surf')] if role!='reflectron' else []
                downstream[role]=dict(carrier_record=family[1] if family else record(role+'.pa'),family_records=family)
            kwargs=dict(field_design=design,stored_bank=field_bank(design,domains),frontend_records=frontend,
                downstream_assets=downstream,downstream_receipt=record('audit.json'),native_sources=sources)
            result=_render_tracing_controls(self.model,self.plan(),rebuild_split_model=rebuild_split_tracing_model,split_facts=model_split_facts(self.model),field_facts=admit_split_field_facts(self.model,rf_reference_voltage_v=kwargs["field_design"].get("rf_reference_voltage_v")),**kwargs)
            self.assertIn('simion.workbench_program()',result['program'])
            from msplatform.applications.tracing_recovery import tracing_applicability
            baseline = self.plan()
            for selector, enabled in (("ideal:accel.ez", "ideal_accelerator_axial"),
                    ("ideal:drift.ez", "ideal_drift_axial"),
                    ("ideal:stage1.ez", "ideal_reflectron_stage1_axial"),
                    ("ideal:stage2.ez", "ideal_reflectron_stage2_axial")):
                self.observations['field_intervention'] = {'id': 'case', 'selector': selector}
                plan = self.plan()
                changed_result = _render_tracing_controls(self.model, plan,rebuild_split_model=rebuild_split_tracing_model,split_facts=model_split_facts(self.model),field_facts=admit_split_field_facts(self.model,rf_reference_voltage_v=kwargs["field_design"].get("rf_reference_voltage_v")), **kwargs)
                self.assertNotEqual(tracing_applicability(plan), tracing_applicability(baseline))
                self.assertEqual(changed_result['build_metadata']['field_intervention']['selector'], selector)
                self.assertIn(enabled + '=true', changed_result['program'])
            self.observations['field_intervention'] = {'id': 'bad', 'selector': 'ideal:accel.ex'}
            with self.assertRaisesRegex(ValueError, 'Ez only'):
                self.plan()
            del self.observations['field_intervention']
            self.assertEqual(len(result['immutable_input_records']),sum(map(len,frontend.values()))+9)
            self.assertEqual(result['build_metadata']['source_clock']['original_birth_times_us'],
                [row['particle_birth_time_us'] for row in self.packet['rows']])
            changed=copy.deepcopy(kwargs);changed['stored_bank']['dynamic_roles'][0]['instance_index']=999
            with self.assertRaisesRegex(ValueError,'actual design'):
                _render_tracing_controls(self.model,self.plan(),rebuild_split_model=rebuild_split_tracing_model,split_facts=model_split_facts(self.model),field_facts=admit_split_field_facts(self.model,rf_reference_voltage_v=kwargs["field_design"].get("rf_reference_voltage_v")),**changed)
            changed=copy.deepcopy(kwargs);changed['frontend_records'][domains[0]].pop('carrier_off')
            with self.assertRaisesRegex(ValueError,'cover'):
                _render_tracing_controls(self.model,self.plan(),rebuild_split_model=rebuild_split_tracing_model,split_facts=model_split_facts(self.model),field_facts=admit_split_field_facts(self.model,rf_reference_voltage_v=kwargs["field_design"].get("rf_reference_voltage_v")),**changed)
            import json
            persisted=json.loads(json.dumps(design,allow_nan=False))
            self.assertNotEqual(persisted,design)  # native table int -> JSON str
            actual=_render_tracing_controls(self.model,self.plan(),rebuild_split_model=rebuild_split_tracing_model,split_facts=model_split_facts(self.model),field_facts=admit_split_field_facts(self.model,rf_reference_voltage_v=kwargs["field_design"].get("rf_reference_voltage_v")),**dict(kwargs,field_design=persisted))
            self.assertEqual(actual['program'],result['program'])
            for fault in ('missing','extra','value'):
                bad=copy.deepcopy(persisted)
                table=bad['accelerator_voltage_states']['operating_voltages_v']
                key=next(iter(table))
                if fault=='missing':table.pop(key)
                elif fault=='extra':table['999999']=0.
                else:table[key]+=1.
                with self.subTest(fault=fault),self.assertRaises(ValueError):
                    _render_tracing_controls(self.model,self.plan(),rebuild_split_model=rebuild_split_tracing_model,split_facts=model_split_facts(self.model),field_facts=admit_split_field_facts(self.model,rf_reference_voltage_v=kwargs["field_design"].get("rf_reference_voltage_v")),**dict(kwargs,field_design=bad))

    def test_fly_uses_verified_execution_alias_and_canonical_records(self):
        """Real public alias, inert native protocol; no SIMION process is launched."""
        import json
        import os
        import shutil
        import sys
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from msplatform.execution.context import ExecutionContext
        from msplatform.execution.resources import resource_path
        from msplatform.execution.run_paths import create_execution_alias,remove_execution_alias
        from msplatform.applications.field_admission import require_downstream_reuse
        from msplatform.applications.simion_tracing_execution import execute_tracing
        if os.name!='nt' or not shutil.which('pwsh'):
            self.skipTest('public Windows execution alias requires PowerShell')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            artifact,Session,_=tracing_action_fixture(self,root)
            workspace=root/'workspace';workspace.mkdir()
            context=ExecutionContext(workspace=workspace,python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')),tools={},
                host_state_path=Path(os.environ['MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH']),
                policy_path=resource_path('host_resource_policy.json'))
            for fault in (None,'completion'):
                with self.subTest(fault=fault):
                    canonical=workspace/'artifacts/projects/instrument_assembly/runs'/('run_'+str(fault))
                    canonical.mkdir(parents=True)
                    alias=Path(create_execution_alias(context,canonical)['execution_alias'])
                    class AliasSession(Session):
                        def declare_file(inner,path,role):return inner.canonical_path(path)
                        def run_process(inner,operation_id,*,immutable_input_records,**kwargs):
                            native_iob=canonical/'simion/tracing/instrument.iob'
                            alias_iob=alias/'simion/tracing/instrument.iob'
                            if operation_id in ('build_tracing_iob','verify_tracing_iob','tracing_fly'):
                                build_spec=(alias/'inputs/tracing_iob.lua').read_text()
                                from msplatform.adapters.simion.lua_serialization import lua_value
                                self.assertIn('spec.output_iob='+lua_value(str(native_iob)),build_spec)
                                self.assertTrue(os.path.samefile(alias_iob.parent,native_iob.parent))
                            if operation_id=='tracing_fly':
                                self.assertEqual(kwargs['arguments'][-1],str(native_iob))
                                self.assertEqual(kwargs['arguments'][2],'--lua')
                                self.assertIn('d.allow_asynchronous_io=false',kwargs['arguments'][3])
                                self.assertEqual(kwargs['arguments'][-4:],['fly','--retain-trajectories','0',str(native_iob)])
                                self.assertTrue(os.path.samefile(alias_iob,native_iob))
                            return super().run_process(operation_id,immutable_input_records=immutable_input_records,**kwargs)
                    session=AliasSession(alias,fault)
                    try:
                        with patch('msplatform.applications.simion_model_execution._protected_source'):
                            arguments=dict(fields_reference=artifact,particles=self.packet,propagation=self.policy,
                                observations=self.observations,numerics=self.numerics,limits={},allow_asynchronous_io=False,
                                downstream_reuse_validator=require_downstream_reuse)
                            if fault:
                                with self.assertRaisesRegex(ValueError,'completion'):execute_tracing(session,tracing_identity=tracing_applicability,recovery_preparer=prepare_tracing_recovery_for_session,**arguments)
                                self.assertFalse((canonical/'results/collection.json').exists())
                            else:
                                result=execute_tracing(session,tracing_identity=tracing_applicability,recovery_preparer=prepare_tracing_recovery_for_session,**arguments)
                                data=result['manifest_extra_fields']['products']['trajectory']['data']
                                collection=json.loads(Path(data['collection']['path']).read_text())
                                provenance=json.loads(Path(data['source_provenance']['path']).read_text())
                                self.assertEqual(collection['schema_version'], 2)
                                self.assertNotIn('original_mother', collection)
                                self.assertEqual(collection['source_provenance_record'], data['source_provenance'])
                                self.assertEqual(len(provenance['mother_records']), 100)
                                self.assertTrue(collection['native_complete'])
                                mode=collection['fly_io_mode_override']
                                self.assertIs(mode['requested'],False)
                                self.assertEqual(mode['phase'],'before_fly_command_not_after_iob_load')
                                self.assertEqual(mode['stdout_data_keys'],['native_stdout'])
                                self.assertNotIn('applied',mode)
                                self.assertIs(collection['fly_trajectory_retention']['requested'],False)
                        self.assertEqual(len(session.calls),3)
                        self.assertTrue(all(Path(record['path']).is_relative_to(canonical)
                            for record in session.inputs.values()))
                    finally:
                        remove_execution_alias(context,alias,canonical)
                    self.assertFalse(alias.exists())
                    self.assertTrue((canonical/'simion/tracing/instrument.iob').is_file())

    def test_owned_action_protocol_freezes_real_controls_and_reparses_all_actual_wire(self):
        """Inert operation protocol only; no native format or OS lock claim."""
        import json
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from msplatform.applications.simion_tracing_execution import execute_tracing
        from msplatform.applications.field_admission import require_downstream_reuse
        from msplatform.results.artifacts import OpenedArtifact

        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            artifact,Session,producer=tracing_action_fixture(self,root)
            metadata,records=artifact.metadata,artifact.data_records
            session=Session()
            with patch('msplatform.applications.simion_model_execution._protected_source') as protection:
                result=execute_tracing(session,downstream_reuse_validator=require_downstream_reuse,tracing_identity=tracing_applicability,recovery_preparer=prepare_tracing_recovery_for_session,fields_reference=artifact,particles=self.packet,propagation=self.policy,
                    observations=self.observations,numerics=self.numerics,limits={})
            self.assertEqual(protection.call_count,1)
            self.assertEqual([row['id'] for row in session.calls],list(session.expected_operation_ids))
            from msplatform.adapters.simion.resources import structural_seed_path
            seed_path = structural_seed_path(4)
            for call in session.calls:
                guarded = {Path(row['path']).name for row in call['inputs']}
                self.assertIn('simion_tracing_execution.py', guarded)
                self.assertIn('prepared_model_admission.py', guarded)
                self.assertIn('prepared_model.py', guarded)
                self.assertIn('fields.iob', guarded)
                self.assertIn('fields.fly2', guarded)
                self.assertIn('4_instance_seed.iob', guarded)
            original_seed = seed_path.read_bytes()
            for fault in ('missing', 'tampered'):
                fake = root/fault/'4_instance_seed.iob'
                fake.parent.mkdir()
                if fault == 'tampered':
                    fake.write_bytes(bytes([original_seed[0] ^ 1]) + original_seed[1:])
                failed = Session(root/('bad_'+fault))
                with patch('msplatform.adapters.simion.resources.structural_seed_path', return_value=fake),\
                        patch('msplatform.applications.simion_model_execution._protected_source'),\
                        self.subTest(fault=fault), self.assertRaises((AssertionError, FileNotFoundError, ValueError)):
                    execute_tracing(failed,downstream_reuse_validator=require_downstream_reuse,tracing_identity=tracing_applicability,recovery_preparer=prepare_tracing_recovery_for_session, fields_reference=artifact, particles=self.packet, propagation=self.policy,
                        observations=self.observations, numerics=self.numerics, limits={})
                self.assertEqual(failed.calls, [])
            self.assertEqual(seed_path.read_bytes(), original_seed)
            product=result['manifest_extra_fields']['products']['trajectory']
            self.assertEqual(product['schema_version'], 2)
            self.assertEqual(product['metadata']['particle_tracer'], 'simion')
            self.assertNotIn('backend', product['metadata'])
            self.assertNotIn('tracing_workbench',product['data'])
            self.assertIn('native_controls',product['data']);self.assertIn('native_stdout',product['data'])
            self.assertIn('tracing_units', product['data'])
            self.assertTrue((session.log_dir/'tracing_units.json').is_file())
            self.assertFalse((session.log_dir/'tracking_units.json').exists())
            index=json.loads((session.log_dir/'tracing_units.json').read_text(encoding='utf-8'))
            self.assertEqual((index['schema_version'], index['role']), (2, 'simion_tracing_units'))
            collection=json.loads(Path(product['data']['collection']['path']).read_text())
            self.assertEqual((collection['role'], collection['schema_version']), ('simion_tracing_collection', 2))
            self.assertNotIn('original_mother', collection)
            self.assertEqual(collection['source_provenance_record'], product['data']['source_provenance'])
            self.assertEqual(collection['execution_profile'], 'explicit_one_complete_cohort_unit_v1')
            self.assertTrue(collection['native_complete'])
            provenance=json.loads(Path(product['data']['source_provenance']['path']).read_text())
            from msplatform.results.simion_trajectory import read_single_flight_collection_facts
            collection = read_single_flight_collection_facts(
                collection, provenance['execution_particle_ids'], product['data']['single_flight_facts'],
            )
            self.assertEqual(len(collection['native_terminals']),100)
            self.assertEqual(provenance['mother_particle_ids'],self.case['release']['particle_ids'])
            self.assertEqual(collection['native_calls'],3)
            self.assertTrue(all(row['kwargs']['role']=='SIMION' for row in session.calls))
            empty={'role':'retired_state_handoff','rows':[]}
            zero=Session(root/'zero');zero.expected_operation_ids=();zero.operation_dependencies={}
            with patch('msplatform.applications.simion_model_execution._protected_source'),\
                 self.assertRaisesRegex(ValueError,'continuous assembly'):
                execute_tracing(zero,downstream_reuse_validator=require_downstream_reuse,tracing_identity=tracing_applicability,recovery_preparer=prepare_tracing_recovery_for_session,fields_reference=artifact,particles=empty,
                    propagation=dict(self.policy,scope='state_relaunch'),observations=self.observations,
                    numerics=self.numerics,limits={})
            self.assertEqual(zero.calls,[])
            wrong=OpenedArtifact(kind='prepared_model',product_id='model',reference=artifact.reference,metadata=metadata,
                records=records,paths={key:Path(row['path']) for key,row in records.items()},producer={})
            from msplatform.applications.field_admission import require_downstream_reuse
            with self.assertRaisesRegex(ValueError,'field_bundle'):require_downstream_reuse(wrong,metadata['downstream_identity'])
            for fault,message,count in [('verify_marker','completion marker',2),('completion','completion',3)]:
                failed=Session(root/fault,fault)
                with patch('msplatform.applications.simion_model_execution._protected_source'),self.subTest(fault=fault),self.assertRaisesRegex(ValueError,message):
                    execute_tracing(failed,downstream_reuse_validator=require_downstream_reuse,tracing_identity=tracing_applicability,recovery_preparer=prepare_tracing_recovery_for_session,fields_reference=artifact,particles=self.packet,propagation=self.policy,
                        observations=self.observations,numerics=self.numerics,limits={})
                self.assertEqual(len(failed.calls),count)
                self.assertFalse((failed.result_dir/'collection.json').exists())
            (producer/'fields.lua').write_text('error("UNDECLARED_HOOK")',encoding='utf-8')
            rejected=Session(root/'ambient_hook')
            with self.assertRaisesRegex(ValueError,'undeclared automatic'):
                execute_tracing(rejected,downstream_reuse_validator=require_downstream_reuse,tracing_identity=tracing_applicability,recovery_preparer=prepare_tracing_recovery_for_session,fields_reference=artifact,particles=self.packet,propagation=self.policy,
                    observations=self.observations,numerics=self.numerics,limits={})
            self.assertEqual(rejected.calls,[])


class PublicObservationTests(unittest.TestCase):
    def setUp(self):
        from tests.assembly.single_reflection.test_single_reflection_program import field_observation_spec
        self.case = TracingExecutionPlanTests()
        self.case.setUp()
        self.spec = field_observation_spec(anchor=self.case.packet['rows'][0]['particle_id'],
            clock=self.case.packet['clock']['clock_epoch_id'], source_instance='multipole')
        end_before, end_after = self.spec['buckets'][6:8]
        end_before.update(time_min_us=11., time_max_us=12., target_time_us=12.)
        end_after.update(time_min_us=12., time_max_us=13., target_time_us=12.)
        self.observations = dict(plane_observations=copy.deepcopy(self.case.observations['plane_observations']), native_field_observation=self.spec)

    def plan(self, observations):
        return plan_tracing_execution(self.case.model, particles=self.case.packet,
            clock_records=self.case.clocks, propagation=self.case.policy,
            observations=observations, numerics=self.case.numerics)

    def test_real_public_trace_passes_frozen_spec_and_default_is_unchanged(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from msplatform.applications import simion_operations as operations
        from msplatform.results.artifacts import open_artifact as actual_open_artifact
        before = copy.deepcopy((self.case.packet, self.observations))
        with tempfile.TemporaryDirectory() as directory:
            fields, Session, _ = tracing_action_fixture(self.case, Path(directory))
            session = Session()
            from contextlib import ExitStack, nullcontext
            from msplatform.execution.owner import managed_native_store
            from msplatform.storage import ArtifactStore
            store = ArtifactStore(Path(directory) / 'store')
            session.context.workspace = Path(directory)
            stage = {'limits': {'transient_run_directory_bytes': 1}, 'artifact_retention': {}}
            # Inert routing fixture: native managed-ground authentication is covered separately.
            inert_origin=actual_open_artifact(fields.metadata['ground_source_reference'],expected_kind='field_bundle')
            with ExitStack() as lifetime, managed_native_store(store, task_key='public-observation-fixture', lifetime=lifetime, account=lambda _: None),\
                 patch('msplatform.execution.native_source_guard.guard_native_source', side_effect=lambda *args, **kwargs: nullcontext()),\
                 patch('msplatform.applications.analytic_ground.verified_ground_origin',return_value=inert_origin),\
                 patch('msplatform.execution.stage_policy.read_stage_policy', return_value=(stage, {})),\
                 patch('msplatform.execution.owner.run_managed_stage', return_value={'manifest': {}}) as owner,\
                 patch('msplatform.results.artifacts.open_artifact', return_value='published'):
                result = operations.trace_particles(fields, self.case.packet, propagation=self.case.policy,
                    observations=self.observations, numerics=self.case.numerics, context=session.context)
                self.assertEqual(result, 'published')
                actual = owner.call_args.kwargs
                self.assertEqual(actual['payload']['observations'], self.observations)
                self.assertEqual(actual['action'].keywords['observations'], self.observations)
                plain = copy.deepcopy(self.case.observations)
                operations.trace_particles(fields, self.case.packet, propagation=self.case.policy,
                    observations=plain, numerics=self.case.numerics, context=session.context)
                self.assertEqual(owner.call_args.kwargs['payload']['observations'], plain)
        self.assertEqual((self.case.packet, self.observations), before)

    def test_invalid_observation_rejected_before_owner(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from msplatform.applications import simion_operations as operations
        with tempfile.TemporaryDirectory() as directory:
            fields, Session, _ = tracing_action_fixture(self.case, Path(directory))
            for key, value in [('clock_epoch_id','wrong'), ('source_instance_id','wrong'),
                               ('eligible_batch_anchor_particle_id', 999999), ('max_rows', 17)]:
                bad = copy.deepcopy(self.observations)
                bad['native_field_observation'][key] = value
                with self.subTest(key=key), patch('msplatform.execution.owner.run_managed_stage') as owner:
                    with self.assertRaises(ValueError):
                        operations.trace_particles(fields, self.case.packet, propagation=self.case.policy,
                            observations=bad, numerics=self.case.numerics, context=Session().context)
                    owner.assert_not_called()

    def test_renderer_instruments_only_anchor_unit_using_actual_program(self):
        from pathlib import Path
        import tempfile
        from msplatform.adapters.simion.tracing_execution import _render_tracing_controls
        from msplatform.adapters.simion.native_plans import plan_solve_fields
        from msplatform.adapters.simion.field_bank import field_bank
        from msplatform.adapters.simion.field_identity import working_point_member_id
        from msplatform.adapters.simion.resources import native_resource_path
        from msplatform.adapters.simion.tracing_units import slice_tracing_plan
        from msplatform.execution.resources import resource_path
        numerical = copy.deepcopy(self.case.case['numerics']['fields'])
        numerical.pop('downstream_convergence_v')
        design = plan_solve_fields(self.case.model, numerics=numerical, field_facts=admit_split_field_facts(self.case.model, rf_reference_voltage_v=(numerical).get("rf_reference_voltage_v")))['field_design']
        domains = [row['domain_id'] for row in design['domains']]
        names = dict(analyzer_component_source='oatof_analyzer_component.lua', pulse_hook_source='pulse_timing_hook.lua',
                     frontend_hook_source='rf_oatof_frontend_hook.lua', rf_drive_kernel_source='rf_drive.lua',
                     voltage_waveforms_source='voltage_waveforms.lua')
        sources = {key:native_resource_path(value).read_text(encoding='utf-8') for key,value in names.items()}
        sources['native_path_source'] = resource_path('native_run_path.lua').read_text(encoding='utf-8')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def record(name):
                return dict(path=str(root/name), exists=True, bytes=123, sha256='A'*64)
            frontend = {domain:{working_point_member_id(point):record(
                ('frontend' if domain=='parent' else 'frontend_entrance_refinement')+'.'+working_point_member_id(point)+'.pa')
                for point in design['working_points']} for domain in domains}
            downstream = {}
            for role in ('flight_tube','reflectron','detector'):
                family = [record(role+suffix) for suffix in ('.pa#','.pa0','.pa1','.pa-surf')] if role!='reflectron' else []
                downstream[role] = dict(carrier_record=family[1] if family else record(role+'.pa'), family_records=family)
            kwargs = dict(field_design=design, stored_bank=field_bank(design, domains), frontend_records=frontend,
                          downstream_assets=downstream, downstream_receipt=record('audit.json'), native_sources=sources)
            plan = plan_tracing_execution(self.case.model, particles=self.case.packet,
                clock_records=self.case.clocks, propagation=self.case.policy, observations=self.observations,
                numerics=self.case.numerics, unit_size=50)
            first = _render_tracing_controls(self.case.model, slice_tracing_plan(plan, plan['units'][0]), rebuild_split_model=rebuild_split_tracing_model, split_facts=model_split_facts(self.case.model),field_facts=admit_split_field_facts(self.case.model,rf_reference_voltage_v=kwargs["field_design"].get("rf_reference_voltage_v")), **kwargs)
            second = _render_tracing_controls(self.case.model, slice_tracing_plan(plan, plan['units'][1]), rebuild_split_model=rebuild_split_tracing_model, split_facts=model_split_facts(self.case.model),field_facts=admit_split_field_facts(self.case.model,rf_reference_voltage_v=kwargs["field_design"].get("rf_reference_voltage_v")), **kwargs)
            self.assertIn('applied_field_observation_header', first['program'])
            self.assertEqual(first['build_metadata']['native_field_observation']['specification'], self.spec)
            self.assertNotIn('applied_field_observation_header', second['program'])
            self.assertNotIn('native_field_observation', second['build_metadata'])

    def test_renderer_binds_static_detector_carrier_and_slot(self):
        self.spec["domain_id"] = "detector"
        from pathlib import Path
        import tempfile
        from msplatform.adapters.simion.tracing_execution import _render_tracing_controls
        from msplatform.adapters.simion.native_plans import plan_solve_fields
        from msplatform.adapters.simion.field_bank import field_bank
        from msplatform.adapters.simion.field_identity import working_point_member_id
        from msplatform.adapters.simion.resources import native_resource_path
        from msplatform.adapters.simion.tracing_units import slice_tracing_plan
        from msplatform.execution.resources import resource_path
        numerical = copy.deepcopy(self.case.case['numerics']['fields'])
        numerical.pop('downstream_convergence_v')
        design = plan_solve_fields(self.case.model, numerics=numerical, field_facts=admit_split_field_facts(self.case.model, rf_reference_voltage_v=(numerical).get("rf_reference_voltage_v")))['field_design']
        domains = [row['domain_id'] for row in design['domains']]
        names = dict(analyzer_component_source='oatof_analyzer_component.lua', pulse_hook_source='pulse_timing_hook.lua',
                     frontend_hook_source='rf_oatof_frontend_hook.lua', rf_drive_kernel_source='rf_drive.lua',
                     voltage_waveforms_source='voltage_waveforms.lua')
        sources = {key:native_resource_path(value).read_text(encoding='utf-8') for key,value in names.items()}
        sources['native_path_source'] = resource_path('native_run_path.lua').read_text(encoding='utf-8')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def record(name):
                return dict(path=str(root/name), exists=True, bytes=123, sha256='A'*64)
            frontend = {domain:{working_point_member_id(point):record(
                ('frontend' if domain=='parent' else 'frontend_entrance_refinement')+'.'+working_point_member_id(point)+'.pa')
                for point in design['working_points']} for domain in domains}
            downstream = {}
            for role in ('flight_tube','reflectron','detector'):
                family = [record(role+suffix) for suffix in ('.pa#','.pa0','.pa1','.pa-surf')] if role!='reflectron' else []
                downstream[role] = dict(carrier_record=family[1] if family else record(role+'.pa'), family_records=family)
            kwargs = dict(field_design=design, stored_bank=field_bank(design, domains), frontend_records=frontend,
                          downstream_assets=downstream, downstream_receipt=record('audit.json'), native_sources=sources)
            plan = plan_tracing_execution(self.case.model, particles=self.case.packet,
                clock_records=self.case.clocks, propagation=self.case.policy, observations=self.observations,
                numerics=self.case.numerics, unit_size=50)
            first = _render_tracing_controls(self.case.model, slice_tracing_plan(plan, plan['units'][0]), rebuild_split_model=rebuild_split_tracing_model, split_facts=model_split_facts(self.case.model),field_facts=admit_split_field_facts(self.case.model,rf_reference_voltage_v=kwargs["field_design"].get("rf_reference_voltage_v")), **kwargs)
            second = _render_tracing_controls(self.case.model, slice_tracing_plan(plan, plan['units'][1]), rebuild_split_model=rebuild_split_tracing_model, split_facts=model_split_facts(self.case.model),field_facts=admit_split_field_facts(self.case.model,rf_reference_voltage_v=kwargs["field_design"].get("rf_reference_voltage_v")), **kwargs)
            self.assertIn('applied_field_observation_header', first['program'])
            self.assertEqual(first['build_metadata']['native_field_observation']['specification'], self.spec)
            context = first['build_metadata']['native_field_observation']['context']
            self.assertEqual(context['instance_index'], 4)
            self.assertEqual(context['observation_basis'], 'native_entry_gradient_no_extra_query')
            self.assertEqual(context['static_carrier_record'], downstream['detector']['carrier_record'])
            self.assertIn("basis='native_entry_gradient_no_extra_query'", first['program'])
            self.assertIn('carrier_native_path=instance.pa.path', first['program'])
            self.assertNotIn('applied_field_observation_header', second['program'])
            self.assertNotIn('native_field_observation', second['build_metadata'])
            for role, index in (('flight_tube',1),('reflectron',2)):
                self.spec['domain_id'] = role
                selected = plan_tracing_execution(self.case.model, particles=self.case.packet,
                    clock_records=self.case.clocks, propagation=self.case.policy, observations=self.observations,
                    numerics=self.case.numerics, unit_size=50)
                value = _render_tracing_controls(self.case.model, slice_tracing_plan(selected, selected['units'][0]), rebuild_split_model=rebuild_split_tracing_model, split_facts=model_split_facts(self.case.model),field_facts=admit_split_field_facts(self.case.model,rf_reference_voltage_v=kwargs["field_design"].get("rf_reference_voltage_v")), **kwargs)
                actual = value['build_metadata']['native_field_observation']['context']
                self.assertEqual(actual['instance_index'], index)
                self.assertEqual(actual['static_carrier_record'], downstream[role]['carrier_record'])

    def test_observation_affects_recovery_identity(self):
        from msplatform.applications.tracing_recovery import tracing_applicability
        plain = self.plan(copy.deepcopy(self.case.observations))
        observed = self.plan(self.observations)
        self.assertNotEqual(tracing_applicability(plain), tracing_applicability(observed))
        self.assertEqual(observed['observations'], self.observations)

from unittest.mock import patch
from msplatform.applications.simion_tracing_plan import _birth_states

def pose(src,rotation,translation):
 return dict(schema_version=1,role='rigid_transform',from_frame_id=src,to_frame_id='world',rotation=rotation,translation_mm=translation)
class BirthFrameTests(unittest.TestCase):
 def setUp(self):
  self.row=dict(source_component_id='source',frame_id='source_local',particle_id=77,instrument_time_us=12.5,mass_amu=100,position_x_mm=1,position_y_mm=0,position_z_mm=0,velocity_x_m_s=0,velocity_y_m_s=1,velocity_z_m_s=0)
  source=pose('source_local',[[0,-1,0],[1,0,0],[0,0,1]],[10,0,0]);anchor=pose('native_local',[[1,0,0],[0,0,-1],[0,1,0]],[0,2,0])
  self.plan=dict(assembly_frame_id='world',scope=dict(instance_ids=['source','anchor']),components={'source':dict(local_frame_id='source_local'),'anchor':dict(local_frame_id='native_local')},composition=dict(instances=[dict(instance_id='anchor',transform=anchor),dict(instance_id='source',transform=source)]))
 def call(self,frame,plan=None):
  with patch('msplatform.applications.simion_tracing_plan._validate_birth_source',return_value=([self.row],object(),object())),patch('msplatform.applications.simion_tracing_plan.validate_component_particle_state_rows'):
   return _birth_states({},dict(composition_plan=plan or self.plan,native_frame_id=frame))[0][0]
 def test_world_and_noncommuting_native_anchor(self):
  world=self.call('world');self.assertEqual([world['position_'+a+'_mm'] for a in 'xyz'],[10,1,0]);self.assertEqual([world['velocity_'+a+'_m_s'] for a in 'xyz'],[-1,0,0]);self.assertEqual(world['instrument_time_us'],12.5)
  native=self.call('native_local');self.assertEqual([native['position_'+a+'_mm'] for a in 'xyz'],[10,0,1]);self.assertEqual([native['velocity_'+a+'_m_s'] for a in 'xyz'],[-1,0,0]);self.assertEqual(native['instrument_time_us'],12.5)
  renamed=copy.deepcopy(self.plan);renamed['scope']['instance_ids']=['renamed','source'];renamed['components']['renamed']=renamed['components'].pop('anchor');renamed['composition']['instances'][0]['instance_id']='renamed';self.assertEqual(self.call('native_local',renamed),native)
 def test_missing_and_ambiguous_anchor(self):
  with self.assertRaisesRegex(ValueError,'missing or ambiguous'):self.call('missing')
  p=copy.deepcopy(self.plan);p['scope']['instance_ids'].append('other');p['components']['other']=dict(local_frame_id='native_local');row=copy.deepcopy(p['composition']['instances'][0]);row['instance_id']='other';p['composition']['instances'].append(row)
  with self.assertRaisesRegex(ValueError,'missing or ambiguous'):self.call('native_local',p)


if __name__=='__main__': unittest.main()

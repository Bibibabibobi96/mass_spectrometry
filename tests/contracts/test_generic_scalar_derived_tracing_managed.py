from msplatform.assembly.scalar_interiors import InvalidNodeClassifier
"""Managed model-to-sample witness; inert leaves only, no native qualification."""

import copy
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.contracts import test_generic_scalar_binding as fixture
from tests.contracts.test_support.carrier_rf_pulse_scalar_owner_fixture import make_context
from msplatform.applications import simion_operations as operations
from msplatform.applications.linear_scalar_fields import admit_linear_samples
from msplatform.adapters.simion.prepared_model import RF_PHYSICS
from tests.contracts.test_support.generic_scalar_owner_harness import published_neutral_geometry_plan
from msplatform.execution.run_session import RunSession
from msplatform.io.manifest_records import file_record


def _inert_surface_path(native_args, private_root):
    """The inert leaf writes the CSV requested by the actual rewritten Lua spec."""
    script_index, = (i for i, value in enumerate(native_args) if Path(value).name == "build_frontend_geometry.lua")
    spec = Path(native_args[script_index + 1]).read_text(encoding="utf-8")
    binding, = re.findall(r'surface_witnesses=("(?:[^"\\]|\\.)*")', spec)
    path = Path(json.loads(binding))
    if path.suffix != ".csv" or not path.is_relative_to(private_root):
        raise AssertionError("Native geometry fixture requires a Store-private surface wire")
    return path


@unittest.skipUnless(os.name == "nt", "Windows process guard required")
class GenericScalarTracingManagedTests(unittest.TestCase):
    def test_derived_window_tracing_live_leases_and_failure(self):
        self._exercise(True)

    def _exercise(self, derived, recovery_callback=None, *, typed_grid=False):
        case = fixture.GenericScalarTests(methodName="runTest")
        case.setUp()
        self.addCleanup(case.doCleanups)
        from msplatform.adapters.simion.prepared_model import model_geometry

        compiled = model_geometry(case.model)
        original = RunSession.run_process
        calls = []
        field_guards = []
        tracing_guards = []
        tracing_refs = []
        tracing_checks = []
        expected_track_paths = set()
        fail_fly = [False]
        pause_counter = [0]
        fail_verify = [False]
        live_refs = []
        live_checks = []

        def inert(session, operation_id, *, immutable_input_records=(), **kwargs):
            if kwargs["role"] != "SIMION":
                return original(
                    session,
                    operation_id,
                    immutable_input_records=immutable_input_records,
                    **kwargs,
                )
            calls.append(operation_id)
            if operation_id in ('build_tracing_iob', 'verify_tracing_iob', 'tracing_fly'):
                tracing_guards.append({str(Path(row['path']).resolve()) for row in immutable_input_records})
            run = session.run_dir
            if operation_id in ('collision_build_01','collision_verify_01','background_build','background_verify','collision_iob_build','collision_iob_verify'):
                field_guards.append({str(Path(row['path']).resolve()) for row in immutable_input_records})
            code = "from pathlib import Path\nimport json\n"
            if operation_id == 'collision_verify_01' and fail_verify[0]:
                code += 'raise SystemExit(7)\n'
                return original(session, operation_id, executable=Path(sys.executable),arguments=['-I','-B','-c',code],role='GATE',stage='inert_model',limits=kwargs['limits'],immutable_input_records=immutable_input_records)
            if operation_id == "geometry_world":
                plan = published_neutral_geometry_plan(session)
                op = next(
                    row
                    for row in plan.operations
                    if row["operation_id"] == operation_id
                )
                for path in op["outputs"]:
                    if path.endswith("_surface.parquet"):
                        # The owner publishes Parquet after this child has stopped.
                        wire = _inert_surface_path(kwargs["arguments"], session.native_work_directory())
                        code += f'Path({str(wire)!r}).write_bytes(b"0,0,0,0.25,nil,nil\\n")\n'
                    elif path.endswith("_surface_state.json"):
                        dims = compiled.frontend_geometry["dimensions"]
                        pitch = compiled.frontend_geometry["pitch_mm"]
                        state = dict(
                            schema_version=1,
                            mode="present",
                            grid=dims,
                            pitch=[pitch] * 3,
                            scanned_nodes=None,
                            offset_nodes=None,
                        )
                        code += f'p=Path({path!r});p.parent.mkdir(parents=True,exist_ok=True);p.write_text({json.dumps(state)!r},encoding="utf8")\n'
                    else:
                        code += f'p=Path({path!r});p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b"INERT")\n'
                code += f'Path({op["optional_surface"]!r}).write_bytes(b"INERT")\nprint({op["success_marker"]!r})\n'
            elif operation_id in (
                "build_geometry",
                "verify_geometry",
                "build_model",
                "verify_model",
            ):
                if operation_id.startswith("build_"):
                    for path in (
                        run / "simion/geometry/geometry.iob",
                        run / "simion/geometry/geometry.fly2",
                    ):
                        code += f'p=Path({str(path)!r});p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b"INERT")\n'
                if operation_id == "verify_model":
                    code += f'm=json.loads(Path({str(session.input_dir / "compiled_model.json")!r}).read_text(encoding="utf8"));p=Path({str(run / "results/model_drive_readback.txt")!r});p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(dict(fixture="INERT_ONLY",model_identity_sha256=m["model_identity_sha256"],groups=m["native_drive_rows"],clock=m["drive"]["clock"])),encoding="utf8")\n'
                markers = {
                    "build_geometry": "NEUTRAL_WORLD_GEOMETRY_IOB=PASS",
                    "verify_geometry": "NEUTRAL_WORLD_GEOMETRY_IOB_REOPEN=PASS",
                    "build_model": "NEUTRAL_WORLD_MODEL_BUILD=PASS",
                    "verify_model": "NEUTRAL_WORLD_MODEL_READBACK=PASS",
                }
                code += f"print({markers[operation_id]!r})\n"
            elif operation_id in ("collision_build_01", "collision_verify_01"):
                target=run/'simion/collision/collision_01.pa'
                if operation_id=='collision_build_01':
                    code+=f'p=Path({str(target)!r});p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b"INERT");p.with_suffix(".pa-surf").write_bytes(b"INERT")\n'
                mode='BUILD' if operation_id=='collision_build_01' else 'VERIFY'
                code+=f'print("RAW_COLLISION_{mode}=PASS nodes=1 metal_nodes=1 surface_nodes=1 FIELD_STATUS=not_solved REFINE=False FLY=False")\n'
            elif operation_id in ("background_build", "background_verify"):
                target=run/'simion/collision/background.pa'
                if operation_id=='background_build':code+=f'p=Path({str(target)!r});p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b"INERT")\n'
                marker='NUMERICAL_CARRIER_REOPEN=PASS' if operation_id=='background_build' else 'NUMERICAL_CARRIER_COLD_REOPEN=PASS'
                code+=f'print({marker!r})\n'
            elif operation_id in ("collision_iob_build", "collision_iob_verify"):
                if operation_id=='collision_iob_build':
                    for target in (run/'simion/collision/collision.iob',run/'simion/collision/collision.fly2'):
                        code+=f'p=Path({str(target)!r});p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b"INERT")\n'
                marker='NEUTRAL_SAMPLED_COLLISION_IOB=PASS' if operation_id=='collision_iob_build' else 'NEUTRAL_SAMPLED_COLLISION_IOB_REOPEN=PASS'
                code+=f'print({marker!r})\n'
            elif operation_id in ('build_tracing_iob', 'verify_tracing_iob'):
                if operation_id == 'build_tracing_iob':
                    for path in (run/'simion/tracing/instrument.iob', run/'inputs/structural_seed/iob_seed_placeholder_01.pa0', run/'inputs/structural_seed/iob_seed_placeholder_02.pa0'):
                        code += f'p=Path({str(path)!r});p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b"INERT")\n'
                marker = 'NEUTRAL_SAMPLED_TRACING_IOB=PASS' if operation_id == 'build_tracing_iob' else 'NEUTRAL_SAMPLED_TRACING_IOB_REOPEN=PASS'
                code += f'print({marker!r})\n'
            elif operation_id == 'tracing_fly':
                if fail_fly[0]:
                    code += 'raise SystemExit(7)\n'
                else:
                    code += 'rows=json.loads(Path('+repr(str(session.input_dir/'canonical_source_states.json'))+').read_text(encoding="utf8"));print(\'RF_DYNAMICS_V1: {"grouped":1,"repulsion":"none","relativity":0,"segment_global":1}\')\n'
                    from tests.contracts.test_support.terminal_evidence_fixture import native_run_from_program, inert_wire_source
                    code += inert_wire_source()+"native_run="+repr(native_run_from_program(run/"simion/tracing/instrument.lua"))+"\n"
                    code += 'for ion,row in enumerate(rows,1):\n state=dict(event="source_release",reason="none",particle_id=row["particle_id"],ion=ion,instrument_time_us=row["instrument_time_us"],mass_amu=row["mass_amu"],charge_state=row["charge_state"],instance=1);state.update({a+"_mm":row["position_"+a+"_mm"] for a in "xyz"});state.update({"v"+a+"_mm_per_us":row["velocity_"+a+"_m_s"]/1000 for a in "xyz"});print("RF_NATIVE_STATE_V1: "+json.dumps(state));state.update(event="terminal",reason="unknown",instrument_time_us=2.);print("RF_NATIVE_STATE_V1: "+json.dumps(state));print("\\n".join(terminal_wire_lines(row,ion,native_run,2.,1)))\nprint("status,Fly completed. 2 splats")\n'
            else:
                raise AssertionError("unexpected operation " + operation_id)
            observe_field = operation_id == 'collision_build_01' and bool(live_refs)
            observe_tracing = operation_id in ('build_tracing_iob', 'verify_tracing_iob', 'tracing_fly') and bool(tracing_refs)
            if observe_field or observe_tracing:
                import threading, time
                from msplatform.storage import ArtifactStore
                pause_counter[0] += 1
                ready = Path(directory)/f'fixture_child_ready_{pause_counter[0]}'
                release = Path(directory)/f'fixture_child_release_{pause_counter[0]}'
                code = ('import time\nfrom pathlib import Path\n'
                        + f'Path({str(ready)!r}).write_text("ready")\n'
                        + f'while not Path({str(release)!r}).exists(): time.sleep(.05)\n' + code)
                result, errors = [], []
                def child():
                    try:
                        result.append(original(session, operation_id, executable=Path(sys.executable),
                            arguments=['-I','-B','-c',code], role='GATE', stage='inert_model',
                            limits=kwargs['limits'], immutable_input_records=immutable_input_records))
                    except BaseException as exc:
                        errors.append(exc)
                import contextvars
                worker_context = contextvars.copy_context()
                worker = threading.Thread(target=lambda: worker_context.run(child))
                worker.start()
                try:
                    deadline = time.monotonic()+30
                    while not ready.exists() and worker.is_alive() and time.monotonic()<deadline:
                        time.sleep(.05)
                    self.assertTrue(ready.exists(), 'inert child did not reach pause')
                    claim_store=ArtifactStore(Path(directory)/'store')
                    refs = tracing_refs if observe_tracing else live_refs
                    expected_claims={Path(ref['manifest']['path']).resolve().relative_to(claim_store.root).parts[3] for ref in refs}
                    with claim_store._db() as db:
                        actual_claims={row[0] for row in db.execute('SELECT asset_id FROM claims')}
                    self.assertTrue(expected_claims <= actual_claims)
                    if observe_tracing:
                        actual = {str(Path(row['path']).resolve()) for row in immutable_input_records}
                        self.assertTrue(expected_track_paths <= actual, operation_id)
                        tracing_checks.append((operation_id, len(refs), len(expected_track_paths)))
                    else:
                        live_checks.append(len(refs))
                finally:
                    release.parent.mkdir(parents=True, exist_ok=True)
                    release.write_text('release', encoding='utf8')
                    worker.join(30)
                if worker.is_alive():
                    raise RuntimeError('inert child did not exit')
                if errors:
                    raise errors[0]
                return result[0]
            return original(
                session,
                operation_id,
                executable=Path(sys.executable),
                arguments=["-I", "-B", "-c", code],
                role="GATE",
                stage="inert_model",
                limits=kwargs["limits"],
                immutable_input_records=immutable_input_records,
            )

        private = {
            "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": "",
            "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID": "",
            "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE": "",
        }
        with (
            tempfile.TemporaryDirectory(prefix="generic-dynamic-owner-") as directory,
            patch.dict(os.environ, private),
        ):
            context, _, _ = make_context(Path(directory))
            from msplatform.storage import ArtifactStore
            store = ArtifactStore(Path(directory) / "store")
            policy = json.loads(context.stage_policy_path.read_text(encoding="utf8"))
            for name in ("build_geometry", "prepare_model", "solve_fields", "export_assembly_world_scalar"):
                policy["stages"][name] = copy.deepcopy(policy["stages"]["trace"])
            policy["stages"]["solve_fields"]["limits"]["reserved_run_payload_bytes"] = 1048576
            context.stage_policy_path.write_text(json.dumps(policy), encoding="utf8")
            from tests.contracts import test_execution_runtime as owner_fixture
            from msplatform.execution.owner import run_managed_stage, standalone_native_store
            from msplatform.execution.completion import no_particle_batch_completion_api
            from msplatform.results.artifacts import open_artifact
            helper=owner_fixture.NormalOwnerTests()
            counter=[0]
            def publish(kind, data, metadata, *, payload, linked=None, sources=(), product_version=1):
                counter[0]+=1
                def action(session):
                    records={};outputs=[]
                    for name,value in data.items():
                        target=session.declare_file(session.result_dir/(name+('.pa' if name in ('field_v','field_valid') else '.h5' if name == 'scalar_grid' else '.bin' if isinstance(value,bytes) else '.json')),'required_evidence')
                        target.write_bytes(value if isinstance(value,bytes) else json.dumps(value,allow_nan=False).encode())
                        records[name]=file_record(session.canonical_path(target),'required_evidence');outputs.append(str(target))
                    for name,record in (linked or {}).items():
                        session.add_input(name,record)
                        if name in {'field_solution_manifest','prepared_manifest','geometry_manifest'}:records[name]=record
                    product_id={'field_solution':'solution','prepared_model':'model'}.get(kind,'product')
                    return dict(status='success',summary={'fixture':'INERT_ONLY'},output_paths=outputs,required_output_paths=outputs,retention_preserve_paths=[],manifest_extra_fields={'products':{product_id:dict(schema_version=product_version,kind=kind,status='complete',metadata=metadata,data=records)}})
                args=helper._arguments(Path(directory),action)
                args.update(run_id=f'20261115_1300{counter[0]:02d}__analysis__python__fixture',payload=payload,action_record=file_record(Path(__file__),'required_evidence'),completion_api=no_particle_batch_completion_api,source_references=[{'manifest_record':ref['manifest']} for ref in sources])
                args['artifact_store']=store
                with standalone_native_store(store,task_key='fixture:'+args['run_id'],budget=args['committed_new_bytes']) as source_scope:
                    result=run_managed_stage(context,**args)
                    source_scope['reported_status']=result['status']
                return open_artifact({'manifest':result['manifest'],'product_id':{'field_solution':'solution','prepared_model':'model'}.get(kind,'product')},expected_kind=kind)
            geometry_sample=publish('geometry_artifact',{'projection':case.projection},dict(backend='comsol',scope='geometry_only',native_reopen_verified=True),payload={'action':'build_comsol_geometry','assembly':case.snapshot,'projection':case.projection})
            owned_samples={}
            for name,row in case.samples.items():
                selected=open_artifact(row['reference'],expected_kind='scalar_field_samples')
                old_source=open_artifact({'manifest':selected.data_records['field_solution_manifest'],'product_id':'solution'},expected_kind='field_solution')
                source_data={key:(old_source.data_path(key).read_bytes() if key=='model' else json.loads(old_source.data_path(key).read_text(encoding='utf8'))) for key in old_source.data_records}
                prepared=publish('prepared_model',{},
                    dict(backend='comsol',scope='assembly_electrostatic_unsolved',geometry_source_reference=geometry_sample.reference),payload={'action':'fixture_model'},linked={'geometry_manifest':geometry_sample.reference['manifest']})
                solution=publish('field_solution',source_data,dict(old_source.metadata,
                    stationary_source={'reference':prepared.reference,'kind':'prepared_model'}),payload={'action':'fixture_stationary'},
                    linked={'prepared_manifest':prepared.reference['manifest']})
                sample_data={}
                for key in selected.data_records:
                    if key=='field_solution_manifest':continue
                    path=selected.data_path(key);sample_data[key]=path.read_bytes() if key in ('field_v','field_valid') else json.loads(path.read_text(encoding='utf8'))
                sample_data['report']['model_path']=str(solution.data_path('model'))
                if derived:
                    import struct
                    from msplatform.adapters.simion.standalone_pa_composition import PaHeader
                    grid=sample_data['grid'];grid['dimensions']=[5,5,5];grid['maximum_mm']=[4.,4.,4.];grid['point_count']=125
                    header=PaHeader(-2,1,10000.,5,5,5,1<<28,1.,1.,1.).pack()
                    sample_data['field_v']=header+struct.pack('<125d',*([0.]*125))
                    sample_data['field_valid']=header+struct.pack('<125d',0.,*([1.]*124))
                    sample_data['report'].update(grid,invalid_count=1,fem_valid=124)
                sample_meta = dict(selected.metadata)
                if typed_grid:
                    import numpy as np
                    from msplatform.adapters.simion.scalar_pa_payload import HEADER
                    from msplatform.io.cartesian_scalar_grid import CARTESIAN_SCALAR_GRID_FORMAT, write_cartesian_scalar_grid
                    target = Path(directory) / f'{name}.h5'
                    potential = np.frombuffer(sample_data.pop('field_v')[HEADER.size:], dtype='<f8')
                    mask = np.frombuffer(sample_data.pop('field_valid')[HEADER.size:], dtype='<f8').astype('u1')
                    mask_sha = write_cartesian_scalar_grid(target, grid=sample_data['grid'], sample_role='raw',
                        blocks=[(potential, mask)], block_points=len(potential))
                    sample_data['scalar_grid'] = target.read_bytes()
                    sample_meta.update(scalar_grid_format=CARTESIAN_SCALAR_GRID_FORMAT,
                                       scalar_grid_role='raw', mask_sha256=mask_sha,
                                       field_solution_product_id=solution.product_id)
                sample=publish('scalar_field_samples',sample_data,sample_meta,payload={'action':'fixture_scalar'},
                    linked={'field_solution_manifest':solution.reference['manifest'],'field_solution_model':solution.data_records['model']},
                    sources=(solution.reference,), product_version=2 if typed_grid else 1)
                owned_samples[name]=dict(reference=sample.reference,request=row['request'],weights=row['weights'])
            case.geometry=geometry_sample.reference
            case.samples=owned_samples
            selected_refs=[]
            original_refs=[]
            windows=None
            if derived:
                from msplatform.adapters.comsol.assembly_field_export import derive_world_scalar_support
                codec = {'scalar_grid_format': CARTESIAN_SCALAR_GRID_FORMAT} if typed_grid else {}
                base_samples={};window_samples={}
                for name,row in owned_samples.items():
                    base=derive_world_scalar_support(row['reference'],context=context,classifier_factory=InvalidNodeClassifier, artifact_store=store, **codec)
                    window=derive_world_scalar_support(row['reference'],context=context,classifier_factory=InvalidNodeClassifier, artifact_store=store, **codec)
                    self.assertEqual(base.metadata['original_samples_reference'],row['reference'])
                    self.assertEqual(window.metadata['original_samples_reference'],row['reference'])
                    selected_refs.extend([base.reference,window.reference]);original_refs.append(row['reference'])
                    base_samples[name]=dict(reference=base.reference,request=row['request'],weights=row['weights'])
                    window_samples[name]=window.reference
                case.samples=base_samples
                windows=[dict(name='window',active_box_mm=[[1.,2.],[1.,2.],[1.,2.]],samples=window_samples)]
            drive = copy.deepcopy(case.drive)
            drive["clock"] = {"phase_reference_instrument_time_us": 0.0}
            drive["clock_authority"] = {
                "example_resource": "instrument_clock_authority_v1.json"
            }
            with patch.object(RunSession, "run_process", new=inert):
                geometry = operations.build_geometry(compiled, context=context, artifact_store=store)
                model = operations.prepare_model(
                    geometry, drive=drive, physics=RF_PHYSICS, context=context, artifact_store=store
                )
                admitted = admit_linear_samples(
                    model_reference=model.reference,
                    assembly=case.assembly,
                    geometry_artifact=case.geometry,
                    operator=case.operator,
                    samples=case.samples,
                )
                # Evaluate the same owner-published model through the real Lua consumer and adapter.
                from msplatform.applications.field_admission import load_field_model

                case.model = load_field_model(model.reference).model
                case.model_reference = model.reference
                if not derived:case.test_actual_lua_model_and_scalar_adapter()
                selection=dict(geometry_artifact=case.geometry,operator=case.operator,samples=case.samples)
                if derived:live_refs.extend([*selected_refs,*original_refs])
                if windows is not None:selection['refinement_windows']=windows
                field=operations.solve_fields(model,numerics={},context=context, artifact_store=store,scalar_field_basis=selection)
                self.assertEqual(field.metadata['field_representation'],'neutral_sampled_basis_with_collision_geometry')
                self.assertEqual((field.metadata['refine_calls'],field.metadata['compute_calls'],field.metadata['fly_calls']),(0,0,0))
                from tests.contracts.test_simion_rf_tracing import rf_tracing_case
                _, _, packet, _, propagation, numerics = rf_tracing_case()
                packet['clock'] = {key: case.model.document['drive']['clock'][key] for key in ('clock_epoch_id', 'authority_sha256')}
                source_names = [next(name for name, groups in case.drive['groups'].items()
                                     if any(value['kind'] == kind for value in groups.values()))
                                for kind in ('rf', 'pulse')]
                for row, name in zip(packet['rows'], source_names, strict=True):
                    row['clock_epoch_id'] = case.model.document['drive']['clock']['clock_epoch_id']
                    row['source_component_id'] = name
                    row['target_component_id'] = name
                    row['frame_id'] = 'toy_local'
                    mother = packet['mother']['records'][row['particle_id']]
                    mother['clock_epoch_id'] = case.model.document['drive']['clock']['clock_epoch_id']
                    mother['source_component_id'] = name
                    mother['target_component_id'] = name
                    mother['frame_id'] = 'toy_local'
                scalar_record_keys = ('scalar_grid', 'grid') if typed_grid else ('field_v', 'field_valid', 'grid')
                if derived:
                    tracing_refs.extend([*selected_refs, *original_refs])
                    selected_paths = {key: set() for key in scalar_record_keys}
                    for reference in selected_refs:
                        sample = open_artifact(reference, expected_kind='scalar_field_samples')
                        for key in selected_paths:
                            selected_paths[key].add(str(sample.data_path(key).resolve()))
                    for key in scalar_record_keys[:-1]:
                        self.assertEqual(len(selected_paths[key]), 4)
                    # Derived base/window products forward each original small grid.
                    self.assertEqual(len(selected_paths['grid']), 2)
                    expected_track_paths.update(*selected_paths.values())
                    self.assertEqual(len(tracing_refs), 6)
                    self.assertEqual(len(expected_track_paths), 6 if typed_grid else 10)
                trajectory = operations.trace_particles(field, packet, propagation=propagation,
                    observations=dict(plane_observations=[]), numerics=numerics, context=context, artifact_store=store)
                self.assertEqual(trajectory.metadata['mother_count'], 2)
                self.assertEqual(trajectory.metadata['execution_count'], 2)
                collection = json.loads(trajectory.data_path('collection').read_text(encoding='utf8'))
                self.assertEqual([row['particle_id'] for row in collection['native_terminals']], [7, 91])
                provenance=json.loads(trajectory.data_path('source_provenance').read_text(encoding='utf-8'))
                self.assertNotIn('original_mother', collection)
                self.assertEqual(provenance['mother_records'], list(packet['mother']['records'].values()))
                self.assertEqual(collection['clock_epoch_id'], packet['clock']['clock_epoch_id'])
                program = (trajectory.manifest_location.parent/'simion/tracing/instrument.lua').read_text(encoding='utf8')
                self.assertIn('local rf_static_operating=true', program)
                self.assertIn('function segment.efield_adjust()', program)
                self.assertIn('refinement_windows', program)
                self.assertEqual([row[0] for row in tracing_checks], ['build_tracing_iob', 'verify_tracing_iob', 'tracing_fly'])
                self.assertTrue(all(row[1:] == (6, len(expected_track_paths)) for row in tracing_checks))
                self.assertEqual(len(tracing_guards), 3)
                tracked_paths = {str(open_artifact(row['reference'], expected_kind='scalar_field_samples').data_path(key).resolve())
                                 for row in case.samples.values() for key in scalar_record_keys}
                for guards in tracing_guards:
                    self.assertTrue(tracked_paths <= guards)
                # The FieldBundle basis is the sole authority and its bytes must remain valid.
                basis_path = field.data_path('sampled_basis')
                original_basis = basis_path.read_bytes()
                try:
                    basis_path.write_bytes(original_basis + b' ')
                    with patch('msplatform.execution.owner.run_managed_stage') as blocked:
                        with self.assertRaisesRegex(AssertionError, "manifest sampled_basis byte count changed"):
                            operations.trace_particles(field, packet, propagation=propagation,
                                observations=dict(plane_observations=[]), numerics=numerics, context=context, artifact_store=store)
                        blocked.assert_not_called()
                finally:
                    basis_path.write_bytes(original_basis)
                if derived:self.assertEqual(live_checks,[6]);live_refs.clear()
                self.assertEqual(len(field_guards),6)
                for guarded in field_guards:self.assertTrue(tracked_paths <= guarded)
                missing=dict(case.samples);missing.pop('one')
                with patch('msplatform.execution.owner.run_managed_stage') as blocked:
                    with self.assertRaisesRegex(ValueError,'span'):
                        operations.solve_fields(model,numerics={},context=context, artifact_store=store,scalar_field_basis=dict(geometry_artifact=case.geometry,operator=case.operator,samples=missing))
                    blocked.assert_not_called()
                from msplatform.execution.processes import ProcessExecutionError
                fail_fly[0] = True
                with self.assertRaises(ProcessExecutionError):
                    operations.trace_particles(field, packet, propagation=propagation,
                        observations=dict(plane_observations=[]), numerics=numerics, context=context, artifact_store=store)
                self.assertEqual([row[0] for row in tracing_checks[-3:]],
                                 ['build_tracing_iob', 'verify_tracing_iob', 'tracing_fly'])
                self.assertTrue(all(row[1:] == (6, len(expected_track_paths)) for row in tracing_checks))
                if recovery_callback is not None:
                    recovery_callback(field, packet, propagation, numerics, context, tracing_refs,
                                      expected_track_paths, inert, original, directory)
                tracing_refs.clear()
                from msplatform.execution.capacity_protection import load_capacity_protection_leases
                self.assertEqual(load_capacity_protection_leases(context.workspace/'artifacts')['audit'], [])
            self.assertEqual(
                admitted["model_identity_sha256"],
                model.metadata["model_identity_sha256"],
            )
            self.assertEqual(
                calls[:11],
                [
                    "geometry_world",
                    "build_geometry",
                    "verify_geometry",
                    "build_model",
                    "verify_model",
                    "collision_build_01", "collision_verify_01", "background_build",
                    "background_verify", "collision_iob_build", "collision_iob_verify",
                ],
            )

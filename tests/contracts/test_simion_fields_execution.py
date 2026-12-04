"""Field-stage data/identity and actual owned inert-process transport, no SIMION."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.contracts.test_simion_model_execution import model_plan
from tests.contracts.test_simion_prepared_model import model_inputs
from msplatform.adapters.simion.downstream_fields_worker import DOWNSTREAM_RESOURCES, run_downstream
from msplatform.adapters.simion.field_identity import downstream_identity
from msplatform.adapters.simion.prepared_model import model_geometry
from msplatform.adapters.simion.assembly_fields import plan_fields_execution
from msplatform.backends.simion.model import compile_prepared_model, PHYSICS
from msplatform.backends.simion.native_plans import _plan_downstream_solve_with_assets
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.execution import owner
from msplatform.execution.capacity_policy import load_capacity_policy as _capacity_policy
from msplatform.execution.context import ExecutionContext
from msplatform.io.manifest_records import file_record
from msplatform.execution.payload_inputs import materialize_payloads
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.execution.processes import ProcessExecutionError
from msplatform.io.file_identity import file_sha256
from msplatform.storage import ArtifactStore

LUA = Path(shutil.which("lua") or shutil.which("lua5.1") or "C:/Program Files/SIMION-2020/lua.exe")


def field_case(root):
    model, assets, _seed, _plan = model_plan(root)
    _assembly, numerical, _compiled, _drive = model_inputs(root/'numerical-author')
    domains = copy.deepcopy(numerical['frontend_domains'])
    for value in domains.values():
        value['refine_convergence_v'] = dict(carrier_off=.001, rf_reference=.002, pulse_delta=.003)
    numerics = dict(frontend_domains=domains, rf_reference_voltage_v=10000.,
        downstream_convergence_v=dict(flight_tube=.001, detector=.002, reflectron=.003))
    assets = {role:assets[role] for role in ('flight_tube','reflectron','detector')}
    resources = {name:native_resource_path(name) for name in DOWNSTREAM_RESOURCES}
    tool = dict(release='SIMION 2020', executable_bytes=Path(sys.executable).stat().st_size,
        executable_sha256=file_sha256(sys.executable))
    # The tool is deliberately Python for the inert transport fixture, not a
    # statement that a native SIMION executable or numerical result was tested.
    identity = downstream_identity(model_geometry(model, downstream_drive=True).downstream_specs, raw_assets=assets, convergence_v=numerics['downstream_convergence_v'],
        tool_identity=tool, builder_identities={name:file_sha256(path) for name,path in resources.items()})
    return model, assets, numerics, resources, identity


class FieldExecutionPlanningTests(unittest.TestCase):
    def test_declared_downstream_resources_cover_real_literal_loads_without_lua(self):
        """Keep declaration coverage on CI where the plain Lua test is skipped."""
        import re
        from msplatform.adapters.simion.assembly_fields import FIELD_RESOURCES
        pending=list(DOWNSTREAM_RESOURCES)
        seen=set()
        while pending:
            name=pending.pop()
            if name in seen:continue
            seen.add(name)
            self.assertIn(name,DOWNSTREAM_RESOURCES)
            self.assertIn(name,FIELD_RESOURCES)
            text=native_resource_path(name).read_text(encoding='utf-8')
            pending.extend(re.findall(r"(?:loadfile|dofile)\(resource_dir\s*\.\.\s*['\"]/([^'\"]+)['\"]",text))
        self.assertIn('gem2pa_geometry.lua',seen)

    @unittest.skipUnless(LUA.is_file(),'plain Lua interpreter unavailable')
    def test_all_actual_downstream_builders_load_frozen_transitive_closure_before_native(self):
        """Execute real builder prefixes, stopping at the first native PA call.

        This is not a replacement/inert builder: its real loadfile/dofile and
        physical projection validation execute. No SIMION/PA API is executed.
        """
        from msplatform.adapters.simion.assembly_fields import FIELD_RESOURCES
        from msplatform.adapters.simion.lua_serialization import lua_value
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            model,assets,numerics,resources,identity=field_case(root/'author')
            frozen=root/'frozen';frozen.mkdir()
            for name in DOWNSTREAM_RESOURCES:
                (frozen/name).write_bytes(resources[name].read_bytes())
            plan,_assets=_plan_downstream_solve_with_assets(model,raw_geometry_assets=assets,
                working_directory=root/'work',convergence_v=numerics['downstream_convergence_v'],
                exporter_resource=frozen/'export_standalone_pa.lua',verifier_resource=frozen/'audit_downstream_fields.lua')
            for path,text in plan.materializations.items():
                target=Path(path);target.parent.mkdir(parents=True,exist_ok=True)
                target.write_text(text,encoding='utf-8',newline='\n')
            def invoke(operation):
                arguments=operation['arguments']
                script=root/(operation['operation_id']+'.lua')
                script.write_text('arg='+lua_value(arguments[4:])+"\n"+
                    "local entered=false\nsimion={pas={close=function() entered=true;error('EXPECTED_NATIVE_BOUNDARY') end}}\n"+
                    'local okay,message=pcall(function() dofile('+lua_value(str(frozen/Path(arguments[3]).name))+') end)\n'+
                    "assert(not okay and entered and tostring(message):find('EXPECTED_NATIVE_BOUNDARY',1,true),tostring(message))\nprint('ACTUAL_BUILDER_CLOSURE_PASS')\n",
                    encoding='utf-8',newline='\n')
                return subprocess.run([str(LUA),str(script)],cwd=root,
                    capture_output=True,text=True,encoding='utf-8',timeout=30)
            builders=[operation for operation in plan.operations if operation['operation_id'].startswith('solve_')]
            self.assertEqual(len(builders),3)
            for operation in builders:
                with self.subTest(builder=operation['operation_id']):
                    result=invoke(operation)
                    self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                    self.assertIn('ACTUAL_BUILDER_CLOSURE_PASS',result.stdout)
            self.assertIn('gem2pa_geometry.lua',FIELD_RESOURCES)
            original=resources['gem2pa_geometry.lua'].read_bytes()
            (frozen/'gem2pa_geometry.lua').unlink()
            for operation in builders:
                with self.subTest(missing='gem2pa_geometry.lua',builder=operation['operation_id']):
                    result=invoke(operation)
                    self.assertNotEqual(result.returncode,0)
                    self.assertIn('gem2pa_geometry.lua',result.stderr)
                    self.assertNotIn('ACTUAL_BUILDER_CLOSURE_PASS',result.stdout)
            changed={name:file_sha256(path) for name,path in resources.items()}
            changed['gem2pa_geometry.lua']='F'*64
            self.assertNotEqual(identity,downstream_identity(model_geometry(model, downstream_drive=True).downstream_specs,raw_assets=assets,
                convergence_v=numerics['downstream_convergence_v'],tool_identity=identity['tool_identity'],builder_identities=changed))
            self.assertEqual(native_resource_path('gem2pa_geometry.lua').read_bytes(),original)

    def test_graph_has_real_member_downstream_copy_and_source_free_workbench_operations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model, _assets, numerics, _resources, _identity = field_case(root)
            before = copy.deepcopy(numerics)
            plan = plan_fields_execution(model, numerics=numerics)
            self.assertEqual(numerics, before)
            ids = plan['expected_operation_ids']
            self.assertEqual(ids, ['materialize_geometry', 'frontend_parent_carrier_off',
                'frontend_parent_rf_reference', 'frontend_parent_pulse_delta', 'downstream_fields',
                'materialize_field_responses', 'build_fields', 'verify_fields'])
            self.assertEqual(plan['operation_dependencies']['materialize_field_responses'], ids[1:5])
            self.assertEqual(plan['operation_dependencies']['verify_fields'], ['build_fields'])
            reused = plan_fields_execution(model, numerics=numerics,
                reuse_fields_reference={'manifest':{}, 'product_id':'fields'})
            self.assertEqual(reused['expected_operation_ids'], ids)
            self.assertTrue(reused['reuse_requested'])
            self.assertFalse(plan['reuse_requested'])
            for invalid in ({}, {**numerics,'ignored_mesh_override':1},
                            {**numerics,'downstream_convergence_v':dict(flight_tube=0)}):
                with self.assertRaises((ValueError, KeyError)):
                    plan_fields_execution(model, numerics=invalid)

    def test_downstream_identity_excludes_temporal_drive_but_binds_actual_spatial_inputs(self):
        from msplatform.backends.simion import field_closure
        self.assertFalse(hasattr(field_closure, 'downstream_identity'))
        with tempfile.TemporaryDirectory() as directory:
            model, assets, numerics, resources, identity = field_case(Path(directory))
            document = model.document
            drive = copy.deepcopy(document['drive'])
            drive['pulse']['time_us'] += 1
            for groups in drive['groups'].values():
                for group in groups.values():
                    if group['kind'] == 'rf':
                        group['frequency_hz'] *= 2
                        group['phase_rad'] += .1
            from msplatform.adapters.simion.prepared_model import model_geometry
            changed = compile_prepared_model(model_geometry(model), document['components_resolved'], drive=drive, physics=PHYSICS)
            kwargs = dict(raw_assets=assets, convergence_v=numerics['downstream_convergence_v'],
                tool_identity=identity['tool_identity'], builder_identities={name:file_sha256(path) for name,path in resources.items()})
            self.assertEqual(downstream_identity(model_geometry(changed, downstream_drive=True).downstream_specs, **kwargs), identity)
            voltage_drive = copy.deepcopy(document['drive'])
            reflectron = next(groups for groups in voltage_drive['groups'].values()
                              if 'reflectron_stage1_ring_1' in groups)
            reflectron['reflectron_stage1_ring_1']['voltage_v'] += 1
            voltage_model = compile_prepared_model(model_geometry(model), document['components_resolved'],
                                                  drive=voltage_drive, physics=PHYSICS)
            self.assertNotEqual(downstream_identity(model_geometry(voltage_model, downstream_drive=True).downstream_specs, **kwargs), identity)
            for field in ('raw_assets','convergence_v','tool_identity','builder_identities'):
                broken = copy.deepcopy(kwargs)
                if field == 'raw_assets': broken[field]['detector']['raw_record']['sha256'] = 'F'*64
                elif field == 'convergence_v': broken[field]['reflectron'] *= 2
                elif field == 'tool_identity': broken[field]['executable_sha256'] = 'F'*64
                else: broken[field]['build_reflectron_variant.lua'] = 'F'*64
                with self.subTest(field=field):
                    self.assertNotEqual(downstream_identity(model_geometry(model, downstream_drive=True).downstream_specs, **broken), identity)

    def test_response_exports_are_private_stage_standalone_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model, assets, numerics, resources, _identity = field_case(root)
            plan, bindings = _plan_downstream_solve_with_assets(model, raw_geometry_assets=assets,
                working_directory=root/'work', convergence_v=numerics['downstream_convergence_v'],
                exporter_resource=resources['export_standalone_pa.lua'],
                verifier_resource=resources['audit_downstream_fields.lua'])
            responses = next(row for row in bindings if row['role'] == 'reflectron')['response_paths']
            operations = [row for row in plan.operations if row['operation_id'].startswith('export_reflectron_response_')]
            self.assertTrue(responses)
            self.assertEqual(len(operations), len(responses))
            for index, (operation, output) in enumerate(zip(operations, responses, strict=True), 1):
                self.assertTrue(output.endswith('reflectron_response_'+str(index)+'.pa'))
                self.assertEqual(operation['outputs'], [output])
                self.assertIn('reflectron.pa'+str(index), operation['arguments'][-2])
                self.assertLess(list(plan.operations).index(operation),
                                next(i for i, row in enumerate(plan.operations) if row['operation_id'] == 'audit_downstream'))

    def test_reflectron_response_reader_authenticates_order_identity_grid_and_bytes(self):
        from msplatform.backends.simion.field_closure import load_reflectron_response_records
        from msplatform.results.artifacts import OpenedArtifact
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            records = {}
            for response_id in (1,2):
                path = root/('reflectron_response_'+str(response_id)+'.pa')
                path.write_bytes(b'INERT_RESPONSE_'+bytes([response_id]))
                records['response_'+str(response_id)] = file_record(path, 'solver_native_binary')
            model_identity = 'A'*64
            spatial_identity = dict(schema_version=1, identity_sha256='B'*64)
            grid = dict(nx=10, ny=11, nz=12, dx_mm=.1, dy_mm=.1, dz_mm=.1)
            basis = dict(schema_version=2, model_identity_sha256=model_identity,
                downstream_identity=spatial_identity, grid=grid, symmetry='2dcylindrical',
                responses=[dict(response_id=index, data_key='response_'+str(index)) for index in (1,2)])
            metadata = dict(model_identity_sha256=model_identity, downstream_identity=spatial_identity,
                reflectron_response_basis=basis)
            reference = dict(manifest=dict(path=str(root/'run_manifest.json'), bytes=1, sha256='D'*64),
                product_id='fields')
            def artifact(value):
                return OpenedArtifact(kind='field_bundle', product_id='fields', reference=reference,
                    metadata=value, records=records, paths={key:Path(row['path']) for key,row in records.items()},
                    producer={}, manifest_location=root/'run_manifest.json')
            kwargs = dict(expected_model_identity_sha256=model_identity,
                expected_downstream_identity=spatial_identity, expected_grid=grid,
                expected_symmetry='2dcylindrical')
            actual = load_reflectron_response_records(artifact(metadata), **kwargs)
            self.assertEqual(actual, [dict(records['response_'+str(index)], response_id=index) for index in (1,2)])
            faults = {}
            faults['missing'] = dict(metadata, reflectron_response_basis=None)
            faults['legacy_family'] = dict(metadata, reflectron_response_basis=dict(basis, schema_version=1))
            for case in ('reordered','duplicated','duplicated_keys','wrong_model','wrong_spatial',
                         'wrong_grid','wrong_symmetry','extra_field'):
                changed = copy.deepcopy(basis)
                if case == 'reordered': changed['responses'].reverse()
                elif case == 'duplicated': changed['responses'] = [changed['responses'][0]]*2
                elif case == 'duplicated_keys': changed['responses'][1]['data_key'] = 'response_1'
                elif case == 'wrong_model': changed['model_identity_sha256'] = 'F'*64
                elif case == 'wrong_spatial': changed['downstream_identity'] = {}
                elif case == 'wrong_grid': changed['grid'] = dict(grid, nx=99)
                elif case == 'wrong_symmetry': changed['symmetry'] = '3dplanar'
                else: changed['unexpected'] = True
                faults[case] = dict(metadata, reflectron_response_basis=changed)
            for case, changed in faults.items():
                with self.subTest(case=case), self.assertRaises(ValueError):
                    load_reflectron_response_records(artifact(changed), **kwargs)
            for case, override in (('expected_model',dict(expected_model_identity_sha256='F'*64)),
                                   ('expected_grid',dict(expected_grid=dict(grid, nx=99)))):
                with self.subTest(case=case), self.assertRaises(ValueError):
                    load_reflectron_response_records(artifact(metadata), **dict(kwargs, **override))
            path = root/'reflectron_response_2.pa'
            original = path.read_bytes()
            path.write_bytes(b'TAMPERED')
            with self.assertRaises((ValueError, AssertionError)):
                load_reflectron_response_records(artifact(metadata), **kwargs)
            path.write_bytes(original)


INERT_DOWNSTREAM = r'''
"""TEST ONLY: real Python processes producing inert protocol bytes, never PA data."""
import json
from msplatform.adapters.simion import downstream_fields_worker as worker
original=worker._native_operation
def inert(context,op,**kwargs):
    audit=op['operation_id']=='audit_downstream'
    text=json.dumps({'status':'success','fixture':'INERT_NOT_NATIVE_EVIDENCE',
        'checked_assets':[{'role':role} for role in ('flight_tube','reflectron','detector')]}) if audit else 'INERT_NOT_SOLVED_PA'
    code="from pathlib import Path;outputs="+repr(op['outputs'])+";text="+repr(text)+"\nfor p in outputs:\n path=Path(p);path.parent.mkdir(parents=True,exist_ok=True)\n if not path.exists(): path.write_text(text,encoding='utf-8')\nprint("+repr(op['success_marker'])+")"
    return original(context,dict(op,arguments=['-c',code]),**kwargs)
worker._native_operation=inert
worker.main()
'''


def inert_downstream_source():
    source_root = Path(__file__).resolve().parents[2]/'src'
    return 'import sys\nsys.path.insert(0,'+repr(str(source_root))+')\n'+INERT_DOWNSTREAM


@unittest.skipUnless(os.name == 'nt' and shutil.which('pwsh'), 'Windows PowerShell required')
class DownstreamWorkerTests(unittest.TestCase):
    def test_actual_public_execution_alias_reaches_the_same_owned_worker_and_original_release(self):
        actual_owner = owner.run_managed_stage
        observations = []
        def managed(*args, **options):
            if getattr(options['action'], '_alias_observed', False):
                return actual_owner(*args, **options)
            original_action = options['action']
            def action(session):
                alias = session.run_dir
                canonical = session.artifact_run_dir.resolve()
                self.assertNotEqual(alias, canonical)
                self.assertEqual(alias.resolve(), canonical)
                self.assertEqual(Path(session.package['execution_alias']), alias)
                result = original_action(session)
                request_path = canonical/'inputs/downstream_fields.json'
                request = json.loads(request_path.read_text(encoding='utf-8'))
                parameters = request['parameters']
                work = Path(parameters['working_directory'])
                self.assertNotEqual(work, work.resolve())
                self.assertTrue(work.is_relative_to(alias))
                self.assertTrue(work.resolve().is_relative_to(canonical))
                self.assertEqual(Path(parameters['run_directory']), canonical)
                self.assertEqual(Path(parameters['log_directory']), canonical/'logs/downstream_fields')
                self.assertEqual(Path(parameters['receipt_path']), canonical/'results/downstream_fields.json')
                report = json.loads(Path(parameters['receipt_path']).read_text(encoding='utf-8'))
                self.assertEqual(report['request']['path'], str(request_path))
                self.assertEqual(report['native_count'], 5 + len(next(row for row in report['assets'] if row['role'] == 'reflectron')['response_records']))
                observations.append(dict(run_id=session.run_id, alias=str(alias), canonical=str(canonical),
                    request_record=report['request'], working_directory=str(work),
                    worker_native_observations=report['native_operations']))
                return result
            action._alias_observed = True
            options.update(action=action, use_short_execution_path=True)
            return actual_owner(*args, **options)
        with patch.object(owner, 'run_managed_stage', side_effect=managed):
            # Reuse all original scientific/protocol/source-byte/release assertions.
            self.test_actual_worker_uses_owned_raw_surface_closure_and_one_outer_release()
        self.assertEqual(len(observations), 1, observations)
        self.assertFalse(Path(observations[0]['alias']).exists())
        print('INERT_DOWNSTREAM_ALIAS_PROOF='+json.dumps(observations, ensure_ascii=True), flush=True)

    def test_real_worker_rejects_relative_and_outside_working_paths_preserving_primary_and_secondary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')), tools={'simion':Path(sys.executable)},
                host_state_path=Path(os.environ['MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH']),
                policy_path=resource_path('host_resource_policy.json'))
            actual_process = RunSession.run_process
            def inert_preflight(session, operation_id, **options):
                options.update(role='GATE', stage='inert_downstream_preflight')
                return actual_process(session, operation_id, **options)
            for case in ('relative', 'outside'):
                with self.subTest(case=case):
                    run = root/case
                    for name in ('inputs','results','logs'):
                        (run/name).mkdir(parents=True, exist_ok=True)
                    (run/'run_config.json').write_text('{"inputs":{}}', encoding='utf-8')
                    session = RunSession(context=context, artifact_root=root/'not-used-artifact-root',
                        run_id='inert-downstream-path-'+case, project='software_fixture', mode='analysis',
                        package=dict(run_dir=str(run), artifact_run_dir=str(run)), capacity_session={},
                        execution_request=run/'not-used.json', result_path=run/'result.json',
                        expected_operation_ids=('downstream_fields',))
                    work = Path('relative/downstream') if case == 'relative' else root/'outside-owned-run'
                    parameters = dict(compiled_model_record={}, raw_geometry_assets={}, owned_geometry_records=[],
                        working_directory=work, convergence_v={}, resources={}, spatial_identity={})
                    with patch.object(session, 'renew_capacity', return_value={}), \
                            patch.object(RunSession, 'run_process', inert_preflight):
                        with self.assertRaises(ProcessExecutionError) as caught:
                            run_downstream(session, parameters=parameters, limits={})
                    self.assertTrue(caught.exception.observed_process_exit_confirmed)
                    self.assertTrue(session.writers_stopped)
                    self.assertEqual(session.operations[0]['observation']['returncode'], 1)
                    self.assertEqual(len(session.resource_releases), 1)
                    error = (run/'logs/operation_0001.stderr.log').read_text(encoding='utf-8')
                    primary = 'ValueError: downstream stage paths escape the original run'
                    secondary = 'Downstream request binding preservation failed:'
                    self.assertIn(primary, error)
                    self.assertIn(secondary, error)
                    self.assertLess(error.index(primary), error.index(secondary))
                    self.assertFalse((run/'results/downstream_fields.json').exists())
                    self.assertFalse((root/'outside-owned-run').exists())
                    print('INERT_DOWNSTREAM_PATH_REFUSAL='+json.dumps(dict(case=case,
                        operations=session.operations, releases=session.resource_releases), ensure_ascii=True), flush=True)

    def test_worker_accepts_real_frozen_model_identity_and_refuses_mismatch(self):
        from msplatform.adapters.simion import downstream_fields_worker as worker
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            model, assets, numerics, resources, identity = field_case(root)
            run = root / 'run'
            run.mkdir()
            model_path = run / 'compiled_model.json'
            model_path.write_text(json.dumps(model.document), encoding='utf8')
            record = file_record(model_path, 'required_evidence')
            context = SimpleNamespace(tools={'simion': Path(sys.executable)})
            kwargs = dict(compiled_model_record=record, raw_geometry_assets=assets, owned_geometry_records=[],
                run_directory=run, working_directory=run/'work', log_directory=run/'logs',
                receipt_path=run/'receipt.json', convergence_v=numerics['downstream_convergence_v'],
                resources=resources, spatial_identity=identity, limits={})
            with patch.object(worker, 'inherited_host_token', return_value='inert'), \
                    patch.object(worker, '_plan_downstream_solve_with_assets', side_effect=RuntimeError('plan reached')) as plan:
                with self.assertRaisesRegex(RuntimeError, 'plan reached'):
                    worker.execute_downstream(context, **kwargs)
                plan.assert_called_once()
                changed = copy.deepcopy(identity)
                changed['physical_inputs']['detector']['grid']['nx'] += 1
                plan.reset_mock()
                with self.assertRaisesRegex(ValueError, 'spatial identity differs'):
                    worker.execute_downstream(context, **dict(kwargs, spatial_identity=changed))
                plan.assert_not_called()

    def test_large_executable_evidence_role_preserves_bytes_sha_and_avoids_pa_reader(self):
        from msplatform.adapters.simion import downstream_fields_worker as worker
        from msplatform.io import manifest_records
        if not os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN'):
            self.skipTest('public GATE lease required for no-launch downstream preflight')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            model,assets,numerics,resources,identity=field_case(root)
            run=root/'run';run.mkdir()
            model_path=run/'compiled_model.json'
            model_path.write_text(json.dumps(model.document),encoding='utf-8')
            record=file_record(model_path,'required_evidence')
            context=ExecutionContext(workspace=root,python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')),tools={'simion':Path(sys.executable)},
                host_state_path=Path(os.environ['MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH']),
                policy_path=resource_path('host_resource_policy.json'))
            for case in ('valid_tool_bad_builder','tool_sha','tool_bytes'):
                changed=copy.deepcopy(identity)
                if case=='tool_sha':changed['tool_identity']['executable_sha256']='F'*64
                elif case=='tool_bytes':changed['tool_identity']['executable_bytes']+=1
                else:changed['builder_identities']['build_detector_variant.lua']='F'*64
                expected='spatial identity differs' if case=='valid_tool_bad_builder' else 'SHA-256 changed' if case=='tool_sha' else 'byte count changed'
                with self.subTest(case=case), patch.object(manifest_records,'_UNBUFFERED_SOLVER_PAYLOAD_BYTES',1), patch.object(
                        manifest_records,'file_sha256_unbuffered',side_effect=AssertionError('exe is not a solver PA')) as unbuffered, patch.object(
                        worker,'_native_operation',side_effect=AssertionError('no native launch')) as native:
                    with self.assertRaisesRegex((ValueError,AssertionError),expected):
                        worker.execute_downstream(context,compiled_model_record=record,raw_geometry_assets=assets,
                            owned_geometry_records=[],run_directory=run,working_directory=run/'simion/downstream',
                            log_directory=run/'logs/downstream',receipt_path=run/'results/receipt.json',
                            convergence_v=numerics['downstream_convergence_v'],resources=resources,spatial_identity=changed,limits={})
                    unbuffered.assert_not_called()
                    native.assert_not_called()
                    self.assertFalse((run/'results/receipt.json').exists())

    def test_actual_worker_uses_owned_raw_surface_closure_and_one_outer_release(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model, assets, numerics, resources, identity = field_case(root)
            source_before = {Path(row['path']):Path(row['path']).read_bytes() for asset in assets.values()
                             for row in [asset['raw_record'],*asset['surface_records']]}
            script = root/'inert_downstream.py'
            script.write_text(inert_downstream_source(), encoding='utf-8')
            budget = root/'budget.json'
            budget.write_text('{"bytes":10485760}', encoding='utf-8')
            context = ExecutionContext(workspace=root/'study', python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')), tools={'simion':Path(sys.executable)},
                host_state_path=root/'private.sqlite3', policy_path=resource_path('host_resource_policy.json'))
            actual = RunSession.run_process
            def inert_transport(session, operation_id, **kwargs):
                if operation_id == 'downstream_fields':
                    self.assertEqual(kwargs['arguments'][4:6], ['-m','msplatform.adapters.simion.downstream_fields_worker'])
                    kwargs['arguments'] = ['-I','-B','-X','utf8',str(script),kwargs['arguments'][-1]]
                try:
                    return actual(session, operation_id, **kwargs)
                except BaseException as failure:
                    for path in session.log_dir.glob('*.stderr.log'):
                        failure.add_note('INERT_STDERR='+path.read_text(encoding='utf-8'))
                    raise
            reports = []
            def action(session):
                model_path = session.declare_file(session.input_dir/'compiled_model.json', 'required_evidence')
                model_path.write_text(json.dumps(model.document), encoding='utf-8')
                record = file_record(model_path, 'required_evidence')
                session.add_input('compiled_model', record)
                session.add_input('inert_fixture', file_record(script, 'required_evidence'))
                work = session.run_dir/'simion/downstream'
                plan, bindings = _plan_downstream_solve_with_assets(model, raw_geometry_assets=assets,
                    working_directory=work, convergence_v=numerics['downstream_convergence_v'],
                    exporter_resource=resources['export_standalone_pa.lua'], verifier_resource=resources['audit_downstream_fields.lua'])
                for path in plan.declared_outputs:
                    session.declare_file(path, 'required_evidence' if path.endswith('.json') else 'solver_native_binary')
                for path in plan.materializations:
                    session.declare_file(path, 'required_evidence')
                copied = materialize_payloads(plan.input_copies, session=session, limits={})
                report = run_downstream(session, parameters=dict(compiled_model_record=record,
                    raw_geometry_assets=assets, owned_geometry_records=copied, working_directory=work,
                    convergence_v=numerics['downstream_convergence_v'], resources=resources, spatial_identity=identity), limits={})
                reports.append(report)
                self.assertEqual([row['role'] for row in report['assets']], [row['role'] for row in bindings])
                return dict(status='success', summary=dict(fixture='INERT_ONLY'), output_paths=plan.declared_outputs,
                    required_output_paths=plan.declared_outputs, retention_preserve_paths=[], manifest_extra_fields={})
            private = dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='', MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID='',
                MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE='', MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=str(context.host_state_path))
            policy = dict(_capacity_policy(), target_gib=1, minimum_free_gib=0)
            with patch.dict(os.environ, private), patch(
                    'msplatform.execution.capacity_policy.load_capacity_policy', return_value=policy), patch.object(
                    RunSession, 'run_process', new=inert_transport):
                result = owner.run_managed_stage(context,
                    artifact_store=ArtifactStore(root/'store'),
                    descriptor=dict(project='instrument_assembly', mode='inert_downstream', software=[]),
                    run_id='20261104_120000__test__python__downstream-worker', payload={}, committed_new_bytes=10485760,
                    commitment_inputs=[file_record(budget, 'required_evidence')],
                    retention=dict(policy_version=1, **{'class':'solver_review'}, reason='inert native family fixture'),
                    expected_operation_ids=['materialize_geometry','downstream_fields'],
                    operation_dependencies={'downstream_fields':['materialize_geometry']}, action=action,
                    action_record=file_record(Path(__file__), 'required_evidence'),
                    completion_api=lambda:SimpleNamespace(recoverable_batch_logs=lambda _root:set()))
            self.assertEqual(result['stage'], 'complete')
            self.assertEqual(reports[0]['native_count'], 5 + len(next(row for row in reports[0]['assets'] if row['role'] == 'reflectron')['response_records']))
            self.assertEqual(reports[0]['refine_calls'], 3)
            self.assertEqual([len(row['family_records']) for row in reports[0]['assets']], [4,4,0])
            reflectron = reports[0]['assets'][2]
            self.assertEqual([row['response_id'] for row in reflectron['response_records']],
                list(range(1, len(reflectron['response_records'])+1)))
            self.assertEqual([Path(row['record']['path']).name for row in reflectron['response_records']],
                ['reflectron_response_'+str(row['response_id'])+'.pa' for row in reflectron['response_records']])
            completion = json.loads((Path(result['run_directory'])/'results/execution_completion.json').read_text())
            self.assertEqual(len(completion['writer_completion']['operations']), 2)
            self.assertEqual(len(completion['writer_completion']['resource_releases']), 2)
            outer = completion['writer_completion']['resource_releases'][1]['completion_receipt']['host_release']
            self.assertFalse(outer['inherited'])
            for row in reports[0]['native_operations']:
                self.assertTrue(row['receipt']['host_release']['inherited'])
                self.assertEqual(row['receipt']['host_release']['token'], outer['token'])
            for path, before in source_before.items():
                self.assertEqual(path.read_bytes(), before)

"""Neutral producer proof and isolated provider-free static projection."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

from tests.contracts import test_static_world_model as fixture
from msplatform.adapters.simion import generic_geometry
from msplatform.assembly import resolve_assembly
from msplatform.adapters.simion import prepared_model as model
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.applications.simion_operations import _seal_neutral_geometry_for_publication, admit_published_neutral_layout


class NeutralColdProjectionTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.StaticWorldModelTests(methodName='runTest')
        self.case.setUp()
        self.compiled = self.case.compiled
        self.sealed = _seal_neutral_geometry_for_publication(self.compiled)

    def test_source_validation_precedes_producer_projection(self):
        proof = self.sealed.frontend_geometry['producer_validated_members']
        self.assertEqual(len(proof['members']), 2)
        self.assertTrue(all('shape' in row and 'transform' in row and 'source_refs' in row for row in proof['members']))
        with self.assertRaisesRegex(ValueError, 'caller-supplied'):
            _seal_neutral_geometry_for_publication(self.sealed)
        forged = copy.deepcopy(self.compiled)
        forged.frontend_gems['world'] += '-- forged'
        with self.assertRaisesRegex(ValueError, 'canonical source'):
            _seal_neutral_geometry_for_publication(forged)
        stale = copy.deepcopy(self.compiled)
        stale.frontend_geometry['source_snapshot']['components_source']['first']['width_mm'] = 20
        with self.assertRaises(ValueError):
            _seal_neutral_geometry_for_publication(stale)
        with self.assertRaises(ValueError):
            model.compile_prepared_model(self.sealed, self.case.assembly.components_resolved,
                                         drive=self.case.drive, physics=model.RF_PHYSICS)

    def test_projection_tamper_and_static_physics_refuse(self):
        generic_geometry.validate_published_neutral_geometry(
            self.sealed, canonical_neutral_layout=admit_published_neutral_layout(self.sealed))
        for mode in ('shape', 'group', 'pose', 'gem', 'witness', 'port', 'interface', 'grid'):
            candidate = copy.deepcopy(self.sealed)
            proof = candidate.frontend_geometry['producer_validated_members']['members']
            if mode == 'shape': proof[0]['shape']['parts'][0]['size_mm'][0] += 1
            elif mode == 'group': proof[0]['electrode_group_id'] = 'wrong'
            elif mode == 'pose': proof[0]['transform']['translation_mm'][0] += 1
            elif mode == 'gem': candidate.frontend_gems['world'] += '-- changed'
            elif mode == 'witness': candidate.frontend_geometry['metal_witnesses'][0]['gu'] = [0,0,0]
            elif mode == 'port': candidate.frontend_geometry['source_snapshot']['composition_plan']['components']['first']['ports']['out']['center_mm'][0] += 1
            elif mode == 'interface': candidate.frontend_geometry['source_snapshot']['composition_plan']['components']['first']['component_electrodes'][0]['electrode_group_id'] = 'changed'
            else: candidate.frontend_geometry['dimensions'][0] += 1
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                generic_geometry.validate_published_neutral_geometry(
                    candidate, canonical_neutral_layout=admit_published_neutral_layout(candidate))
        with self.assertRaises(ValueError):
            model._compile_static_world_published_model(self.sealed, self.case.assembly.components_resolved,
                drive=self.case.drive, physics=dict(model.RF_PHYSICS, boundary_policy='grounded_pa_faces'),
                canonical_neutral_layout=admit_published_neutral_layout(self.sealed))
        bad = copy.deepcopy(self.case.drive); bad['groups']['first']['body']['voltage_v'] = float('nan')
        with self.assertRaises(ValueError):
            model._compile_static_world_published_model(self.sealed, self.case.assembly.components_resolved,
                drive=bad, physics=model.RF_PHYSICS, canonical_neutral_layout=admit_published_neutral_layout(self.sealed))

    def test_isolated_cold_projection_needs_no_provider_registration(self):
        import msplatform
        payload = dict(compiled=asdict(self.sealed), components=self.case.assembly.components_resolved,
                       drive=self.case.drive, physics=model.RF_PHYSICS,
                       source_root=str(Path(msplatform.__file__).resolve().parent.parent))
        code = '''
import json,sys
sys.path.insert(0,sys.argv[2])
with open(sys.argv[1],encoding="utf-8") as source:
 p=json.load(source)
from msplatform.components.registry import component_descriptor
try: component_descriptor("toy_registered")
except ValueError: pass
else: raise AssertionError("unexpected toy provider registration")
from msplatform.adapters.simion.model_types import CompiledSimionGeometry
from msplatform.adapters.simion.prepared_model import _compile_static_world_published_model
from msplatform.applications.simion_operations import admit_published_neutral_layout
p["compiled"]["downstream_specs"]=tuple(p["compiled"]["downstream_specs"])
c=CompiledSimionGeometry(**p["compiled"])
m=_compile_static_world_published_model(c,p["components"],drive=p["drive"],physics=p["physics"],
 canonical_neutral_layout=admit_published_neutral_layout(c))
assert len(m.document["native_drive_rows"])==2
print("COLD_PROJECTION=PASS")
print("COLD_MODEL="+json.dumps(m.document,sort_keys=True))
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request = root/'projection.json'
            request.write_text(json.dumps(payload), encoding='utf-8')
            result = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(request), payload['source_root']],
                                    cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('COLD_PROJECTION=PASS', result.stdout)
            actual = json.loads(next(line.removeprefix('COLD_MODEL=') for line in result.stdout.splitlines()
                                     if line.startswith('COLD_MODEL=')))
            expected = compile_admitted_prepared_model(self.compiled, self.case.assembly.components_resolved,
                                                   drive=self.case.drive, physics=model.RF_PHYSICS).document
            self.assertEqual(actual['drive'], expected['drive'])
            self.assertEqual(actual['native_drive_rows'], expected['native_drive_rows'])
            self.assertEqual(actual['physics'], expected['physics'])
            actual.pop('model_identity_sha256'); expected.pop('model_identity_sha256')
            actual['geometry']['frontend_geometry'].pop('producer_validated_members')
            self.assertEqual(actual, expected)

    def test_public_build_rejects_untrusted_projection_before_owner(self):
        from unittest.mock import patch
        from msplatform.applications import simion_operations as operations
        limits = dict(wall_clock_seconds=120, transient_run_directory_bytes=1048576,
            process_tree_working_set_bytes=1048576, minimum_system_available_memory_bytes=1048576,
            compact_final_retained_bytes=1048576, automatic_retry_count=0)
        policy = dict(schema_version=1, role='execution_stage_policy', stages={'build_geometry': dict(
            limits=limits, artifact_retention={'policy_version':1, 'class':'solver_review', 'reason':'inert test'})})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'stage.json'
            path.write_text(json.dumps(policy), encoding='utf-8')
            context = SimpleNamespace(tools={'simion':Path(sys.executable)}, stage_policy_path=path, environment=None,
                                      execution_root=Path(directory) / 'execution')
            with patch('msplatform.execution.owner.run_managed_stage') as owner:
                with self.assertRaisesRegex(ValueError, 'caller-supplied'):
                    operations.build_geometry(self.sealed, context=context)
                damaged = copy.deepcopy(self.compiled)
                damaged.frontend_gems['world'] += '-- forged'
                with self.assertRaisesRegex(ValueError, 'canonical source'):
                    operations.build_geometry(damaged, context=context)
                owner.assert_not_called()
    def test_public_prepare_requires_producer_seal_for_current_neutral_roles(self):
        from contextlib import nullcontext
        from unittest.mock import patch
        from msplatform.applications import simion_operations as operations
        from msplatform.applications.capability_planning import compile_admitted_simion_geometry
        from msplatform.execution.manifest_publication import build_run_manifest
        from msplatform.io.manifest_records import file_record
        from msplatform.results.artifacts import open_artifact
        from tests.contracts.test_simion_geometry_admission import current_neutral_numerics

        design, world, multi = current_neutral_numerics()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            limits = dict(wall_clock_seconds=120, transient_run_directory_bytes=1048576,
                          process_tree_working_set_bytes=1048576, minimum_system_available_memory_bytes=1048576,
                          compact_final_retained_bytes=1048576, automatic_retry_count=0)
            policy = dict(schema_version=1, role='execution_stage_policy', stages={'prepare_model': dict(
                limits=limits, artifact_retention={'policy_version': 1, 'class': 'solver_review', 'reason': 'inert test'})})
            policy_path = root/'policy.json'
            policy_path.write_text(json.dumps(policy), encoding='utf-8')
            context = SimpleNamespace(tools={'simion':Path(sys.executable)}, stage_policy_path=policy_path,
                                      environment=None, execution_root=root/'execution', workspace=root)

            def publish_fixture(folder, geometry, *, mode='geometry_only'):
                run = root/('20261204_120000__test__simion__geometry-'+folder)
                run.mkdir()
                config = run/'run_config.json'
                config.write_text(json.dumps(dict(schema_version=1, run_id=run.name,
                    project='instrument_assembly', mode=mode, inputs={})), encoding='utf-8')
                payload = run/'compiled_geometry.json'
                payload.write_text(json.dumps(asdict(geometry)), encoding='utf-8')
                record = file_record(payload)
                product = dict(schema_version=1, kind='geometry_artifact', status='complete',
                    metadata=dict(backend='simion', geometry_materialized=True,
                                  field_status='not_solved', source_status='not_requested'),
                    data=dict(compiled_geometry=record))
                manifest = build_run_manifest(config, 'success', output_paths=[payload],
                                              extra_fields=dict(products=dict(geometry=product)))
                manifest_path = run/'run_manifest.json'
                manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
                return dict(manifest=file_record(manifest_path), product_id='geometry')

            for slot, numerics in enumerate((world, multi)):
                with self.subTest(role=numerics['representation']):
                    raw = compile_admitted_simion_geometry(design, numerics=numerics)
                    sealed = _seal_neutral_geometry_for_publication(raw)
                    projected = raw.frontend_geometry.get('domains', {'world': raw.frontend_geometry})
                    groups = {}
                    for domain in projected.values():
                        for row in domain['electrode_mapping']:
                            groups.setdefault(row['instance_id'], {})[row['electrode_group_id']] = dict(
                                kind='static', voltage_v=-2)
                    drive = dict(groups=groups, clock=dict(phase_reference_instrument_time_us=0),
                                 clock_authority=dict(example_resource='instrument_clock_authority_v1.json'))
                    legacy = publish_fixture(f'{slot}-unsealed', raw)
                    selected = publish_fixture(f'{slot}-sealed', sealed)
                    false_owner = publish_fixture(f'{slot}-wrong-owner', sealed, mode='reference')
                    damaged = copy.deepcopy(sealed)
                    damaged.frontend_geometry['producer_validated_members']['members'].pop()
                    false_proof = publish_fixture(f'{slot}-wrong-proof', damaged)
                    self.assertEqual(open_artifact(legacy, expected_kind='geometry_artifact').reference, legacy)
                    store = object()
                    with (patch.object(resolve_assembly, 'assembly_geometry_members',
                                       side_effect=AssertionError('native prepare re-entered unsealed adapter fallback')),
                          patch.object(operations, '_native_store_scope', return_value=nullcontext(store)) as scope,
                          patch('msplatform.execution.owner.run_managed_stage',
                                side_effect=RuntimeError('real prepare reached managed owner boundary')) as owner):
                        with self.assertRaisesRegex(ValueError, 'producer-validated member projection'):
                            operations.prepare_model(legacy, drive=drive, physics=model.RF_PHYSICS,
                                                     context=context, artifact_store=store)
                        with self.assertRaisesRegex(ValueError, 'successful published geometry owner'):
                            operations.prepare_model(false_owner, drive=drive, physics=model.RF_PHYSICS,
                                                     context=context, artifact_store=store)
                        with self.assertRaises(ValueError):
                            operations.prepare_model(false_proof, drive=drive, physics=model.RF_PHYSICS,
                                                     context=context, artifact_store=store)
                        scope.assert_not_called()
                        owner.assert_not_called()
                        with self.assertRaisesRegex(RuntimeError, 'reached managed owner boundary'):
                            operations.prepare_model(selected, drive=drive, physics=model.RF_PHYSICS,
                                                     context=context, artifact_store=store)
                        protected = scope.call_args.kwargs
                        self.assertEqual(protected['sources'][0][0].reference, selected)
                        self.assertEqual(protected['sources'][0][1], 'geometry_artifact')
                        self.assertEqual(len(protected['records']), 2)
                        selected_call = owner.call_args.kwargs
                        self.assertIs(selected_call['artifact_store'], store)
                        self.assertEqual(selected_call['expected_operation_ids'],
                                         ('materialize_geometry', 'build_model', 'verify_model'))
                        self.assertEqual(selected_call['source_references'], [dict(manifest_record=selected['manifest'])])
                        self.assertEqual(selected_call['payload']['model']['geometry']['frontend_geometry'],
                                         sealed.frontend_geometry)
                        self.assertEqual(len(selected_call['payload']['model']['native_drive_rows']), 16)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows process owner required')
    def test_actual_public_geometry_and_cold_model_owner(self):
        import os
        from unittest.mock import patch
        import msplatform
        from tests.contracts.test_support.carrier_rf_pulse_scalar_owner_fixture import make_context
        from msplatform.applications import simion_operations as operations
        from msplatform.execution.run_session import RunSession
        _inert_simion_leaf.original = RunSession.run_process
        private = {'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN':'',
                   'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID':'',
                   'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE':''}
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, private):
            root = Path(directory)
            context, _, _ = make_context(root)
            policy = json.loads(context.stage_policy_path.read_text(encoding='utf-8'))
            for name in ('build_geometry', 'prepare_model'):
                policy['stages'][name] = copy.deepcopy(policy['stages']['trace'])
            context.stage_policy_path.write_text(json.dumps(policy), encoding='utf-8')
            with patch.object(RunSession, 'run_process', new=_inert_simion_leaf):
                from msplatform.storage import ArtifactStore
                store = ArtifactStore(root / 'store')
                geometry = operations.build_geometry(self.compiled, context=context, artifact_store=store)
            drive = dict(groups=self.case.drive['groups'], clock=dict(phase_reference_instrument_time_us=0),
                         clock_authority=dict(example_resource='instrument_clock_authority_v1.json'))
            request = dict(geometry=geometry.reference, drive=drive, store=str(store.root), context=dict(
                workspace=str(context.workspace), python=str(context.python_executable),
                powershell=str(context.powershell_executable), simion=str(context.tools['simion']),
                host_state=str(context.host_state_path), policy=str(context.policy_path),
                capacity_policy=str(context.capacity_policy_path), stage_policy=str(context.stage_policy_path)))
            request_path=root/'cold_request.json'; request_path.write_text(json.dumps(request), encoding='utf-8')
            repo = Path(fixture.__file__).resolve().parents[2]
            source = Path(msplatform.__file__).resolve().parent.parent
            child = '''
import importlib.util,sys
sys.path[:0]=[sys.argv[2],sys.argv[3]]
s=importlib.util.spec_from_file_location("cold_fixture",sys.argv[4]);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);m._cold_public_model(sys.argv[1])
'''
            result=subprocess.run([sys.executable,'-I','-B','-c',child,str(request_path),str(repo),str(source),
                                   str(Path(__file__).resolve())],cwd=root,capture_output=True,
                                  text=True,encoding='utf-8',timeout=600,check=False)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('PUBLIC_COLD_MODEL=PASS',result.stdout)
            cold = json.loads(next(line.removeprefix('PUBLIC_COLD_MODEL_JSON=') for line in result.stdout.splitlines()
                                   if line.startswith('PUBLIC_COLD_MODEL_JSON=')))
            provider_drive = dict(groups=copy.deepcopy(self.case.drive['groups']), clock=copy.deepcopy(cold['drive']['clock']))
            provider = compile_admitted_prepared_model(self.compiled, self.case.assembly.components_resolved,
                                                     drive=provider_drive, physics=model.RF_PHYSICS).document
            self.assertEqual(cold['drive'], provider['drive'])
            self.assertEqual(cold['native_drive_rows'], provider['native_drive_rows'])
            self.assertEqual(cold['physics'], provider['physics'])
            cold.pop('model_identity_sha256'); provider.pop('model_identity_sha256')
            cold['geometry']['frontend_geometry'].pop('producer_validated_members')
            self.assertEqual(cold, provider)

def _inert_simion_leaf(session, operation_id, *, immutable_input_records=(), **kwargs):
    """Replace only the vendor process; keep the real public managed owner."""
    if kwargs['role'] != 'SIMION':
        return _inert_simion_leaf.original(session, operation_id,
            immutable_input_records=immutable_input_records, **kwargs)
    run = session.run_dir
    code = 'from pathlib import Path\nimport json\n'
    if operation_id == 'geometry_world':
        from tests.contracts.test_support.oa_focus_inert import geometry_capture_path
        wire = geometry_capture_path(kwargs['arguments'])
        code += 'Path('+repr(str(wire))+').write_bytes(b"1,1,1,0.25,nil,nil\\n")\n'
        for path in (run/'simion/geometry/world.pa#', run/'simion/geometry/world.pa-surf'):
            code += 'p=Path('+repr(str(path))+');p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b"INERT_ONLY")\n'
        geometry = json.loads((session.input_dir/'compiled_geometry.json').read_text(encoding='utf-8'))['frontend_geometry']
        state = dict(schema_version=1, mode='present', grid=geometry['dimensions'],
                     pitch=[geometry['pitch_mm']]*3, scanned_nodes=None, offset_nodes=None)
        code += 'Path('+repr(str(run/'results/world_surface_state.json'))+').write_text('+repr(json.dumps(state, separators=(',', ':')))+',encoding="utf8")\n'
        code += 'print("BUILD_GEOMETRY=PASS ROLE=world")\n'
    elif operation_id in ('build_geometry', 'verify_geometry'):
        if operation_id == 'build_geometry':
            for path in (run/'simion/geometry/geometry.iob', run/'simion/geometry/geometry.fly2'):
                code += 'p=Path('+repr(str(path))+');p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b"INERT_ONLY")\n'
        code += 'print('+repr('NEUTRAL_WORLD_GEOMETRY_IOB=PASS' if operation_id == 'build_geometry'
                              else 'NEUTRAL_WORLD_GEOMETRY_IOB_REOPEN=PASS')+')\n'
    elif operation_id == 'materialize_geometry':
        raise AssertionError('existing real materializer should own this operation')
    elif operation_id in ('build_model', 'verify_model'):
        if operation_id == 'build_model':
            for path in (run/'simion/geometry/geometry.iob', run/'simion/geometry/geometry.fly2'):
                code += 'p=Path('+repr(str(path))+');p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b"INERT_ONLY")\n'
        else:
            output = run/'results/model_drive_readback.txt'
            document = session.input_dir/'compiled_model.json'
            code += ('m=json.loads(Path('+repr(str(document))+').read_text(encoding="utf-8"));'
                     'p=Path('+repr(str(output))+');p.parent.mkdir(parents=True,exist_ok=True);'
                     'p.write_text(json.dumps({"fixture":"INERT_ONLY","model_identity_sha256":m["model_identity_sha256"],'
                     '"groups":m["native_drive_rows"],"clock":m["drive"]["clock"]}),encoding="utf-8")\n')
        code += 'print('+repr('NEUTRAL_WORLD_MODEL_BUILD=PASS' if operation_id == 'build_model'
                              else 'NEUTRAL_WORLD_MODEL_READBACK=PASS')+')\n'
    else:
        raise AssertionError('unexpected inert SIMION operation '+operation_id)
    return _inert_simion_leaf.original(session, operation_id, executable=Path(sys.executable),
        arguments=['-I','-B','-c',code], role='GATE', stage='inert_static_world', limits=kwargs['limits'],
        immutable_input_records=immutable_input_records)


def _cold_public_model(request_path):
    """Called only by isolated child; no registration of the external toy provider."""
    import os
    from unittest.mock import patch
    from msplatform.applications import simion_operations as operations
    from msplatform.components.registry import component_descriptor
    from msplatform.execution.context import ExecutionContext
    from msplatform.execution.run_session import RunSession
    from msplatform.storage import ArtifactStore
    request = json.loads(Path(request_path).read_text(encoding='utf-8'))
    try:
        component_descriptor('toy_registered')
    except ValueError:
        pass
    else:
        raise AssertionError('external provider was implicitly registered')
    data = request['context']
    context = ExecutionContext(workspace=Path(data['workspace']), python_executable=Path(data['python']),
        powershell_executable=Path(data['powershell']), tools={'simion': Path(data['simion'])},
        host_state_path=Path(data['host_state']), policy_path=Path(data['policy']),
        capacity_policy_path=Path(data['capacity_policy']), stage_policy_path=Path(data['stage_policy']))
    _inert_simion_leaf.original = RunSession.run_process
    private = {'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN':'',
               'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID':'',
               'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE':''}
    with patch.dict(os.environ, private), patch.object(RunSession, 'run_process', new=_inert_simion_leaf):
        result = operations.prepare_model(request['geometry'], drive=request['drive'],
                                          physics=model.RF_PHYSICS, context=context,
                                          artifact_store=ArtifactStore(Path(request['store'])))
    doc = json.loads(result.data_path('compiled_model').read_text(encoding='utf-8'))
    assert len(doc['native_drive_rows']) == 2
    print('PUBLIC_COLD_MODEL=PASS', flush=True)
    print('PUBLIC_COLD_MODEL_JSON='+json.dumps(doc,sort_keys=True), flush=True)

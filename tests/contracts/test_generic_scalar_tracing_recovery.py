"""Neutral sampled whole-unit recovery with actual owner and inert leaves only."""

import json
import os
import subprocess
from pathlib import Path
import shutil
import sys
import threading
import time
import unittest
from unittest.mock import patch

from tests.contracts import test_generic_scalar_derived_tracing_managed as fixture
from tests.contracts.test_support.grouped_tracing_fixture import grouped_inert_transport
from msplatform.io.component_particle_state_table import read_component_particle_states
from msplatform.applications import simion_operations as operations
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.io.manifest_records import file_record
from msplatform.results.artifacts import open_artifact
from msplatform.results.simion_trajectory import read_rf_collection_facts


@unittest.skipUnless(os.name == 'nt' and shutil.which('pwsh'), 'Windows PowerShell required')
class NeutralSampledRecoveryTests(unittest.TestCase):
    def test_public_partial_recovery_and_original_source_tamper(self):
        case = fixture.GenericScalarTracingManagedTests(methodName='runTest')
        self.addCleanup(case.doCleanups)
        case._exercise(True, self._recovery)

    def test_public_typed_partial_recovery_and_original_source_tamper(self):
        case = fixture.GenericScalarTracingManagedTests(methodName='runTest')
        self.addCleanup(case.doCleanups)
        case._exercise(True, self._recovery, typed_grid=True)

    def test_fresh_process_explicit_provider_registration_and_recovery(self):
        case = fixture.GenericScalarTracingManagedTests(methodName='runTest')
        self.addCleanup(case.doCleanups)
        case._exercise(True, self._cold_recovery)

    def test_installed_typed_partial_recovery_in_fresh_process(self):
        origin = Path(operations.__file__).resolve()
        source = Path(__file__).resolve().parents[2] / 'src'
        if sys.prefix == sys.base_prefix or origin.is_relative_to(source):
            self.skipTest('requires a clean wheel installation, without checkout src on sys.path')
        case = fixture.GenericScalarTracingManagedTests(methodName='runTest')
        self.addCleanup(case.doCleanups)
        def installed_recovery(*args):
            self._cold_recovery(*args, installed=True)
        case._exercise(True, installed_recovery, typed_grid=True)

    def _cold_recovery(self, field, packet, propagation, numerics, context, refs, expected_paths,
                       inert, actual_single, directory, *, installed=False):
        del inert, actual_single
        transport = Path(directory) / 'cold_recovery_input.json'
        names = ('workspace', 'python_executable', 'powershell_executable', 'host_state_path',
                 'policy_path', 'execution_root', 'capacity_policy_path', 'stage_policy_path')
        context_data = {name: str(getattr(context, name)) for name in names}
        context_data['tools'] = {name: str(path) for name, path in context.tools.items()}
        payload = dict(field=field.reference, packet=packet, propagation=propagation, numerics=numerics,
                       context=context_data, refs=refs, expected_paths=sorted(expected_paths), directory=directory)
        transport.write_text(json.dumps(payload, allow_nan=False), encoding='utf8')
        repo = Path(__file__).resolve().parents[2]
        test_paths = [str(repo)] if installed else [str(repo / 'src'), str(repo)]
        script = ("import sys;sys.path[:0]=" + repr(test_paths) + ";"
                  "from tests.contracts.test_generic_scalar_tracing_recovery import cold_recovery_child;"
                  f"cold_recovery_child(sys.argv[1],sys.argv[2],installed={installed!r})")
        process = subprocess.run([sys.executable, '-I', '-B', '-c', script, str(transport), str(repo)],
                                 cwd=directory, capture_output=True, text=True, encoding='utf8', errors='replace', timeout=600)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertIn('COLD_REGISTERED_RECOVERY=PASS', process.stdout)

    def _recovery(self, field, packet, propagation, numerics, context, refs, expected_paths, inert, actual_single, directory):
        root = Path(directory)
        from msplatform.storage import ArtifactStore
        store = ArtifactStore(root / 'store')
        copied = root / 'recovery_ps'
        copied.mkdir()
        for name in ('batch_process_owner.ps1', 'simion_dispatch_support.ps1', 'resource_process_support.ps1', 'host_execution_lease.ps1', 'payload_file_support.ps1'):
            text = resource_path(name).read_text(encoding='utf8')
            if name == 'batch_process_owner.ps1':
                marker = ". (Join-Path $PSScriptRoot 'simion_dispatch_support.ps1')"
                self.assertIn(marker, text)
                text = text.replace(marker, marker + "\nfunction Assert-HostResourceHeavyStage {}\nfunction Get-SystemCpuPercent {return 0}\n")
            (copied / name).write_text(text, encoding='utf8', newline='\n')
        actual_group = RunSession.run_process_group
        from msplatform.execution.simion_dispatch import plan_simion_dispatch as actual_dispatch
        calls = []
        fail = [True]
        checks = []
        selected_source_paths = {}
        gate = {}
        typed_basis = any(Path(path).suffix == '.h5' for path in expected_paths)
        private_by_run = {}
        def check(session, records):
            expected_claims={Path(ref['manifest']['path']).resolve().relative_to(store.root).parts[3] for ref in refs}
            with store._db() as db:
                actual_claims={row[0] for row in db.execute('SELECT asset_id FROM claims')}
            self.assertTrue(expected_claims <= actual_claims)
            actual = {str(Path(row['path']).resolve()) for row in records}
            self.assertTrue(expected_paths <= actual)
            self.assertTrue(globals().get('COLD_PROVIDER_PATHS', set()) <= actual)
            if typed_basis:
                private_root = session._native_work_path.resolve()
                private_pas = {p for p in map(Path, actual) if p.is_relative_to(private_root)
                               and p.name in {'field_v.pa', 'field_valid.pa'}}
                self.assertEqual(len(private_pas), 8)
                previous = private_by_run.setdefault(session.run_id, private_pas)
                self.assertEqual(previous, private_pas)
            from msplatform.adapters.simion import generic_geometry
            from msplatform.adapters.simion import mr_geometry
            from msplatform.components import cad_geometry
            from msplatform.adapters.cadquery import geometry as cadquery_geometry
            for module in (generic_geometry, mr_geometry, cad_geometry, cadquery_geometry):
                self.assertIn(selected_source_paths.get(module.__name__, str(Path(module.__file__).resolve())), actual)
                copy_name = module.__name__.replace('.', '_') + '.py'
                self.assertTrue(any(Path(path).name == copy_name and 'native_sources' in Path(path).parts for path in actual))

            checks.append(len(refs))
        def single(session, operation_id, *, immutable_input_records=(), **kwargs):
            if '__unit_' not in operation_id:
                return inert(session, operation_id, immutable_input_records=immutable_input_records, **kwargs)
            calls.append((session.run_id, operation_id))
            check(session, immutable_input_records)
            unit = operation_id.split('__')[-1]
            output = session.run_dir / 'units' / unit / 'simion/tracing/instrument.iob'
            build = operation_id.startswith('build_tracing_iob')
            marker = 'NEUTRAL_SAMPLED_TRACING_IOB=PASS' if build else 'NEUTRAL_SAMPLED_TRACING_IOB_REOPEN=PASS'
            code = 'from pathlib import Path\n'
            if build:
                code += f'p=Path({str(output)!r});p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b"INERT")\n'
            code += f'print({marker!r})\n'
            return actual_single(session, operation_id, executable=Path(sys.executable),
                arguments=['-I','-B','-c',code], role='GATE', stage='inert_model',
                limits=kwargs['limits'], immutable_input_records=immutable_input_records)
        def payload(session, name, argv, *, partial_log=False):
            unit = int(name.split('_')[-1])
            row = read_component_particle_states(session.input_dir / 'canonical_source_states.parquet')[unit-1]
            code = 'import json,sys,time\nfrom pathlib import Path\n'
            code += f'Path({str(gate["ready"])!r}).write_text("ready")\n'
            code += f'while not Path({str(gate["release"])!r}).exists(): time.sleep(.05)\n'
            from tests.contracts.test_support.terminal_evidence_fixture import native_run_from_program, inert_wire_source
            program=session.run_dir/'units'/name.split('__')[-1]/'simion/tracing/instrument.lua'
            code += inert_wire_source()+'native_run='+repr(native_run_from_program(program))+'\n'
            code += 'r=' + repr(row) + '\n'
            code += 'print(\'RF_DYNAMICS_V1: {"grouped":1,"repulsion":"none","relativity":0,"segment_global":1}\')\n'
            code += 's=dict(event="source_release",reason="none",particle_id=r["particle_id"],ion=1,instrument_time_us=r["instrument_time_us"],mass_amu=r["mass_amu"],charge_state=r["charge_state"],instance=1);s.update({a+"_mm":r["position_"+a+"_mm"] for a in "xyz"});s.update({"v"+a+"_mm_per_us":r["velocity_"+a+"_m_s"]/1000 for a in "xyz"});print("RF_NATIVE_STATE_V1: "+json.dumps(s));s.update(event="terminal",reason="unknown",instrument_time_us=2.);print("RF_NATIVE_STATE_V1: "+json.dumps(s))\n'
            code += 'print("\\n".join(terminal_wire_lines(r,1,native_run,2.,1)))\n'
            code += 'sys.exit(7)\n' if partial_log else 'print("status,Fly completed. 1 splats")\n'
            return ['-I','-B','-c',code]
        grouped = grouped_inert_transport(actual_group, payload, calls, is_failed=lambda _: fail[0],
                                          sort_failed=lambda row: row['scheduler_batch']['index'])
        def group(session, specs, *, immutable_input_records=(), **kwargs):
            gate.update(ready=root / ('ready_' + str(len(checks))),
                        release=root / ('release_' + str(len(checks))))
            result, errors = [], []
            def worker():
                try:
                    result.append(grouped(session, specs, immutable_input_records=immutable_input_records, **kwargs))
                except BaseException as exc:
                    errors.append(exc)
            import contextvars
            worker_context = contextvars.copy_context()
            thread = threading.Thread(target=lambda: worker_context.run(worker))
            thread.start()
            try:
                deadline = time.monotonic() + 30
                while not gate['ready'].exists() and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(.05)
                self.assertTrue(gate['ready'].exists(), 'inert grouped child did not reach pause')
                check(session, immutable_input_records)
            finally:
                gate['release'].write_text('release', encoding='utf8')
                thread.join(30)
            if thread.is_alive():
                raise RuntimeError('inert grouped child did not exit')
            if errors:
                raise errors[0]
            return result[0]
        def dispatch(*args, **kwargs):
            value = actual_dispatch(*args, **kwargs)
            value['estimation'] = dict(kind='exact_resource_profile', per_process_memory_budget_bytes=1024**2,
                                       per_process_cpu_percent=1., observed_batch_work_units=1)
            value['limits'].update(maximum_concurrency=1, launch_stagger_seconds=1)
            return value
        real_resource = resource_path
        def tracing_runs():
            return {path for path in store.root.glob('assets/native_stage/*/*/runs/*__sim__simion__trace-*') if path.is_dir()}
        before = tracing_runs()
        def track(recovery=None):
            return operations.trace_particles(field, packet, propagation=propagation, observations=dict(plane_observations=[]),
                                    numerics=numerics, context=context, unit_size=1, recovery_reference=recovery,
                                    artifact_store=store)
        with patch.object(RunSession, 'run_process', new=single), patch.object(RunSession, 'run_process_group', new=group),\
             patch('msplatform.execution.simion_dispatch.plan_simion_dispatch', side_effect=dispatch),\
             patch('msplatform.execution.processes.resource_path', side_effect=lambda name: copied/name if name == 'batch_process_owner.ps1' else real_resource(name)):
            with self.assertRaisesRegex(Exception, "batch wave failed"):
                track()
            created = tracing_runs() - before
            self.assertEqual(len(created), 1)
            failed = created.pop()
            index = json.loads((failed / 'logs/tracing_units.json').read_text(encoding='utf8'))
            self.assertEqual([row['complete'] for row in index['units']], [True, False])
            predecessor = file_record(failed / 'run_manifest.json', 'required_evidence')
            original = open_artifact(refs[-1], expected_kind='scalar_field_samples')
            target = original.data_path('scalar_grid' if original.product_schema_version == 2 else 'field_valid')
            saved = target.read_bytes()
            try:
                target.write_bytes(saved + b'tamper')
                prior = len(calls)
                with self.assertRaises((AssertionError, ValueError)):
                    track(predecessor)
                self.assertEqual(len(calls), prior)
            finally:
                target.write_bytes(saved)
            # Select the same real-byte copy for both recovery attempts; only its bytes change.
            from msplatform.applications import neutral_sampled_fields as neutral_sampled_field
            from msplatform.adapters.cadquery import geometry as cadquery_geometry
            source_paths = neutral_sampled_field.neutral_source_paths
            source_name = 'msplatform.adapters.cadquery.geometry'
            selected = root / 'selected_cad_geometry.py'
            original_bytes = Path(cadquery_geometry.__file__).read_bytes()
            selected.write_bytes(original_bytes)
            selected_source_paths[source_name] = str(selected.resolve())
            def selected_source(model):
                paths = source_paths(model)
                paths[source_name] = selected
                return paths
            fail[0] = False
            with patch.object(neutral_sampled_field, 'neutral_source_paths', new=selected_source):
                prior = len(calls)
                result = track(predecessor)
                names = [name for _, name in calls[prior:]]
                self.assertEqual([n.split('__')[0] for n in names], ['build_tracing_iob','verify_tracing_iob','tracing_fly'])
                self.assertTrue(all(n.endswith('unit_0002') for n in names))
                if typed_basis:
                    first, retry = private_by_run.values()
                    self.assertTrue(first.isdisjoint(retry))
                    all_reused = track(file_record(result.manifest_location, 'required_evidence'))
                    self.assertEqual(len(calls), prior + 3)
                    self.assertEqual(all_reused.metadata['execution_count'], result.metadata['execution_count'])
                selected.write_bytes(original_bytes + b'\n# changed source\n')
                prior = len(calls)
                with self.assertRaisesRegex(ValueError, 'tracing predecessor scientific applicability or partition differs'):
                    track(predecessor)
                self.assertEqual(len(calls), prior)
            collection = json.loads(result.data_path('collection').read_text(encoding='utf8'))
            provenance=json.loads(result.data_path('source_provenance').read_text(encoding='utf-8'))
            collection = read_rf_collection_facts(result, collection, provenance['execution_particle_ids'])
            self.assertEqual([row['particle_id'] for row in collection['native_terminals']], [7,91])
            self.assertNotIn('original_mother', collection)
            self.assertEqual(provenance['mother_records'], list(packet['mother']['records'].values()))
            self.assertEqual(collection['clock_epoch_id'], packet['clock']['clock_epoch_id'])
            self.assertTrue(checks and all(value == len(refs) for value in checks))
        with store._db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM claims').fetchone()[0],0)


def cold_recovery_child(transport, repo, *, installed=False):
    """Fresh interpreter: actual references and context cross only JSON wire."""
    from msplatform.contracts.machine_contracts import ContractError
    from msplatform.execution.context import ExecutionContext
    from msplatform.storage import ArtifactStore
    from msplatform.components.registry import component_descriptor
    root = Path(repo).resolve()
    def assert_package_origin():
        from sysconfig import get_path
        package_roots = (Path(get_path('purelib')).resolve(), Path(get_path('platlib')).resolve())
        for name, module in tuple(sys.modules.items()):
            if not (name == 'msplatform' or name.startswith('msplatform.')):
                continue
            origin = getattr(module, '__file__', None)
            if origin is None:
                continue
            path = Path(origin).resolve()
            if installed:
                if sys.prefix == sys.base_prefix or not any(path.is_relative_to(p) for p in package_roots):
                    raise AssertionError(f'not a wheel-installed package member: {name}: {path}')
            elif not path.is_relative_to(root / 'src'):
                raise AssertionError(f'not a checkout package member: {name}: {path}')

    assert_package_origin()
    payload = json.loads(Path(transport).read_text(encoding='utf8'))
    context = ExecutionContext(**payload['context'])
    records = payload['packet']['mother']['records']
    restored = {int(key): value for key, value in records.items()}
    if len(restored) != len(records) or any(str(key) != original for key, original in zip(restored, records, strict=True)):
        raise ValueError('mother identifier JSON transport differs')
    payload['packet']['mother']['records'] = restored
    field = open_artifact(payload['field'], expected_kind='field_bundle')
    try:
        operations.trace_particles(field, payload['packet'], propagation=payload['propagation'],
                         observations=dict(plane_observations=[]), numerics=payload['numerics'],
                         context=context, unit_size=1, artifact_store=ArtifactStore(Path(payload['directory'])/'store'))
    except ContractError as error:
        if str(error) not in {'unsupported component identity: toy_registered',
                              'unsupported component identity: toy_other'}:
            raise
    else:
        raise AssertionError('unregistered provider unexpectedly admitted')
    from tests.contracts.test_support import registered_component, generic_other_provider
    registered_component.ensure_registered()
    generic_other_provider.ensure_registered()
    from msplatform.execution.inputs import resolve_python_module_sources
    provider_paths = set()
    for component_id in ('toy_registered', 'toy_other'):
        descriptor = component_descriptor(component_id)
        if not descriptor.source_closure:
            raise AssertionError('provider source closure missing')
        provider_paths.update(str(path.resolve()) for path in resolve_python_module_sources(descriptor.source_closure).values())
    globals()['COLD_PROVIDER_PATHS'] = provider_paths
    def unexpected(*args, **kwargs):
        raise AssertionError('unexpected non-unit inert operation')
    case = NeutralSampledRecoveryTests(methodName='runTest')
    case._recovery(field, payload['packet'], payload['propagation'], payload['numerics'], context,
                   payload['refs'], set(payload['expected_paths']), unexpected, RunSession.run_process,
                   payload['directory'])
    assert_package_origin()
    print('COLD_REGISTERED_RECOVERY=PASS', flush=True)

"""Exact versioned stationary field metadata; no solver or inferred authority."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.contracts.field_solution import validate_field_solution_metadata
from msplatform.io.manifest_records import file_record
from msplatform.results.artifacts import OpenedArtifact, open_artifact
from msplatform.results.field_solution_product import (
    read_field_solution_product, field_solution_solver,
)


class FieldSolutionProductTests(unittest.TestCase):
    def product(self, root, version, metadata):
        data = root / 'solution.json'; data.write_text('{"solution":"sealed"}', encoding='utf8')
        record = file_record(data, 'required_evidence')
        manifest = root / 'manifest.json'
        manifest.write_text(json.dumps(dict(schema_version=2, role='simulation_run_manifest', status='success',
            inputs={}, outputs=[record], products=dict(solution=dict(schema_version=version, kind='field_solution',
                status='complete', metadata=metadata, data=dict(reopen_solution=record))))), encoding='utf8')
        return dict(manifest=file_record(manifest, 'required_evidence'), product_id='solution')

    def test_both_versions_keep_original_bytes_names_and_sealed_identity(self):
        from msplatform.results.scalar_sample_lineage import read_metadata_product

        for version, key in ((1, 'backend'), (2, 'field_solver')):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                metadata = {key: 'comsol', 'scope': 'single_stationary_workpoint', 'field_status': 'solved'}
                before = copy.deepcopy(metadata); reference = self.product(root, version, metadata)
                original = Path(reference['manifest']['path']).read_bytes()
                with patch('subprocess.Popen', side_effect=AssertionError('reader launched process')):
                    source = read_field_solution_product(reference)
                    self.assertEqual(field_solution_solver(source), 'comsol')
                    self.assertIs(read_field_solution_product(source), source)
                    _, selected, _ = read_metadata_product(reference, 'field_solution', ('reopen_solution',))
                    self.assertEqual(selected['schema_version'], version)
                    self.assertEqual(selected['metadata'], before)
                self.assertEqual(source.product_schema_version, version)
                self.assertEqual(source.metadata, before)
                self.assertEqual(Path(reference['manifest']['path']).read_bytes(), original)
                self.assertNotIn('field_solver' if version == 1 else 'backend', source.metadata)

    def test_scalar_lineage_accepts_published_hdf5_schema_without_opening_unconsumed_grid(self):
        from msplatform.results.scalar_sample_lineage import read_metadata_product

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            reference = self.product(root, 2, {})
            manifest = Path(reference['manifest']['path'])
            document = json.loads(manifest.read_text())
            product = document['products']['solution']
            grid = root / 'scalar_grid.h5'
            grid.write_bytes(b'INERT OPTIONAL TO THE METADATA READER')
            grid_record = file_record(grid, 'required_evidence')
            product.update(kind='scalar_field_samples')
            product['data']['scalar_grid'] = grid_record
            document['outputs'].append(grid_record)
            record = product['data']['reopen_solution']
            grid.unlink()

            def read(version, kind='scalar_field_samples'):
                product.update(schema_version=version, kind=kind)
                manifest.write_text(json.dumps(document), encoding='utf8')
                reference['manifest'] = file_record(manifest, 'required_evidence')
                return read_metadata_product(reference, kind, ('reopen_solution',))[1]

            self.assertEqual(read(2)['data']['scalar_grid'], grid_record)
            for version, kind in ((3, 'scalar_field_samples'), (True, 'scalar_field_samples'), (2, 'field_bundle')):
                with self.subTest(version=version, kind=kind), self.assertRaisesRegex(ValueError, 'successful complete'):
                    read(version, kind)
            Path(record['path']).write_text('tampered', encoding='utf8')
            with self.assertRaisesRegex(AssertionError, 'byte count changed'):
                read(2)

    def test_mixed_wrong_version_unknown_solver_and_undeclared_schema_refuse(self):
        for version, metadata in ((1, {'field_solver': 'comsol'}), (2, {'backend': 'comsol'}),
                (1, {'backend': 'comsol', 'field_solver': 'comsol'}),
                (2, {'backend': 'comsol', 'field_solver': 'comsol'}),
                (2, {'field_solver': 'simion'}), (3, {'field_solver': 'comsol'}),
                (True, {'backend': 'comsol'}), (None, {'backend': 'comsol'})):
            with self.subTest(version=version, metadata=metadata), tempfile.TemporaryDirectory() as temporary:
                reference = self.product(Path(temporary), version, metadata)
                with self.assertRaises(ValueError):
                    read_field_solution_product(reference)

    def test_opaque_schema1_still_opens_without_granting_solver_applicability(self):
        for metadata in ({}, {'scope': 'legacy'}):
            with self.subTest(metadata=metadata), tempfile.TemporaryDirectory() as temporary:
                reference = self.product(Path(temporary), 1, metadata)
                source = open_artifact(reference, expected_kind='field_solution')
                self.assertEqual(source.metadata, metadata)
                self.assertIsNone(validate_field_solution_metadata(1, metadata, require_solver=False))
                with self.assertRaises(ValueError): field_solution_solver(source)

    def test_manual_snapshot_has_no_guessed_product_version(self):
        source = OpenedArtifact(kind='field_solution', product_id='solution',
            reference={'manifest': {'path': str(Path('unverified.json').absolute())}},
            metadata={'backend': 'comsol'}, records={}, paths={}, producer={})
        with self.assertRaises(ValueError): field_solution_solver(source)

    def test_authenticated_snapshot_tamper_and_field_bundle_version_stay_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); reference = self.product(root, 2, {'field_solver': 'comsol'})
            source = read_field_solution_product(reference)
            Path(reference['manifest']['path']).write_text('changed', encoding='utf8')
            with self.assertRaises(AssertionError): read_field_solution_product(source)
            reference = self.product(root, 2, {'field_solver': 'comsol'})
            manifest = Path(reference['manifest']['path'])
            document = json.loads(manifest.read_text()); document['products']['solution']['kind'] = 'field_bundle'
            manifest.write_text(json.dumps(document))
            reference['manifest'] = file_record(manifest, 'required_evidence')
            with self.assertRaises(ValueError): open_artifact(reference, expected_kind='field_bundle')


class CurrentComsolFieldSolutionProducts(unittest.TestCase):
    """Run actual publication callbacks with explicit inert native readbacks."""

    def test_co_resident_and_both_cold_recovery_callbacks_publish_v2(self):
        from types import SimpleNamespace
        from msplatform.adapters.comsol import assembly_particle_tracing as pulse
        from msplatform.adapters.comsol import assembly_field_solution as stationary
        from msplatform.execution.run_session import RunSession
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = ArtifactStore(root/'store')
            def write(path, value, role='required_evidence'):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode('utf8'))
                return file_record(path, role)
            projection = {'electrode_groups': [{'instance_id': 'one', 'electrode_group_id': 'g'}]}
            baseline = dict(group_keys=['one/g'], group_faces=[3], vacuum_domains=[1], outer_faces=[4])
            off = dict(group_voltages=[dict(instance_id='one', electrode_group_id='g', voltage_v=0.)],
                       relative_permittivity=1., exterior=dict(kind='potential', voltage_v=0.),
                       mesh=dict(global_automatic_level=9, electrode_hmax_mm=1.), study=dict(kind='stationary'))
            on = copy.deepcopy(off); on['group_voltages'][0]['voltage_v'] = 1.
            source_records = {name: write(root/'original'/(name+'.json'), value) for name, value in
                dict(request=off, projection=projection, descriptor={}, geometry_validation={}, reopen_geometry=baseline).items()}
            source_records['model'] = write(root/'original/model.mph', b'INERT PREPARED NOT COMSOL', 'solver_native_binary')
            prepared = write(root/'prepared.json', {'status': 'success'})
            source = SimpleNamespace(reference=dict(manifest=prepared, product_id='model'),
                manifest_location=Path(prepared['path']), kind='prepared_model', data_records=source_records,
                data_locations={name: Path(row['path']) for name, row in source_records.items()},
                data_path=lambda name: Path(source_records[name]['path']))
            def solution(tag):
                return dict(study_tag='std1', solution_tag=tag, dataset_tag='dset_'+tag, dataset_solution=tag,
                            solution_empty=False, solution_count=1, stored_main_solutions=1, solution_dofs=1)
            computed = dict(off_solution=solution('sol1'), on_solution=solution('sol2'), mesh_identity={'sealed': True},
                            mesh_element_count=2, maximum_mesh_elements=10, group_keys=['one/g'],
                            off_voltages_v=[0.], on_voltages_v=[1.], vacuum_domains=[1])
            selected = root/'basis/assembly-pulse-basis.mph'
            operations = []
            def session_for(name, mode, *, confirmed=True):
                run = root/name
                for folder in ('inputs', 'results', 'logs'): (run/folder).mkdir(parents=True)
                context = SimpleNamespace(workspace=root, python_executable=root/'python', host_state_path=root/'host',
                    policy_path=root/'policy', powershell_executable=root/'pwsh',
                    tools=dict(comsol_launcher=root/'comsol', matlab_root=root/'matlab'))
                write(run/'run_config.json', {'inputs': {}})
                session = RunSession(context=context, artifact_root=store.root, run_id=name,
                    project='example', mode='test', package=dict(run_dir=str(run), artifact_run_dir=str(run)),
                    capacity_session={'status': 'active'}, execution_request=run/'inputs/execution_request.json',
                    result_path=run/'results/result.json')
                session._store_managed = True
                session._native_work_store = store

                def native(operation, **kwargs):
                    operations.append(operation)
                    arguments = kwargs['arguments']
                    runtime = Path(arguments[arguments.index('-RunDir') + 1])
                    self.assertTrue(runtime.is_dir())
                    if name != 'basis-recovery':
                        self.assertTrue(kwargs['run_in_native_work'])
                        self.assertTrue(runtime.is_relative_to(session.native_work_directory()))
                        self.assertFalse(runtime.is_relative_to(run))
                    else:
                        self.assertFalse(kwargs.get('run_in_native_work', False))
                        self.assertTrue(runtime.is_relative_to(run/'comsol_runtime'))
                    completion = Path(arguments[arguments.index('-CompletionPath') + 1])
                    write(completion, dict(schema_version=1, role='comsol_launcher_completion', run_id=name,
                        operations=[dict(operation_id='launcher-attempt-1', observation=dict(exit_confirmed=confirmed,
                            returncode=0, process_id=1, process_started_at_utc_ticks=1))],
                        host_release=dict(inherited=True, token='fixture-owner', result=None, error=None)))
                    if mode == 'stationary':
                        readback = solution('sol1'); readback.update(dataset_tag='assembly_field_solution',
                            solver_policy='comsol_stationary_default', solver_type='Stationary',
                            solver_sequence_type='Stationary', solver_features=['st1'], comsol_version='6.4')
                        row = dict(baseline, scope='single_stationary_workpoint', operation='recover', compute_calls=0,
                                   model_path=str(selected), solution=readback)
                    else:
                        if operation == 'solve_pulse_basis':
                            write(selected, b'INERT SOLVED NOT COMSOL', 'solver_native_binary')
                            write(run/'results/mesh_facts.json', {'mesh': 'inert'})
                        row = dict(computed, operation='compute' if operation == 'solve_pulse_basis' else 'reopen',
                                   compute_calls=2 if operation == 'solve_pulse_basis' else 0, model_path=str(selected))
                    write(run/'results'/(operation+'.json'), row)
                    (run/'logs'/(operation+'.bootstrap.log')).write_text('STATUS=PASS')
                session.run_process = native
                return session
            first_session = session_for('basis', 'basis')
            first = pulse._execute_basis(first_session, source=source, off=off, on=on,
                                         projection=projection, maximum_mesh_elements=10, limits={})
            products = first['manifest_extra_fields']['products']
            model = products['background']['data']['model']; before = Path(model['path']).read_bytes()
            failed = write(root/'failed.json', {'status': 'failed'})
            inputs = {name: products['background']['data'][name] for name in
                      ('projection', 'descriptor', 'reopen_geometry', 'geometry_validation')}
            inputs.update(off_request=file_record(first_session.input_dir/'off_request.json', 'required_evidence'),
                          on_request=file_record(first_session.input_dir/'on_request.json', 'required_evidence'),
                          prepared_manifest=prepared)
            recovery_session = session_for('basis-recovery', 'basis')
            recovered = pulse._execute_basis_recovery(recovery_session, source=source,
                inputs=inputs, model=model, report=products['background']['data']['solve_pulse_basis'],
                computed=computed, limits={}, failed_manifest=failed,
                captured_at="2026-12-03T00:00:00+00:00")
            numerics = write(root/'numerics.json', {'kind': 'comsol_stationary_default'})
            stationary_session = session_for('stationary-recovery', 'stationary')
            cold = stationary._execute_recovery(stationary_session, source=source,
                failed_manifest=failed, selected_output=model, numeric_record=numerics,
                names=tuple(source_records), projection=projection, limits={})
            for session in (first_session, recovery_session, stationary_session):
                self.assertTrue(session.writers_stopped)
            for publication in (first, recovered, cold):
                for product in publication['manifest_extra_fields']['products'].values():
                    self.assertEqual(product['schema_version'], 2)
                    self.assertEqual(product['metadata']['field_solver'], 'comsol')
                    self.assertNotIn('backend', product['metadata'])
                self.assertNotIn('field_solver', publication['summary'])
            self.assertEqual(cold['summary']['backend'], 'comsol')
            self.assertEqual(operations, ['solve_pulse_basis', 'reopen_pulse_basis', 'reopen_pulse_basis', 'reopen_solution'])
            self.assertEqual(Path(model['path']).read_bytes(), before)
            unknown = session_for('unknown-writer', 'basis', confirmed=False)
            with self.assertRaisesRegex(ValueError, 'Native writer observation lacks its actual process or bound release'):
                pulse._execute_basis(unknown, source=source, off=off, on=on,
                                     projection=projection, maximum_mesh_elements=10, limits={})
            self.assertFalse(unknown.writers_stopped)
            with self.assertRaisesRegex(ValueError, 'active or unconfirmed processes'):
                unknown.discard_native_work()
            self.assertTrue(unknown.native_work_directory().is_dir())

"""Managed named raw HDF5 publication with real RunSession/Store and inert COMSOL transport."""
from contextlib import nullcontext
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from msplatform.adapters.comsol.scalar_wire import WORLD_SCALAR_WIRE_PREFIX_BYTES
from msplatform.adapters.comsol import assembly_field_export as export
from msplatform.execution.run_session import RunSession
from msplatform.io.cartesian_scalar_grid import CARTESIAN_SCALAR_GRID_FORMAT, iter_cartesian_scalar_grid
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.results.artifacts import open_artifact
from msplatform.storage.store import ArtifactStore


class ManagedNamedRawHdf5Tests(unittest.TestCase):
    def test_exact_named_products_and_failed_batch_has_no_public_grid(self):
        for case in ('success', 'late_invalid_wire', 'unknown_writer', 'no_format'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                self._run_case(Path(directory), case)

    def test_explicit_format_reaches_the_managed_owner(self):
        grids = {'world': {}}
        store = object()
        source = object()
        context = SimpleNamespace(workspace=Path.cwd())
        with (patch('msplatform.execution.owner.current_managed_native_store', return_value=dict(store=store)),
              patch('msplatform.execution.native_source_guard.guard_native_source', return_value=nullcontext(source)),
              patch.object(export, 'read_stage_policy', return_value=({}, None)),
              patch.object(export, '_export_world_scalar_guarded') as guarded):
            export.export_world_scalar_grids(source, grids=grids, context=context,
                                            scalar_grid_format=CARTESIAN_SCALAR_GRID_FORMAT)
            self.assertEqual(guarded.call_args.kwargs['scalar_grid_format'], CARTESIAN_SCALAR_GRID_FORMAT)
            guarded.reset_mock()
            with self.assertRaisesRegex(ValueError, 'explicit canonical scalar grid format'):
                export.export_world_scalar_grids(source, grids=grids, context=context, scalar_grid_format='guess')
            guarded.assert_not_called()

    def _run_case(self, root, case):
        store = ArtifactStore(root / 'store')
        solution = dict(study_tag='std1', solution_tag='sol1', dataset_tag='dset1', dataset_solution='sol1',
                        solution_empty=False, solution_dofs=17, solution_count=1, stored_main_solutions=1)
        baseline = {'vacuum_domains': [1]}
        grid = dict(frame_id='world', origin_mm=[1, 2, 3], pitch_mm=[1, 1, 1], dimensions=[3, 3, 3],
                    point_count=27, coordinate_sanity_mm=1e-10,
                    study_tag='std1', solution_tag='sol1', dataset_tag='dset1')
        with store.inplace_asset('fixture', 'model') as (source_asset, src, _, seal):
            data = {}
            for name in ('model', 'projection', 'request', 'geometry_validation', 'reopen_geometry', 'reopen_solution'):
                path = src / name
                path.write_bytes(b'{}')
                data[name] = file_record(path, 'solver_native_binary' if name == 'model' else 'required_evidence')
            model_manifest = src / 'manifest.json'
            model_manifest.write_bytes(b'{}')
            manifest_record = file_record(model_manifest, 'required_evidence')
            seal()
        with store.claim_verified(source_asset):
            source = SimpleNamespace(product_id='solution', data_records=data,
                                     data_locations={name: row['path'] for name, row in data.items()},
                                     data_path=lambda name: Path(data[name]['path']))
            with store.reserve(16 * 1024**2) as reservation, store.inplace_asset('fixture', 'named') as (asset, dest, _, seal):
                hosts = SimpleNamespace(workspace=root, python_executable=root / 'python',
                                        host_state_path=root / 'host', policy_path=root / 'policy',
                                        powershell_executable=root / 'pwsh',
                                        tools={'comsol_launcher': root / 'comsol', 'matlab_root': root})
                session = RunSession(hosts, store.root, 'test-run', 'instrument_assembly', 'world_scalar_export',
                    dict(run_dir=str(dest), artifact_run_dir=str(dest)),
                    dict(status='active', lease_id=reservation), dest / 'inputs/request.json', dest / 'results/status.json',
                    ('export_world_scalar',))
                session._store_managed = True
                session._native_work_store = store
                accounted = []
                session._store_account = accounted.append
                for folder in ('inputs', 'results', 'logs'):
                    (dest / folder).mkdir()
                session.run_config.write_text('{"inputs": {}}', encoding='utf-8')
                wire_paths = []
                def transport(_operation, *, arguments, immutable_input_records, run_in_native_work, **kwargs):
                    self.assertTrue(run_in_native_work)
                    self.assertTrue(session.writers_stopped)
                    scratch = session.native_work_directory()
                    runtime = Path(arguments[arguments.index('-RunDir') + 1])
                    self.assertEqual(runtime, scratch / 'export_world_scalar')
                    for name in ('comsol_tmp', 'comsol_recovery', 'comsol_configuration'):
                        folder = runtime / name
                        folder.mkdir()
                        (folder / 'private-vendor-sentinel').write_bytes(b'inert scratch')
                    for record in immutable_input_records:
                        verify_record('inert operation input', record)
                    batch = json.loads((session.input_dir / 'world-grid-batch.json').read_text(encoding='utf-8'))
                    for index, entry in enumerate(batch['entries']):
                        work = Path(entry['output_directory'])
                        self.assertTrue(work.is_relative_to(session.native_work_directory()))
                        self.assertFalse(work.is_relative_to(dest))
                        values = np.full(27, float(index), dtype='<f8')
                        validity = np.ones(27, dtype='<f8')
                        values[7] = validity[7] = 0.0
                        if case == 'late_invalid_wire' and index == 1:
                            validity[-1] = 0.5
                        for name, array in [('field_v.pa', values), ('field_valid.pa', validity)]:
                            path = work / name
                            path.write_bytes(bytes(WORLD_SCALAR_WIRE_PREFIX_BYTES) + array.tobytes())
                            wire_paths.append(path)
                        row = dict(grid, status='success', scope='assembly_world_scalar_samples',
                            field_qualification=False, compute_calls=0, filled_conductor_count=0,
                            coordinate_mapping='world_identity', model_path=data['model']['path'], vacuum_domains=[1],
                            fem_valid=26, invalid_count=1, solution_readback=solution,
                            coordinate_witness=dict(status='insufficient', index=0, requested_mm=[],
                                                    actual_mm=[], geometry_length_unit='mm'))
                        Path(entry['report_path']).write_text(json.dumps(row), encoding='utf-8')
                    report = dict(status='success', scope='assembly_world_scalar_grid_batch', grid_count=2, compute_calls=0)
                    (session.result_dir / 'export_world_scalar_batch.json').write_text(json.dumps(report), encoding='utf-8')
                    bootstrap = Path(arguments[arguments.index('-ReportPath') + 1])
                    bootstrap.write_text('STATUS=PASS', encoding='utf-8')
                    Path(str(bootstrap) + '.launcher.attempt1.stdout.log').write_text('sanctioned log', encoding='utf-8')
                    receipt = dict(schema_version=1, role='comsol_launcher_completion', run_id=session.run_id,
                        operations=[dict(operation_id='scalar_export', observation=dict(exit_confirmed=case != 'unknown_writer',
                            returncode=0, process_id=17, process_started_at_utc_ticks=45))],
                        host_release=dict(inherited=False, token='owner', result=dict(status='released', token='owner'), error=None))
                    Path(arguments[arguments.index('-CompletionPath') + 1]).write_text(json.dumps(receipt), encoding='utf-8')
                with patch.object(session, 'run_process', side_effect=transport):
                    def run():
                        return export.execute_export(session, source=source, manifest_record=manifest_record, grid=grid,
                            grids={'world': grid, 'refinement': grid}, baseline=baseline, solution_identity=solution, limits={},
                            scalar_grid_format=None if case == 'no_format' else CARTESIAN_SCALAR_GRID_FORMAT)
                    if case == 'no_format':
                        with self.assertRaisesRegex(ValueError, 'explicit canonical scalar grid format'):
                            run()
                        self.assertFalse(wire_paths)
                        self.assertFalse(list(dest.rglob('*.pa')))
                        self.assertFalse(list(dest.rglob('*.h5')))
                        return
                    if case in ('late_invalid_wire', 'unknown_writer'):
                        with self.assertRaisesRegex(ValueError, 'validity must contain|observation lacks'):
                            run()
                        self.assertFalse(list(dest.rglob('*.h5')))
                        self.assertFalse(list(dest.rglob('*.pa')))
                        self.assertEqual(session.writers_stopped, case != 'unknown_writer')
                        self.assertEqual(all(path.exists() for path in wire_paths), case == 'unknown_writer')
                        return
                    result = run()
                products = result['manifest_extra_fields']['products']
                self.assertEqual(set(products), {'samples_world', 'samples_refinement'})
                self.assertTrue(accounted)
                self.assertFalse(any(path.exists() for path in wire_paths))
                self.assertFalse(list(dest.rglob('*.pa')))
                self.assertFalse(list(dest.rglob('private-vendor-sentinel')))
                diagnostic = dest / 'logs/export_world_scalar.bootstrap.log.launcher.attempt1.stdout.log'
                self.assertEqual(diagnostic.read_text(encoding='utf-8'), 'sanctioned log')
                inputs = dict(model_manifest=manifest_record)
                inputs.update({f'source_{i}': data[key] for i, key in enumerate(data)})
                output = [row for product in products.values() for row in product['data'].values()
                          if row not in inputs.values()]
                path = dest / 'run_manifest.json'
                path.write_text(json.dumps(dict(role='simulation_run_manifest', schema_version=1, status='success',
                    products=products, inputs=inputs, outputs=output)), encoding='utf-8')
                ref = file_record(path, 'required_evidence')
                seal()
            with store.claim_verified(asset):
                for i, name in enumerate(('world', 'refinement')):
                    product = open_artifact(dict(manifest=ref, product_id='samples_' + name),
                                            expected_kind='scalar_field_samples')
                    self.assertEqual(product.product_schema_version, 2)
                    self.assertNotIn('field_v', product.data_records)
                    blocks = list(iter_cartesian_scalar_grid(product.data_path('scalar_grid'), grid=grid,
                        sample_role='raw', block_points=27, expected_mask_sha256=product.metadata['mask_sha256']))
                    self.assertEqual((blocks[0][0][0], blocks[0][1][7]), (i, 0))
            with product.data_path('scalar_grid').open('ab') as stream:
                stream.write(b'tampered after sealing')
            with self.assertRaisesRegex(ValueError, 'published asset is incomplete or modified'):
                with store.claim_verified(asset):
                    self.fail('modified typed asset remained claimable')

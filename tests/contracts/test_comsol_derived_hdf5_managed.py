"""Public raw-to-filled HDF5 derivation with real Store and no solver process."""
from contextlib import contextmanager, ExitStack
import json
import os
import shutil
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from msplatform.adapters.comsol import assembly_field_export as export
from msplatform.assembly.scalar_interiors import InvalidNodeClassifier
from msplatform.execution.context import ExecutionContext
from msplatform.execution.native_source_guard import guard_native_source, registered_store_stage
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.io.cartesian_scalar_grid import (
    CARTESIAN_SCALAR_GRID_FORMAT, iter_cartesian_scalar_grid, write_cartesian_scalar_grid,
)
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.results.artifacts import open_artifact
from msplatform.results.scalar_sample_lineage import original_sample_source
from msplatform.storage import ArtifactStore
from tests.contracts.test_assembly_scalar_fill import fixture


@contextmanager
def _portable_guard(path, *, expected_bytes, expected_sha256):
    # The Linux harness exercises exact recorded bytes, not Windows deny-write.
    record = dict(path=str(path), exists=True, bytes=expected_bytes, sha256=expected_sha256)
    verify_record('inert Store consumer', record)
    yield
    verify_record('inert Store consumer after read', record)


class ComsolManagedDerivedHdf5Tests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.store = ArtifactStore(self.root / 'store')
        if os.name != 'nt':
            stack.enter_context(patch('msplatform.execution.native_source_guard.guarded_file_identity', _portable_guard))
        stack.enter_context(patch.object(RunSession, 'run_process', side_effect=AssertionError('unexpected native process')))
        pwsh = shutil.which('pwsh')
        if pwsh is None:
            # This route never requests an alias and starts no native worker.
            stack.enter_context(patch('msplatform.execution.owner.path_capacity',
                                      return_value={'legacy_windows_compatible': True}))
        self.projection, self.request, self.grid = fixture()
        self.projection['outer_box_mm'] = dict(min=[-2, -1, -1], max=[2, 1, 1])
        self.grid.update(block_points=7, study_tag='std1', solution_tag='sol1', dataset_tag='dset1',
                         coordinate_sanity_mm=1e-10)
        self.solution = dict(study_tag='std1', solution_tag='sol1', dataset_tag='dset1', dataset_solution='sol1',
                             solution_empty=False, solution_dofs=17, solution_count=1, stored_main_solutions=1)
        limits = dict(wall_clock_seconds=10, transient_run_directory_bytes=16 * 1024**2,
                      process_tree_working_set_bytes=16 * 1024**2, minimum_system_available_memory_bytes=1,
                      compact_final_retained_bytes=8 * 1024**2, automatic_retry_count=0)
        retention = dict(policy_version=1, **{'class': 'solver_review'}, reason='inert typed record fixtures')
        policy = self._json(self.root, 'stage-policy', dict(schema_version=1, role='execution_stage_policy',
            stages={'export_assembly_world_scalar': dict(limits=limits, artifact_retention=retention)}))
        self.context = ExecutionContext(workspace=self.root / 'workspace', python_executable=Path(sys.executable),
            powershell_executable=Path(pwsh or sys.executable), tools={}, host_state_path=self.root / 'host.sqlite3',
            policy_path=resource_path('host_resource_policy.json'), stage_policy_path=Path(policy['path']))

    @staticmethod
    def _json(parent, filename, data):
        file = parent / (filename + '.json')
        file.write_text(json.dumps(data), encoding='utf-8')
        return file_record(file, 'required_evidence')

    def _terminal(self, run, name, kind, schema, data, metadata, *, extra_inputs=None, exclude=()):
        config = self._json(run, 'run_config', dict(run_id=run.name))
        inputs = dict(extra_inputs or {})
        outputs = [record for key, record in data.items() if key not in exclude and record not in inputs.values()]
        record = self._json(run, 'run_manifest', dict(schema_version=1, role='simulation_run_manifest',
            run_id=run.name, status='success', run_config=config, inputs=inputs, outputs=outputs,
            products={name: dict(schema_version=schema, kind=kind, status='complete', data=data, metadata=metadata)}))
        return dict(manifest=record, product_id=name)

    def _field(self, name):
        with self.store.inplace_asset('native_stage', name, run_id=name) as (_, asset, _, seal):
            run = asset / 'runs' / name
            run.mkdir(parents=True)
            data = {key: self._json(run, key, value) for key, value in dict(
                projection=self.projection, request=self.request, geometry_validation={},
                reopen_geometry={'vacuum_domains': [1]}, reopen_solution={'solution': self.solution}).items()}
            model = run / 'not-a-real-model.mph'
            model.write_bytes(b'INERT model, never opened by any solver')
            data['model'] = file_record(model, 'solver_native_binary')
            reference = self._terminal(run, 'on', 'field_solution', 2, data, dict(field_solver='comsol',
                scope='co_resident_stationary_workpoint', co_resident_workpoint='on', field_status='solved',
                native_reopen_verified=True, solution=self.solution))
            seal()
        return reference, data

    def _raw(self, name, *, unbound=False, moved=False, foreign=None, schema=2, wrong_producer=None, shift_mask=False, legacy=False):
        producer, evidence = self._field(name + '-comsol-field')
        with self.store.inplace_asset('native_stage', name, run_id=name) as (_, asset, _, seal):
            run = asset / 'runs' / name
            run.mkdir(parents=True)
            data = {key: self._json(run, key, json.loads(Path(evidence[key]['path']).read_bytes()))
                    for key in ('projection', 'request', 'geometry_validation', 'reopen_geometry', 'reopen_solution')}
            data['grid'] = self._json(run, 'grid', self.grid)
            data['report'] = self._json(run, 'report', dict(self.grid, status='success',
                scope='assembly_world_scalar_samples', field_qualification=False, compute_calls=0,
                filled_conductor_count=0, coordinate_mapping='world_identity', vacuum_domains=[1],
                model_path=evidence['model']['path'], solution_readback=self.solution, fem_valid=1, invalid_count=44,
                coordinate_witness=dict(status='insufficient', index=0, requested_mm=[], actual_mm=[],
                                        geometry_length_unit='mm')))
            data['field_solution_manifest'] = (wrong_producer or producer)['manifest']
            raw = run / 'raw.h5'
            values = np.zeros(45, dtype='<f8')
            values[0] = -0.0
            valid = np.zeros(45, dtype='u1')
            valid[1 if shift_mask else 0] = 1
            header = dict(self.grid, origin_mm=[-1.9, -1, -1]) if moved else self.grid
            mask = write_cartesian_scalar_grid(raw, grid=header, sample_role='raw',
                                               blocks=[(values, valid)], block_points=45)
            data['scalar_grid'] = foreign if foreign is not None else file_record(raw, 'required_evidence')
            metadata = dict(backend='comsol', scope='assembly_world_scalar_samples', field_status='sampled',
                frame_id='world', scalar_grid_format=CARTESIAN_SCALAR_GRID_FORMAT, scalar_grid_role='raw',
                mask_sha256=mask, field_solution_product_id='on')
            if legacy:
                from msplatform.adapters.simion.standalone_pa_composition import PaHeader

                raw.unlink()
                del data['scalar_grid']
                for key in ('scalar_grid_format', 'scalar_grid_role', 'mask_sha256'):
                    del metadata[key]
                header = PaHeader(-2, 1, 200., 5, 3, 3, 1 << 28, 1., 1., 1.).pack()
                for key, block in (('field_v', values), ('field_valid', valid)):
                    path = run / f'{key}.pa'
                    path.write_bytes(header + block.astype('<f8').tobytes())
                    data[key] = file_record(path, 'solver_native_binary')
                schema = 1
            reference = self._terminal(run, 'samples_world', 'scalar_field_samples', schema, data, metadata,
                extra_inputs=dict(field=data['field_solution_manifest'], field_solution_model=evidence['model']),
                exclude=('scalar_grid',) if unbound else ())
            seal()
        return reference, data, mask

    def _derive(self, reference, **options):
        defaults = dict(scalar_grid_format=CARTESIAN_SCALAR_GRID_FORMAT, classifier_factory=InvalidNodeClassifier)
        return export.derive_world_scalar_support(reference, context=self.context, artifact_store=self.store,
                                                  **(defaults | options))

    def test_derivation_keeps_original_store_record_and_one_filled_file(self):
        reference, data, mask = self._raw('valid-typed-raw')
        raw_path = Path(data['scalar_grid']['path'])
        raw_bytes = raw_path.read_bytes()
        derived = self._derive(reference)
        self.assertEqual(derived.product_schema_version, 2)
        self.assertEqual(derived.data_records['raw_grid'], data['scalar_grid'])
        self.assertEqual(derived.metadata['original_samples_reference'], reference)
        self.assertEqual(derived.metadata['raw_mask_sha256'], mask)
        self.assertEqual(derived.metadata['field_solution_product_id'], 'on')
        self.assertEqual(original_sample_source(derived).reference, reference)
        directory = derived.manifest_location.parent
        self.assertEqual(list(directory.rglob('*.h5')), [derived.data_path('scalar_grid')])
        self.assertFalse(list(directory.rglob('*.pa')))
        self.assertFalse(list(directory.rglob('*.csv')))
        manifest = json.loads(derived.manifest_location.read_bytes())
        self.assertIn(data['scalar_grid'], manifest['inputs'].values())
        self.assertNotIn(data['scalar_grid'], manifest['outputs'])
        self.assertEqual(raw_path.read_bytes(), raw_bytes)
        _, asset, _ = registered_store_stage(self.store, derived.reference['manifest'])
        with self.store.claim_verified(asset), guard_native_source(derived.reference, expected_kind='scalar_field_samples',
                expected_artifact_root=self.context.workspace / 'artifacts', artifact_store=self.store,
                require_registered_stage=True) as proved:
            self.assertEqual(proved.data_records['raw_grid'], data['scalar_grid'])
            blocks = list(iter_cartesian_scalar_grid(derived.data_path('scalar_grid'), grid=self.grid,
                sample_role='filled', block_points=9, expected_mask_sha256=derived.metadata['mask_sha256']))
        values, flags = (np.concatenate(block) for block in zip(*blocks))
        self.assertTrue(np.signbit(values[0]))
        self.assertEqual((flags[0], values[21], flags[21], flags[22]), (1, -100, 1, 0))

    def test_registered_prepared_labels_publish_and_reuse_without_raw_copy(self):
        reference, data, _ = self._raw('valid-prepared-raw')
        first = self._derive(reference, publish_prepared_support=True)
        self.assertEqual(first.data_path('prepared_support_labels').suffix, '.parquet')
        self.assertEqual(first.data_records['raw_grid'], data['scalar_grid'])
        self.assertNotIn('prepared_support_labels', original_sample_source(first).data_records)
        reused = self._derive(reference, prepared_support=first.reference)
        self.assertEqual(reused.metadata['mask_sha256'], first.metadata['mask_sha256'])
        self.assertEqual(reused.data_path('scalar_grid').read_bytes(), first.data_path('scalar_grid').read_bytes())
        self.assertNotIn('prepared_support_labels', reused.data_records)
        borrowed = json.loads(reused.manifest_location.read_bytes())['inputs']
        self.assertEqual(borrowed['prepared_support_prepared_support_labels'],
                         first.data_records['prepared_support_labels'])
        from msplatform.io import cartesian_scalar_fill

        prepared = json.loads(first.data_path('conductor_support').read_bytes())['prepared_identity']
        current_fill = file_record(Path(cartesian_scalar_fill.__file__).resolve(), 'required_evidence')
        self.assertEqual(prepared['support_code_sha256'][0], current_fill['sha256'])

        class EquivalentClassifier(InvalidNodeClassifier):
            pass

        # Identical science with different bound source code is not a reusable
        # prepared receipt. A new derivation may be requested explicitly.
        with self.assertRaisesRegex(ValueError, 'prepared support geometry/grid/mask/query identity differs'):
            self._derive(reference, prepared_support=first.reference, classifier_factory=EquivalentClassifier)
        changed, _, _ = self._raw('changed-prepared-mask', shift_mask=True)
        with self.assertRaisesRegex(ValueError, 'prepared support geometry/grid/mask/query identity differs'):
            self._derive(changed, prepared_support=first.reference)
        for artifact in (first, reused):
            self.assertFalse(any(artifact.manifest_location.parent.rglob('*.pa')))
            self.assertFalse(any(artifact.manifest_location.parent.rglob('*.csv')))

    def test_single_grid_delegates_to_named_typed_owner_and_real_offline_derive(self):
        raw_ref, data, _ = self._raw('single-via-typed')
        raw = open_artifact(raw_ref, expected_kind='scalar_field_samples')
        field_ref = {'manifest': data['field_solution_manifest'], 'product_id': 'on'}
        from msplatform.execution.owner import standalone_native_store

        with (standalone_native_store(self.store, task_key='single-typed-fixture', budget=16 * 1024**2),
              patch.object(export, '_export_world_scalar_guarded', return_value={'world': raw}) as sampler):
            first = export.export_world_scalar(field_ref, grid=self.grid, context=self.context, artifact_store=self.store)
            self.assertEqual(first.reference, raw_ref)
            filled = export.export_world_scalar(field_ref, grid=self.grid, context=self.context, artifact_store=self.store,
                fill_conductor_interiors=True, publish_prepared_support=True, classifier_factory=InvalidNodeClassifier)
        for call in sampler.call_args_list:
            self.assertEqual(call.kwargs['grids'], {'world': self.grid})
            self.assertEqual(call.kwargs['scalar_grid_format'], CARTESIAN_SCALAR_GRID_FORMAT)
            self.assertNotIn('fill_conductor_interiors', call.kwargs)
        self.assertEqual(filled.metadata['original_samples_reference'], raw_ref)
        self.assertEqual(filled.data_path('prepared_support_labels').suffix, '.parquet')
        self.assertEqual(filled.data_path('scalar_grid').suffix, '.h5')
        chain = export.derive_world_scalar_support(filled, context=self.context, artifact_store=self.store,
            classifier_factory=InvalidNodeClassifier)
        self.assertEqual(original_sample_source(chain).reference, raw_ref)
        report = json.loads(chain.data_path('derivation_report').read_bytes())
        self.assertEqual(report['source_samples'], filled.reference)
        self.assertFalse(any(chain.manifest_location.parent.rglob('*.pa')))
        self.assertFalse(any(chain.manifest_location.parent.rglob('*.csv')))

    def test_registered_frozen_v1_is_cold_only(self):
        reference, data, _ = self._raw('stored-v1-pair', legacy=True)
        legacy = open_artifact(reference, expected_kind='scalar_field_samples')
        self.assertEqual(legacy.product_schema_version, 1)
        raw_before = {key: legacy.data_path(key).read_bytes() for key in ('field_v', 'field_valid')}
        self.assertEqual({key: len(content) for key, content in raw_before.items()},
                         {'field_v': 56 + 8 * 45, 'field_valid': 56 + 8 * 45})
        with self.assertRaisesRegex(ValueError, 'requires an explicit canonical raw grid product'):
            self._derive(reference)
        for key, content in raw_before.items():
            self.assertEqual(legacy.data_path(key).read_bytes(), content)
            self.assertEqual(file_record(legacy.data_path(key), 'solver_native_binary'), data[key])

    def test_explicit_and_unbound_moved_foreign_reject(self):
        reference, data, _ = self._raw('unadopted-typed-raw')
        with self.assertRaisesRegex(ValueError, 'explicit canonical scalar grid format'):
            self._derive(reference, scalar_grid_format=None)
        with self.assertRaisesRegex(ValueError, 'explicit canonical scalar grid format'):
            self._derive(reference, scalar_grid_format='guess')
        with self.assertRaisesRegex(ValueError, 'current typed filled grid'):
            self._derive(reference, prepared_support=reference)
        wrong_owner, _ = self._field('other-registered-comsol')
        for tag, options, expected in (
                ('wrong-owner', {'wrong_producer': wrong_owner}, 'native model differs from its COMSOL owner'),
                ('unbound', {'unbound': True}, 'not bound|not declared'),
                ('moved', {'moved': True}, 'format or geometry differs'),
                ('foreign', {'foreign': data['scalar_grid']}, 'unprotected external payload'),
                ('mixed', {'schema': 1}, 'canonical raw grid')):
            with self.subTest(tag=tag):
                with self.assertRaisesRegex(ValueError, expected):
                    self._derive(self._raw(tag, **options)[0])
        self.assertFalse(list(self.store.root.rglob('scalar_grid_filled.h5')))

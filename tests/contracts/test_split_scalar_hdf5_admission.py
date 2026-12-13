"""Read typed scalar products from a real sealed Store without a solver."""
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from msplatform.adapters.comsol.assembly_field_export import _stage_raw_scalar_hdf5
from msplatform.adapters.comsol.scalar_wire import WORLD_SCALAR_WIRE_PREFIX_BYTES
from msplatform.applications.scalar_samples import verify_scalar_sample
from msplatform.applications.split_scalar_fields import _basis_references
from msplatform.io.cartesian_scalar_grid import CARTESIAN_SCALAR_GRID_FORMAT, write_cartesian_scalar_grid
from msplatform.io.manifest_records import file_record
from msplatform.storage.store import ArtifactStore


class SplitScalarHdf5AdmissionTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.store = ArtifactStore(self.root / 'store')
        self.projection = dict(assembly_frame_id='world', members=[],
                               electrode_groups=[dict(instance_id='oa', electrode_group_id='metal', member_ids=[])])
        self.request = dict(group_voltages=[dict(instance_id='oa', electrode_group_id='metal', voltage_v=-100.0)],
                            relative_permittivity=1.0, exterior=dict(kind='potential', voltage_v=0.0),
                            mesh=dict(global_automatic_level=3, electrode_hmax_mm=1.0), study=dict(kind='stationary'))
        self.grid = dict(frame_id='world', origin_mm=[1, 2, 3], pitch_mm=[1, 1, 1], dimensions=[3, 3, 3],
                         point_count=27, coordinate_sanity_mm=1e-10,
                         study_tag='std1', solution_tag='sol1', dataset_tag='dset1')
        self.solution = dict(study_tag='std1', solution_tag='sol1', dataset_tag='dset1',
                             dataset_solution='sol1', solution_empty=False, solution_dofs=50,
                             solution_count=1, stored_main_solutions=1)
        self.values = np.zeros(27, dtype='<f8')
        self.values[0] = -0.0
        self.mask = np.zeros(27, dtype='u1')
        self.mask[0] = 1
        with self.store.inplace_asset('fixture', 'solution') as (_, dest, _, seal):
            path = dest / 'solution.mph'
            path.write_bytes(b'cold-read-back evidence fixture')
            self.model = file_record(path, 'solver_native_binary')
            self.shared = {k: self._write(dest, k, v) for k, v in
                           dict(projection=self.projection, request=self.request, geometry_validation={},
                                reopen_geometry={'vacuum_domains': [1]},
                                reopen_solution={'solution': self.solution}).items()}
            self.source = self._publish(
                dest, 'solution', 'field_solution',
                dict(backend='comsol', scope='single_stationary_workpoint', field_status='solved',
                     native_reopen_verified=True, solution=self.solution),
                dict(self.shared, model=self.model), {})
            seal()

    @staticmethod
    def _write(dest, key, value):
        path = dest / (key + '.json')
        path.write_text(json.dumps(value), encoding='utf-8')
        return file_record(path, 'required_evidence')

    def _publish(self, dest, product_id, kind, metadata, data, inputs, version=1):
        output = [record for record in data.values() if record not in inputs.values()]
        record = self._write(dest, 'run_manifest', dict(role='simulation_run_manifest', schema_version=1,
            status='success', run_id=product_id, inputs=inputs, outputs=output, products={product_id: dict(
                kind=kind, schema_version=version, status='complete', metadata=metadata, data=data)}))
        return dict(manifest=record, product_id=product_id)

    def _raw(self, name, dest, data, metadata, *, historical=False):
        data['grid'] = self._write(dest, 'grid', self.grid)
        data['report'] = self._write(dest, 'report', dict(
            self.grid, status='success', scope='assembly_world_scalar_samples',
            field_qualification=False, compute_calls=0, filled_conductor_count=0,
            coordinate_mapping='world_identity', model_path=self.model['path'], vacuum_domains=[1],
            fem_valid=1, invalid_count=26, solution_readback=self.solution,
            coordinate_witness=dict(status='insufficient', index=0, requested_mm=[],
                                    actual_mm=[], geometry_length_unit='mm')))
        private = self.root / (name + '_private')
        private.mkdir()
        wires = []
        for key, values in [('potential', self.values), ('valid', self.mask.astype('<f8'))]:
            path = private / (key + '.pa')
            path.write_bytes(bytes(WORLD_SCALAR_WIRE_PREFIX_BYTES) + values.tobytes())
            wires.append(file_record(path, 'solver_native_binary'))
        if historical:
            data['field_v'], data['field_valid'] = wires
            return
        completion = self._write(private, 'completion', dict(
            schema_version=1, role='comsol_launcher_completion', run_id=name,
            operations=[dict(observation=dict(exit_confirmed=True, returncode=0, process_id=17,
                                              process_started_at_utc_ticks=45))],
            host_release=dict(result=dict(status='released'))))
        bootstrap = private / 'bootstrap.log'
        bootstrap.write_text('STATUS=PASS', encoding='utf-8')
        path = dest / 'field.h5'
        metadata.update(scalar_grid_role='raw', mask_sha256=_stage_raw_scalar_hdf5(
            path, potential_record=wires[0], validity_record=wires[1], grid=self.grid,
            report=Path(data['report']['path']), baseline={'vacuum_domains': [1]},
            solution_identity=self.solution, model=Path(self.model['path']),
            completion=Path(completion['path']), run_id=name, bootstrap=bootstrap))
        data['scalar_grid'] = file_record(path, 'required_evidence')

    def _samples(self, name, *, original=None, wrong_mask=False, bad_valid=False, historical=False, no_format=False):
        with self.store.inplace_asset('fixture', name) as (asset, dest, _, seal):
            metadata = dict(backend='comsol', scope='assembly_world_scalar_samples', field_status='sampled',
                            frame_id='world', scalar_grid_format=CARTESIAN_SCALAR_GRID_FORMAT)
            data = dict(self.shared, field_solution_manifest=self.source['manifest'])
            if original is None:
                self._raw(name, dest, data, metadata, historical=historical)
            else:
                raw_ref, raw, raw_meta = original
                metadata.update(derivation='offline_from_published_raw_samples', original_samples_reference=raw_ref,
                                scalar_grid_role='filled', raw_mask_sha256='0'*64 if wrong_mask else raw_meta['mask_sha256'],
                                conductor_support_policy='equipotential_dirichlet_solid_interiors_v2')
                data.update(grid=raw['grid'], report=raw['report'], raw_grid=raw['scalar_grid'])
                values, mask = self.values.copy(), self.mask.copy()
                values[17], mask[17] = -100, 1
                if bad_valid:
                    values[0] = +0.0
                path = dest / 'field.h5'
                metadata['mask_sha256'] = write_cartesian_scalar_grid(path, grid=self.grid, sample_role='filled',
                                                                      blocks=[(values, mask)], block_points=27)
                data['scalar_grid'] = file_record(path, 'required_evidence')
                lineage = {key: data[key] for key in ('grid', 'projection', 'request', 'field_solution_manifest')}
                data['conductor_support'] = self._write(dest, 'support', dict(
                    lineage, schema_version=1, role='assembly_scalar_conductor_support'))
            if no_format:
                del metadata['scalar_grid_format']
            inputs = dict(field_solution_model=self.model)
            inputs.update({key: record for key, record in data.items() if Path(record['path']).parent != dest})
            ref = self._publish(dest, 'samples', 'scalar_field_samples', metadata, data, inputs, version=2)
            seal()
        with self.store.claim_verified(asset) as verified:
            self.assertEqual(verified, dest)
            self.assertEqual(len(list(verified.glob('*.h5'))), 0 if historical else 1)
        return ref, data, metadata

    def _admit(self, source, typed=True):
        return verify_scalar_sample(source, self.projection, check_workpoint=lambda r: self.assertEqual(r, self.request),
                                    resolve_reference=True, require_typed_grid=typed)

    def test_application_accepts_raw_and_filled_and_keeps_raw_owner(self):
        raw = self._samples('raw')
        filled = self._samples('filled', original=raw)
        left, right = self._admit(raw[0]), self._admit(filled[0])
        self.assertEqual(left['mask_sha256'], right['raw_mask_sha256'])
        self.assertNotEqual(right['mask_sha256'], left['mask_sha256'])
        self.assertEqual(right['original_samples_reference'], raw[0])
        self.assertEqual(set(right['records']), {'scalar_grid', 'grid', 'conductor_support'})
        self.assertIn((raw[0], 'scalar_field_samples'), _basis_references(
            dict(geometry_reference=self.source, bases={'off': right, 'on': right})))
        with self.assertRaisesRegex(ValueError, 'does not admit typed grids'):
            self._admit(raw[0], typed=False)

    def test_refuses_legacy_disguised_as_v2_missing_format_wrong_raw_mask_and_changed_valid_value(self):
        raw = self._samples('raw')
        for fixture, options, message in (
            ('disguised-pa', {'historical': True}, 'format, role or required records'),
            ('no-format', {'no_format': True}, 'format, role or required records'),
            ('wrong-mask', {'original': raw, 'wrong_mask': True}, 'original mask or schema differs'),
            ('changed-valid', {'original': raw, 'bad_valid': True}, 'changes an original valid point'),
        ):
            with self.subTest(fixture=fixture), self.assertRaisesRegex(ValueError, message):
                self._admit(self._samples(fixture, **options)[0])

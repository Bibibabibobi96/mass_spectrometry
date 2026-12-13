"""Portable staging of actual COMSOL MATLAB wire bytes, without starting a solver."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from msplatform.adapters.comsol.assembly_field_export import _stage_raw_scalar_hdf5
from msplatform.adapters.comsol.scalar_wire import WORLD_SCALAR_WIRE_PREFIX_BYTES
from msplatform.io.cartesian_scalar_grid import iter_cartesian_scalar_grid
from msplatform.io.manifest_records import file_record


class ComsolScalarHdf5StagingTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.output = self.root / 'world.h5'
        self.grid = dict(frame_id='assembly.world', origin_mm=[1, 2, 3], pitch_mm=[0.1, 0.2, 0.3],
                         dimensions=[3, 4, 2], point_count=24, coordinate_sanity_mm=1e-10,
                         study_tag='std1', solution_tag='sol1', dataset_tag='dset1')
        self.potential = np.arange(24, dtype='<f8')
        self.potential[0] = -0.0
        self.mask = np.ones(24, dtype='<f8')
        self.mask[13] = self.potential[13] = 0.0
        self.model = self.root / 'field.mph'
        self.solution = dict(study_tag='std1', solution_tag='sol1', dataset_tag='dset1',
                             dataset_solution='sol1', solution_empty=False, solution_dofs=50,
                             solution_count=1, stored_main_solutions=1)
        self.baseline = dict(vacuum_domains=[1])
        self.report = self.root / 'report.json'
        self.row = dict(self.grid, status='success', scope='assembly_world_scalar_samples',
                        field_qualification=False, compute_calls=0, filled_conductor_count=0,
                        coordinate_mapping='world_identity', model_path=str(self.model),
                        vacuum_domains=[1], fem_valid=23, invalid_count=1, solution_readback=self.solution,
                        coordinate_witness=dict(status='verified', index=15, requested_mm=[1.2, 2, 3.3],
                                                actual_mm=[1.2, 2, 3.3], geometry_length_unit='mm'))
        self.completion = self.root / 'completion.json'
        self.receipt = dict(role='comsol_launcher_completion', schema_version=1, run_id='test-run',
                            operations=[dict(observation=dict(exit_confirmed=True, returncode=0, process_id=17,
                                                              process_started_at_utc_ticks=45))],
                            host_release=dict(result=dict(status='released')))
        self.bootstrap = self.root / 'bootstrap.log'
        self.bootstrap.write_text('STATUS=PASS', encoding='utf-8')
        self.paths = [self.root / name for name in ('field_v.pa', 'field_valid.pa')]
        for path, values in zip(self.paths, (self.potential, self.mask)):
            # Freeze pre-change MATLAB wire bytes independently of the decoder.
            path.write_bytes(bytes(56) + values.tobytes())
        self.records = [file_record(path, 'solver_native_binary') for path in self.paths]

    def _stage(self):
        self.report.write_text(json.dumps(self.row), encoding='utf-8')
        self.completion.write_text(json.dumps(self.receipt), encoding='utf-8')
        return _stage_raw_scalar_hdf5(
            self.output, potential_record=self.records[0], validity_record=self.records[1],
            grid=self.grid, report=self.report, baseline=self.baseline, solution_identity=self.solution,
            model=self.model, completion=self.completion, run_id='test-run', bootstrap=self.bootstrap)

    def test_exact_x_fast_voltage_mask_and_unchanged_wire(self):
        before = [path.read_bytes() for path in self.paths]
        digest = self._stage()
        blocks = list(iter_cartesian_scalar_grid(self.output, grid=self.grid, sample_role='raw',
                                                 block_points=7, expected_mask_sha256=digest))
        self.assertEqual(np.concatenate([pair[0] for pair in blocks]).tobytes(), self.potential.tobytes())
        np.testing.assert_array_equal(np.concatenate([pair[1] for pair in blocks]), self.mask)
        self.assertEqual([path.read_bytes() for path in self.paths], before)
        self.assertEqual(list(self.root.glob('*.h5')), [self.output])

    def _assert_unpublished(self, message):
        with self.assertRaisesRegex(ValueError, message):
            self._stage()
        self.assertEqual(list(self.root.glob('*.h5')), [])

    def test_no_hdf5_on_unstopped_writer_or_wrong_report(self):
        self.receipt['operations'][0]['observation']['exit_confirmed'] = False
        self._assert_unpublished('no successful native exit evidence')
        self.receipt['operations'][0]['observation']['exit_confirmed'] = True
        self.row['dataset_tag'] = 'wrong'
        self._assert_unpublished('grid or solution differs: dataset_tag')
        self.row['dataset_tag'] = self.grid['dataset_tag']
        self.row.update(fem_valid=24, invalid_count=0)
        self._assert_unpublished('validity counts differ from the report')

    def test_no_hdf5_on_changed_wire_nonbinary_or_nonzero_invalid(self):
        path = self.paths[0]
        changed = self.potential.copy()
        changed[1] += 1
        path.write_bytes(bytes(WORLD_SCALAR_WIRE_PREFIX_BYTES) + changed.tobytes())
        self._assert_unpublished('wire SHA-256 differs')
        changed[13] = 1
        path.write_bytes(bytes(WORLD_SCALAR_WIRE_PREFIX_BYTES) + changed.tobytes())
        self.records[0] = file_record(path, 'solver_native_binary')
        self._assert_unpublished('zero invalid storage')
        self.paths[1].write_bytes(bytes(WORLD_SCALAR_WIRE_PREFIX_BYTES) + (self.mask * 0.5).tobytes())
        self._assert_unpublished('validity must contain only zero or one')


if __name__ == '__main__':
    unittest.main()

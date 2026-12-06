"""Typed split scalar source to exactly the existing private SIMION PA wire."""
import copy
from pathlib import Path
import tempfile
import unittest

import numpy as np

from msplatform.adapters.simion.lua_serialization import lua_value
from msplatform.adapters.simion.scalar_pa_payload import HEADER, finalize_scalar_pair, lower_scalar_grid_to_private_pa
from msplatform.adapters.simion.tracing_program import _instrument_split_scalar
from msplatform.applications.simion_tracing_execution import _lower_typed_scalar_runtime
from msplatform.execution.run_session import RunSession
from msplatform.io.cartesian_scalar_grid import CARTESIAN_SCALAR_GRID_FORMAT, write_cartesian_scalar_grid
from msplatform.io.manifest_records import file_record, freeze_file
from msplatform.storage.store import ArtifactStore


class SplitScalarPrivateLoweringTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.grid = dict(frame_id='world', origin_mm=[1, 2, 3], pitch_mm=[0.1, 0.2, 0.3],
                         dimensions=[3, 4, 2])
        self.values = np.arange(24, dtype='<f8')
        self.values[0], self.values[13] = -0.0, 0.0
        self.valid = np.ones(24, dtype='u1')
        self.valid[13] = 0
        self.store = ArtifactStore(self.root / 'store')

    def _typed(self, root, values, sample_role='raw'):
        target = root / 'field.h5'
        mask = write_cartesian_scalar_grid(target, grid=self.grid, sample_role=sample_role,
                                           blocks=[(values, self.valid)], block_points=24)
        return dict(scalar_grid_format=CARTESIAN_SCALAR_GRID_FORMAT, scalar_grid_role=sample_role,
                    mask_sha256=mask, records={'scalar_grid': file_record(target, 'required_evidence')},
                    grid=self.grid, ideal_sheet_projection=[dict(instance_id='oa', electrode_group_id='grid',
                        member_id='grid1', i_min=0, i_max=2, j_min=1, j_max=1, k=1)])

    def _legacy(self, root, values):
        root.mkdir()
        paths = [root / name for name in ('field_v.pa', 'field_valid.pa')]
        for path, block in zip(paths, (values, self.valid.astype('<f8')), strict=True):
            path.write_bytes(bytes(HEADER.size) + block.tobytes())
        finalize_scalar_pair(*paths, dict(self.grid, point_count=24))
        return {key: file_record(path, 'solver_native_binary')
                for key, path in zip(('field_v', 'field_valid'), paths, strict=True)}

    def test_neutral_attempts_get_distinct_private_paths_without_changing_canonical_basis(self):
        with self.store.inplace_asset("fixture", "neutral") as (asset, dest, _, seal):
            authority = self._typed(dest, self.values)
            seal()
        basis = dict(schema_version=2, role="generic_linear_scalar_admission",
                     bases={"one": authority}, weights={"one": []}, model_identity_sha256="identity")
        before = copy.deepcopy(basis)

        def attempt(label, *, reuse=False):
            with self.store.reserve(8 * 1024**2) as reservation:
                owner = self.root / label
                session = RunSession(None, self.store.root, label, "instrument_assembly", "tracing",
                    dict(run_dir=str(owner), artifact_run_dir=str(owner)),
                    dict(status="active", lease_id=reservation), owner / "request", owner / "status")
                session._native_work_store = self.store
                session._store_managed = True
                accounted = []
                session._store_account = accounted.append

                def small(_name, path, *, source_path):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    return freeze_file(Path(source_path), path, retention_role="required_evidence")

                plan = dict(scalar_field_basis=basis, units=[dict(action="reuse" if reuse else "execute")])
                lowered, _ = _lower_typed_scalar_runtime(session, plan, small=small)
                if reuse:
                    self.assertIsNone(lowered)
                    self.assertIsNone(session._native_work_path)
                    return None
                records = lowered["bases"]["one"]["records"]
                self.assertEqual(records["scalar_grid"], authority["records"]["scalar_grid"])
                path = Path(records["field_v"]["path"])
                self.assertTrue(path.is_relative_to(session._native_work_path))
                self.assertEqual(path.read_bytes()[HEADER.size:], self.values.tobytes())
                self.assertFalse(list(owner.rglob("*.pa")))
                private = session._native_work_path
                session.discard_native_work()
                self.assertEqual(accounted, [private])
                self.assertFalse(path.exists())
                return path

        with self.store.claim_verified(asset):
            for role in ("generic_linear_scalar_admission", "ip_mr_scalar_basis_binding"):
                with self.subTest(role=role):
                    basis["role"] = role
                    before["role"] = role
                    self.assertNotEqual(attempt(role + "-first"), attempt(role + "-retry"))
                    attempt(role + "-all-reuse", reuse=True)
                    self.assertEqual(basis, before)

    def test_exact_native_bytes_and_masks_and_failure_cleanup(self):
        with self.store.inplace_asset('fixture', 'one') as (asset, dest, _, seal):
            authority = self._typed(dest, self.values)
            seal()
        with self.store.claim_verified(asset):
            target = self.root / 'private'
            target.mkdir()
            source = authority['records']['scalar_grid']
            for digest in ('0' * 64, authority['mask_sha256']):
                if digest != authority['mask_sha256']:
                    with self.assertRaisesRegex(ValueError, 'mask identity'):
                        lower_scalar_grid_to_private_pa(source, grid=self.grid, sample_role='raw',
                                                        mask_sha256=digest, directory=target)
                    self.assertEqual(list(target.iterdir()), [])
                else:
                    pair = lower_scalar_grid_to_private_pa(source, grid=self.grid, sample_role='raw',
                                                           mask_sha256=digest, directory=target)
            legacy = self._legacy(self.root / 'legacy', self.values)
            for key, record in pair.items():
                self.assertEqual(Path(record['path']).read_bytes(), Path(legacy[key]['path']).read_bytes())
            with self.assertRaisesRegex(AssertionError, 'SHA-256 changed'):
                lower_scalar_grid_to_private_pa(dict(source, sha256='F'*64), grid=self.grid, sample_role='raw',
                                                mask_sha256=authority['mask_sha256'], directory=target)

    def test_one_live_wave_shared_private_runtime_unchanged_boundary_controls_and_stop_custody(self):
        with self.store.inplace_asset('fixture', 'off-on') as (asset, dest, _, seal):
            basis = dict(schema_version=2, role='split_off_on_scalar_binding', bases={})
            for offset, name in enumerate(('off', 'on')):
                roles = []
                for index in range(3):
                    root = dest / f'{name}_{index}'
                    root.mkdir()
                    values = self.values.copy()
                    values[1] += 10 * offset + index
                    typed = self._typed(root, values, sample_role='raw' if index == 0 else 'filled')
                    if index:
                        typed.update(name=f'window_{index}', active_box_mm=[[1.03, 1.07], [2.15, 2.25], [3.05, 3.2]])
                    roles.append(typed)
                basis['bases'][name] = dict(roles[0], refinement_windows=roles[1:])
            seal()
        with self.store.claim_verified(asset), self.store.reserve(8 * 1024**2) as reservation:
            owner = self.root / 'run'
            session = RunSession(None, self.store.root, 'test-run', 'instrument_assembly', 'tracing',
                                 dict(run_dir=str(owner), artifact_run_dir=str(owner)),
                                 dict(status='active', lease_id=reservation), owner / 'request', owner / 'status')
            session._native_work_store = self.store
            session._store_managed = True
            counted = []
            session._store_account = counted.append
            def small(_name, path, *, source_path):
                path.parent.mkdir(parents=True, exist_ok=True)
                return freeze_file(Path(source_path), path, retention_role='required_evidence')
            units = [dict(action='reuse'), dict(action='execute'), dict(action='execute')]
            before = copy.deepcopy(basis)
            plan = dict(scalar_field_basis=basis, units=units)
            all_reused = dict(plan, units=[dict(action='reuse')])
            self.assertEqual(_lower_typed_scalar_runtime(session, all_reused, small=small), (None, []))
            self.assertIsNone(session._native_work_path)
            ready, guards = _lower_typed_scalar_runtime(session, plan, small=small)
            self.assertEqual(len(guards), 4)
            self.assertEqual(basis, before)
            private = session._native_work_path
            self.assertEqual(len(list(private.rglob('*.pa'))), 12)
            legacy = copy.deepcopy(basis)
            normalized_paths = {}
            for offset, name in enumerate(('off', 'on')):
                base, native = legacy['bases'][name], ready['bases'][name]
                for index, (ref, actual) in enumerate(zip((base, *base['refinement_windows']),
                                                           (native, *native['refinement_windows']), strict=True)):
                    values = self.values.copy()
                    values[1] += 10 * offset + index
                    pair = self._legacy(self.root / f'legacy_{name}_{index}', values)
                    ref['records'].update(pair)
                    for key, record in pair.items():
                        lowered = actual['records'][key]
                        self.assertEqual(Path(lowered['path']).read_bytes(), Path(record['path']).read_bytes())
                        normalized_paths[record['path']] = lowered['path']
            program = ('local single_flight_trace_path=1\n'
                       '    single_flight_frontend=single_flight_frontend_component.new\n'
                       '  if instance==nil then return end\n'
                       '  local state={z_mm=ion_pz_mm,instance_id=ion_instance,instance_dx_mm=instance.pa.dx_mm,\n')
            reference = _instrument_split_scalar(program, legacy, '', '', False)
            for old, new in normalized_paths.items():
                self.assertIn(lua_value(old), reference)
                reference = reference.replace(lua_value(old), lua_value(new))
            self.assertEqual(_instrument_split_scalar(program, ready, '', '', False), reference)
            self.assertFalse(list(owner.rglob('*.pa')))
            session._active.add('observed-flight-without-confirmed-exit')
            with self.assertRaisesRegex(ValueError, 'active or unconfirmed processes'):
                session.discard_native_work()
            self.assertEqual(len(list(private.rglob('*.pa'))), 12)
            session._active.clear()
            session.discard_native_work()
            self.assertFalse(private.exists())
            self.assertEqual(counted, [private])

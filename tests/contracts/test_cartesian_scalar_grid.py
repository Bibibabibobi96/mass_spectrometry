"""Canonical grid contract and point-for-point parity with current SIMION PA."""
from pathlib import Path
import tempfile
import unittest

import h5py
import numpy as np

from msplatform.adapters.simion import scalar_pa_payload
from msplatform.io.cartesian_scalar_grid import iter_cartesian_scalar_grid, write_cartesian_scalar_grid


GRID = dict(frame_id="instrument", origin_mm=[12.0, -4.0, 3.0], pitch_mm=[0.1, 0.2, 0.3],
            dimensions=[3, 4, 2], point_count=24)
V = np.tile(np.array([-0.0, 0, -5, 6, 0, 2, 3, 4, 5, 0, -7, 8], dtype="<f8"), 2)
VALID = np.tile(np.array([1, 0, 1, 1, 0, 1, 1, 1, 1, 0, 1, 1], dtype="u1"), 2)


class CartesianScalarGridTests(unittest.TestCase):
    def write(self, path, *, grid=GRID, voltage=V, valid=VALID, role="raw"):
        return write_cartesian_scalar_grid(path, grid=grid, sample_role=role, block_points=3,
            blocks=((voltage[i:i + 3], valid[i:i + 3]) for i in range(0, len(voltage), 3)))

    def read(self, path, identity, *, grid=GRID, role="raw"):
        rows = list(iter_cartesian_scalar_grid(path, grid=grid, sample_role=role,
                                               expected_mask_sha256=identity, block_points=5))
        self.assertEqual([len(block[0]) for block in rows], [5, 5, 5, 5, 4])
        return tuple(np.concatenate(parts) for parts in zip(*rows, strict=True))

    def test_exact_native_values_order_mask_and_independent_digest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            header_bytes = scalar_pa_payload.HEADER.size
            source_v, source_mask = root / "field_v.pa", root / "field_valid.pa"
            for path, values in ((source_v, V), (source_mask, VALID.astype("<f8"))):
                path.write_bytes(bytes(header_bytes) + values.tobytes())
            scalar_pa_payload.finalize_scalar_pair(source_v, source_mask, GRID)
            native_values = np.frombuffer(source_v.read_bytes()[header_bytes:], dtype="<f8")
            native_mask = np.frombuffer(source_mask.read_bytes()[header_bytes:], dtype="<f8").astype("u1")
            path = root / "scalar_grid.h5"
            identity = self.write(path, voltage=native_values, valid=native_mask)
            observed_v, observed_mask = self.read(path, identity)
            self.assertEqual(observed_v.tobytes(), native_values.tobytes())
            self.assertEqual(observed_mask.tobytes(), native_mask.tobytes())
            self.assertEqual((observed_v[0], observed_v[1], observed_mask[0], observed_mask[1]), (0, 0, 1, 0))
            with h5py.File(path, "r") as data:
                self.assertEqual(data["potential_v"].chunks, (3,))
                self.assertEqual(data["valid"].shape, (GRID["point_count"],))
            self.assertEqual(identity, self.write(root / "other_workpoint.h5", voltage=V * 2))
            self.assertNotEqual(identity, self.write(root / "other_shape.h5", grid=dict(GRID, dimensions=[4, 3, 2])))
            changed = VALID.copy()
            changed[0] = 0
            self.assertNotEqual(identity, self.write(root / "other_mask.h5", valid=changed))
            with self.assertRaises(FileExistsError):
                self.write(path, voltage=V * 2)
            self.assertEqual(self.read(path, identity)[0].tobytes(), V.tobytes())

    def test_bad_values_and_incomplete_stream_are_never_published(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "scalar_grid.h5"
            for values, valid in ((V[:-1], VALID[:-1]), (V.astype(">f8"), VALID),
                                  (V, VALID.astype("<f8")), (V + 1, VALID)):
                with self.subTest(values=values.dtype, size=len(values), valid=valid.dtype):
                    with self.assertRaisesRegex(ValueError, "block|incomplete|zero invalid"):
                        self.write(path, voltage=values, valid=valid)
                    self.assertEqual(list(path.parent.iterdir()), [])
            changed = V.copy()
            changed[2] = np.inf
            with self.assertRaisesRegex(ValueError, "finite voltage"):
                self.write(path, voltage=changed)

    def test_rejects_bad_geometry_role_mask_identity_and_nonlocal_dataset(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "grid.h5"
            identity = self.write(path)
            for args in (dict(grid=dict(GRID, frame_id="other")), dict(role="filled"),
                         dict(grid=dict(GRID, pitch_mm=[0.1, 0.2, 0.31]))):
                with self.assertRaisesRegex(ValueError, "format or geometry differs"):
                    self.read(path, identity, **args)
            with self.assertRaisesRegex(ValueError, "recorded mask identity differs"):
                self.read(path, "0" * 64)
            with h5py.File(path, "r+") as data:
                data["valid"][0] = 0
            with self.assertRaisesRegex(ValueError, "computed mask identity differs"):
                self.read(path, identity)
            external = root / "external.h5"
            self.write(external)
            with h5py.File(path, "r+") as data:
                del data["valid"]
                data["valid"] = h5py.ExternalLink(external.name, "/valid")
            with self.assertRaisesRegex(ValueError, "must be local"):
                self.read(path, identity)

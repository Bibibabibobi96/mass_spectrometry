import copy
from functools import partial
from pathlib import Path
import tempfile
import unittest
from msplatform.io.cartesian_scalar_fill import fill_invalid_scalar_hdf5
from msplatform.assembly.scalar_interiors import InvalidNodeClassifier
from tests.contracts.test_assembly_scalar_fill import fixture

class Hdf5FillTests(unittest.TestCase):
    def setUp(self):
        from msplatform.io.cartesian_scalar_grid import write_cartesian_scalar_grid
        from msplatform.io.manifest_records import file_record
        import numpy as np

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.projection, self.request, self.grid = fixture()
        self.source = self.root / "raw.h5"
        self.target = self.root / "filled.h5"
        self.v = np.zeros(45, dtype="<f8")
        self.v[0] = -0.0
        self.v[4] = -7.5
        self.m = np.zeros(45, dtype="u1")
        self.m[[0, 1, 4]] = 1
        self.mask = write_cartesian_scalar_grid(
            self.source, grid=self.grid, sample_role="raw", blocks=[(self.v, self.m)], block_points=45)
        self.record = file_record(self.source, "required_evidence")

    def fill_grid(self, **kwargs):
        return fill_invalid_scalar_hdf5(
            kwargs.pop("raw", self.record), kwargs.pop("target", self.target),
            grid=kwargs.pop("grid", self.grid), raw_mask_sha256=kwargs.pop("mask", self.mask),
            classifier_factory=partial(InvalidNodeClassifier, self.projection, self.request, self.grid),
            chunk_nodes=7, **kwargs)

    def test_strict_off_on_parity_and_no_duplicate_raw(self):
        from msplatform.io.cartesian_scalar_grid import iter_cartesian_scalar_grid
        import numpy as np

        before = self.source.read_bytes()
        # Independent exact fixture oracle: these one-based nodes are strict
        # conductor interiors. Zero-voltage fills must still set their mask.
        interior = np.array([3, 4, 7, 9, 12, 13, 14, 17, 18, 19, 22, 24, 27, 28, 29,
                             32, 33, 34, 37, 39, 42, 43, 44]) - 1
        for voltage in (-100.0, 0.0):
            with self.subTest(voltage=voltage):
                self.request["group_voltages"][1]["voltage_v"] = voltage
                summary = self.fill_grid()
                self.assertEqual(summary["nodes"], 45)
                self.assertFalse(summary["qualification"])
                self.assertEqual(summary["classifications"], {"interior": 23, "outside": 11, "boundary": 8})
                self.assertEqual(summary["filled_conductor_count"], len(interior))
                self.assertEqual(summary["raw_grid"], self.record)
                self.assertEqual(summary["raw_mask_sha256"], self.mask)
                self.assertNotEqual(summary["mask_sha256"], self.mask)
                arrays = list(iter_cartesian_scalar_grid(self.target, grid=self.grid, sample_role="filled",
                                                         block_points=11, expected_mask_sha256=summary["mask_sha256"]))
                values, valid = (np.concatenate(part) for part in zip(*arrays))
                expected_values, expected_mask = self.v.copy(), self.m.copy()
                expected_values[interior], expected_mask[interior] = voltage, 1
                self.assertEqual(values.tobytes(), expected_values.tobytes())
                np.testing.assert_array_equal(valid, expected_mask)
                self.assertEqual((float(values[0]), bool(np.signbit(values[0])), valid[0]), (-0.0, True, 1))
                self.assertEqual((values[21], valid[21]), (voltage, 1))
                self.assertEqual((values[22], valid[22]), (0.0, 0))  # hole, not a measured zero
                self.assertEqual((values[24], valid[24]), (0.0, 0))  # ideal sheet not filled
                self.assertEqual(self.source.read_bytes(), before)
                self.assertEqual(sorted(self.root.iterdir()), [self.target, self.source])
                self.target.unlink()

    def test_strict_boundary_rotated_and_unsupported_nodes(self):
        import math
        import numpy as np
        from msplatform.io.cartesian_scalar_grid import iter_cartesian_scalar_grid, write_cartesian_scalar_grid
        from msplatform.io.manifest_records import file_record

        for variant in ("rotated", "unsupported", math.nextafter(1.25, -math.inf), 1.25,
                        math.nextafter(1.25, math.inf)):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory(dir=self.root) as temporary:
                grid = copy.deepcopy(self.grid)
                self.projection, self.request, _ = fixture()
                if variant == "rotated":
                    for member in self.projection["members"]:
                        member["transform"]["rotation"] = [[0, -1, 0], [1, 0, 0], [0, 0, 1]]
                    index, expected_valid = 17, 1
                elif variant == "unsupported":
                    self.projection["members"][0]["shape"] = {"kind": "unsupported_cone"}
                    index, expected_valid = 21, 0
                else:
                    grid.update(origin_mm=[variant, 0, 0], dimensions=[2, 2, 2], point_count=8)
                    index, expected_valid = 0, 0
                source, target = (Path(temporary).resolve() / name for name in ("raw.h5", "filled.h5"))
                nodes = grid["point_count"]
                mask = write_cartesian_scalar_grid(source, grid=grid, sample_role="raw",
                    blocks=[(np.zeros(nodes), np.zeros(nodes, dtype="u1"))], block_points=nodes)
                result = fill_invalid_scalar_hdf5(file_record(source), target, grid=grid, raw_mask_sha256=mask,
                    classifier_factory=partial(InvalidNodeClassifier, self.projection, self.request, grid),
                    chunk_nodes=7)
                (_, valid), = iter_cartesian_scalar_grid(target, grid=grid, sample_role="filled",
                    expected_mask_sha256=result["mask_sha256"], block_points=nodes)
                self.assertEqual(valid[index], expected_valid)

    def test_sparse_labels_reuse_revalidates_current_voltage_and_geometry(self):
        from msplatform.io.cartesian_scalar_fill import _prepared_label_schema
        from msplatform.io.cartesian_scalar_grid import iter_cartesian_scalar_grid
        from msplatform.io.manifest_records import file_record
        from msplatform.io.scientific_parquet import iter_rows, publish_rows
        import numpy as np

        other = copy.deepcopy(self.projection['members'][0])
        other.update(member_id='second', electrode_group_id='other')
        self.projection['members'].append(other)
        self.projection['electrode_groups'].append(dict(instance_id='oa', electrode_group_id='other', member_ids=['second']))
        self.request['group_voltages'].append(dict(instance_id='oa', electrode_group_id='other', voltage_v=-100.))
        labels = self.root / 'labels.parquet'
        first = self.fill_grid(write_labels_path=labels)
        rows = list(iter_rows(labels, _prepared_label_schema()))
        self.assertEqual(len(rows), first['filled_conductor_count'])
        self.assertTrue(any(len(row['group_ordinals']) == 2 for row in rows))
        self.target.unlink()
        self.request['group_voltages'][1]['voltage_v'] = -200.
        self.request['group_voltages'][-1]['voltage_v'] = -200.
        options = dict(read_labels_record=file_record(labels, 'required_evidence'),
                       prior_classifications=first['classifications'])
        reused = self.fill_grid(**options)
        self.assertEqual(first['classifications'], reused['classifications'])
        self.assertEqual(first['mask_sha256'], reused['mask_sha256'])
        full = list(iter_cartesian_scalar_grid(self.target, grid=self.grid, sample_role='filled', block_points=45, expected_mask_sha256=reused['mask_sha256']))
        values = np.concatenate([v for v, _ in full])
        self.assertEqual(values[21], -200.)
        self.target.unlink()

        changed = self.root / 'changed.parquet'
        corrupt = [dict(rows[0], group_ordinals=rows[0]['group_ordinals'][:1]), *rows[1:]]
        self.assertNotEqual(corrupt[0], rows[0])
        publish_rows(changed, _prepared_label_schema(), corrupt)
        with self.assertRaisesRegex(ValueError, 'group set differs'):
            self.fill_grid(**dict(options, read_labels_record=file_record(changed, 'required_evidence')))
        self.assertFalse(self.target.exists())

        for name, malformed, reason in (
                ('earlier', [*rows, rows[0]], 'ordered and in range'),
                ('duplicate', [rows[0], *rows], 'ordered and in range'),
                ('out-of-range', [dict(rows[0], index=46)], 'ordered and in range'),
                ('invalid-ordinal', [dict(rows[0], group_ordinals=[77])], 'ordered and in range'),
                ('valid-node', [dict(rows[0], index=1), *rows], 'valid or earlier'),
                ('missing', rows[1:], 'raw mask accounting differs')):
            with self.subTest(name=name):
                tampered = self.root / (name + '.parquet')
                publish_rows(tampered, _prepared_label_schema(), malformed)
                with self.assertRaisesRegex(ValueError, reason):
                    self.fill_grid(**dict(options, read_labels_record=file_record(tampered, 'required_evidence')))
                self.assertFalse(self.target.exists())

        self.request['group_voltages'][-1]['voltage_v'] += 1.
        with self.assertRaisesRegex(ValueError, 'overlapping electrode groups have different voltages'):
            self.fill_grid(**options)
        self.assertFalse(self.target.exists())

    def test_late_mask_refusal_publishes_neither_typed_file(self):
        labels = self.root / 'labels.parquet'
        with self.assertRaisesRegex(ValueError, 'recorded mask identity differs'):
            self.fill_grid(mask='0'*64, write_labels_path=labels)
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_stale_geometry_identity_wrong_role_and_late_mask_refused(self):
        from msplatform.io.manifest_records import file_record
        import h5py

        good = self.source.read_bytes()
        with self.assertRaisesRegex((AssertionError, ValueError), "SHA-256|hash differs"):
            self.fill_grid(raw={**self.record, "sha256": "0"*64})
        with self.assertRaisesRegex(ValueError, "format or geometry differs"):
            self.fill_grid(grid={**self.grid, "frame_id": "foreign"})
        with self.assertRaisesRegex(ValueError, "recorded mask identity differs"):
            self.fill_grid(mask="0"*64)
        with h5py.File(self.source, "r+") as data:
            data["valid"][-1] = 1
        with self.assertRaisesRegex(ValueError, "computed mask identity differs"):
            self.fill_grid(raw=file_record(self.source, "required_evidence"))
        self.assertFalse(self.target.exists())
        self.source.write_bytes(good)
        summary = self.fill_grid()
        tampered_role = file_record(self.target, "required_evidence")
        with self.assertRaisesRegex(ValueError, "format or geometry differs"):
            self.fill_grid(raw=tampered_role, target=self.root / "not-produced.h5", mask=summary["mask_sha256"])
        with self.assertRaisesRegex(ValueError, "canonical HDF5"):
            fake = self.root / "old.pa"
            fake.write_bytes(good)
            self.fill_grid(raw=file_record(fake), target=self.root / "not-produced.h5")
        before = self.target.read_bytes()
        with self.assertRaisesRegex(ValueError, "output must be new and distinct"):
            self.fill_grid()
        self.assertEqual(self.target.read_bytes(), before)
        self.assertFalse((self.root / "not-produced.h5").exists())

    def test_group_voltage_conflict_does_not_publish_partial_hdf5(self):
        original = self.source.read_bytes()
        other = copy.deepcopy(self.projection["members"][0])
        other.update(member_id="second", electrode_group_id="other")
        self.projection["members"].append(other)
        self.projection["electrode_groups"].append(
            {"instance_id": "oa", "electrode_group_id": "other", "member_ids": ["second"]})
        self.request["group_voltages"].append({"instance_id": "oa", "electrode_group_id": "other", "voltage_v": 1.0})
        with self.assertRaisesRegex(ValueError, "overlapping electrode groups have different voltages"):
            self.fill_grid()
        self.assertEqual(list(self.root.iterdir()), [self.source])
        self.assertEqual(self.source.read_bytes(), original)

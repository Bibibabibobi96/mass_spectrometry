import copy
from functools import partial
from pathlib import Path
import struct
import tempfile
import unittest
from msplatform.adapters.simion.standalone_pa_composition import PaHeader
from msplatform.adapters.simion.scalar_fill import fill_invalid_scalar_hdf5, fill_invalid_scalar_pa
from msplatform.assembly.scalar_interiors import InvalidNodeClassifier
from tests.contracts.test_assembly_scalar_fill import fixture

class PaFillTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.projection,self.request,self.grid=fixture()
        self.header=PaHeader(-2,1,200.,5,3,3,1<<28,1.,1.,1.)
        self.mask_header=PaHeader(-2,1,1.,5,3,3,1<<28,1.,1.,1.)
        self.p=self.root/'in.pa';self.m=self.root/'mask.pa';self.o=self.root/'out.pa';self.om=self.root/'outmask.pa'
        v=[0.]*45;v[0]=-0.;v[1]=0.;mask=[0.]*45;mask[0:2]=[1.,1.]
        self.write(self.p,self.header,v);self.write(self.m,self.mask_header,mask)
    def write(self,path,header,values):
        path.write_bytes(header.pack()+b''.join(struct.pack('<d',v) for v in values))
    def run_fill(self):
        return fill_invalid_scalar_pa(self.p,self.m,self.o,self.om,grid=self.grid, classifier_factory=partial(InvalidNodeClassifier, self.projection, self.request, self.grid),chunk_nodes=7)
    def test_interior_vacuum_and_valid_bit_preservation(self):
        before=self.p.read_bytes();r=self.run_fill();out=self.o.read_bytes();mask=self.om.read_bytes()
        self.assertEqual(out[:56],before[:56]);self.assertEqual(out[56:72],before[56:72])
        self.assertEqual(out[56:64],struct.pack('<d',-0.));self.assertEqual(out[64:72],struct.pack('<d',0.))
        def node(raw,i):return struct.unpack_from('<d',raw,56+8*(i-1))[0]
        self.assertEqual(node(out,22),-100.);self.assertEqual(node(mask,22),1.)
        self.assertEqual(node(mask,23),0.);self.assertEqual(r['status'],'success');self.assertGreater(r['filled_conductor_count'],0)
    def test_late_bad_mask_preserves_private_staging(self):
        raw=bytearray(self.m.read_bytes());struct.pack_into('<d',raw,56+8*44,.5);self.m.write_bytes(raw)
        inputs=(self.p.read_bytes(),self.m.read_bytes())
        with self.assertRaisesRegex(ValueError,'binary'):self.run_fill()
        self.assertTrue(self.o.exists());self.assertTrue(self.om.exists())
        self.assertEqual((self.p.read_bytes(),self.m.read_bytes()),inputs)
    def test_conflict_never_publishes(self):
        other=copy.deepcopy(self.projection['members'][0]);other.update(member_id='second',electrode_group_id='other')
        self.projection['members'].append(other);self.projection['electrode_groups'].append({'instance_id':'oa','electrode_group_id':'other','member_ids':['second']})
        self.request['group_voltages'].append({'instance_id':'oa','electrode_group_id':'other','voltage_v':1.})
        inputs=(self.p.read_bytes(),self.m.read_bytes())
        with self.assertRaisesRegex(ValueError,'overlapping electrode groups have different voltages'):self.run_fill()
        self.assertTrue(self.o.exists());self.assertTrue(self.om.exists())
        self.assertEqual((self.p.read_bytes(),self.m.read_bytes()),inputs)
    def test_bad_header_nonfinite_flags_and_existing_destination(self):
        for mode in ('grid','nonfinite','electrode','exists'):
            with self.subTest(mode=mode):
                self.setUp()
                if mode=='grid':self.grid['pitch_mm'][0]=2
                elif mode=='nonfinite':
                    raw=bytearray(self.p.read_bytes());struct.pack_into('<d',raw,56+8*44,float('nan'));self.p.write_bytes(raw)
                elif mode=='electrode':
                    raw=bytearray(self.p.read_bytes());struct.pack_into('<d',raw,56+8*44,201.);self.p.write_bytes(raw)
                else:self.o.write_bytes(b'preserve')
                with self.assertRaises(ValueError):self.run_fill()
                if mode=='exists':self.assertEqual(self.o.read_bytes(),b'preserve')
                elif mode in ('nonfinite','electrode'):
                    self.assertTrue(self.o.exists());self.assertTrue(self.om.exists())
                else:self.assertFalse(self.o.exists())
                if mode not in ('nonfinite','electrode'):self.assertFalse(self.om.exists())
    def test_ulp_boundaries_remain_invalid(self):
        import math
        for x in (math.nextafter(1.25,-math.inf),1.25,math.nextafter(1.25,math.inf)):
            with self.subTest(x=x):
                self.setUp();self.grid.update(origin_mm=[x,0,0],dimensions=[2,2,2],point_count=8)
                h=PaHeader(-2,1,200.,2,2,2,1<<28,1.,1.,1.);m=PaHeader(-2,1,1.,2,2,2,1<<28,1.,1.,1.)
                self.write(self.p,h,[0.]*8);self.write(self.m,m,[0.]*8);self.run_fill()
                self.assertEqual(struct.unpack_from('<d',self.om.read_bytes(),56)[0],0.)
    def test_rotated_boolean_and_unsupported(self):
        rotation=[[0,-1,0],[1,0,0],[0,0,1]]
        for member in self.projection['members']:member['transform']['rotation']=rotation
        self.run_fill();mask=self.om.read_bytes()
        self.assertEqual(struct.unpack_from('<d',mask,56+8*(18-1))[0],1.)
        self.setUp();self.projection['members'][0]['shape']={'kind':'unsupported_cone'}
        self.run_fill();mask=self.om.read_bytes()
        self.assertEqual(struct.unpack_from('<d',mask,56+8*(22-1))[0],0.)
    def test_second_existing_destination_and_input_read_failure(self):
        from unittest.mock import patch
        inputs=(self.p.read_bytes(),self.m.read_bytes());self.om.write_bytes(b'foreign')
        with self.assertRaisesRegex(ValueError,'output exists'):self.run_fill()
        self.assertFalse(self.o.exists());self.assertEqual(self.om.read_bytes(),b'foreign')
        self.assertEqual((self.p.read_bytes(),self.m.read_bytes()),inputs)
        self.om.unlink()
        with patch('msplatform.adapters.simion.standalone_pa_composition._read_block',side_effect=OSError('input read failure')):
            with self.assertRaisesRegex(OSError,'input read failure'):self.run_fill()
        self.assertTrue(self.o.exists());self.assertTrue(self.om.exists())
        self.assertEqual((self.p.read_bytes(),self.m.read_bytes()),inputs)
    def test_write_failure_preserves_originals_and_private_staging(self):
        from unittest.mock import patch
        inputs=(self.p.read_bytes(),self.m.read_bytes())
        with patch('os.fsync',side_effect=OSError('staging sync failure')):
            with self.assertRaisesRegex(OSError,'staging sync failure'):self.run_fill()
        self.assertTrue(self.o.exists());self.assertTrue(self.om.exists())
        self.assertEqual((self.p.read_bytes(),self.m.read_bytes()),inputs)
    def test_unused_high_voltage_leaves_header_and_payload_unchanged(self):
        self.request['group_voltages'][1]['voltage_v']=500.
        for vacuum_hole in (False,True):
            with self.subTest(vacuum_hole=vacuum_hole):
                self.setUp();self.request['group_voltages'][1]['voltage_v']=500.
                mask=[1.]*45
                if vacuum_hole:mask[22]=0.
                self.write(self.m,self.mask_header,mask)
                before=self.p.read_bytes();before_mask=self.m.read_bytes();result=self.run_fill()
                self.assertEqual(self.o.read_bytes(),before);self.assertEqual(self.om.read_bytes(),before_mask)
                self.assertEqual(result['filled_conductor_count'],0)
    def test_actual_high_voltage_expands_only_range_and_preserves_valid_bits(self):
        self.request['group_voltages'][1]['voltage_v']=-500.
        mask=[1.]*45;mask[21]=0.;self.write(self.m,self.mask_header,mask)
        before=self.p.read_bytes();result=self.run_fill();out=self.o.read_bytes()
        self.assertEqual(out[:8],before[:8]);self.assertEqual(out[16:56],before[16:56])
        self.assertEqual(struct.unpack_from('<d',out,8)[0],500.)
        self.assertEqual(out[56:72],before[56:72])
        self.assertEqual(struct.unpack_from('<d',out,56+8*21)[0],-500.)
        self.assertEqual(result['filled_conductor_count'],1)
    def test_duplicate_outputs_and_filled_voltage_overflow(self):
        def unexpected_classifier():
            self.fail('path admission must precede scientific classifier creation')
        with self.assertRaisesRegex(ValueError,'distinct'):
            fill_invalid_scalar_pa(self.p, self.m, self.o, self.o, grid=self.grid,
                                   classifier_factory=unexpected_classifier)
        self.assertFalse(self.o.exists())
        self.request['group_voltages'][1]['voltage_v']=1e308
        before=(self.p.read_bytes(),self.m.read_bytes())
        with self.assertRaisesRegex(ValueError,'overflows'):self.run_fill()
        self.assertEqual((self.p.read_bytes(),self.m.read_bytes()),before)
        self.assertTrue(self.o.exists());self.assertTrue(self.om.exists())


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
        comparison = PaFillTests()
        comparison.setUp()
        self.addCleanup(comparison.tmp.cleanup)
        comparison.write(comparison.m, comparison.mask_header, self.m)
        comparison.write(comparison.p, comparison.header, self.v)
        for voltage in (-100.0, 0.0):
            with self.subTest(voltage=voltage):
                self.request["group_voltages"][1]["voltage_v"] = voltage
                comparison.request = self.request
                summary = self.fill_grid()
                legacy = comparison.run_fill()
                for key in ("nodes", "classifications", "filled_conductor_count", "qualification"):
                    self.assertEqual(summary[key], legacy[key])
                self.assertEqual(summary["raw_grid"], self.record)
                self.assertEqual(summary["raw_mask_sha256"], self.mask)
                self.assertNotEqual(summary["mask_sha256"], self.mask)
                arrays = list(iter_cartesian_scalar_grid(self.target, grid=self.grid, sample_role="filled",
                                                         block_points=11, expected_mask_sha256=summary["mask_sha256"]))
                values, valid = (np.concatenate(part) for part in zip(*arrays))
                self.assertEqual(values.tobytes(), comparison.o.read_bytes()[56:])
                legacy_mask = np.frombuffer(comparison.om.read_bytes()[56:], dtype="<f8")
                np.testing.assert_array_equal(valid, legacy_mask)
                self.assertEqual((float(values[0]), bool(np.signbit(values[0])), valid[0]), (-0.0, True, 1))
                self.assertEqual((values[21], valid[21]), (voltage, 1))
                self.assertEqual((values[22], valid[22]), (0.0, 0))  # hole, not a measured zero
                self.assertEqual((values[24], valid[24]), (0.0, 0))  # ideal sheet not filled
                self.assertEqual(self.source.read_bytes(), before)
                self.assertEqual(sorted(self.root.iterdir()), [self.target, self.source])
                self.target.unlink()
                comparison.o.unlink()
                comparison.om.unlink()

    def test_sparse_labels_reuse_revalidates_current_voltage_and_geometry(self):
        from msplatform.adapters.simion.scalar_fill import _prepared_label_schema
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

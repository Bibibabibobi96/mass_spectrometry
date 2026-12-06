"""Pure carrier export plans; inert bytes never qualify native PA behavior."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from msplatform.adapters.simion.tracing_workbench import plan_assembly_pulse_collision_carriers
from msplatform.io.manifest_records import file_record
from msplatform.io.scientific_parquet import publish_rows
from msplatform.io.simion_projected_nodes import COLUMNS, SCHEMA


class CarrierPlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sources = {}
        self.reports = {}
        for role in ('background','oa','tof'):
            path = self.root/(role+'.pa0'); path.write_bytes(b'INERT_NOT_PA')
            self.sources[role] = file_record(path,'solver_native_binary')
            report = self.root/(role+'.json'); report.write_text('{}')
            self.reports[role] = file_record(report,'required_evidence')
        self.mask = self.root/'mask.parquet'
        self.mask_rows = ((1, 0, 0, 2, 2, True), (1, 1, 0, 2, 1, False))
        self.write_mask(self.mask_rows)
        self.geometry = {'rendered':dict(electrode_mapping=[dict(native_id=1),dict(native_id=2)],
            dimensions=[3,3,3],pitch_mm=1,domain=dict(minimum_mm=[0,0,0]),
            ideal_surface_projection=[dict(native_id=2,node_count=2,gu_start=[1,0,0],
                gu_end=[1,1,0],axis=0,inclusion=dict(kind='rectangle'))])}

    def write_mask(self, rows):
        self.mask.unlink(missing_ok=True)
        publish_rows(self.mask, SCHEMA, [dict(zip(COLUMNS, row, strict=True)) for row in rows])

    def plan(self, **changes):
        args = dict(background_geometry=self.geometry,source_records=self.sources,
            source_report_records=self.reports,source_report_binding=self.sources,
            projection_mask_record=file_record(self.mask,'required_evidence'),run_directory=self.root/'run')
        with patch('msplatform.adapters.simion.generic_geometry.validate_assembly_background_geometry'):
            return plan_assembly_pulse_collision_carriers(**(args|changes))

    def test_exact_three_operations_metadata_and_no_writes(self):
        plan = self.plan()
        self.assertFalse((self.root/'run').exists())
        self.assertEqual(len(plan.operations),3)
        self.assertFalse(plan.input_copies)
        self.assertEqual([len(row['immutable_input_records']) for row in plan.operations], [3, 2, 2])
        self.assertIn('--collision-carrier',plan.operations[0]['arguments'])
        self.assertNotIn('--collision-carrier',plan.operations[1]['arguments'])
        self.assertEqual(len(plan.operations[1]['arguments']),6)
        metadata = next(iter(plan.materializations.values()))
        self.assertIn('expected_rows',metadata)
        self.assertIn(self.sources['background']['sha256'],metadata)
        self.assertIn(file_record(self.mask)['sha256'], metadata)
        self.assertEqual(len(plan.declared_outputs),3)

    def test_bad_mask_counts_ids_duplicates_and_hash_fail(self):
        extra, covered = self.mask_rows
        for rows, reason in (
            (((1, 0, 0, 99, 99, True), covered), 'unknown or out-of-domain nodes'),
            ((extra, extra), 'duplicate projected-node coordinate'),
            ((extra,), 'counts differ from compiled sheets'),
            (((1, 0, 0, 2, 1, True), covered), 'extra projection native IDs differ'),
        ):
            with self.subTest(reason=reason):
                self.write_mask(rows)
                with self.assertRaisesRegex(ValueError, reason):
                    self.plan()
        self.write_mask(self.mask_rows)
        record = file_record(self.mask,'required_evidence')
        self.mask.write_text('tampered')
        with self.assertRaises(AssertionError): self.plan(projection_mask_record=record)

    def test_source_report_binding_and_family_refused(self):
        binding = dict(self.sources);binding['oa']=self.sources['tof']
        with self.assertRaises(ValueError): self.plan(source_report_binding=binding)
        sources = dict(self.sources);sources['oa']=dict(sources['oa'],path=str(self.root/'oa.pa1'))
        with self.assertRaises(ValueError): self.plan(source_records=sources,source_report_binding=sources)
        self.assertFalse((self.root/'run').exists())

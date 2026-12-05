"""Canonical birth authoring preserves the real sampler and released cohort."""
import copy
import math
import unittest
from unittest.mock import patch

from msplatform.contracts.clock import ClockIdentity
from msplatform.contracts.particle_state import validate_component_particle_state_rows
from msplatform.particle_release.authoring import author_release
from msplatform.particle_release.release import generate_release_states
from tests.particle_release.test_mt19937_disk_cone_rf_phase import _spec
from tests.particle_release.test_cylinder import halton_spec


class ReleaseAuthoringTests(unittest.TestCase):
    def test_recorded_birth_sparse_weights_clock_and_rejections(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from pathlib import Path
        import tempfile
        from msplatform.io.manifest_records import file_record
        from msplatform.particle_release.authoring import load_recorded_release
        from msplatform.particle_release.state_table import write_release_state_table

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'birth.parquet'
            raw = generate_release_states(_spec(3))
            ids = [11, 1009, 2**60 + 1]
            for row, pid in zip(raw, ids, strict=True):
                row['particle_id'] = pid
            write_release_state_table(source, raw)
            clock = ClockIdentity('explicit-clock', 'a' * 64)
            args = dict(clock=clock, frame_id=_spec(3)['frame_id'], source_component_id='rf',
                        species_id='declared', species_kind='ion', relative_weights={11: .5, 1009: 2., ids[2]: 3.},
                        instrument_origin_us=12.5, expected_particle_ids=ids)
            with patch('msplatform.particle_release.authoring.generate_release_states', side_effect=AssertionError('resampled')):
                packet = load_recorded_release(file_record(source), **args)
            self.assertEqual(packet['role'], 'canonical_recorded_birth_realization')
            self.assertEqual(packet['clock'], {'clock_epoch_id': clock.clock_epoch_id, 'authority_sha256': clock.authority_sha256})
            self.assertEqual(list(packet['mother']['records']), ids)
            for row, before in zip(packet['rows'], raw, strict=True):
                self.assertEqual(row['particle_birth_time_us'], 12.5 + before['birth_time_s'] * 1e6)
                self.assertEqual(row['particle_weight'], args['relative_weights'][row['particle_id']])
            table = pq.ParquetFile(source).read()
            self.assertEqual(table.column('particle_id').to_pylist(), ids)
            with self.assertRaisesRegex(ValueError, 'ordered mother IDs'):
                load_recorded_release(file_record(source), **{**args, 'expected_particle_ids': ids[::-1]})

            duplicate = copy.deepcopy(raw)
            duplicate[1]['particle_id'] = duplicate[0]['particle_id']
            pq.write_table(pa.Table.from_pylist(duplicate, schema=table.schema), source)
            with self.assertRaisesRegex(ValueError, 'invalid particle identity'):
                load_recorded_release(file_record(source), **args)

            pq.write_table(table.drop(['charge_state']), source)
            with self.assertRaisesRegex(ValueError, 'canonical schema'):
                load_recorded_release(file_record(source), **args)

            invalid = copy.deepcopy(raw)
            invalid[0]['birth_time_s'] = float('nan')
            pq.write_table(pa.Table.from_pylist(invalid, schema=table.schema), source)
            with self.assertRaisesRegex(ValueError, 'numeric types'):
                load_recorded_release(file_record(source), **args)

            csv_source = source.with_suffix('.csv')
            csv_source.write_text('particle_id,birth_time_s,x_mm,y_mm,z_mm,vx_m_s,vy_m_s,vz_m_s,mass_amu,charge_state\n'
                                  '11,0,0,0,0,0,0,1000,100,1\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, r'require a \.parquet file'):
                load_recorded_release(file_record(csv_source), **args)
            missing = file_record(source)
            source.unlink()
            with self.assertRaises(AssertionError):
                load_recorded_release(missing, **args)

    def author(self, spec, **changes):
        args = dict(clock=ClockIdentity("instrument", "a"*64), instrument_origin_us=12.5,
                    species_id="test_ion", source_component_id="rf", relative_weights=None)
        args.update(changes)
        return author_release(spec, **args)

    def test_sparse_births_preserve_actual_rows_weights_clock_and_full_real_mother(self):
        spec = _spec(3)
        before = copy.deepcopy(spec)
        raw = generate_release_states(spec)
        ids = [11, 1009, 2**60+1]
        weights = {11:.5, 1009:2., 2**60+1:3.}
        with patch("msplatform.particle_release.authoring.generate_release_states", wraps=generate_release_states) as sample:
            result = self.author(spec, particle_ids=ids, relative_weights=weights)
        sample.assert_called_once()
        self.assertEqual(spec, before)
        self.assertEqual(result["realization"]["generator_rows"], raw)
        self.assertEqual(result["realization"]["spec"], before)
        self.assertEqual(list(result["mother"]["records"]), ids)
        self.assertEqual(len(result["mother"]["fates"]), 3)
        self.assertEqual(spec["mother_particle_count"], 5000)
        for ordinal, (row, original) in enumerate(zip(result["rows"], raw, strict=True), 1):
            birth = 12.5 + original["birth_time_s"]*1e6
            self.assertEqual(row["instrument_time_us"], birth)
            self.assertEqual(row["particle_birth_time_us"], birth)
            self.assertEqual(row["lineage_birth_time_us"], birth)
            self.assertEqual((row["particle_age_us"],row["lineage_age_us"],row["last_component_elapsed_time_us"]),(0.,0.,0.))
            self.assertEqual(row["particle_weight"], weights[row["particle_id"]])
            self.assertIsNone(row["phase_rad"])
            self.assertIsNone(row["phase_reference_id"])
            self.assertEqual(result["realization"]["source_id_map"][ordinal-1],dict(ordinal=ordinal,generator_particle_id=original["particle_id"],particle_id=ids[ordinal-1]))
            for axis in "xyz":
                self.assertEqual(row[f"position_{axis}_mm"],original[f"{axis}_mm"])
                self.assertEqual(row[f"velocity_{axis}_m_s"],original[f"v{axis}_m_s"])
            energy=.5*original["mass_amu"]*1.66053906660e-27*sum(original[f"v{axis}_m_s"]**2 for axis in "xyz")/1.602176634e-19
            self.assertTrue(math.isclose(row["kinetic_energy_eV"],energy,rel_tol=2e-15))
        self.assertEqual(len({r["particle_birth_time_us"] for r in result["rows"]}),3)
        validate_component_particle_state_rows(result["rows"])
        result["rows"][0]["particle_weight"]=99
        self.assertEqual(result["mother"]["records"][11]["particle_weight"],.5)
        spec["sampling"]["seed"]=0
        self.assertEqual(result["realization"]["spec"],before)

    def test_default_ids_and_existing_family_prefix_remain_exact(self):
        for make in (_spec, halton_spec):
            small, large = make(3), make(5)
            a,b=self.author(small),self.author(large)
            self.assertEqual(a["rows"],b["rows"][:3])
            self.assertEqual([r["particle_id"] for r in a["rows"]],[1,2,3])
            self.assertEqual(a["realization"]["generator_rows"],generate_release_states(small))
            self.assertEqual(len(a["mother"]["records"]),3)
            self.assertTrue(all(r["particle_weight"]==1 for r in a["rows"]))

    def test_invalid_author_identity_weights_clock_and_schema_fail(self):
        for ids in ([],[1,1,3],[True,2,3],[1.,2,3],[0,2,3],[1,2]):
            with self.subTest(ids=ids),self.assertRaises(ValueError): self.author(_spec(3),particle_ids=ids)
        for weights in ({},{1:1,2:1},{1:1,2:1,3:0},{1:1,2:1,3:float("nan")},{1:True,2:1,3:1},{True:1,2:1,3:1}):
            with self.subTest(weights=weights),self.assertRaises(ValueError): self.author(_spec(3),relative_weights=weights)
        for changes in (dict(clock=None),dict(instrument_origin_us=float("inf")),dict(instrument_origin_us=True),dict(species_id=""),dict(source_component_id="bad space")):
            with self.subTest(changes=changes),self.assertRaises(ValueError): self.author(_spec(3),**changes)
        for changes in (dict(particle_count=0),dict(schema_version=99),dict(role="existing_handoff")):
            spec=_spec(3);spec.update(changes)
            with self.subTest(changes=changes),self.assertRaises(ValueError): self.author(spec)
        with patch("msplatform.particle_release.authoring.generate_release_states",return_value=[]),self.assertRaises(ValueError): self.author(_spec(3))

    def test_snapshot_is_not_silently_reclassified_as_birth(self):
        with patch("msplatform.particle_release.authoring.generate_release_states") as sample:
            with self.assertRaisesRegex(ValueError,"snapshot"):
                self.author(dict(role="continuous_axial_volume_particle_beam_source"))
        sample.assert_not_called()


if __name__ == "__main__":
    unittest.main()

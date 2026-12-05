"""Canonical finite-pulse export fixtures; no native solver qualification."""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.analysis.paired_accelerator_pulse import (
    COMSOL_COLUMNS, FIELDS, compare_pulse_rows,
)
from msplatform.applications.paired_accelerator_pulse import compare_paired_accelerator_pulse
from msplatform.io.paired_pulse_observation_table import COLUMNS

SIMION_COLUMNS = COLUMNS


class PairedPulseComparisonTests(unittest.TestCase):
    def write_csv(self, path: Path, columns: tuple[str, ...], rows: list[dict]) -> None:
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)

    def fixture(self, root: Path) -> tuple[Path, dict, list[dict], list[dict]]:
        source = []
        comsol = []
        simion = []
        for native, pid in enumerate((9, 2), 1):
            state = dict(zip(FIELDS, (pid, 1, 2, 3, 4, 5)))
            source.append(dict(particle_id=pid, mass_amu=100, charge_state=1, **state, kinetic_energy_eV=1))
            for time in (50, 51, 52, 53):
                row = dict(particle_id=pid, native_particle_index=native, instrument_time_us=time,
                           **state, state_present=1, solver_raw_status=0)
                comsol.append(dict(**row, solver_stop_time_us="NaN"))
                simion.append(dict(**row, event="observation", requested_time_us=time,
                                   original_birth_time_us=pid / 100, terminal_reason=""))
            simion.append(dict(simion[-4], event="source_state"))
            simion.append(dict(simion[-2], event="terminal", requested_time_us="", terminal_reason="observation_window_complete"))
        plan = dict(schema_version=3, role="paired_accelerator_pulse_plan",
                    selected_particle_ids=[9, 2], particle_count=2, mass_amu=100, charge_state=1,
                    source_time_us=50, observation_times_us=[50, 51, 52, 53],
                    clock_epoch_id="original_unique_clock", instrument_epoch_us=0, frame_id="oatof_global",
                    original_mother_particle_ids=[2, 9, 22], original_birth_times_us={"2": .02, "9": .09, "22": .22},
                    uncontinued_mother_particle_ids=[22])
        from msplatform.io.paired_pulse_source_table import write_source_table
        plan["source_table"] = write_source_table(root/"source.parquet", source, frame_id=plan["frame_id"], clock_epoch_id=plan["clock_epoch_id"], source_time_us=plan["source_time_us"])
        path = root / "plan.json"
        path.write_text(json.dumps(plan), encoding="utf-8")
        return path, plan, comsol, simion

    def compare(self, root: Path, plan: Path, comsol: list[dict], simion: list[dict]) -> dict:
        from msplatform.io.paired_pulse_observation_table import write_observations
        self.write_csv(root / "comsol.csv", COMSOL_COLUMNS, comsol)
        samples = write_observations(root / "simion.parquet", [{key: str(row[key]) for key in SIMION_COLUMNS} for row in simion])
        receipt = root / "baseline.json"
        receipt.write_text(json.dumps(dict(schema_version=2, role="paired_accelerator_pulse_simion_collection", phase="baseline", native_complete=True, samples=samples)))
        return compare_paired_accelerator_pulse(plan, root / "comsol.csv", receipt, root / "out", historical_csv=True)

    def test_typed_comsol_rows_preserve_initial_and_native_absence(self):
        from msplatform.io.paired_pulse_comsol_table import (
            FILENAME, comparison_rows, read_observations, write_from_wire)
        from msplatform.io.paired_pulse_observation_table import write_observations

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan_path, plan, comsol, simion = self.fixture(root)
            comsol[1].update(state_present=0, x_mm='NaN', native_particle_index='NaN', solver_raw_status='NaN')
            wire = root / 'wire.csv'
            self.write_csv(wire, COMSOL_COLUMNS, comsol)
            target = root / FILENAME
            write_from_wire(wire, target, plan, base_dir=root)
            decoded = read_observations(target, plan, base_dir=root)
            self.assertEqual([row['particle_id'] for row in decoded], [9]*4 + [2]*4)
            self.assertFalse(decoded[1]['state_present'])
            for key in ('x_mm', 'native_particle_index', 'solver_raw_status', 'solver_stop_time_us'):
                self.assertTrue(math.isnan(decoded[1][key]))
            self.assertEqual([row['state_present'] for row in comparison_rows(target, plan, base_dir=root)][:2], ['1', '0'])
            samples = write_observations(root/'simion.parquet',
                [{key: str(row[key]) for key in SIMION_COLUMNS} for row in simion])
            receipt = root/'baseline.json'
            receipt.write_text(json.dumps(dict(schema_version=2,role='paired_accelerator_pulse_simion_collection',
                phase='baseline',native_complete=True,samples=samples)),encoding='utf-8')
            legacy = compare_paired_accelerator_pulse(plan_path,wire,receipt,root/'legacy', historical_csv=True)
            current = compare_paired_accelerator_pulse(plan_path,target,receipt,root/'current')
            self.assertEqual({k:v for k,v in legacy.items() if k!='differences_table'},
                             {k:v for k,v in current.items() if k!='differences_table'})
            self.assertEqual((root/'legacy/paired_pulse_differences.parquet').read_bytes(),
                             (root/'current/paired_pulse_differences.parquet').read_bytes())
            initial = root/'historical_initial.csv'
            self.write_csv(initial, COMSOL_COLUMNS, [comsol[0], comsol[4]])
            write_from_wire(wire, root/'migrated.parquet', plan, base_dir=root, historical_initial=initial)
            self.assertEqual(target.read_bytes(), (root/'migrated.parquet').read_bytes())
            self.write_csv(initial, COMSOL_COLUMNS, [{**comsol[0], 'x_mm': 20}, comsol[4]])
            with self.assertRaisesRegex(ValueError, 'initial table differs'):
                write_from_wire(wire, root/'bad.parquet', plan, base_dir=root, historical_initial=initial)
            self.assertFalse((root/'bad.parquet').exists())
            with self.assertRaisesRegex(ValueError, 'schema/frame differs'):
                read_observations(target, {**plan, 'frame_id':'alien'}, base_dir=root)

    def test_diagnostics_do_not_open_or_publish_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, plan, comsol, simion = self.fixture(root)
            from msplatform.io.paired_pulse_source_table import read_source_table
            source = read_source_table(plan['source_table'],frame_id=plan['frame_id'],clock_epoch_id=plan['clock_epoch_id'],source_time_us=plan['source_time_us'],expected_particle_ids=plan['selected_particle_ids'])
            rows = lambda entries: ({key: str(value) for key, value in row.items()} for row in entries)
            with patch.object(Path, 'open', side_effect=AssertionError('analysis cannot open a file')):
                report, differences = compare_pulse_rows(plan, iter(source), rows(comsol), rows(simion))
            self.assertEqual(report['expected_observation_pairs'], 8)
            self.assertEqual(len(differences), 48)
            self.assertNotIn('differences_table', report)
            self.assertEqual(report['fields']['x_mm']['rms'], 0.)

    def test_file_boundary_rejects_invalid_plan_before_receipt_or_csv(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan = root/'wrong-plan.json'
            plan.write_text(json.dumps({'schema_version': 1}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'paired pulse plan identity differs'):
                compare_paired_accelerator_pulse(plan, root/'missing-comsol.csv', root/'missing-simion.json', root/'out')
            self.assertFalse((root/'out').exists())

    def test_public_csv_export_reads_the_only_scientific_table_and_does_not_replace_files(self):
        import pyarrow.parquet as pq
        from msplatform.applications.results_export import export_csv

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan, _, comsol, simion = self.fixture(root)
            report = self.compare(root, plan, comsol, simion)
            publication = root / 'out'
            reference = publication / 'paired_pulse_comparison.json'
            table = publication / report['differences_table']['path']
            before = {path: path.read_bytes() for path in publication.iterdir()}
            target = root / 'diagnostic.csv'
            argv = [sys.executable, '-I', '-B', '-m', 'msplatform', 'results', 'export-csv',
                    '--kind', 'paired-pulse-differences', '--reference', str(reference), '--output', str(target)]
            completed = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            with target.open(newline='', encoding='utf8') as stream:
                csv_rows = list(csv.DictReader(stream))
            canonical = pq.read_table(table).to_pylist()
            self.assertEqual(len(csv_rows), len(canonical))
            for exported, row in zip(csv_rows, canonical, strict=True):
                self.assertEqual(int(exported['particle_id']), row['particle_id'])
                self.assertEqual(float(exported['requested_time_us']), row['requested_time_us'])
                self.assertEqual(exported['field'], row['field'])
                self.assertEqual(float(exported['simion_minus_comsol']), row['simion_minus_comsol'])
            original = target.read_bytes()
            with self.assertRaises((FileExistsError, ValueError)):
                export_csv('paired-pulse-differences', reference, target)
            self.assertEqual(target.read_bytes(), original)
            self.assertEqual({path: path.read_bytes() for path in publication.iterdir()}, before)

    def test_public_export_preserves_original_simion_observation_states(self):
        from msplatform.applications.results_export import export_csv
        from msplatform.io.paired_pulse_observation_table import read_observations

        with tempfile.TemporaryDirectory() as temporary:
            outside = Path(temporary)
            root = outside / 'native'
            root.mkdir()
            plan, _, comsol, simion = self.fixture(root)
            self.compare(root, plan, comsol, simion)
            reference = root / 'baseline.json'
            samples = json.loads(reference.read_text())['samples']
            source = Path(samples['path'])
            before = (reference.read_bytes(), source.read_bytes())
            target = outside / 'external.csv'
            export_csv('paired-pulse-observations', reference, target)
            with target.open(newline='', encoding='utf8') as stream:
                rows = list(csv.DictReader(stream))
            canonical = read_observations(samples)
            self.assertEqual(len(rows), len(canonical))
            for record, original in zip(rows, canonical, strict=True):
                self.assertEqual((int(record['particle_id']), record['event']), (original['particle_id'], original['event']))
                if original['event'] == 'terminal':
                    self.assertEqual(record['requested_time_us'], '')
                    self.assertEqual(record['terminal_reason'], original['terminal_reason'])
            with self.assertRaises(ValueError):
                export_csv('paired-pulse-observations', reference, root / 'internal.csv')
            self.assertEqual((reference.read_bytes(), source.read_bytes()), before)

    def test_original_ids_outer_pair_known_differences_order_and_read_once(self):
        self.assertEqual(tuple(COLUMNS), SIMION_COLUMNS)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plan, original, comsol, simion = self.fixture(root)
            for row in simion:
                if row["event"] == "observation" and row["requested_time_us"] == 51:
                    row["x_mm"] += 3 if row["particle_id"] == 9 else 4
            comsol.reverse()
            simion.reverse()
            opened = []
            native_open = Path.open

            def counted(path, *args, **kwargs):
                if path.name == "comsol.csv" and (not args or args[0] == "r"):
                    opened.append(path.name)
                return native_open(path, *args, **kwargs)

            with patch.object(Path, "open", counted):
                report = self.compare(root, plan, comsol, simion)
            self.assertEqual(opened, ["comsol.csv"])
            self.assertEqual(report["qualification"], "diagnostic_only")
            self.assertEqual(report["fields"]["x_mm"]["finite_pair_count"], 8)
            self.assertEqual(report["fields"]["x_mm"]["max_abs"], 4)
            self.assertAlmostEqual(report["fields"]["x_mm"]["rms"], math.sqrt(25 / 8))
            self.assertEqual(report["fields"]["vy_m_per_s"]["max_abs"], 0)
            for key in ("original_mother_particle_ids", "original_birth_times_us", "uncontinued_mother_particle_ids"):
                self.assertEqual(report[key], original[key])
            import pyarrow.parquet as pq
            diffs = pq.read_table(root / "out" / report["differences_table"]["path"]).to_pylist()
            self.assertEqual(len(diffs), 48)
            self.assertEqual({int(row["particle_id"]) for row in diffs}, {9, 2})
            self.assertEqual(json.loads((root / "out/paired_pulse_comparison.json").read_text()), report)

    def test_late_early_stop_nan_and_missed_time_are_not_inner_joined_away(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plan, _, comsol, simion = self.fixture(root)
            comsol[:] = [row for row in comsol if not (row["particle_id"] == 9 and row["instrument_time_us"] == 53)]
            for row in simion:
                if row["event"] != "observation":
                    continue
                if row["particle_id"] == 2 and row["requested_time_us"] == 52:
                    row.update(state_present=0, x_mm="NaN")
                if row["particle_id"] == 9 and row["requested_time_us"] == 52:
                    row["instrument_time_us"] += .01
                if row["particle_id"] == 2 and row["requested_time_us"] == 53:
                    row["vz_m_per_s"] = "Inf"
            report = self.compare(root, plan, comsol, simion)
            self.assertEqual(report["expected_observation_pairs"], 8)
            self.assertEqual(report["availability"]["comsol"]["missing_record"], 1)
            self.assertEqual(report["availability"]["simion"]["missing_state"], 1)
            self.assertEqual(report["availability"]["simion"]["missed_time"], 1)
            self.assertEqual(report["availability"]["simion"]["nonfinite_state"], 1)
            self.assertEqual(report["fields"]["x_mm"]["finite_pair_count"], 5)
            self.assertEqual(report["fields"]["vz_m_per_s"]["finite_pair_count"], 4)
            import pyarrow.parquet as pq
            differences = pq.read_table(root / "out" / report["differences_table"]["path"]).to_pylist()
            self.assertEqual(len(differences), 48)
            missed = [row for row in differences if row["simion_availability"] == "missed_time"]
            self.assertEqual(len(missed), 6)
            self.assertTrue(all(row["simion_minus_comsol"] is None for row in missed))
            self.assertTrue(all(row["simion_terminal_reason"] == "unknown" for row in differences))

    def test_guarded_typed_batches_and_tamper_rejection(self):
        from msplatform.results.paired_pulse_differences import open_paired_pulse_differences
        from msplatform.io.manifest_records import file_record
        import pyarrow as pa
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plan, _, comsol, simion = self.fixture(root)
            before = {p: p.read_bytes() for p in (plan, root / "source.parquet")}
            report = self.compare(root, plan, comsol, simion)
            reference = file_record(root / "out/paired_pulse_comparison.json")
            with open_paired_pulse_differences(reference, batch_size=7) as (schema, batches):
                batches = list(batches)
                self.assertEqual(sum(b.num_rows for b in batches), 48)
                self.assertGreater(len(batches), 1)
                self.assertEqual(pa.Table.from_batches(batches, schema=schema)["particle_id"].to_pylist()[:6], [9] * 6)
            self.assertFalse((root / "out/paired_pulse_differences.csv").exists())
            self.assertEqual(before, {p: p.read_bytes() for p in before})
            data = root / "out" / report["differences_table"]["path"]
            data.write_bytes(data.read_bytes() + b"tamper")
            with self.assertRaises((ValueError, AssertionError, OSError)):
                with open_paired_pulse_differences(reference, batch_size=7):
                    self.fail("tampered table was accepted")

    def test_old_plan_cannot_start_new_comparison(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plan, document, comsol, simion = self.fixture(root)
            document["schema_version"] = 1
            plan.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaises(ValueError):
                self.compare(root, plan, comsol, simion)
            self.assertFalse((root / "out").exists())

    def test_initial_identity_clock_birth_duplicates_and_units_rejected(self):
        scenarios = ("missing_initial", "initial_6d", "initial_nan", "source_state", "clock", "birth", "duplicate", "foreign", "units")
        for scenario in scenarios:
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                plan, _, comsol, simion = self.fixture(root)
                if scenario == "missing_initial":
                    comsol.pop(0)
                elif scenario == "initial_6d":
                    comsol[0]["x_mm"] += 1
                elif scenario == "initial_nan":
                    comsol[0]["x_mm"] = "NaN"
                elif scenario == "source_state":
                    simion[:] = [row for row in simion if row["event"] != "source_state"]
                elif scenario == "clock":
                    simion[0]["instrument_time_us"] += 1
                elif scenario == "birth":
                    simion[1]["original_birth_time_us"] += 1
                elif scenario == "duplicate":
                    simion.append(dict(simion[1]))
                elif scenario == "foreign":
                    comsol[-1]["particle_id"] = 22
                else:
                    self.write_csv(root / "comsol.csv", tuple("x_m" if key == "x_mm" else key for key in COMSOL_COLUMNS),
                                   [dict(("x_m" if key == "x_mm" else key, value) for key, value in row.items()) for row in comsol])
                    self.write_csv(root / "simion.csv", SIMION_COLUMNS, simion)
                    with self.assertRaisesRegex(ValueError, "columns/units"):
                        compare_paired_accelerator_pulse(plan, root / "comsol.csv", root / "simion.csv", root / "out", historical_csv=True)
                    continue
                with self.assertRaises(ValueError):
                    self.compare(root, plan, comsol, simion)

    def test_both_backends_missing_late_still_has_every_expected_pair(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plan, _, comsol, simion = self.fixture(root)
            comsol[:] = [row for row in comsol if row["instrument_time_us"] != 53]
            simion[:] = [row for row in simion if row["event"] != "observation" or row["requested_time_us"] != 53]
            report = self.compare(root, plan, comsol, simion)
            self.assertEqual(report["availability"]["comsol"]["missing_record"], 2)
            self.assertEqual(report["availability"]["simion"]["missing_record"], 2)
            self.assertEqual(report["fields"]["x_mm"]["finite_pair_count"], 6)
            import pyarrow.parquet as pq
            missing = [row for row in pq.read_table(root / "out" / report["differences_table"]["path"]).to_pylist()
                       if row["requested_time_us"] == 53.0]
            self.assertEqual(len(missing), 12)
            self.assertTrue(all(row["simion_value"] == row["comsol_value"] == row["simion_minus_comsol"] is None
                                for row in missing))


if __name__ == "__main__":
    unittest.main()

"""Synthetic lifecycle evidence only: never execute a vendor flight."""
from __future__ import annotations

import csv
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from msplatform.contracts.particle_state import load_component_particle_state_csv, write_component_particle_state_csv
from msplatform.results.historical_joint_source import read_measured_source, validate_measured_peak_source_reference
from msplatform.analysis.mr_population import prepare_detector_peak


def _prepare_detector_peak(contract, base, receipt, states, detectors):
    pulse = validate_measured_peak_source_reference(contract, base, receipt, states) if contract is not None else None
    return prepare_detector_peak(contract, pulse, receipt, states, detectors)

from msplatform.applications.mr_recorded_analysis import analyze_measured_component
from msplatform.results.mr_joint_output import open_joint_diagnostic_table
from msplatform.results.mr_peak_output import write_detector_peak, open_detector_peak_table
from msplatform.io.manifest_records import file_record
from tests.contracts.test_support.historical_measured_fixture import captured_measured_fixture


def _terminal(particle: int, code: int, time: float) -> str:
    return (f"MRTOF_EVENT terminal ion={particle} splat={code} t_us={time:.12g} "
            "x_mm=1 y_mm=2 z_mm=3 vx_mm_us=.01 vy_mm_us=.1 vz_mm_us=-30 turns=49 central_crossings=49")


def _detector(particle: int, time: float) -> str:
    return f"MRTOF_EVENT detector ion={particle} t_us={time:.12g} x_mm=1 y_mm=2 z_mm=3"


def _census(output):
    with open_joint_diagnostic_table(file_record(output / "analysis_receipt.json"), "particle_census",
                                     batch_size=2) as (schema, batches):
        return schema, [row for batch in batches for row in batch.to_pylist()]


class MeasuredComponentAnalysisTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "prepared_source"
        captured_measured_fixture(self.source)
        self.log = self.root / "flight.log"
        self.output = self.root / "analysis"
        # Same individual downstream duration, different absolute arrivals.
        self.text = "\n".join((_detector(1, 7600.51), _terminal(1, 1, 7600.51),
                                _detector(7, 7600.57), _terminal(7, 1, 7600.57),
                                "status,Fly completed. 2 splats")) + "\n"
        self.log.write_text(self.text, encoding="utf-8")

    def _analyze(self) -> dict:
        return analyze_measured_component(self.log, self.source / "source_receipt.json", self.output)

    def _peak_contract(self, pulse: float = 7500.0) -> dict:
        timing = self.root / "native_timing.json"
        timing.write_text(json.dumps(dict(schema_version=1, role="native_electrode_timing", pulse_start_us=pulse)))
        source = json.loads((self.source / "source_receipt.json").read_text())
        from msplatform.analysis.peak_metrics import AnalysisSettings
        return dict(method_id="common_gaussian_kde_time_v2", resolution_definition="mean_tof_us/(2*direct_fwhm_tof_us)",
                    time_basis="instrument_arrival_minus_common_extraction_pulse_us",
                    settings={key: value for key, value in vars(AnalysisSettings()).items()},
                    common_time_reference=dict(clock_epoch_id=source["clock_epoch_id"], timing=file_record(timing), field="pulse_start_us"))

    def test_direct_output_cannot_write_into_canonical_source_or_stopped_owner(self) -> None:
        owner = self.root / "stopped_owner"
        owner.mkdir()
        (owner / "run_manifest.json").write_text(json.dumps(dict(status="failed")))
        log = owner / "flight.log"
        log.write_bytes(self.log.read_bytes())
        before = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        for observed_log, output in ((self.log, self.source / "new_analysis"),
                                     (log, owner / "new_analysis")):
            with self.subTest(output=output), self.assertRaisesRegex(ValueError, "outside original run and source"):
                analyze_measured_component(observed_log, self.source / "source_receipt.json", output)
            self.assertFalse(output.exists())
        with self.assertRaises(FileExistsError):
            analyze_measured_component(self.log, self.source / "source_receipt.json",
                self.source / "component_particle_state.csv")
        self.assertEqual({path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}, before)

    def test_analysis_reads_canonical_source_once(self) -> None:
        canonical = self.source / "component_particle_state.csv"
        open_file, reads = Path.open, []

        def track(path, *args, **kwargs):
            if path == canonical and (not args or args[0] == "r"):
                reads.append(path)
            return open_file(path, *args, **kwargs)

        with patch.object(Path, "open", track):
            _, states, _, _ = read_measured_source(self.source / "source_receipt.json")
        self.assertEqual(len(reads), 1)
        self.assertIs(type(states[1]["mass_amu"]), float)
        self.assertIs(type(states[1]["charge_state"]), int)

    def test_typed_peak_empty_and_guarded_source_hash_schema_and_timing(self):
        import pyarrow.parquet as pq
        self.output.mkdir()
        origin=self.root/'peak-origin.json';origin.write_text('{"source":"original"}',encoding='utf-8')
        peak=dict(status='unavailable_fewer_than_three_hits',detected_particle_ids=[],
                  common_time_reference=dict(resolved_pulse_start_us=10.))
        producer = self.root / "producer.py"
        producer.write_text("# recorded implementation", encoding="utf-8")
        metadata=dict(counts=dict(detected=0,mother_source=3,downstream_released=2),
                      inputs=dict(source=file_record(origin)), producer=file_record(producer))
        write_detector_peak(self.output,peak,None,{}, {},metadata)
        producer.unlink()
        reference=file_record(self.output/'detector_peak.metadata.json')
        with open_detector_peak_table(reference,'samples',batch_size=1) as (schema,batches):
            self.assertEqual(schema.names,['particle_id','detector_instrument_time_us','common_pulse_time_us','tof_from_common_pulse_us','handoff_instrument_time_us'])
            self.assertEqual(sum(batch.num_rows for batch in batches),0)
        for name in ('spectrum','unknown'):
            with self.assertRaises(ValueError):
                with open_detector_peak_table(reference,name):pass
        report_path=self.output/'detector_peak.metadata.json';report_bytes=report_path.read_bytes()
        for change in ('missing_samples','evaluated_without_spectrum'):
            changed=json.loads(report_bytes)
            if change=='missing_samples':changed['tables']['samples']=None
            else:changed['peak_analysis']['status']='evaluated'
            report_path.write_text(json.dumps(changed),encoding='utf-8')
            with self.subTest(change=change),self.assertRaises(ValueError):
                with open_detector_peak_table(file_record(report_path),'samples'):pass
        report_path.write_bytes(report_bytes)
        before=origin.read_bytes();origin.write_bytes(before+b' ')
        with self.assertRaises((ValueError,AssertionError)):
            with open_detector_peak_table(reference,'samples'):pass
        origin.write_bytes(before)
        report_path=self.output/'detector_peak.metadata.json';report=json.loads(report_path.read_bytes())
        table_path=self.output/'detector_peak_samples.parquet';original=table_path.read_bytes();table_path.write_bytes(original+b' ')
        with self.assertRaises((ValueError,AssertionError)):
            with open_detector_peak_table(reference,'samples'):pass
        table_path.write_bytes(original)
        table=pq.read_table(table_path);pq.write_table(table.replace_schema_metadata({b'wrong':b'units'}),table_path)
        report['tables']['samples'].update(file_record(table_path,recorded_path=Path(table_path.name)))
        report_path.write_text(json.dumps(report),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'schema'):
            with open_detector_peak_table(file_record(report_path),'samples'):pass
        self.assertEqual(origin.read_bytes(),before)

    def test_rehashed_detector_sample_timing_is_rejected(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        self.output.mkdir()
        peak=dict(status='unavailable_fewer_than_three_hits',detected_particle_ids=[4],
                  common_time_reference=dict(resolved_pulse_start_us=10.))
        write_detector_peak(self.output,peak,None,{4:dict(instrument_time_us=10.2)}, {4:dict(t_us=11.)},
                            dict(counts=dict(detected=1,mother_source=3,downstream_released=2)))
        metadata=self.output/'detector_peak.metadata.json'
        with open_detector_peak_table(file_record(metadata),'samples',batch_size=1) as (_,batches):
            self.assertEqual(next(batches).to_pylist()[0]['particle_id'],4)
        path=self.output/'detector_peak_samples.parquet';table=pq.read_table(path)
        index=table.schema.get_field_index('tof_from_common_pulse_us')
        table=table.set_column(index,table.schema.field(index),pa.array([2.],type=pa.float64()))
        pq.write_table(table,path)
        report=json.loads(metadata.read_bytes());report['tables']['samples'].update(file_record(path,recorded_path=Path(path.name)))
        metadata.write_text(json.dumps(report),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'timing'):
            with open_detector_peak_table(file_record(metadata),'samples'):pass

    def test_declared_peak_auto_exports_with_two_hits_unavailable(self) -> None:
        report = analyze_measured_component(self.log, self.source / "source_receipt.json", self.output,
                                            peak_analysis_contract=self._peak_contract())
        peak = report["detector_peak"]
        self.assertEqual(peak["status"], "unavailable_fewer_than_three_hits")
        self.assertIsNone(peak["time_equivalent_resolution"])
        for name in ("detector_peak_samples.parquet", "detector_peak.png", "detector_peak.svg", "detector_peak.metadata.json"):
            self.assertTrue((self.output / name).is_file())
        with open_detector_peak_table(file_record(self.output / "detector_peak.metadata.json"), "samples", batch_size=1) as (_, batches):
            rows = [row for batch in batches for row in batch.to_pylist()]
        self.assertFalse((self.output / "detector_peak_samples.csv").exists())
        with self.assertRaisesRegex(ValueError, "unavailable"):
            with open_detector_peak_table(file_record(self.output / "detector_peak.metadata.json"), "spectrum"):
                pass
        self.assertAlmostEqual(float(rows[1]["tof_from_common_pulse_us"])-float(rows[0]["tof_from_common_pulse_us"]), .06)

    def test_common_peak_algorithm_and_time_translation_preserve_exit_spread(self) -> None:
        from msplatform.analysis.peak_metrics import AnalysisSettings, compute_peak_metrics
        source = json.loads((self.source / "source_receipt.json").read_text())
        offsets = [.01, .02, .05, .08, .11]
        states = {i: dict(mass_amu=524.0, charge_state=1, mass_to_charge_Th=524.0, particle_weight=1.0, instrument_time_us=7500+offset)
                  for i, offset in enumerate(offsets, 1)}
        # Every particle flies the same elapsed time; actual exit spread must survive.
        detectors = {i: {"t_us": float(row["instrument_time_us"])+100} for i, row in states.items()}
        contract = self._peak_contract()
        peak, _ = _prepare_detector_peak(contract, self.root, source, states, detectors)
        expected, _ = compute_peak_metrics([100+offset for offset in offsets], 524, AnalysisSettings())
        self.assertEqual(peak["status"], "evaluated")
        self.assertAlmostEqual(peak["fwhm_us"]*1000, expected["direct_fwhm_tof_ns"], places=8)
        self.assertAlmostEqual(peak["time_equivalent_resolution"], expected["time_equivalent_resolution"], places=5)
        peak, spectra = _prepare_detector_peak(contract, self.root, source, states, detectors)
        self.output.mkdir()
        write_detector_peak(self.output, peak, spectra, states, detectors,
                            dict(counts=dict(detected=5, mother_source=8, downstream_released=6)))
        with open_detector_peak_table(file_record(self.output / "detector_peak.metadata.json"), "spectrum", batch_size=1000) as (schema, batches):
            batches = list(batches)
            rows = [row for batch in batches for row in batch.to_pylist()]
        self.assertGreater(len(batches), 1)
        self.assertEqual(len(rows), 4001)
        self.assertEqual(schema.names, ["tof_from_common_pulse_us", "probability_density_per_us", "peak_normalized_density"])
        for row, t, density, normalized in zip(rows, spectra["time_grid_us"], spectra["time_density"], spectra["time_density_normalized"], strict=True):
            self.assertEqual(tuple(row.values()), (t, density, normalized))
        self.assertFalse((self.output / "detector_peak_spectrum.csv").exists())
        from msplatform.applications.results_export import export_csv

        destination = self.root / "explicit_spectrum.csv"
        report = self.output / "detector_peak.metadata.json"
        files_before = {path: path.read_bytes() for path in self.output.iterdir()}
        with patch("msplatform.results.export._BATCH_SIZE", 1000):
            export_csv("mr-detector-peak", file_record(report), destination, table="spectrum")
        with destination.open(encoding="utf-8", newline="") as stream:
            exported_rows = list(csv.DictReader(stream))
        self.assertEqual(len(exported_rows), len(rows))
        for exported, canonical in zip(exported_rows, rows, strict=True):
            self.assertEqual(tuple(exported), tuple(canonical))
            self.assertEqual([float(value) for value in exported.values()], list(canonical.values()))
        with self.assertRaises(FileExistsError):
            export_csv("mr-detector-peak", report, destination, table="spectrum")
        with self.assertRaisesRegex(ValueError, "outside"):
            export_csv("mr-detector-peak", report, self.output / "inside.csv", table="spectrum")
        self.assertEqual(files_before, {path: path.read_bytes() for path in self.output.iterdir()})

        metadata = json.loads((self.output / "detector_peak.metadata.json").read_text())
        self.assertEqual(metadata["peak_analysis"]["detected_particle_ids"], [1, 2, 3, 4, 5])
        self.assertTrue((self.output / "detector_peak.png").read_bytes().startswith(b"\x89PNG"))
        shift = 10000
        shifted_states = {i: dict(row, instrument_time_us=float(row["instrument_time_us"])+shift) for i, row in states.items()}
        shifted_detectors = {i: {"t_us": row["t_us"]+shift} for i, row in detectors.items()}
        translated, _ = _prepare_detector_peak(self._peak_contract(7500+shift), self.root, source, shifted_states, shifted_detectors)
        self.assertAlmostEqual(peak["fwhm_us"], translated["fwhm_us"], places=9)
        self.assertAlmostEqual(peak["time_equivalent_resolution"], translated["time_equivalent_resolution"], places=4)

    def test_current_method_keeps_canonical_species_and_explicit_equal_weights(self) -> None:
        source = json.loads((self.source / "source_receipt.json").read_text())
        states = {i: dict(mass_amu=524.0, charge_state=2, mass_to_charge_Th=262.0,
                          particle_weight=3.5, instrument_time_us=7500.1) for i in range(1, 5)}
        detectors = {i: {"t_us": 7600.0 + i*.01} for i in states}
        peak, spectra = _prepare_detector_peak(self._peak_contract(), self.root, source, states, detectors)
        self.assertEqual(peak["species"], dict(mass_amu=524.0, charge_state=2, mass_to_charge_Th=262.0))
        self.assertNotIn("mass_resolution", peak["metrics"])
        self.assertNotIn("mass_grid_Da", spectra)
        self.assertEqual(peak["detected_particle_ids"], [1, 2, 3, 4])
        self.assertEqual(peak["analysis_metadata"]["time_reference"]["clock_qualification"],
                         "validated_epoch_and_frozen_timing")
        # Typed identity propagation is not a multi-charge flight qualification.
        self.assertEqual(peak["qualification"], "detector_survivor_conditioned_time_equivalent_only")
        states[4]["particle_weight"] = 1.0
        with self.assertRaisesRegex(ValueError, "nonuniform weights"):
            _prepare_detector_peak(self._peak_contract(), self.root, source, states, detectors)

    def test_old_or_unknown_method_is_not_an_active_request(self) -> None:
        for method in ("common_gaussian_kde_time_v1", "unknown"):
            contract = self._peak_contract()
            contract["method_id"] = method
            with self.subTest(method=method), self.assertRaisesRegex(ValueError, "Unsupported measured"):
                analyze_measured_component(self.log, self.source / "source_receipt.json", self.output,
                                           peak_analysis_contract=contract)
            self.assertFalse(self.output.exists())

    def test_peak_empty_few_and_zero_variance_are_unavailable(self) -> None:
        source = json.loads((self.source / "source_receipt.json").read_text())
        states = {i: dict(mass_amu=524.0, charge_state=1, mass_to_charge_Th=524.0, particle_weight=3.5, instrument_time_us=7500.1) for i in range(1, 4)}
        for times, status in (([], "unavailable_fewer_than_three_hits"), ([7600], "unavailable_fewer_than_three_hits"),
                              ([7600, 7601], "unavailable_fewer_than_three_hits"), ([7600]*3, "unavailable_zero_variance")):
            with self.subTest(times=times):
                peak, spectra = _prepare_detector_peak(self._peak_contract(), self.root, source, states,
                                                        {i: {"t_us": time} for i, time in enumerate(times, 1)})
                self.assertEqual(peak["status"], status)
                self.assertIsNone(spectra)
                self.assertIsNone(peak["fwhm_us"])
                metadata = peak["analysis_metadata"]
                self.assertEqual(metadata["sample_count"], len(times))
                self.assertEqual(metadata["weight_sum"], 3.5 * len(times))
                self.assertEqual(metadata["effective_sample_count"], float(len(times)))
                self.assertEqual(metadata["sample_sigma_ddof"], 1)
                self.assertEqual(metadata["weight_policy"], "equal_positive_relative_weights")
                self.assertEqual(metadata["status"], status)
                self.assertEqual(metadata["units"]["time_width"], "ns")
                self.assertEqual(metadata["settings"], peak["settings"])
                self.assertEqual(metadata["time_reference"]["reference_time_us"], 7500.)
                self.assertEqual(metadata["time_reference"]["clock_qualification"], "validated_epoch_and_frozen_timing")
                self.assertEqual(metadata["scientific_qualification"], "not_assessed")

    def test_missing_peak_contract_keeps_actual_weights_without_inventing_time_reference(self) -> None:
        source = json.loads((self.source / "source_receipt.json").read_text())
        states = {i: dict(mass_amu=524., charge_state=1, mass_to_charge_Th=524.,
                          particle_weight=weight, instrument_time_us=7500.1)
                  for i, weight in ((7, .125), (19, 8.))}
        detectors = {7: {"t_us": 7600.}, 19: {"t_us": 7601.}}
        peak, spectra = _prepare_detector_peak(None, self.root, source, states, detectors)
        metadata = peak["analysis_metadata"]
        self.assertIsNone(spectra)
        self.assertIsNone(peak["fwhm_us"])
        self.assertIsNone(metadata["method_id"])
        self.assertIsNone(metadata["settings"])
        self.assertEqual(metadata["sample_count"], 2)
        self.assertEqual(metadata["weight_sum"], 8.125)
        self.assertAlmostEqual(metadata["effective_sample_count"], 8.125**2 / (.125**2 + 8.**2))
        self.assertEqual(metadata["weight_policy"], "nonuniform_positive_relative_weights__kde_unsupported")
        self.assertEqual(metadata["time_reference"]["clock_qualification"], "unspecified")
        self.assertEqual(peak["detected_particle_ids"], [7, 19])

    def test_single_centroid_source_can_validate_without_width_analysis(self) -> None:
        source = json.loads((self.source / "source_receipt.json").read_text())
        states = {1: dict(mass_amu=524.0, charge_state=1, mass_to_charge_Th=524.0, particle_weight=1.0, instrument_time_us=7500.1)}
        contract = self._peak_contract()
        self.assertEqual(validate_measured_peak_source_reference(contract, self.root, source, states), 7500)
        peak, _ = _prepare_detector_peak(contract, self.root, source, states, {})
        self.assertEqual(peak["status"], "unavailable_fewer_than_three_hits")

    def test_peak_clock_source_and_invalid_reference_fail_before_output(self) -> None:
        for change in ("epoch", "hash", "field", "late", "nan"):
            with self.subTest(change=change):
                contract = self._peak_contract(7601 if change == "late" else (float("nan") if change == "nan" else 7500))
                if change == "epoch":
                    contract["common_time_reference"]["clock_epoch_id"] = "wrong"
                elif change == "hash":
                    contract["common_time_reference"]["timing"]["sha256"] = "0"*64
                elif change == "field":
                    contract["common_time_reference"]["field"] = "primary_quench_us"
                with self.assertRaises((ValueError, AssertionError)):
                    analyze_measured_component(self.log, self.source / "source_receipt.json", self.output,
                                               peak_analysis_contract=contract)
                self.assertFalse(self.output.exists())

    def test_noncontiguous_ids_absolute_width_and_upstream_loss_preserved(self) -> None:
        report = self._analyze()
        self.assertEqual(report["counts"], {"mother_source": 3, "upstream_not_transferred": 1,
                                         "downstream_released": 2, "detected": 2,
                                         "downstream_timeout": 0, "downstream_loss": 0,
                                         "downstream_topology_rejected": 0, "downstream_unknown": 0})
        self.assertEqual(report["detected_fraction_of_mother"], 2/3)
        self.assertIsNone(report["weighted_efficiency"]["mother"])
        self.assertEqual(report["weighted_efficiency"]["mother_unavailable_reason"], "incomplete_mother_weights")
        self.assertEqual(report["weighted_efficiency"]["handoff"]["relative_weight_fraction"], 1)
        self.assertAlmostEqual(report["absolute_arrival"]["population_sigma"], .03)
        self.assertAlmostEqual(report["elapsed_since_handoff"]["population_sigma"], 0)
        self.assertIsNone(report["absolute_arrival"]["fwhm"])
        self.assertIsNone(report["physical_performance_pass"])
        _, rows = _census(self.output)
        self.assertEqual([row["particle_id"] for row in rows], [1, 7, 9])
        self.assertEqual(rows[2]["downstream_status"], "not_transferred")
        self.assertEqual(rows[2]["upstream_terminal_reason"], "solver_stop")
        self.assertIsNone(rows[2]["handoff_instrument_time_us"])
        self.assertIsNone(rows[2]["downstream_terminal_splat"])
        self.assertEqual(rows[0]["terminal_velocity_z_m_s"], -30000.0)

    def test_census_preserves_original_provenance_order_exact_ids_and_optional_export(self):
        from msplatform.applications.results_export import export_csv

        source = self.source / "source_census.csv"
        receipt = self.source / "source_receipt.json"
        header, *before = source.read_text(encoding="utf-8").splitlines()
        lost, *tail = before[-1].split(",")
        self.assertEqual(lost, "9")
        particle = 2**53 + 1
        source.write_text("\n".join((header, ",".join((str(particle), *tail)), *before[:-1])) + "\n", encoding="utf-8")
        document = json.loads(receipt.read_text(encoding="utf-8"))
        # Demonstrate that a frozen run-relative original remains bound, not copied.
        original = file_record(source)
        document["outputs"]["source_census"] = dict(original, path=source.name)
        receipt.write_text(json.dumps(document), encoding="utf-8")
        originals = {path: path.read_bytes() for path in self.source.iterdir() if path.is_file()}
        result = self._analyze()
        schema, rows = _census(self.output)
        self.assertEqual([r["particle_id"] for r in rows], [particle, 1, 7])
        self.assertEqual(result["inputs"]["source_census"], original)
        self.assertEqual(result["tables"]["particle_census"]["rows"], 3)
        self.assertEqual({r.name for r in self.output.iterdir()}, {"analysis_receipt.json", "particle_census.parquet"})
        meta = json.loads(schema.metadata[b"msplatform"])
        self.assertEqual(meta["frame_id"], result["frame_id"])
        self.assertEqual(meta["clock_epoch_id"], result["clock_epoch_id"])
        self.assertEqual(meta["units"]["velocity"], "m/s")
        destination = self.root / "requested.csv"
        source_ref = self.output / "analysis_receipt.json"
        export_csv("mr-recorded-joint-diagnostics", source_ref, destination, table="particle_census")
        with destination.open(newline="", encoding="utf-8") as stream:
            reader = csv.DictReader(stream)
            self.assertEqual(reader.fieldnames, schema.names)
            self.assertEqual(list(reader), [{key: "" if value is None else str(value) for key, value in row.items()}
                                            for row in rows])
        with self.assertRaises((ValueError, FileExistsError)):
            export_csv("mr-recorded-joint-diagnostics", source_ref, destination, table="particle_census")
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)

        # An original changed without the prepared-source receipt is not admitted.
        contents = originals[source]
        source.write_bytes(contents.replace(b"solver_stop", b"solver_tampered"))
        rejected = self.root / "rejected"
        with self.assertRaisesRegex(AssertionError, "source_census .*changed"):
            analyze_measured_component(self.log, receipt, rejected)
        self.assertFalse(rejected.exists())
        # Cold reading a publication needs its receipt and output, not the historic source.
        self.assertEqual(_census(self.output)[1], rows)
        path = self.output / "particle_census.parquet"
        protected = path.read_bytes()
        path.write_bytes(bytes([protected[0] ^ 1]) + protected[1:])
        # On Windows the deny-write identity guard rejects before the
        # portable manifest verifier reaches the same digest mismatch.
        if os.name == "nt":
            with self.assertRaisesRegex(ValueError, "^guarded file SHA-256 does not match the file record$"):
                _census(self.output)
        else:
            with self.assertRaisesRegex(AssertionError, "^manifest guarded input SHA-256 changed: "):
                _census(self.output)

    def test_complete_mother_weights_produce_weighted_full_chain_efficiency(self) -> None:
        path = self.source / "source_census.csv"
        with path.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        weights = {1: 1, 7: 1, 9: 4}
        for row in rows:
            row["particle_weight"] = weights[int(row["particle_id"])]
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        receipt_path = self.source / "source_receipt.json"
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        receipt["outputs"]["source_census"] = file_record(path)
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
        report = self._analyze()
        self.assertEqual(report["weighted_efficiency"]["mother"]["relative_weight_fraction"], 2/6)
        self.assertEqual(report["weighted_efficiency"]["mother"]["count_fraction"], 2/3)

    def test_unknown_and_programmatic_rejection_are_not_physical_losses(self) -> None:
        self.log.write_text("\n".join((_terminal(1, 0, 7600.51), _terminal(7, 4, 7600.57),
                                       "status,Fly completed. 2 splats")), encoding="utf-8")
        report = self._analyze()
        self.assertEqual(report["counts"]["downstream_loss"], 0)
        self.assertEqual(report["counts"]["downstream_unknown"], 1)
        self.assertEqual(report["counts"]["downstream_topology_rejected"], 1)
        self.assertEqual(report["population_partition_counts"]["not_transferred"], 1)

    def test_unconfirmed_detector_stop_keeps_unknown_full_cohort(self) -> None:
        candidate = ("MRTOF_EVENT observation_candidate ion=1 field=detector status=rejected "
                     "reason=terminal_precedes_candidate_event native_splat=0 t_us=7600.51")
        terminal = (_terminal(1, 1, 7600.51) +
                    " status=unknown_unconfirmed_detector_stop "
                    "termination_kind=programmatic_stop_with_unconfirmed_crossing")
        self.log.write_text("\n".join((candidate, terminal, _terminal(7, 2, 7600.57),
                                       "status,Fly completed. 2 splats")), encoding="utf-8")
        report = self._analyze()
        self.assertEqual(report["counts"]["detected"], 0)
        self.assertEqual(report["counts"]["downstream_unknown"], 1)
        self.assertEqual(report["counts"]["downstream_timeout"], 1)
        self.assertEqual(report["counts"]["mother_source"], 3)
        _, rows = _census(self.output)
        self.assertEqual([row["downstream_status"] for row in rows],
                         ["unknown", "timeout", "not_transferred"])
        self.assertEqual(rows[0]["terminal_position_z_mm"], 3.0)
        from msplatform.adapters.simion.mr_observations import read_scientific_events

        event_source = report["inputs"]["log"]
        parsed, completions, digest = read_scientific_events(Path(event_source["path"]))
        self.assertEqual(digest.upper(), event_source["sha256"])
        self.assertEqual(str(self.log.resolve()), event_source["path"])
        self.assertEqual(len(completions), 1)
        self.assertEqual(parsed[0]["kind"], "observation_candidate")
        self.assertEqual(parsed[0]["status"], "rejected")
        self.assertFalse((self.output / "parsed_events.json").exists())

    def test_all_one_hundred_mother_ids_are_denominator(self) -> None:
        ids = [1, 7, *range(1000, 1095)]
        source = self.root / "source_100"
        receipt = captured_measured_fixture(source)
        seed = load_component_particle_state_csv(source / 'component_particle_state.csv').rows[0]
        rows = [dict(seed, particle_id=particle) for particle in ids]
        write_component_particle_state_csv(source / 'component_particle_state.csv', rows)
        lost = [24, 64, 80]
        lines = ["particle_id,transfer_status,terminal_reason,instrument_time_us,particle_birth_time_us,particle_age_us"]
        lines += [f"{row['particle_id']},transferred,downstream_domain_exit,{row['instrument_time_us']},0,{row['instrument_time_us']}" for row in rows]
        lines += [f"{particle},not_transferred,solver_stop,21,0,21" for particle in lost]
        (source/'source_census.csv').write_text("\n".join(lines) + "\n", encoding="utf-8")
        receipt['counts'] = dict(source=100, transferred=97, not_transferred=3)
        receipt['outputs']['component_particle_state'] = file_record(source/'component_particle_state.csv')
        receipt['outputs']['source_census'] = file_record(source/'source_census.csv')
        (source/'source_receipt.json').write_text(json.dumps(receipt), encoding='utf-8')
        events = []
        for index, row in enumerate(rows):
            particle = row["particle_id"]
            time = row["instrument_time_us"] + 100
            if index < 95:
                events.append(_detector(particle, time))
            events.append(_terminal(particle, 1 if index < 95 else (2 if index == 95 else -1), time))
        events.append("status,Fly completed. 97 splats")
        self.log.write_text("\n".join(events), encoding="utf-8")
        report = analyze_measured_component(self.log, source / "source_receipt.json", self.output)
        self.assertEqual(report["counts"]["mother_source"], 100)
        self.assertEqual(report["counts"]["downstream_released"], 97)
        self.assertEqual(report["counts"]["upstream_not_transferred"], 3)
        self.assertEqual(report["counts"]["downstream_timeout"], 1)
        self.assertEqual(report["counts"]["downstream_loss"], 1)
        self.assertEqual(report["detected_fraction_of_mother"], .95)
        self.assertEqual(report["detected_fraction_of_handoff"], 95/97)
        _, observed = _census(self.output)
        self.assertEqual([row["particle_id"] for row in observed], [*ids, *lost])

    def test_duplicate_terminal_rejected(self) -> None:
        self.log.write_text(self.text + _terminal(7, 1, 7600.57), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate terminal"):
            self._analyze()
        self.assertFalse(self.output.exists())

    def test_unknown_or_upstream_lost_id_rejected(self) -> None:
        for particle in (9, 200):
            with self.subTest(particle=particle):
                self.log.write_text(self.text + "\n" + _terminal(particle, -1, 7600.57), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Unknown downstream particle"):
                    self._analyze()

    def test_missing_terminal_rejected(self) -> None:
        self.log.write_text(self.text.replace(_terminal(7, 1, 7600.57), ""), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Missing downstream terminal"):
            self._analyze()

    def test_relative_solver_time_cannot_masquerade_as_absolute(self) -> None:
        self.log.write_text(self.text.replace("7600.51", "100"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Absolute event clock"):
            self._analyze()

    def test_duplicate_detector_and_detector_terminal_conflict_rejected(self) -> None:
        self.log.write_text(self.text.replace(_terminal(1, 1, 7600.51),
                                             _detector(1, 7600.51) + "\n" + _terminal(1, 1, 7600.51)), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate detector"):
            self._analyze()
        self.log.write_text(self.text.replace("splat=1", "splat=2", 1), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Detector and terminal"):
            self._analyze()

    def test_no_hits_and_single_hit_have_no_width(self) -> None:
        self.log.write_text("\n".join((_terminal(1, 2, 7600.51), _terminal(7, -1, 7600.57),
                                       "status,Fly completed. 2 splats")), encoding="utf-8")
        report = self._analyze()
        self.assertEqual(report["counts"]["detected"], 0)
        self.assertIsNone(report["absolute_arrival"]["mean"])
        self.assertIsNone(report["absolute_arrival"]["population_sigma"])
        one_output = self.root / "single_analysis"
        self.log.write_text("\n".join((_detector(1, 7600.51), _terminal(1, 1, 7600.51),
                                       _terminal(7, -1, 7600.57), "status,Fly completed. 2 splats")), encoding="utf-8")
        report = analyze_measured_component(self.log, self.source / "source_receipt.json", one_output)
        self.assertEqual(report["counts"]["detected"], 1)
        self.assertIsNone(report["absolute_arrival"]["population_sigma"])

    def test_source_byte_tamper_and_incomplete_fly_rejected(self) -> None:
        self.log.write_text(self.text.replace("status,Fly completed. 2 splats", ""), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Fly completion"):
            self._analyze()
        self.log.write_text(self.text, encoding="utf-8")
        path = self.source / "component_particle_state.csv"
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaises((ValueError, AssertionError)):
            self._analyze()


if __name__ == "__main__":
    unittest.main()

"""Synthetic measured-source diagnostics: complete evidence and headless figures."""
from __future__ import annotations
from tests.components.multi_reflection_tof.test_support.mr_geometry_inputs import pure_geometry_inputs

import csv
import json
import math
import os
import re
import sys
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import patch

from msplatform.execution.retention import file_record
from msplatform.io.mr_batch_trajectory import read_trajectory
from msplatform.contracts.particle_state import load_component_particle_state_csv
from tests.contracts.test_support.historical_measured_fixture import captured_measured_fixture
from msplatform.applications.mr_recorded_analysis import main, analyze_recorded_joint_flight
from functools import partial
from msplatform.results.mr_joint_output import open_joint_diagnostic_table, save_figure, write_joint_diagnostic_table
_save_figure = partial(save_figure, record_file=file_record)
from msplatform.analysis.mr_trajectory_diagnostics import prism_statistics, prism_rows, build_prism_figure, trajectory_lifetimes, snapshot_rows, snapshot_times
from msplatform.results.historical_joint_source import iter_trajectory_rows, validate_birth_clock_projection, read_design_reference
from msplatform.execution.retention import verify_record
_design_reference = partial(read_design_reference, verify=verify_record)


def _typed_joint_rows(directory, name, receipt="diagnostics_receipt.json"):
    with open_joint_diagnostic_table(file_record(directory / receipt, "required_evidence"),
                                     name, batch_size=3) as (schema, batches):
        return schema, [row for batch in batches for row in batch.to_pylist()]


class RecordedJointDiagnosticsTests(unittest.TestCase):
    def test_figure_export_preserves_names_dpi_records_and_closes(self) -> None:
        from matplotlib import pyplot as plt
        from PIL import Image
        from xml.etree import ElementTree

        figure, axis = plt.subplots(figsize=(2, 1))
        self.addCleanup(plt.close, figure)
        axis.plot([0, 1], [1, 0])
        metadata = {"schema_version": 1, "counts": {"mother": 3}}
        _save_figure(figure, self.root / "diagnostic.v1", metadata)
        with Image.open(self.root / "diagnostic.png") as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (360, 180))
            self.assertEqual(image.getpixel((0, 0)), (255, 255, 255, 255))
        svg = ElementTree.parse(self.root / "diagnostic.svg").getroot()
        self.assertEqual((svg.attrib["width"], svg.attrib["height"]), ("144pt", "72pt"))
        actual = json.loads((self.root / "diagnostic.metadata.json").read_text())
        self.assertEqual(actual, dict(metadata, figure_role="diagnostic.v1", figure_size_inches=[2, 1],
                                     dpi=180, outputs={ext: file_record(self.root / f"diagnostic.{ext}")
                                                       for ext in ("png", "svg")}))
        self.assertFalse(plt.fignum_exists(figure.number))

    def test_figure_export_failure_preserves_existing_files_and_closes(self) -> None:
        from matplotlib import pyplot as plt

        for failure in ("collision", "render", "metadata"):
            with self.subTest(failure=failure):
                directory = self.root / failure
                directory.mkdir()
                target = directory / "figure"
                figure, _ = plt.subplots(figsize=(2, 1))
                self.addCleanup(plt.close, figure)
                if failure == "collision":
                    protected = target.with_suffix(".svg")
                    protected.write_bytes(b"existing figure")
                    with self.assertRaises(FileExistsError):
                        _save_figure(figure, target, {})
                    self.assertEqual(protected.read_bytes(), b"existing figure")
                    self.assertFalse(target.with_suffix(".png").exists())
                elif failure == "render":
                    original = figure.savefig

                    def fail_svg(stream, **kwargs):
                        if kwargs.get("format") == "svg" or str(stream).endswith(".svg"):
                            raise OSError("render failure")
                        return original(stream, **kwargs)

                    with patch.object(figure, "savefig", side_effect=fail_svg), \
                         self.assertRaisesRegex(OSError, "render failure"):
                        _save_figure(figure, target, {})
                    self.assertEqual(list(directory.iterdir()), [])
                else:
                    with patch("msplatform.results.mr_joint_output._write",
                               side_effect=OSError("metadata failure")), \
                         self.assertRaisesRegex(OSError, "metadata failure"):
                        _save_figure(figure, target, {})
                    self.assertEqual({path.suffix for path in directory.iterdir()}, {".png", ".svg"})
                self.assertFalse(target.with_suffix(".metadata.json").exists())
                self.assertFalse(plt.fignum_exists(figure.number))

    def setUp(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "measured_source"
        captured_measured_fixture(self.source)
        rows = load_component_particle_state_csv(self.source/'component_particle_state.csv').rows
        # Synthetic log coordinates reproduce the inverse of the captured
        # registered frame; no source producer or native flight is invoked.
        rows = [dict(row, position_y_mm=row['position_y_mm']+225) for row in rows]
        def write(path, value):
            path.write_text(json.dumps(value)+'\n', encoding='utf-8')
        producer = SimpleNamespace(rows=rows, _write=write)
        self.fixture = SimpleNamespace(fixture=producer)
        (self.root / "simion").mkdir()
        for name in ("events.csv", "samples.csv"):
            (self.root / "simion" / name).write_text(
                "particle_id,t_us,x_mm\n9,0,1\n9,21,2\n1,22,3\n", encoding="utf-8")
        self.manifest = self.root / "run_manifest.json"
        producer._write(self.manifest, {"inputs": {}, "outputs": [file_record(p) for p in (self.root / "simion").iterdir()]})
        # Synthetic wrapper binds the synthetic upstream logs; it is not a
        # captured producer manifest or evidence of a native run.
        component = self.root/'synthetic_component.json'
        producer._write(component, {'source_run':str(self.root), 'inputs':{'run_manifest.json':file_record(self.manifest)}})
        handoff = self.root/'synthetic_handoff.json'
        producer._write(handoff, {'inputs':{'component_receipt':file_record(component)}})
        receipt_path = self.source/'source_receipt.json'
        captured_receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
        captured_receipt['inputs']['handoff_receipt'] = file_record(handoff)
        producer._write(receipt_path, captured_receipt)
        policy = dict(schema_version=1, mode="fixed_interval", interval_us=.1,
                      retention_class="solver_review", reason="synthetic evidence test", output_budget_bytes=2000000)
        contract = self.root / "contract.json"
        producer._write(contract, {"coordinate_system": {"frame_id": "mr_frame.v2"}, "simion": {"trajectory_recording": policy}})
        point = self.root / "operating_point.lua"
        point.write_text("return {}\n", encoding="utf-8")
        reference = self.root / "reference_materialization.json"
        producer._write(reference, {"target_low_field_tangent_ratio_vy_over_vz": .035,
                                    "target_nominal_injection_angle_degrees": math.degrees(math.atan(.035)),
                                    "target_positive_mirror_turn_y_mm": 0,
                                    "p2_low_field_reference_section": {"reference_plane_project_z_mm": 33,
                                         "transit_aperture_project_mm": {"x_mm": [-2, 2], "y_mm": [-32, 3]}}})
        self.preparation = self.root / "prepared_joint_trial.json"
        source = json.loads((self.source / "source_receipt.json").read_text())
        self.prepared = dict(schema_version=1, role="mrtof_prepared_joint_trial", measured_source_directory=str(self.source),
                             source_receipt=file_record(self.source / "source_receipt.json"),
                             trajectory_contract=file_record(contract), operating_point=file_record(point),
                             reference_materialization=file_record(reference), trajectory_recording=policy,
                             expected_particle_ids=[1, 7], mother_particle_count=3,
                             solver_epoch_instrument_time_us=source["solver_epoch_instrument_time_us"])
        binding_path = self.root / "field_binding.json"
        producer._write(binding_path, {"fixture": "native geometry is mocked; no PA is read"})
        self.prepared["field_binding"] = file_record(binding_path)
        geometry = {key: [] for key in ("mirror_electrodes", "mirror_slot", "mirror_inner_shield_slot",
                    "mirror_ground_shields", "mirror_e_closures", "stripe_electrodes", "stripe_slot",
                    "central_ground_electrodes", "central_ground_slots", "prism_electrodes", "prism_ground_shields")}
        geometry["frame_id"] = "mr_frame.v2"
        binding_mock = patch("msplatform.applications.mr_recorded_analysis.load_binding",
                             return_value=dict(geometry=geometry, refinement_windows=[]))
        binding_mock.start()
        self.binding_mock = binding_mock
        self.addCleanup(binding_mock.stop)
        producer._write(self.preparation, self.prepared)
        self.log = self.root / "merged.log"
        self.original_lines = []
        for row in producer.rows:
            particle, birth = row["particle_id"], row["instrument_time_us"]
            for phase, t in (("birth", birth), ("step", birth+1), ("terminal", birth+2)):
                position = (row["position_x_mm"], row["position_y_mm"]-225, row["position_z_mm"])
                velocity = tuple(row[f"velocity_{axis}_m_s"]/1000 for axis in "xyz")
                if phase == "terminal":
                    position, velocity = (.1, -10, 33), (.05, .1, 37.8)
                self.original_lines.append(f"MRTOF_TRAJECTORY ion={particle} phase={phase} t_us={t:.17g} " +
                    " ".join(f"{key}={value:.17g}" for key, value in zip(("x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"), (*position, *velocity))))
            self.original_lines.extend((
                f"MRTOF_EVENT prism_pass ion={particle} n=1 t_us={birth+.5:.12g} x_mm=.1 y_mm=-50 z_mm=-101 vx_mm_us=.05 vy_mm_us=.1 vz_mm_us=-37.8",
                f"MRTOF_EVENT p2_low_field_crossing ion={particle} t_us={birth+1:.12g} x_mm=.1 y_mm=-10 z_mm=33 vx_mm_us=.05 vy_mm_us={.1 if particle==1 else -.1} vz_mm_us=37.8 inside_aperture={1 if particle==1 else 0} direction_ok={1 if particle==1 else 0}"))
            if particle == 1:
                self.original_lines.append(f"MRTOF_EVENT detector ion=1 t_us={birth+2:.12g} x_mm=.1 y_mm=-10 z_mm=33")
            self.original_lines.append(f"MRTOF_EVENT terminal ion={particle} splat={1 if particle==1 else -1} t_us={birth+2:.12g} x_mm=.1 y_mm=-10 z_mm=33 vx_mm_us=.05 vy_mm_us=.1 vz_mm_us=37.8 turns=49 central_crossings=49")
        self.original_lines.append("status,Fly completed. 2 splats")
        self.log.write_text("\n".join(self.original_lines)+"\n", encoding="utf-8")
        self.output = self.root / "diagnostics"

    @unittest.skipUnless(os.environ.get("SIMULATION_VERIFY_REAL_JOINT_ANALYSIS") == "1",
                         "explicit retained native-97 post-hoc verification")
    def test_retained_native_97_results_analyze_when_exact_pa_paths_are_unavailable(self):
        from msplatform.applications.static_field_binding import load_binding, verify_joint_asset_records
        self.binding_mock.stop()
        retained = Path(__file__).resolve().parents[5] / "artifacts/projects/instrument_assembly/runs/20261025_093701__sim__simion__ip-mr-joint-841cccc2"
        preparation = retained / "results/prepared_joint_trial.json"
        if not preparation.is_file():
            self.skipTest("explicit retained native-97 run is unavailable")
        prepared = json.loads(preparation.read_text())
        binding = load_binding(Path(prepared["field_binding"]["path"]))
        payloads = {str(Path(level["sources"][name]).resolve()).casefold()
                    for level in [binding, *binding["refinement_windows"]]
                    for name in ("scalar_pa", "surface") if level["sources"].get(name)}
        for instance in binding["instances"]:
            payloads.add(str(Path(instance["pa_path"]).resolve()).casefold())
            payloads.add(str(Path(str(instance["pa_path"])+"-surf").resolve()).casefold())
        original_open, original_stat = Path.open, Path.stat
        retained_root = str(retained.resolve()).casefold()
        def unavailable_stat(path, *args, **kwargs):
            if str(path).casefold() in payloads:
                raise FileNotFoundError("Exact PA availability fault injection: " + str(path))
            return original_stat(path, *args, **kwargs)
        def readonly_inputs(path, mode="r", *args, **kwargs):
            if str(path).casefold() in payloads:
                raise FileNotFoundError("Exact PA availability fault injection: " + str(path))
            if str(path).casefold().startswith(retained_root) and any(flag in mode for flag in "wax+"):
                raise AssertionError("Retained native results must stay read-only")
            return original_open(path, mode, *args, **kwargs)
        prior = json.loads((retained / "results/diagnostics/diagnostics_receipt.json").read_text())
        output = self.root / "retained_97_analysis_without_fields"
        with patch.object(Path, "stat", unavailable_stat), patch.object(Path, "open", readonly_inputs):
            result = analyze_recorded_joint_flight(preparation, retained / "logs/native_two_prism_flight.log", output)
            with self.assertRaises((ValueError, AssertionError, FileNotFoundError)):
                verify_joint_asset_records(binding)
        self.assertEqual(result["counts"], prior["counts"])
        from pyarrow.types import is_floating, is_integer
        for name in ("prism_phase_space", "timed_spatial_clouds"):
            historic = retained / "results/diagnostics" / (name + ".csv")
            original = historic.read_bytes()
            schema, actual = _typed_joint_rows(output, name)
            with historic.open(newline="") as stream:
                reader = csv.DictReader(stream)
                self.assertEqual(reader.fieldnames, schema.names)
                expected = [{field.name: (None if not row[field.name] else
                    int(float(row[field.name])) if field.name in {"inside_aperture", "direction_ok"} else
                    int(row[field.name]) if is_integer(field.type) else
                    float(row[field.name]) if is_floating(field.type) else row[field.name])
                    for field in schema} for row in reader]
            self.assertEqual(actual, expected)
            self.assertEqual(historic.read_bytes(), original)
            self.assertFalse((output / historic.name).exists())

    def _prepare_sealed_native_binding(self):
        from tests.components.multi_reflection_tof.analysis.test_static_field_binding import IonProcessorNativeBindingTest
        from msplatform.adapters.simion.standalone_pa_composition import PaHeader
        self.binding_mock.stop()
        fields = self.root / "tiny_fields"
        fields.mkdir()
        helper = IonProcessorNativeBindingTest()
        descriptor, binding_path, owner = helper.fixture(fields, detector_box=[0,0,0,1,1,1])
        from msplatform.components.multi_reflection_tof.resolved_geometry import resolve_geometry
        from msplatform.inputs.mr_physical_model import read_current_physical_model
        # Real complete provider solids support the actual loss classifier. Only
        # this synthetic binding's frame label and IP placeholder are test-owned;
        # the tiny fields do not claim a solve of this full physical analyzer.
        geometry = resolve_geometry(read_current_physical_model(Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document, **pure_geometry_inputs(read_current_physical_model(Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document))
        geometry.pop("accelerator_component_layout", None)
        geometry.pop("accelerator_component_geometry", None)
        geometry.update(frame_id="mr_frame.v2", ion_processor_electrodes=[])
        (fields / "assembly_geometry.json").write_text(json.dumps(geometry))
        receipt_path = fields / "replacement.json"
        receipt = json.loads(receipt_path.read_text())
        receipt["assembly_coordinate_transform"]["to_frame_id"] = "mr_frame.v2"
        receipt_path.write_text(json.dumps(receipt))
        replacement = helper.record(receipt_path)
        design_owner = fields / "design_manifest.json"
        design_owner.write_text(json.dumps(dict(status="success", outputs=[helper.record(path) for path in
            (receipt_path, fields / "point.json", fields / "assembly_geometry.json")])))
        for level in [descriptor["parent"], *descriptor["refinement_windows"]]:
            Path(level["geometry_authority_path"]).write_text(json.dumps(geometry))
            authority_path = Path(level["voltage_authority_path"])
            authority = json.loads(authority_path.read_text())
            authority["assembly"].update(ion_processor_registration=receipt["assembly_coordinate_transform"],
                detector=geometry["detector"], replacement_assembly=replacement,
                replacement_assembly_manifest=helper.record(design_owner))
            authority_path.write_text(json.dumps(authority))
            grid = level["grid"]
            header = PaHeader(-2,1,100000,*grid["dimensions"],1,*grid["pitch_mm"])
            Path(level["pa_path"]).write_bytes(header.pack()+b"\0"*(header.node_count*8))
        for instance in descriptor["instances"][1:]:
            header = PaHeader(-2,1,100000,3,3,3,1,1,1,1)
            Path(instance["pa_path"]).write_bytes(header.pack()+b"\0"*(header.node_count*8))
        descriptor["replacement_assembly"] = replacement
        binding_path.write_text(json.dumps(descriptor))
        helper.seal(fields, owner)
        self.prepared["field_binding"] = file_record(binding_path)
        self.preparation.write_text(json.dumps(self.prepared))
        return fields, binding_path

    def test_actual_sealed_native_metadata_analyzes_without_pa_and_native_use_refuses(self):
        from msplatform.applications.static_field_binding import load_binding, verify_joint_asset_records
        fields, binding_path = self._prepare_sealed_native_binding()
        metadata = load_binding(binding_path)
        verify_joint_asset_records(metadata)
        before = self.log.read_bytes()
        expected = analyze_recorded_joint_flight(self.preparation, self.log, self.output)
        scientific = {name: (self.output / name).read_bytes() for name in ("prism_phase_space.parquet", "timed_spatial_clouds.parquet")}
        payloads = [path for path in fields.rglob("*") if path.is_file() and path.name.endswith((".pa", ".pa-surf"))]
        for path in payloads:
            path.rename(path.with_name(path.name+".unavailable"))
        metadata_after = load_binding(binding_path)
        self.assertEqual(metadata_after, metadata)
        actual_dir = self.root / "analysis_without_fields"
        actual = analyze_recorded_joint_flight(self.preparation, self.log, actual_dir)
        self.assertEqual(actual["counts"], expected["counts"])
        for name, content in scientific.items():
            self.assertEqual((actual_dir / name).read_bytes(), content)
        self.assertEqual(self.log.read_bytes(), before)
        with self.assertRaises((ValueError, AssertionError)):
            verify_joint_asset_records(metadata_after)

    def test_loss_evidence_preserves_neighboring_native_csv_ids(self) -> None:
        from msplatform.results.historical_joint_source import write_loss_evidence

        lower = 2**53
        upper = lower + 1
        native_csv = self.root / "precise_loss.csv"
        native_csv.write_text(f"ion,kind\n{lower},neighbor\n9.007199254740993e15,terminal\n", encoding="utf-8")
        before = native_csv.read_bytes()
        source = json.loads((self.source / "source_receipt.json").read_bytes())
        census = [{"particle_id": particle, "downstream_status": "loss"} for particle in (lower, upper)]
        target = self.root / "precise_losses"
        result = write_loss_evidence(self.log, target, census, source,
            scientific_event_output={"events_path": str(native_csv)}, verify=verify_record, record_file=file_record)
        self.assertEqual(result["raw_record_counts"], {lower: 1, upper: 1})
        upper_evidence = json.loads((target / f"particle_{upper}.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(upper_evidence["fields"]["kind"], "terminal")
        self.assertEqual(native_csv.read_bytes(), before)
        native_csv.write_text("ion,kind\n2.5,terminal\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "invalid_particle_id_or_time"):
            write_loss_evidence(self.log, self.root / "invalid_losses", census, source,
                scientific_event_output={"events_path": str(native_csv)}, verify=verify_record, record_file=file_record)

    def test_explicit_nested_export_cannot_write_into_standalone_joint_publication(self) -> None:
        from msplatform.applications.results_export import export_csv

        outside = Path(self.enterContext(TemporaryDirectory(prefix="mr_joint_nested_export_")))
        publication = outside / "diagnostics"
        analyze_recorded_joint_flight(self.preparation, self.log, publication)
        nested_receipt = publication / "population" / "analysis_receipt.json"
        forbidden = publication / "not_a_default_output.csv"
        with self.assertRaisesRegex(ValueError, "outside published directories"):
            export_csv("mr-recorded-joint-diagnostics", nested_receipt, forbidden, table="particle_census")
        self.assertFalse(forbidden.exists())
        explicit = outside / "explicit_population.csv"
        export_csv("mr-recorded-joint-diagnostics", nested_receipt, explicit, table="particle_census")
        self.assertTrue(explicit.is_file())

    def test_full_pipeline_preserves_mother_raw_branches_losses_and_figures(self) -> None:
        before = self.log.read_bytes()
        result = analyze_recorded_joint_flight(self.preparation, self.log, self.output)
        self.assertEqual(result["role"], "mrtof_recorded_joint_diagnostics")
        self.assertEqual(result["schema_version"], 3)
        trajectory = result["trajectory"]["trajectory_record"]
        self.assertEqual(Path(trajectory["path"]), self.output / "trajectory_samples.parquet")
        self.assertIn(Path(trajectory["path"]), {Path(record["path"]) for record in result["outputs"]})
        self.assertFalse((self.output / "trajectory_samples.csv").exists())
        rows = list(read_trajectory(trajectory))
        original = [dict(token.split("=", 1) for token in line.split()[1:]) for line in self.log.read_text().splitlines()
                    if line.startswith("MRTOF_TRAJECTORY ")]
        self.assertEqual(rows, [dict(ion=int(row["ion"]), phase=row["phase"],
            **{k: float(v) for k, v in row.items() if k not in {"ion", "phase"}}) for row in original])
        self.assertEqual(set(result["tables"]), {"prism_phase_space", "timed_spatial_clouds", "birth_clock_projection",
                         "loss_acceptance", "mirror_domain_samples", "mirror_x_boundary_crossings"})
        for path in self.output.glob("*.metadata.json"):
            self.assertEqual(json.loads(path.read_text())["role"], "mrtof_recorded_joint_diagnostic_figure")
        self.assertEqual(result["counts"]["mother_source"], 3)
        self.assertEqual(result["counts"]["detected"], 1)
        self.assertEqual(result["counts"]["downstream_loss"], 1)
        self.assertEqual(result["counts"]["upstream_not_transferred"], 1)
        population = self.output / "population"
        _, population_rows = _typed_joint_rows(population, "particle_census", "analysis_receipt.json")
        self.assertEqual([r["particle_id"] for r in population_rows], [1, 7, 9])
        self.assertFalse(list(population.glob("*.csv")))
        for name in ("analysis_receipt.json", "particle_census.parquet"):
            verify_record("joint population output", next(record for record in result["outputs"]
                          if Path(record["path"]) == population / name))
        self.assertEqual(result["prism_statistics"]["p2_fixed_plane"]["outside_aperture_ids"], [7])
        self.assertEqual(result["prism_statistics"]["p2_fixed_plane"]["missing_mother_particle_ids"], [9])
        self.assertEqual(len(list(self.output.glob("*.png"))), 4)
        self.assertEqual(len(list(self.output.glob("*.svg"))), 4)
        self.assertEqual(len(list(self.output.glob("*.metadata.json"))), 4)
        _, loss_rows = _typed_joint_rows(self.output, "loss_acceptance")
        self.assertEqual({r["particle_id"] for r in loss_rows}, {1, 7, 9})
        self.assertIsNone(loss_rows[2]["source_position_x_mm"])
        self.assertIsNone(loss_rows[2]["terminal_splat"])
        self.assertEqual([r["target_phase_event_count"] for r in loss_rows], [0, 0, 0])
        self.assertEqual(result["loss_acceptance"]["group_counts"],
                         {"detected": 1, "early_contact": 1, "not_transferred": 1})
        verify_record("loss analysis producer", result["loss_acceptance"]["producer"])
        prism_schema, rows = _typed_joint_rows(self.output, "prism_phase_space")
        self.assertEqual({r["particle_id"] for r in rows}, {1, 7})
        metadata = json.loads(prism_schema.metadata[b"msplatform"])
        self.assertEqual(metadata["frame_id"], result["frame_id"])
        self.assertEqual(metadata["clock_epoch_id"], result["clock_epoch_id"])
        p2 = [r for r in rows if r["stage"] == "p2_fixed_plane"]
        self.assertEqual(len(p2), 2)
        self.assertTrue(any(r["inside_aperture"] == 0 for r in p2))
        self.assertTrue(any(r["inside_aperture"] is None for r in rows))
        self.assertLess(p2[1]["signed_yz_angle_deg"], 0)
        losses = self.output / "loss_evidence"
        down = [json.loads(line) for line in (losses / "particle_00007.jsonl").read_text().splitlines()]
        expected = [(i, line+"\n") for i, line in enumerate(self.original_lines, 1) if "ion=7 " in line]
        self.assertEqual([(r["line_number"], r["raw_line"]) for r in down], expected)
        self.assertEqual(len((losses / "particle_00009.jsonl").read_text().splitlines()), 4)
        _, snapshots = _typed_joint_rows(self.output, "timed_spatial_clouds")
        self.assertEqual(len(snapshots), result["snapshot_count"]*3)
        self.assertTrue(all(r["x_mm"] is None for r in snapshots if r["particle_id"] == 9))
        self.assertTrue(any(r["state"] == "not_yet_handed_off" for r in snapshots))
        for name in result["tables"]:
            self.assertFalse((self.output / (name + ".csv")).exists())
        self.assertEqual(before, self.log.read_bytes())

        from msplatform.applications.results_export import export_csv
        receipt = self.output / "diagnostics_receipt.json"
        receipt_record = file_record(receipt, "required_evidence")
        sidecars = {"birth_clock_projection.json": ("birth_clock_projection",),
                    "loss_acceptance_receipt.json": ("loss_acceptance", "mirror_domain_samples", "mirror_x_boundary_crossings")}
        protected = [receipt, *(self.output / name for name in sidecars),
                     *(self.output / (name + ".parquet") for name in result["tables"])]
        original_publication = {path: path.read_bytes() for path in protected}
        for sidecar, names in sidecars.items():
            document = json.loads((self.output / sidecar).read_text(encoding="utf-8"))
            self.assertEqual(document["schema_version"], 2)
            self.assertEqual(document["tables"], {name: result["tables"][name] for name in names})
            for name in names:
                self.assertEqual(_typed_joint_rows(self.output, name, sidecar), _typed_joint_rows(self.output, name))
        with self.assertRaisesRegex(ValueError, "not declared for this receipt"):
            _typed_joint_rows(self.output, "birth_clock_projection", "loss_acceptance_receipt.json")
        external = Path(self.enterContext(TemporaryDirectory(prefix="mr_joint_explicit_export_")))
        for name in result["tables"]:
            schema, expected = _typed_joint_rows(self.output, name)
            destination = external / (name + ".csv")
            export_csv("mr-recorded-joint-diagnostics", receipt_record, destination, table=name)
            with destination.open(newline="", encoding="utf-8") as stream:
                exported_rows = csv.DictReader(stream)
                self.assertEqual(exported_rows.fieldnames, schema.names)
                actual = list(exported_rows)
            self.assertEqual(actual, [{key: "" if value is None else str(value) for key, value in row.items()}
                                      for row in expected])
            exported = destination.read_bytes()
            with self.assertRaises((ValueError, FileExistsError)):
                export_csv("mr-recorded-joint-diagnostics", receipt_record, destination, table=name)
            self.assertEqual(destination.read_bytes(), exported)
            with self.assertRaises(ValueError):
                export_csv("mr-recorded-joint-diagnostics", receipt_record, self.output / destination.name, table=name)
            self.assertFalse((self.output / destination.name).exists())
        self.assertEqual(original_publication, {path: path.read_bytes() for path in protected})

        for name, authority in (("prism_phase_space", "diagnostics_receipt.json"),
                                ("loss_acceptance", "loss_acceptance_receipt.json"),
                                ("birth_clock_projection", "birth_clock_projection.json")):
            path = self.output / (name + ".parquet")
            original = path.read_bytes()
            path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
            try:
                if os.name == "nt":
                    with self.assertRaisesRegex(ValueError, "^guarded file SHA-256 does not match the file record$"):
                        _typed_joint_rows(self.output, name, authority)
                else:
                    with self.assertRaisesRegex(AssertionError, "^manifest guarded input SHA-256 changed: "):
                        _typed_joint_rows(self.output, name, authority)
            finally:
                path.write_bytes(original)

    def test_typed_joint_views_keep_empty_prism_and_int64_mother_ids(self):
        coordinates = dict.fromkeys(("x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"), "")
        row = dict(snapshot_index=0, snapshot_label="birth", instrument_time_us=3.75,
                   particle_id=2**53+1, state="upstream_not_transferred", **coordinates)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            context = dict(frame_id="test_frame", clock_epoch_id="test_clock")
            tables = {name: write_joint_diagnostic_table(root, name, rows, **context)
                      for name, rows in (("prism_phase_space", []), ("timed_spatial_clouds", [row]))}
            receipt = root / "diagnostics_receipt.json"
            document = dict(schema_version=2, role="mrtof_recorded_joint_diagnostics",
                            status="complete_recorded_diagnostics", tables=tables, **context)
            receipt.write_text(json.dumps(document), encoding="utf-8")
            self.assertEqual(_typed_joint_rows(root, "prism_phase_space")[1], [])
            self.assertEqual(_typed_joint_rows(root, "timed_spatial_clouds")[1],
                             [dict(row, **dict.fromkeys(coordinates))])
            tables["prism_phase_space"]["file"]["path"] = "../prism_phase_space.parquet"
            receipt.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "table path differs"):
                _typed_joint_rows(root, "prism_phase_space")

    def test_typed_mirror_observations_preserve_signed_brackets_and_unobserved_state(self):
        from msplatform.analysis.mr_trajectory_diagnostics import prepare_mirror_domain_rows

        particle = 2**53 + 1
        binding = dict(geometry={"mirror_electrodes": [{"box": [-2, -2, -9, 2, 2, -3]}]},
                       refinement_windows=[dict(name="fine_negative", active_box_mm=[[-1, 1], [-4, 4], [-12, -2]])])
        trace = (dict(ion=particle, t_us=t, x_mm=x, y_mm=0, z_mm=-6, vx_mm_us=.1, vy_mm_us=.2, vz_mm_us=40)
                 for t, x in ((1, .5), (2, 1.2), (3, -1.3)))
        domains, crossings, _ = prepare_mirror_domain_rows(trace, binding, {particle, particle + 1},
                                                            {particle: dict(t_us=3)})
        names_and_rows = {"loss_acceptance": [], "mirror_domain_samples": domains, "mirror_x_boundary_crossings": crossings}
        context = dict(frame_id="mr_frame", clock_epoch_id="mr_clock")
        tables = {name: write_joint_diagnostic_table(self.root, name, rows, **context) for name, rows in names_and_rows.items()}
        sidecar = "loss_acceptance_receipt.json"
        (self.root / sidecar).write_text(json.dumps(dict(schema_version=2, role="mrtof_recorded_loss_acceptance_diagnostics",
                                                         tables=tables, **context)), encoding="utf-8")
        _, result = _typed_joint_rows(self.root, "mirror_x_boundary_crossings", sidecar)
        self.assertEqual([row["boundary_x_mm"] for row in result], [1.0, -1.0, 1.0])
        self.assertEqual([row["particle_id"] for row in result], [particle] * 3)
        self.assertTrue(all(row["first_negative_mirror_pass"] is True for row in result))
        self.assertEqual([(row["before_t_us"], row["after_t_us"]) for row in result], [(1., 2.), (2., 3.), (2., 3.)])
        _, result = _typed_joint_rows(self.root, "mirror_domain_samples", sidecar)
        self.assertEqual([row["sample_count"] for row in result], [3, 3, 0, 0])
        self.assertEqual([row["maximum_abs_x_mm"] for row in result], [1.3, 1.3, None, None])
        with self.assertRaisesRegex(ValueError, "not Boolean"):
            write_joint_diagnostic_table(self.root, "mirror_x_boundary_crossings",
                                         [dict(crossings[0], first_negative_mirror_pass=2)], **context)

    def test_missing_or_changed_native_binding_fails_before_output(self) -> None:
        binding = self.prepared["field_binding"]
        for mode in ("missing", "changed"):
            with self.subTest(mode=mode):
                value = dict(self.prepared)
                if mode == "missing":
                    del value["field_binding"]
                else:
                    value["field_binding"] = dict(binding, sha256="0"*64)
                self.preparation.write_text(json.dumps(value))
                output = self.root / ("rejected_binding_"+mode)
                with self.assertRaises((KeyError, ValueError, AssertionError)):
                    analyze_recorded_joint_flight(self.preparation, self.log, output)
                self.assertFalse(output.exists())

    def test_posthoc_contract_changes_only_peak_and_keeps_native_inputs(self) -> None:
        import copy
        from msplatform.analysis.peak_metrics import AnalysisSettings
        contract_path = self.root / "contract.json"
        original = json.loads(contract_path.read_text())
        original["simion"].update(default_trajectory_profile_id="fixture",
            trajectory_profiles=dict(fixture=dict(trajectory_quality=3, maximum_step_us=.002, purpose="fixture")))
        original["simion"]["numerical_profiles"] = dict(native_static_field=dict(refine=dict(
            convergence_v=1e-5, skipped_point=False)))
        original["peak_analysis"] = dict(method_id="common_gaussian_kde_time_v1",
            resolution_definition="mean_tof_us/(2*direct_fwhm_tof_us)",
            time_basis="instrument_arrival_us_from_common_zero_birth", settings=vars(AnalysisSettings()))
        contract_path.write_text(json.dumps(original))
        self.prepared["trajectory_contract"] = file_record(contract_path)
        self.preparation.write_text(json.dumps(self.prepared))
        before = {p: p.read_bytes() for p in (self.log, self.preparation, contract_path)}
        with self.assertRaisesRegex(ValueError, "Unsupported measured detector peak"):
            analyze_recorded_joint_flight(self.preparation, self.log, self.output)
        self.assertFalse(self.output.exists())
        source = json.loads((self.source / "source_receipt.json").read_text())
        timing = self.root / "native_timing.json"
        timing.write_text(json.dumps(dict(schema_version=1, role="native_electrode_timing", pulse_start_us=7500)))
        replacement = copy.deepcopy(original)
        replacement["peak_analysis"].update(method_id="common_gaussian_kde_time_v2",
            time_basis="instrument_arrival_minus_common_extraction_pulse_us",
            common_time_reference=dict(clock_epoch_id=source["clock_epoch_id"], timing=file_record(timing), field="pulse_start_us"))
        authored = self.root / "analysis_contract.json"
        for mode in ("physics", "recording", "step", "refine", "refine_equal_integer", "settings", "timing_identity"):
            changed = copy.deepcopy(replacement)
            if mode == "physics":
                changed["coordinate_system"]["frame_id"] = "wrong"
            elif mode == "recording":
                changed["simion"]["trajectory_recording"]["interval_us"] *= 2
            elif mode == "step":
                changed["simion"]["trajectory_profiles"]["fixture"]["maximum_step_us"] *= 2
            elif mode == "refine":
                changed["simion"]["numerical_profiles"]["native_static_field"]["refine"]["skipped_point"] = True
            elif mode == "refine_equal_integer":
                changed["simion"]["numerical_profiles"]["native_static_field"]["refine"]["skipped_point"] = 0
            elif mode == "settings":
                changed["peak_analysis"]["settings"]["grid_points"] += 2
            else:
                changed["peak_analysis"]["common_time_reference"]["timing"]["sha256"] = "0" * 64
            authored.write_text(json.dumps(changed))
            with self.subTest(mode=mode), self.assertRaises((ValueError, AssertionError)):
                analyze_recorded_joint_flight(self.preparation, self.log, self.output, analysis_contract=authored)
            self.assertFalse(self.output.exists())
        for key, section, bad_value, message in (
            ("skipped_point", "numerical_profiles", 0, "skipped_point must be Boolean"),
            ("maximum_step_us", "trajectory_profiles", True, "must be a numeric integration bound"),
            ("time_basis", "peak_analysis", "unknown", "must retain the declared method, time basis and settings"),
        ):
            old, requested = copy.deepcopy((original, replacement))
            if section == "peak_analysis":
                old[section][key] = bad_value
            else:
                for value in (old, requested):
                    profiles = value["simion"][section]
                    authority = profiles["native_static_field"]["refine"] if key == "skipped_point" else profiles["fixture"]
                    authority[key] = bad_value
            contract_path.write_text(json.dumps(old))
            self.prepared["trajectory_contract"] = file_record(contract_path)
            self.preparation.write_text(json.dumps(self.prepared))
            authored.write_text(json.dumps(requested))
            with self.subTest(invalid_authority=key), self.assertRaisesRegex(ValueError, message):
                analyze_recorded_joint_flight(self.preparation, self.log, self.output, analysis_contract=authored)
            self.assertFalse(self.output.exists())
        contract_path.write_bytes(before[contract_path])
        self.prepared["trajectory_contract"] = file_record(contract_path)
        self.preparation.write_bytes(before[self.preparation])
        authored.write_text(json.dumps(replacement))
        # Initialize Windows dependency platform/font discovery before auditing analysis.
        import platform
        from matplotlib import font_manager
        platform.machine()
        font_manager.findfont("DejaVu Sans")
        # Offline analysis uses explicit producer/input records, with no process.
        with patch("subprocess.run", side_effect=AssertionError("Offline analysis must not spawn processes")):
            result = analyze_recorded_joint_flight(self.preparation, self.log, self.output, analysis_contract=authored)
        self.assertEqual(result["counts"]["mother_source"], 3)
        self.assertEqual(result["analysis_contract_provenance"]["change"]["change_kind"],
                         "measured_detector_peak_method_upgrade")
        self.assertEqual(result["analysis_contract_provenance"]["contract"], file_record(authored))
        self.assertEqual(result["analysis_contract_provenance"]["original_trajectory_contract"], self.prepared["trajectory_contract"])
        self.assertEqual(result["detector_peak"]["common_time_reference"]["resolved_pulse_start_us"], 7500)
        self.assertTrue(all(p.read_bytes() == content for p, content in before.items()))
        # A current method can also shift its time reference without being upgraded.
        # Relative timing records belong to the author's contract directory.
        original["peak_analysis"]["method_id"] = "common_gaussian_kde_time_v2"
        contract_path.write_text(json.dumps(original))
        self.prepared["trajectory_contract"] = file_record(contract_path)
        self.preparation.write_text(json.dumps(self.prepared))
        before.update({p: p.read_bytes() for p in (self.preparation, contract_path)})
        replacement["peak_analysis"]["common_time_reference"]["timing"]["path"] = timing.name
        authored.write_text(json.dumps(replacement))
        relative_output = self.root / "relative_timing_analysis"
        self.assertEqual(main(["--preparation", str(self.preparation), "--log", str(self.log),
                               "--output", str(relative_output), "--analysis-contract", str(authored),
                               "--historical-log-read-only"]), 0)
        relative = json.loads((relative_output / "diagnostics_receipt.json").read_text())
        self.assertEqual(relative["analysis_contract_provenance"]["change"]["change_kind"],
                         "measured_detector_common_pulse_reference")
        self.assertEqual(relative["counts"], result["counts"])
        self.assertEqual(relative["detector_peak"]["common_time_reference"]["resolved_pulse_start_us"], 7500)
        self.assertTrue(all(p.read_bytes() == content for p, content in before.items()))

    def test_current_cli_is_direct_and_old_module_and_subcommand_are_absent(self) -> None:
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[4] / "src")}
        current = subprocess.run([sys.executable, "-B", "-m", "msplatform.applications.mr_recorded_analysis", "--help"],
            cwd=self.root, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(current.returncode, 0, current.stdout + current.stderr)
        self.assertIn("--preparation", current.stdout)
        self.assertNotIn("analyze-joint", current.stdout)
        retired = subprocess.run([sys.executable, "-B", "-m", "msplatform.workflows.historical_joint_analysis", "--help"],
            cwd=self.root, env=env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(retired.returncode, 0)
        self.assertIn("ModuleNotFoundError: No module named 'msplatform.workflows'", retired.stderr)
        output = self.root / "old_cli_output"
        old_shape = subprocess.run([sys.executable, "-B", "-m", "msplatform.applications.mr_recorded_analysis",
            "analyze-joint", "--preparation", str(self.preparation), "--log", str(self.log), "--output", str(output)],
            cwd=self.root, env=env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(old_shape.returncode, 0)
        self.assertIn("unrecognized arguments: analyze-joint", old_shape.stderr)
        self.assertFalse(output.exists())

    def test_direct_joint_output_cannot_write_below_original_run(self) -> None:
        (self.root / "run_manifest.json").write_text(json.dumps(dict(status="failed")))
        output = self.root / "new_diagnostics"
        before = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        with self.assertRaisesRegex(ValueError, "outside original run and source"):
            analyze_recorded_joint_flight(self.preparation, self.log, output)
        self.assertFalse(output.exists())
        self.assertEqual({path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}, before)

    def test_cli_forwards_explicit_analysis_contract_to_same_analyzer(self) -> None:
        override = self.root / "analysis.json"
        output = self.root / "output"
        with patch.object(sys, "argv", ["mr_recorded_analysis", "--preparation", str(self.preparation),
                 "--log", str(self.log), "--output", str(output), "--analysis-contract", str(override)]), \
             patch("msplatform.applications.mr_recorded_analysis.analyze_recorded_joint_flight") as analyze:
            self.assertEqual(main(), 0)
        analyze.assert_called_once_with(self.preparation, self.log, output,
            merge_receipt=self.preparation.parent / "batch_log_merge_receipt.json", analysis_contract=override)

    def test_cli_requires_explicit_historical_inline_log(self) -> None:
        self._prepare_sealed_native_binding()
        self._prepare_completed_source_batches()
        output = self.root / "historical_cli_output"
        args = ["--preparation", str(self.preparation), "--log", str(self.log), "--output", str(output)]
        with self.assertRaises(FileNotFoundError):
            main(args)
        self.assertFalse(output.exists())
        self.assertEqual(main([*args, "--historical-log-read-only"]), 0)
        self.assertTrue((output / "diagnostics_receipt.json").is_file())
        structured_log = self.root / "structured.log"
        structured_log.write_text("status,Fly completed. 2 splats\n", encoding="utf-8")
        rejected = self.root / "structured_without_receipt"
        with self.assertRaisesRegex(ValueError, "inline event and trajectory"):
            main(["--preparation", str(self.preparation), "--log", str(structured_log),
                  "--output", str(rejected), "--historical-log-read-only"])
        self.assertFalse(rejected.exists())

    def _structured_trajectory_receipt(self, *, typed):
        """Construct sealed measured-source inputs, not a new legacy batch run."""
        from msplatform.io.mr_event_wire import parse_events
        from msplatform.io.mr_batch_trajectory import COLUMNS, write_trajectory

        pairs = self._prepare_completed_source_batches()
        batches = [dict(log=file_record(log), batch_receipt=file_record(receipt),
            fly2=json.loads(receipt.read_text(encoding="utf-8"))["outputs"]["source"]) for log, receipt in pairs]
        events = parse_events("\n".join(self.original_lines))
        event_path = self.root / "retained-events.csv"
        columns = list(dict.fromkeys(key for event in events for key in event))
        with event_path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            writer.writerows(events)
        rows = [dict(token.split("=", 1) for token in line.split()[1:]) for line in self.original_lines
                if line.startswith("MRTOF_TRAJECTORY ")]
        if typed:
            trajectory_path = self.root / "retained-trajectory.parquet"
            record = write_trajectory(trajectory_path,
                (dict(ion=int(row["ion"]), phase=row["phase"],
                    **{k: float(v) for k, v in row.items() if k not in {"ion", "phase"}}) for row in rows),
                expected_ids={1, 7})
        else:
            trajectory_path = self.root / "retained-trajectory.csv"
            with trajectory_path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=COLUMNS)
                writer.writeheader()
                writer.writerows(rows)
            record = file_record(trajectory_path)
        self.log.write_text("status,Fly completed. 2 splats\n", encoding="utf-8")
        receipt = self.preparation.parent / "batch_log_merge_receipt.json"
        receipt.write_text(json.dumps(dict(schema_version=1, role="mrtof_measured_batch_log_merge",
            status="success", all_batch_losses_retained=True, id_rebasing_applied=False,
            original_particle_ids=[1, 7], particle_count=2, mother_particle_count=3,
            solver_epoch_instrument_time_us=self.prepared["solver_epoch_instrument_time_us"],
            preparation=file_record(self.preparation), merged_log=file_record(self.log), batches=batches,
            scientific_event_output=dict(events_path=str(event_path), events_record=file_record(event_path),
                trajectory_path=str(trajectory_path), trajectory_record=record))), encoding="utf-8")
        return receipt, trajectory_path

    def test_frozen_csv_trajectory_is_borrowed_without_republication(self):
        receipt, source = self._structured_trajectory_receipt(typed=False)
        before = {path: path.read_bytes() for path in (receipt, source, self.log, self.preparation)}
        result = analyze_recorded_joint_flight(self.preparation, self.log, self.output, merge_receipt=receipt)
        self.assertEqual(result["trajectory"]["trajectory_csv"], str(source))
        self.assertEqual(result["trajectory"]["samples_per_particle"], {1: 3, 7: 3})
        self.assertFalse(list(self.output.glob("trajectory_samples.*")))
        self.assertNotIn(source, {Path(row["path"]) for row in result["outputs"]})
        self.assertEqual({path: path.read_bytes() for path in before}, before)

    def test_typed_trajectory_receipt_is_borrowed_without_csv_or_copy(self):
        receipt, source = self._structured_trajectory_receipt(typed=True)
        before = {path: path.read_bytes() for path in (receipt, source, self.log, self.preparation)}
        result = analyze_recorded_joint_flight(self.preparation, self.log, self.output, merge_receipt=receipt)
        trajectory = result["trajectory"]
        self.assertEqual(trajectory["schema_version"], 2)
        self.assertEqual(Path(trajectory["trajectory_record"]["path"]), source)
        self.assertEqual(trajectory["samples_per_particle"], {1: 3, 7: 3})
        self.assertEqual(result["counts"]["detected"], 1)
        self.assertFalse(list(self.output.glob("trajectory_samples.*")))
        self.assertNotIn(source, {Path(row["path"]) for row in result["outputs"]})
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        loss = [json.loads(row) for row in (self.output/'loss_evidence/particle_00007.jsonl').read_text(encoding='utf-8').splitlines()]
        states = [row for row in loss if row.get('source') == str(source)]
        self.assertEqual([row['row_number'] for row in states], [4, 5, 6])
        self.assertEqual([row['fields']['ion'] for row in states], [7, 7, 7])
        self.assertEqual([row['fields']['phase'] for row in states], ['birth', 'step', 'terminal'])
        self.assertTrue(all(row['source_format'] == 'mr_batch_trajectory_parquet_v1' for row in states))
        source.write_bytes(b"X" + source.read_bytes()[1:])
        failed = self.root / "bad_typed"
        with self.assertRaisesRegex((AssertionError, ValueError), "SHA-256"):
            analyze_recorded_joint_flight(self.preparation, self.log, failed, merge_receipt=receipt)
        self.assertFalse((failed / "diagnostics_receipt.json").exists())

    def test_cli_structured_batches_require_real_merge_receipt(self) -> None:
        receipt, _ = self._structured_trajectory_receipt(typed=True)
        receipt.unlink()
        rejected = self.root / "structured_missing_receipt"
        args = ["--preparation", str(self.preparation), "--log", str(self.log), "--output", str(rejected)]
        with self.assertRaises(FileNotFoundError):
            main(args)
        with self.assertRaisesRegex(ValueError, "inline event and trajectory"):
            main([*args, "--historical-log-read-only"])
        self.assertFalse(rejected.exists())

    def test_default_pipeline_transports_declared_peak_contract(self) -> None:
        from msplatform.analysis.peak_metrics import AnalysisSettings
        contract_path = self.root / "contract.json"
        contract = json.loads(contract_path.read_text())
        timing = self.root / "timing.json"
        timing.write_text(json.dumps(dict(schema_version=1, role="native_electrode_timing", pulse_start_us=7500)))
        source = json.loads((self.source / "source_receipt.json").read_text())
        contract["peak_analysis"] = dict(method_id="common_gaussian_kde_time_v2",
            resolution_definition="mean_tof_us/(2*direct_fwhm_tof_us)",
            time_basis="instrument_arrival_minus_common_extraction_pulse_us", settings=vars(AnalysisSettings()),
            common_time_reference=dict(clock_epoch_id=source["clock_epoch_id"], timing=file_record(timing), field="pulse_start_us"))
        contract_path.write_text(json.dumps(contract))
        self.prepared["trajectory_contract"] = file_record(contract_path)
        self.preparation.write_text(json.dumps(self.prepared))
        result = analyze_recorded_joint_flight(self.preparation, self.log, self.output)
        self.assertEqual(result["detector_peak"]["status"], "unavailable_fewer_than_three_hits")
        self.assertEqual(result["detector_peak"]["common_time_reference"]["resolved_pulse_start_us"], 7500)
        self.assertTrue((self.output / "population/detector_peak.png").is_file())
        self.assertTrue((self.output / "population/detector_peak_samples.parquet").is_file())

    def _prepare_completed_source_batches(self, *, structured=False):
        epoch = self.prepared["solver_epoch_instrument_time_us"]
        pairs = []
        for ordinal, particle in enumerate((1, 7), 1):
            directory = self.root / f"batch_{ordinal}"
            directory.mkdir()
            # Reader fixture only: these inert bytes are never sent to SIMION.
            row = next(row for row in load_component_particle_state_csv(self.source/'component_particle_state.csv').rows
                       if row['particle_id'] == particle)
            offset = row['instrument_time_us'] - epoch
            (directory/'joint.fly2').write_text(f'-- INERT TEST FIXTURE, never flown\ntob = {offset:.17g},\n', encoding='utf-8')
            receipt = dict(schema_version=1, role='mrtof_measured_source_batch', count=1,
                ordinal_min=ordinal, ordinal_max=ordinal, original_particle_ids=[particle],
                solver_epoch_instrument_time_us=epoch, outputs={'source': file_record(directory/'joint.fly2')})
            receipt_path, log = directory / "batch_receipt.json", directory / "flight.log"
            receipt_path.write_text(json.dumps(receipt))
            lines = [re.sub(r"t_us=[^ ]+", f"t_us={epoch:.17g}", line)
                     if "phase=birth" in line else line
                     for line in self.original_lines if f"ion={particle} " in line]
            log.write_text("\n".join(lines)+"\nstatus,Fly completed. 1 splats\n")
            if structured:
                from msplatform.io.mr_event_wire import parse_events
                events = parse_events(log.read_text())
                event_path, trajectory_path = directory / "events.csv", directory / "trajectory.csv"
                columns = list(dict.fromkeys(key for event in events for key in event))
                with event_path.open("w", encoding="utf-8", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(events)
                columns = ("ion", "phase", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")
                rows = [dict(part.split("=", 1) for part in line.split()[1:])
                        for line in log.read_text().splitlines() if line.startswith("MRTOF_TRAJECTORY ")]
                with trajectory_path.open("w", encoding="utf-8", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(rows)
                log.write_text("status,Fly completed. 1 splats\n")
                receipt["scientific_event_output"] = dict(events_path=str(event_path), events_record=file_record(event_path),
                    trajectory_path=str(trajectory_path), trajectory_record=file_record(trajectory_path))
                receipt_path.write_text(json.dumps(receipt))
            pairs.append((log, receipt_path))
        return pairs

    def test_signed_angle_uses_full_quadrant_and_preserves_raw_repeats(self) -> None:
        source = self.fixture.fixture.rows[0]
        states = {1: source}
        base = dict(kind="p2_low_field_crossing", ion=1, t_us=7501, x_mm=0, y_mm=0, z_mm=33,
                    vx_mm_us=0, vy_mm_us=1, vz_mm_us=-1, inside_aperture=0, direction_ok=0)
        rows = prism_rows([base, dict(base, t_us=7502)], states)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["signed_yz_angle_deg"], 135)
        self.assertEqual([r["first_recorded_crossing"] for r in rows], [1, 0])
        self.assertAlmostEqual(rows[0]["K_per_charge_eV"], sum(rows[0][key+"_per_charge_eV"] for key in ("Ex", "Ey", "Ez")))

    def test_snapshot_no_extrapolation_and_lost_last_position_is_not_alive(self) -> None:
        path = self.root / "sample.csv"
        path.write_text("ion,phase,t_us,x_mm,y_mm,z_mm,vx_mm_us,vy_mm_us,vz_mm_us\n1,birth,9,0,0,0,1,0,0\n1,terminal,12,2,0,0,1,0,0\n", encoding="utf-8")
        lifetime = {1: {"birth": 10., "terminal": 12., "terminal_state": {key: float(key=="x_mm")*2 for key in ("x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")}}}
        chosen = snapshot_times(lifetime, [{"kind": "p2_low_field_crossing", "t_us": 11.}])
        self.assertEqual([(row["instrument_time_us"], row["label"]) for row in chosen],
                         [(10., "First measured birth"), (11., "Observed lifetime midpoint"),
                          (11., "P2 raw plane median"), (12., "Last terminal")])
        times = [{"label": str(t), "instrument_time_us": t} for t in (9., 11., 13.)]
        rows, gap = snapshot_rows(iter_trajectory_rows(path), lifetime, [{"particle_id": "1"}], {1: "loss"}, times)
        self.assertEqual([r["state"] for r in rows], ["not_yet_handed_off", "alive", "loss"])
        self.assertEqual([r["x_mm"] for r in rows], ["", 1., 2.])
        self.assertEqual(gap, 2)
        self.assertIn("1,birth,9,", path.read_text())  # Raw initialize clock is retained.

    def test_angle_statistics_do_not_average_reverse_beams_to_zero(self) -> None:
        source = self.fixture.fixture.rows[0]
        base = dict(kind="p2_low_field_crossing", ion=1, t_us=7501, x_mm=0, y_mm=0, z_mm=33,
                    vx_mm_us=0, vy_mm_us=.01, vz_mm_us=-1, inside_aperture=1, direction_ok=0)
        rows = prism_rows([base, dict(base, ion=7, vy_mm_us=-.01)], {1: source, 7: source})
        for row in rows:
            row.update(raw_signed_angle_difference_to_reference_deg="", positive_turn_y_difference_to_reference_mm="")
        result = prism_statistics(rows, {1, 7, 9})["p2_fixed_plane"]
        self.assertAlmostEqual(abs(result["signed_yz_circular_mean_deg"]), 180)
        self.assertEqual(result["nonpositive_vz_ids"], [1, 7])
        self.assertEqual(result["missing_mother_particle_ids"], [9])

    def test_missing_bound_target_is_explicit_and_figure_labels_are_english(self) -> None:
        self.assertIn("unavailable", _design_reference({}, self.root)["status"])
        design = _design_reference(self.prepared, self.root)
        figure, axes = build_prism_figure([], 3, design)
        self.addCleanup(lambda: __import__("matplotlib.pyplot", fromlist=["close"]).close(figure))
        self.assertEqual(axes.shape, (4, 2))
        self.assertIn("atan2", axes[1, 1].get_ylabel())
        self.assertTrue(axes[0, 1].patches)
        self.assertTrue(axes[1, 1].lines)

    def test_unknown_identity_and_tampered_preparation_rejected_before_output(self) -> None:
        value = dict(self.prepared, expected_particle_ids=[1, 99])
        self.fixture.fixture._write(self.preparation, value)
        with self.assertRaisesRegex(ValueError, "ID/clock/mother"):
            analyze_recorded_joint_flight(self.preparation, self.log, self.output)
        self.assertFalse(self.output.exists())

    def test_trajectory_terminal_must_match_actual_terminal_event(self) -> None:
        path = self.root / "terminal_mismatch.csv"
        path.write_text("ion,phase,t_us,x_mm,y_mm,z_mm,vx_mm_us,vy_mm_us,vz_mm_us\n1,birth,10,0,0,0,1,0,0\n1,terminal,11,2,0,0,1,0,0\n", encoding="utf-8")
        source = {1: {"instrument_time_us": "10", "position_x_mm": "0", "position_y_mm": "0", "position_z_mm": "0",
                      "velocity_x_m_s": "1000", "velocity_y_m_s": "0", "velocity_z_m_s": "0"}}
        terminal = {1: {"t_us": 11., "x_mm": 3., "y_mm": 0., "z_mm": 0., "vx_mm_us": 1., "vy_mm_us": 0., "vz_mm_us": 0.}}
        with self.assertRaisesRegex(ValueError, "terminal differs"):
            trajectory_lifetimes(iter_trajectory_rows(path), source, terminal)

    def test_initialize_zero_clock_projects_only_birth_in_full_pipeline(self) -> None:
        epoch = self.prepared["solver_epoch_instrument_time_us"]
        lines = []
        for line in self.log.read_text().splitlines():
            if line.startswith("MRTOF_TRAJECTORY") and "phase=birth" in line:
                import re
                line = re.sub(r"t_us=[^ ]+", f"t_us={epoch:.17g}", line)
            lines.append(line)
        self.log.write_text("\n".join(lines)+"\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "actual launched batch FLY2"):
            analyze_recorded_joint_flight(self.preparation, self.log, self.root / "rejected_without_launch_evidence")
        batch_receipt = self.root / "actual_batch_receipt.json"
        self.fixture.fixture._write(batch_receipt, dict(schema_version=1, role="mrtof_measured_source_batch",
            original_particle_ids=[1, 7], count=2, solver_epoch_instrument_time_us=epoch,
            outputs={"source": file_record(self.source / "source.fly2")}))
        self.prepared["completed_source_batches"] = [dict(batch_receipt=file_record(batch_receipt),
            fly2=file_record(self.source / "source.fly2"), log=file_record(self.log))]
        self.fixture.fixture._write(self.preparation, self.prepared)
        result = analyze_recorded_joint_flight(self.preparation, self.log, self.output)
        self.assertEqual(result["birth_clock_projection"]["projected_particle_ids"], [7])
        self.assertFalse(result["birth_clock_projection"]["raw_trajectory_csv_modified"])
        births = [row for row in read_trajectory(result["trajectory"]["trajectory_record"])
                  if row["phase"] == "birth"]
        self.assertEqual([row["t_us"] for row in births], [epoch, epoch])
        _, projected = _typed_joint_rows(self.output, "birth_clock_projection", "birth_clock_projection.json")
        self.assertEqual([row["particle_id"] for row in projected], [1, 7])
        self.assertEqual([row["raw_birth_time_us"] for row in projected], [epoch, epoch])
        self.assertEqual([row["birth_clock_projected"] for row in projected], [False, True])
        self.assertTrue(all(row["six_dimensional_state_exact"] for row in projected))
        self.assertGreater(projected[1]["canonical_birth_time_us"], epoch)
        self.assertFalse((self.output / "birth_clock_projection.csv").exists())

    def test_real_r05_initialize_clock_fixture_preserves_exact_6D_and_rejects_wrong_data(self) -> None:
        # Literal r05 ID1 rows, 20261016_200610 joint run; this regression is
        # self-contained and does not require historical artifacts in checkout.
        path = self.root / "r05_id1.csv"
        text = ("ion,phase,t_us,x_mm,y_mm,z_mm,vx_mm_us,vy_mm_us,vz_mm_us\n"
                "1,birth,7500.6336496307204,-0.046005478801127903,-54.356897566724996,0,0.213750156364789,0.18279108857989901,-40.130961605510699\n"
                "1,step,7500.7029782765412,-0.031982482087465354,-54.344887411366336,-2.636184518095293,0.21340927437750681,0.18279111858948449,-40.121508700683691\n"
                "1,terminal,7512.7064065971335,-2.5103975573863693,-33.898256896807105,-107.00000007015036,-0.011795142005426945,1.9079793421804718,40.077272571627141\n")
        path.write_text(text, encoding="utf-8")
        source = {1: dict(instrument_time_us="7500.63727401505", position_x_mm="-0.0460054788011279",
                         position_y_mm="-54.356897566724996", position_z_mm="0.0", velocity_x_m_s="213.750156364789",
                         velocity_y_m_s="182.791088579899", velocity_z_m_s="-40130.961605510696")}
        raw_terminal = list(csv.DictReader(text.splitlines()))[-1]
        terminal = {1: {key: float(f"{float(raw_terminal[key]):.12g}") for key in ("t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")}}
        result = trajectory_lifetimes(iter_trajectory_rows(path), source, terminal, initialization_epoch_us=7500.63364963072)
        self.assertEqual(result[1]["birth"], 7500.63727401505)
        self.assertEqual(result[1]["raw_birth_time_us"], 7500.63364963072)
        self.assertTrue(result[1]["six_dimensional_state_exact"])
        self.assertEqual(result[1]["first_subsequent_time_us"], 7500.7029782765412)
        self.assertEqual(path.read_text(), text)
        for changed, message in ((text.replace("-0.046005478801127903", "-0.046006"), "canonical 6D"),
                                 (text.replace("7500.6336496307204", "7500.6336506307204"), "neither canonical TOB"),
                                 (text.replace("7500.7029782765412", "7500.634"), "precedes canonical")):
            path.write_text(changed, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, message):
                trajectory_lifetimes(iter_trajectory_rows(path), source, terminal, initialization_epoch_us=7500.63364963072)

    def test_fly2_must_keep_real_non_simultaneous_birth_offsets(self) -> None:
        source_path = self.source / "source_receipt.json"
        source = json.loads(source_path.read_text())
        with (self.source / "component_particle_state.csv").open(newline="") as handle:
            states = {int(r["particle_id"]): r for r in csv.DictReader(handle)}
        result = validate_birth_clock_projection(source, states, self.source)
        self.assertEqual(result["verified_particle_count"], 2)
        fly_path = self.source / "source.fly2"
        import re
        fly_path.write_text(re.sub(r"\btob = [^,]+,", "tob = 0,", fly_path.read_text()), encoding="utf-8")
        source["outputs"]["source"] = file_record(fly_path)
        with self.assertRaisesRegex(ValueError, "birth offset differs"):
            validate_birth_clock_projection(source, states, self.source)


if __name__ == "__main__":
    unittest.main()

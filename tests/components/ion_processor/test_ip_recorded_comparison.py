"""Sealed inert three-mother records; no native producer or process is claimed."""
from __future__ import annotations

import copy
import csv
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications import ip_recorded_comparison as application
from msplatform.components.ion_processor.observation_contracts import derive_numerical_boundaries
from msplatform.execution.retention import file_record
from tests.components.ion_processor.test_geometry_comparison import source_fixture, write_json


def recorded_inputs(root: Path):
    """Current FileRecords around synthetic rows, never evidence of a native solve."""
    configuration = Path(__file__).resolve().parents[3]/"src/msplatform/components/ion_processor/config"
    cells, planned, selected = [], {}, {}
    for index, (length, lift) in enumerate(((80., 4000.), (61.5, 4000.), (80., 4480.), (61.5, 4480.))):
        run = root/("recorded-case-" + str(index))
        source_fixture(run, "flat")
        config = {name: json.loads((configuration/(name+".json")).read_text(encoding="utf-8"))
                  for name in ("baseline", "native_operating_point", "source", "numerics", "coordinate_transform",
                               "diagnostics", "field_diagnostics", "acceptance")}
        config["source"]["particle_count"] = 3
        config["baseline"]["geometry"]["lp_length_mm"] = length
        config["baseline"]["electric"]["lift_v"] = lift
        config["native_operating_point"]["lift_v"] = lift
        config.update(native_timing={"pulse_start_us": 1.}, source_profile="functional",
                      qualification="INERT_TEST_ROWS_NO_NATIVE_MEASUREMENT")
        config["diagnostics"].update(snapshots=[{"label": "source"}, {"label": "pre_extraction"}],
                                     max_extraction_bracket_us=.02)
        config["native_projection"] = application.recorded_native_projection(config)
        config["numerical_boundaries"] = derive_numerical_boundaries(config["native_projection"])
        write_json(run/"inputs/resolved_model.json", config)
        write_json(run/"inputs/diagnostics.json", config["diagnostics"])
        snapshots = run/"results/diagnostic_snapshots.csv"
        with snapshots.open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        for row in rows:
            row["snapshot"] = "pre_extraction"
        with snapshots.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
        write_json(run/"run_config.json", dict(project="ion_processor", mode="native_electrode_functional",
            run_id=run.name, inputs={}, test_only=True, qualification="INERT_RECORDS_NO_NATIVE_PROCESS"))
        files = [p for p in run.rglob("*") if p.is_file() and p.name != "run_manifest.json"]
        write_json(run/"run_manifest.json", dict(schema_version=2, role="simulation_run_manifest",
            project="ion_processor", mode="native_electrode_functional", run_id=run.name, status="success",
            test_only=True, qualification="INERT_RECORDS_NO_NATIVE_PROCESS", inputs={},
            run_config=file_record(run/"run_config.json"), outputs=[file_record(p) for p in files if p.name != "run_config.json"]))
        key = str(index)
        cells.append(dict(cell=key, run_id=run.name, lp_length_mm=length, lift_v=lift))
        planned[key] = str(run)
        selected[key] = file_record(run/"run_manifest.json")
    archive = root/"recorded-analysis"
    study = dict(schema_version=1, role="ion_processor_extraction_control_study", cells=cells,
        factor_A=dict(field="baseline.geometry.lp_length_mm", levels=[80., 61.5]),
        factor_B=dict(authority="baseline.electric.lift_v", derived_projection="native_operating_point.lift_v", levels=[4000., 4480.]),
        execution={"particle_count": 3}, stages=["birth", "pre_extraction", "exit_z0"], analysis={},
        test_only=True, qualification="HISTORICAL_METADATA_FIXTURE_NO_STUDY_PRODUCTION")
    contract = archive/"inputs/recorded_contract.json"
    write_json(contract, study)
    write_json(archive/"run_config.json", dict(project="ion_processor", mode="extraction_controlled_phase_space",
        run_id=archive.name, inputs={"study_contract": str(contract)}, parameters={"planned_runs": planned}))
    write_json(archive/"run_manifest.json", dict(schema_version=2, role="simulation_run_manifest",
        project="ion_processor", mode="extraction_controlled_phase_space", run_id=archive.name, status="success",
        test_only=True, qualification="INERT_ARCHIVED_METADATA_NO_SOLVER", run_config=file_record(archive/"run_config.json"),
        inputs={"study_contract": file_record(contract)}, outputs=[]))
    return file_record(archive/"run_manifest.json"), selected, study, archive


class RecordedComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="ip_recorded_comparison_")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_selected_sealed_sources_remain_held_and_original_bytes_unchanged(self):
        source, selected, _, archive = recorded_inputs(self.root)
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        original = application.build_comparison_figures
        def held_figures(*args):
            for path in (Path(source["path"]), archive/"inputs/recorded_contract.json",
                         Path(selected["0"]["path"]).parent/"simion/events.csv"):
                with self.assertRaises(PermissionError):
                    path.write_bytes(b"blocked")
            return original(*args)
        with patch.object(application, "build_comparison_figures", side_effect=held_figures):
            result = application.compare_recorded_extraction(source, source_manifests=selected,
                output_directory=self.root/"new-report/results")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["common_extracted_ids"], [1, 2])
        self.assertEqual(set(result["source_counts"].values()), {3})
        self.assertEqual(set(result["extracted_counts"].values()), {2})
        self.assertTrue((self.root/"new-report/summary.json").is_file())
        metadata = json.loads((self.root/"new-report/results/figure_manifest.json").read_text())
        self.assertEqual(set(metadata["implementation_sources"]),
                         {"analysis", "crossings", "decoder", "presentation", "physical_authority", "columns"})
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_unsealed_metadata_wrong_role_cross_source_and_source_output_alias_refuse(self):
        source, selected, _, archive = recorded_inputs(self.root)
        destination = self.root/"refused/results"
        for raw in (archive, {"path": source["path"]}):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                application.compare_recorded_extraction(raw, source_manifests=selected, output_directory=destination)
        changed = copy.deepcopy(selected);changed["0"] = selected["1"]
        with self.assertRaisesRegex(ValueError, "registered run identity"):
            application.compare_recorded_extraction(source, source_manifests=changed, output_directory=destination)
        with self.assertRaisesRegex(ValueError, "distinct nonnested"):
            application.compare_recorded_extraction(source, source_manifests=selected, output_directory=archive/"results")
        raw_events = Path(selected["0"]["path"]).parent/"simion/events.csv"
        original_events = raw_events.read_bytes()
        raw_events.write_bytes(original_events.replace(b"source", b"forged", 1))
        try:
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                application.compare_recorded_extraction(source, source_manifests=selected, output_directory=destination)
        finally:
            raw_events.write_bytes(original_events)
        contract = archive/"inputs/recorded_contract.json"
        manifest_path = Path(source["path"])
        original_manifest = manifest_path.read_bytes()
        original = contract.read_bytes()
        for key, value in (("role", "unrelated"), ("schema_version", True), ("schema_version", 2)):
            document = json.loads(original);document[key] = value
            write_json(contract, document)
            manifest = json.loads(original_manifest)
            manifest["inputs"]["study_contract"] = file_record(contract)
            write_json(manifest_path, manifest)
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, "unsupported recorded"):
                application.compare_recorded_extraction(file_record(manifest_path), source_manifests=selected,
                    output_directory=destination)
        contract.write_bytes(original);manifest_path.write_bytes(original_manifest)
        document = json.loads(original);document["cells"][0]["lp_length_mm"] = 61.5
        write_json(contract, document)
        manifest = json.loads(original_manifest);manifest["inputs"]["study_contract"] = file_record(contract)
        write_json(manifest_path, manifest)
        try:
            factor_output = self.root/"factor-refused/results"
            with self.assertRaisesRegex(ValueError, "actual source factors differ from registered cell"):
                application.compare_recorded_extraction(file_record(manifest_path), source_manifests=selected,
                    output_directory=factor_output)
            self.assertEqual(list(factor_output.iterdir()), [])
        finally:
            contract.write_bytes(original);manifest_path.write_bytes(original_manifest)
        original = contract.read_bytes();contract.write_bytes(original+b" ")
        try:
            with self.assertRaises(ValueError):
                application.compare_recorded_extraction(source, source_manifests=selected, output_directory=destination)
        finally:
            contract.write_bytes(original)
        document = json.loads(manifest_path.read_text());document["mode"] = "other"
        write_json(manifest_path, document)
        with self.assertRaisesRegex(ValueError, "terminal identity"):
            application.compare_recorded_extraction(file_record(manifest_path), source_manifests=selected, output_directory=destination)
        self.assertFalse(destination.exists())

    def test_old_module_and_unsealed_author_apis_are_absent(self):
        for name in ("extraction_phase_space_comparison", "spatial_crossings"):
            try:
                spec = importlib.util.find_spec("msplatform.workflows.ion_processor."+name)
            except ModuleNotFoundError as error:
                self.assertEqual(error.name,"msplatform.workflows.ion_processor")
            else:
                self.assertIsNone(spec)
        self.assertFalse(hasattr(application, "analyze_registered_study"))
        self.assertFalse(hasattr(application, "export_comparison"))
        repo = Path(__file__).resolve().parents[3]
        bootstrap = ("import sys,runpy;sys.path.insert(0,sys.argv[1]);"
                     "runpy.run_module(sys.argv[2],run_name='__main__')")
        for name in ("extraction_phase_space_comparison", "spatial_crossings"):
            module = "msplatform.workflows.ion_processor." + name
            result = subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap, str(repo/"src"), module],
                cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue("No module named " + module in result.stderr
                            or "No module named 'msplatform.workflows.ion_processor'" in result.stderr,result.stderr)

    def test_detached_frozen_recorded_call_refuses_missing_decoder_without_live_fallback(self):
        from msplatform.execution.inputs import enumerate_python_sources, freeze_python_package
        source, selected, _, _ = recorded_inputs(self.root)
        selection = self.root/"selected-records.json"
        write_json(selection, {"source": source, "cases": selected})
        repo = Path(__file__).resolve().parents[3]
        code = self.root/"frozen-code"
        freeze_python_package(repo, code, relative_paths=enumerate_python_sources(repo,
            package_roots=("src/msplatform",), provider_root="src/msplatform", resource_suffixes=(".json",)))
        bootstrap = (
            "import sys,json;from pathlib import Path;root=Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root)];"
            "from msplatform.applications import ip_recorded_comparison as app;"
            "assert Path(app.__file__).resolve()==(root/'src/msplatform/applications/ip_recorded_comparison.py').resolve();"
            "data=json.loads(Path(sys.argv[2]).read_text());"
            "result=app.compare_recorded_extraction(data['source'],source_manifests=data['cases'],output_directory=Path(sys.argv[3]));"
            "print(json.dumps({'status':result['status'],'common':result['common_extracted_ids']}))")
        def invoke(name):
            return subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap,
                str(code), str(selection), str(self.root/name/"results")], cwd=self.root,
                capture_output=True, text=True, encoding="utf-8", timeout=60)
        result = invoke("frozen-report")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"status": "success", "common": [1, 2]})
        (code/"src/msplatform/results/ip_recorded_case.py").unlink()
        denied = invoke("refused-report")
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn("ModuleNotFoundError", denied.stderr)
        self.assertIn("msplatform.results.ip_recorded_case", denied.stderr)
        self.assertFalse((self.root/"refused-report").exists())
        self.assertTrue((repo/"src/msplatform/results/ip_recorded_case.py").is_file())

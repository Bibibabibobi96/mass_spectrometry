"""Independent IP report contracts over inert, explicitly qualified recorded rows."""
from __future__ import annotations

from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications import ip_geometry_comparison as application
from msplatform.applications.ip_recorded_comparison import load_recorded_case
from msplatform.components.ion_processor.observation_contracts import derive_numerical_boundaries
from msplatform.inputs.ip_geometry_comparison import IonProcessorGeometryCase, IonProcessorGeometryComparisonRequest
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore
from tests.components.ion_processor.test_geometry_comparison import source_fixture, write_json


def seal_source(run, *, status="success", stopped_wire=False):
    """Only a wire fixture: no native process/host release is claimed observed."""
    config = dict(project="ion_processor", mode="native_electrode_functional", run_id=run.name,
        inputs={}, test_only=True, qualification="INERT_ROWS_AND_WIRE_NO_NATIVE_MEASUREMENT")
    if stopped_wire:
        config["inputs"]["execution_request"] = str(run/"inputs/execution_request.json")
    write_json(run/"run_config.json", config)
    summary = dict(role="ion_processor_functional_summary", status=status, test_only=True,
        qualification="INERT_ROWS_AND_WIRE_NO_NATIVE_MEASUREMENT")
    if stopped_wire:
        summary["writers_stopped"] = True
        write_json(run/"inputs/execution_request.json", dict(schema_version=1,
            role="run_artifact_workflow_request", test_only=True,
            package={"project": "ion_processor", "mode": "native_electrode_functional", "run_id": run.name}))
    write_json(run/"summary.json", summary)
    if stopped_wire:
        write_json(run/"results/execution_completion.json", dict(schema_version=1,
            role="run_artifact_workflow_completion", project="ion_processor", status=status, run_id=run.name,
            test_only=True, qualification="INERT_RECEIPT_FORMAT_NOT_NATIVE_PROOF",
            run_config=file_record(run/"run_config.json"), execution_request=file_record(run/"inputs/execution_request.json"),
            writer_completion={"operations": [{"operation_id": "INERT_WIRE_OPERATION", "resource_release_id": "INERT_PARENT",
                "observation": {"exit_confirmed": True, "returncode": 2, "process_id": 987654,
                                "process_started_at_utc_ticks": 123456789}}],
                "resource_releases": [{"release_id": "INERT_PARENT", "completion_receipt": {"host_release": {
                    "inherited": True, "token": "INERT_NO_ACTUAL_HOST_LEASE", "result": None, "error": None}}}]}))
    files = [p for p in run.rglob("*") if p.is_file() and p.name != "run_manifest.json"]
    write_json(run/"run_manifest.json", dict(schema_version=2, role="simulation_run_manifest",
        project="ion_processor", mode="native_electrode_functional", run_id=run.name, status=status,
        test_only=True, qualification="INERT_ROWS_AND_WIRE_NO_NATIVE_MEASUREMENT",
        run_config=file_record(run/"run_config.json"), inputs=config["inputs"] and {
            "execution_request": file_record(run/"inputs/execution_request.json")} or {},
        outputs=[file_record(p) for p in files if p.name != "run_config.json" and p != run/"inputs/execution_request.json"]))


def comparison_inputs(root, *, failed=False, stopped_wire=False):
    configuration = Path(__file__).resolve().parents[3]/"src/msplatform/components/ion_processor/config"
    cases = []
    for index in range(2):
        run = root/("recorded-geometry-"+str(index))
        source_fixture(run, "flat")
        config = {name: json.loads((configuration/(name+".json")).read_text(encoding="utf-8"))
            for name in ("baseline", "native_operating_point", "source", "numerics", "coordinate_transform",
                         "diagnostics", "field_diagnostics", "acceptance")}
        config["source"]["particle_count"] = 3
        config.update(native_timing={"pulse_start_us": 1.}, source_profile="functional",
                      qualification="INERT_RECORDED_ROWS_NO_NATIVE_MEASUREMENT")
        config["diagnostics"].update(snapshots=[{"label": "source"}, {"label": "pre"}], max_extraction_bracket_us=.02)
        if index:
            config["native_operating_point"]["lp_outer_relative_v"] = 4
        config["native_projection"] = application.recorded_native_projection(config)
        config["numerical_boundaries"] = derive_numerical_boundaries(config["native_projection"])
        write_json(run/"inputs/resolved_model.json", config)
        write_json(run/"inputs/diagnostics.json", config["diagnostics"])
        seal_source(run, status="failed" if failed and index else "success", stopped_wire=stopped_wire and bool(index))
        changes = () if not index else (dict(path="/native_operating_point/lp_outer_relative_v",
            before={"exists": True, "value": 5}, after={"exists": True, "value": 4}),)
        cases.append(IonProcessorGeometryCase("reference" if not index else "variant", "Reference" if not index else "Declared DC",
            file_record(run/"run_manifest.json"), "flat", changes))
    return IonProcessorGeometryComparisonRequest(tuple(cases), "reference", 3, (9.5, 7.3, 6.3, 5., 0.))


class IndependentGeometryComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="ip_independent_geometry_")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_independent_sources_need_no_prior_study_and_stay_held_during_rendering(self):
        request = comparison_inputs(self.root)
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        original = application.figures.build_geometry_figures
        def held(*args):
            for case in request.cases:
                root = Path(case.source_manifest["path"]).parent
                for path in (root/"run_manifest.json", root/"simion/events.csv", root/"simion/runtime.lua"):
                    with self.assertRaises(PermissionError):
                        path.write_bytes(b"blocked")
            return original(*args)
        with patch.object(application.figures, "build_geometry_figures", side_effect=held):
            result = application.compare_ion_processor_geometry(request, artifact_store=ArtifactStore(self.root/"report-store"), budget_bytes=64*1024**2)
        self.assertEqual(result["source_counts"], {"Reference": 3, "Declared DC": 3})
        self.assertEqual(result["common_extracted_ids"], [1, 2])
        self.assertEqual(result["loss_records"], 2)
        self.assertFalse((self.root/"report/run_config.json").exists())
        self.assertFalse(any(self.root.glob("**/study_contract.json")))
        output = Path(result["store_run_path"])/"results/geometry_comparison"
        metadata = json.loads((output/"figure_manifest.json").read_text())
        self.assertEqual(metadata["schema_version"], 2)
        self.assertIn("comparison_request", metadata)
        self.assertNotIn("study_contract", metadata)
        self.assertEqual(len(list(output.glob("*.png"))), 6)
        self.assertEqual(len(list(output.glob("*.svg"))), 6)
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_failed_rows_require_established_stop_wire_and_remain_failed(self):
        request = comparison_inputs(self.root, failed=True, stopped_wire=True)
        failed = Path(request.cases[1].source_manifest["path"])
        original = failed.read_bytes()
        result = application.compare_ion_processor_geometry(request, artifact_store=ArtifactStore(self.root/"report-store"), budget_bytes=64*1024**2)
        self.assertEqual(result["source_run_statuses"]["Declared DC"], "failed")
        self.assertEqual(failed.read_bytes(), original)
        # This is intentionally a controlled receipt-format fixture, not evidence
        # that any native worker actually ran. The real guard is not patched.
        manifest = json.loads(original)
        manifest["outputs"] = [r for r in manifest["outputs"] if Path(r["path"]).name != "execution_completion.json"]
        write_json(failed, manifest)
        modified = replace(request, cases=(request.cases[0], replace(request.cases[1], source_manifest=file_record(failed))))
        with self.assertRaisesRegex(ValueError, "historical output is missing"):
            application.compare_ion_processor_geometry(modified, artifact_store=ArtifactStore(self.root/"report-store"), budget_bytes=64*1024**2)
        self.assertFalse((self.root/"missing-proof").exists())
        forensic = load_recorded_case(failed.parent, "Forensic only", allow_failed=True)
        self.assertEqual(len(forensic["terminals"]), 3)

    def test_untyped_archived_author_stale_source_and_undeclared_changes_refuse(self):
        request = comparison_inputs(self.root)
        old = {"schema_version": 2, "role": "ion_processor_geometry_control_study", "cells": []}
        with self.assertRaisesRegex(TypeError, "typed request"):
            application.compare_ion_processor_geometry(old, artifact_store=ArtifactStore(self.root/"report-store"), budget_bytes=64*1024**2)
        with self.assertRaises(TypeError):
            IonProcessorGeometryComparisonRequest(**old)
        with self.assertRaises(ValueError):
            replace(request.cases[0], source_manifest={"path": request.cases[0].source_manifest["path"]})
        with self.assertRaisesRegex(ValueError, "reference_case_id"):
            replace(request, reference_case_id="not-selected")
        no_change = replace(request, cases=(request.cases[0], replace(request.cases[1], configuration_changes=())))
        with self.assertRaisesRegex(ValueError, "undeclared scientific"):
            application.compare_ion_processor_geometry(no_change, artifact_store=ArtifactStore(self.root/"report-store"), budget_bytes=64*1024**2)
        source = Path(request.cases[0].source_manifest["path"])
        source.write_bytes(source.read_bytes()+b" ")
        with self.assertRaisesRegex(ValueError, "byte count"):
            application.compare_ion_processor_geometry(request, artifact_store=ArtifactStore(self.root/"report-store"), budget_bytes=64*1024**2)
        self.assertFalse((self.root/"stale-source").exists())

    def test_archive_bundle_is_not_mistaken_for_a_native_store_stage(self):
        from msplatform.storage import ArtifactStore
        store = ArtifactStore(self.root/"archive-store")
        with store.inplace_asset("historical_run_evidence", "INERT_ARCHIVE_WIRE") as (asset, base, _, seal):
            request = comparison_inputs(base, failed=True, stopped_wire=True)
            seal()
        result = application.compare_ion_processor_geometry(request, artifact_store=store, budget_bytes=64*1024**2)
        self.assertEqual(result["source_run_statuses"]["Declared DC"], "failed")
        self.assertEqual(store.asset_status(asset)["state"], "ready")

    def test_failed_native_store_stage_without_writer_proof_is_rejected(self):
        from msplatform.storage import ArtifactStore
        store = ArtifactStore(self.root/"failed-store")
        with store.inplace_asset("native_stage", "INERT_NO_NATIVE_WRITER", run_id="recorded-geometry-1") as (asset, base, _, seal):
            request = comparison_inputs(base/"runs", failed=True)
            seal(failure_reason="INERT fixture without a native writer completion")
        with self.assertRaisesRegex(ValueError, "execution_completion.json"):
            application.compare_ion_processor_geometry(request, artifact_store=store, budget_bytes=64*1024**2)
        self.assertFalse((self.root/"unproved-stage").exists())
        self.assertEqual(store.asset_status(asset)["state"], "failed")

    @unittest.skipUnless(os.name == "nt", "actual Windows junction required")
    def test_nested_report_junction_cannot_write_into_immutable_source(self):
        request = comparison_inputs(self.root)
        source = Path(request.cases[0].source_manifest["path"]).parent
        before = {p: p.read_bytes() for p in source.rglob("*") if p.is_file()}
        owner = self.root/"redirected-report";owner.mkdir()
        alias = owner/"results"
        linked = subprocess.run(["cmd", "/c", "mklink", "/J", str(alias), str(source)],
            cwd=owner, capture_output=True, timeout=10)
        self.assertEqual(linked.returncode, 0, linked.stderr)
        try:
            with self.assertRaisesRegex(TypeError, "output_directory"):
                application.compare_ion_processor_geometry(request, output_directory=owner,
                    artifact_store=ArtifactStore(self.root/"report-store"),budget_bytes=64*1024**2)
            self.assertFalse((source/"geometry_comparison").exists())
            self.assertEqual(before, {p: p.read_bytes() for p in source.rglob("*") if p.is_file()})
        finally:
            alias.rmdir()

    def test_old_modules_are_absent_and_archived_v1_v2_never_become_current_requests(self):
        for version in (1, 2):
            archive = self.root/("archive-"+str(version))
            contract = archive/"inputs/old.json"
            document = dict(schema_version=version, role="ion_processor_geometry_control_study", cells=[], particle_count=3)
            write_json(contract, document)
            write_json(archive/"run_config.json", dict(project="ion_processor", mode="geometry_comparison_archive",
                run_id=archive.name, inputs={"study_contract": str(contract)}))
            write_json(archive/"run_manifest.json", dict(schema_version=2, role="simulation_run_manifest",
                project="ion_processor", mode="geometry_comparison_archive", run_id=archive.name, status="success",
                run_config=file_record(archive/"run_config.json"), inputs={"study_contract": file_record(contract)}, outputs=[]))
            before = {p: p.read_bytes() for p in archive.rglob("*") if p.is_file()}
            decoded = application.read_archived_geometry_comparison(file_record(archive/"run_manifest.json"),
                expected_mode="geometry_comparison_archive")
            self.assertEqual(decoded.document, document)
            with self.assertRaisesRegex(TypeError, "typed request"):
                application.compare_ion_processor_geometry(decoded, artifact_store=ArtifactStore(self.root/"report-store"), budget_bytes=64*1024**2)
            for path, data in before.items():
                self.assertEqual(path.read_bytes(), data)
        repo = Path(__file__).resolve().parents[3]
        bootstrap = "import sys,runpy;sys.path.insert(0,sys.argv[1]);runpy.run_module(sys.argv[2],run_name='__main__')"
        for name in ("geometry_comparison", "aperture_acceptance_diagnostics"):
            module = "msplatform.workflows.ion_processor."+name
            result = subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap, str(repo/"src"), module],
                cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue("No module named "+module in result.stderr or
                            "No module named 'msplatform.workflows.ion_processor'" in result.stderr, result.stderr)

    def test_detached_frozen_typed_comparison_refuses_missing_evidence_decoder(self):
        from msplatform.execution.inputs import enumerate_python_sources, freeze_python_package
        request = comparison_inputs(self.root)
        selected = self.root/"selected-sources.json"
        write_json(selected, asdict(request))
        repo = Path(__file__).resolve().parents[3]
        code = self.root/"frozen-code"
        freeze_python_package(repo, code, relative_paths=enumerate_python_sources(repo,
            package_roots=("src/msplatform",), provider_root="src/msplatform", resource_suffixes=(".json",)))
        bootstrap = (
            "import sys,json;from pathlib import Path;root=Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root)];"
            "from msplatform.applications import ip_geometry_comparison as app;"
            "from msplatform.inputs.ip_geometry_comparison import IonProcessorGeometryCase,IonProcessorGeometryComparisonRequest;"
            "assert Path(app.__file__).resolve()==(root/'src/msplatform/applications/ip_geometry_comparison.py').resolve();"
            "data=json.loads(Path(sys.argv[2]).read_text());data['cases']=tuple(IonProcessorGeometryCase(**case) for case in data['cases']);"
            "from msplatform.storage import ArtifactStore;"
            "result=app.compare_ion_processor_geometry(IonProcessorGeometryComparisonRequest(**data),artifact_store=ArtifactStore(Path(sys.argv[3])),budget_bytes=64*1024**2);"
            "print(json.dumps({'status':result['status'],'common':result['common_extracted_ids'],'losses':result['loss_records'],'path':result['store_run_path']}))")
        def invoke(name):
            return subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap, str(code), str(selected), str(self.root/name)],
                cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=60)
        result = invoke("frozen-report")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload=json.loads(result.stdout)
        self.assertEqual({k:v for k,v in payload.items() if k != "path"}, {"status": "success", "common": [1, 2], "losses": 2})
        metadata = json.loads((Path(payload["path"])/"results/geometry_comparison/figure_manifest.json").read_text())
        self.assertTrue(all(Path(record["path"]).is_relative_to(code) for record in metadata["implementation_sources"].values()))
        admission = code / "src/msplatform/applications/ip_recorded_comparison.py"
        self.assertEqual(metadata["implementation_sources"]["source_admission"], file_record(admission))
        (code/"src/msplatform/results/ip_geometry_evidence.py").unlink()
        refused = invoke("refused-report")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("ImportError", refused.stderr)
        self.assertIn("ip_geometry_evidence", refused.stderr)
        self.assertFalse((self.root/"refused-report").exists())
        self.assertTrue((repo/"src/msplatform/results/ip_geometry_evidence.py").is_file())

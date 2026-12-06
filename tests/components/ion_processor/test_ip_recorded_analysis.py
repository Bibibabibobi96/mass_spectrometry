"""Frozen observation reanalysis and ordinary Store publication; no native authority."""
from __future__ import annotations

import base64
import csv
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from msplatform.applications.ip_population_analysis import analyze_recorded_population
from msplatform.compute.api import calculate
from msplatform.compute.ion_processor import analyze_recorded_ion_processor
from msplatform.inputs.ion_processor_records import IonProcessorRecordedAnalysisRequest
from msplatform.io.manifest_records import file_record
from msplatform.results.ip_continuation import require_bound_input
from msplatform.storage import ArtifactStore


def historical_source(root: Path, case="complete"):
    """Publish no native Stage: retain exact two-file original software witness."""
    witness_path=Path(__file__).with_name("fixtures")/"ip_analyzer_old_witness.json"
    witness=json.loads(witness_path.read_text(encoding="utf-8"))["cases"][case]
    source=root/"20261202_120001__analysis__python__recorded-ip"
    for relative,record in witness["inputs"].items():
        data=zlib.decompress(base64.b64decode(record["zlib_base64"],validate=True))
        if len(data)!=record["size"] or hashlib.sha256(data).hexdigest()!=record["sha256"]:
            raise AssertionError("Original IP analyzer witness identity changed")
        path=source/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    (source/"results").mkdir()
    config_path=source/"inputs/resolved_model.json"
    config=json.loads(config_path.read_text(encoding="utf-8"))
    owner=dict(schema_version=2,run_id=source.name,project="dual_pressure_rectilinear_ion_processor",
               mode="native_electrode_functional",inputs={})
    (source/"run_config.json").write_text(json.dumps(owner),encoding="utf-8")
    manifest=dict(schema_version=2,role="simulation_run_manifest",project=owner["project"],
        mode="native_electrode_functional",run_id=source.name,status="success",
        run_config=file_record(source/"run_config.json"),
        inputs={"model":file_record(source/"inputs/resolved_model.json")},
        outputs=[file_record(source/"simion/events.csv")])
    path=source/"run_manifest.json";path.write_text(json.dumps(manifest),encoding="utf-8")
    return source,config,manifest,path


class RecordedAnalysisStoreTests(unittest.TestCase):
    def test_prepared_population_worker_requires_its_exact_code_inventory(self):
        from msplatform.applications import ip_population_analysis

        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory).resolve()
            inputs = run / "inputs"
            inputs.mkdir()
            path = inputs / "analysis_code_inventory.json"
            package = {"code_root": str(inputs / "code")}
            path.write_text(json.dumps(package), encoding="utf-8")
            digest = file_record(path)["sha256"]
            arguments = [
                "--run", str(run), "--native-event-work", str(run / "private"),
                "--analysis-code-inventory", str(path), "--analysis-code-sha256", digest,
            ]
            with patch.object(ip_population_analysis, "analyze", return_value={"status": "success"}) as analyze:
                with patch("builtins.print"):
                    ip_population_analysis.main(arguments)
                analyze.assert_called_once_with(run, native_work=run / "private", analysis_code_inventory=package)
                analyze.reset_mock()
                path.write_text(json.dumps({"code_root": str(inputs / "else")}), encoding="utf-8")
                with self.assertRaisesRegex((ValueError, AssertionError), "SHA-256"):
                    ip_population_analysis.main(arguments)
                with self.assertRaisesRegex(ValueError, "exact prepared run"):
                    ip_population_analysis.main([*arguments[:-1], file_record(path)["sha256"]])
                analyze.assert_not_called()

    def test_cold_analysis_reuses_actual_math_and_publishes_separate_identical_parquet(self):
        from msplatform.applications.ip_population_analysis import analyze_population
        from msplatform.results.ip_particle_state import FORMAT, read_particle_state, write_particle_state
        from msplatform.results.ip_source import frozen_release_states

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, config, manifest, path = historical_source(root)
            reference = root / "reference"
            shutil.copytree(source, reference)
            self.assertNotIn("particle_state_format", config)
            sources = frozen_release_states(reference, config, historical=True)
            with (reference / "simion/events.csv").open(encoding="utf-8", newline="") as stream:
                rows, expected = analyze_population(config, sources, list(csv.DictReader(stream)))
            expected_state = write_particle_state(reference, rows, dict(config, particle_state_format=FORMAT))
            witness=json.loads((Path(__file__).with_name("fixtures")/"ip_analyzer_old_witness.json").read_text(encoding="utf-8"))
            self.assertEqual(expected,witness["cases"]["complete"]["outcome"]["value"])
            before = {item: item.read_bytes() for item in source.rglob("*") if item.is_file()}
            store = ArtifactStore(root / "store")
            result = calculate(IonProcessorRecordedAnalysisRequest(file_record(path)), artifact_store=store,
                               budget_bytes=64*1024**2)
            output = Path(result["store_run_path"])
            self.assertEqual(result["status"], "success")
            self.assertEqual(json.loads((output / "summary.json").read_text(encoding="utf-8")), expected)
            self.assertEqual(
                (output / "particle_state.parquet").read_bytes(),
                expected_state.read_bytes(),
            )
            self.assertEqual(
                len(read_particle_state(output / "particle_state.parquet")), 7 * config["source"]["particle_count"]
            )
            report = json.loads((output / "recorded_analysis.json").read_text(encoding="utf-8"))
            self.assertEqual(report["source_manifest"], file_record(path))
            self.assertEqual((report["schema_version"],report["kind"]),(2,"ip_recorded_analysis"))
            self.assertEqual((report["native_field_solve_count"], report["native_fly_count"]), (0, 0))
            self.assertEqual({item: item.read_bytes() for item in source.rglob("*") if item.is_file()}, before)
            self.assertEqual(store.run_status(result['store_run_id'])['execution_status'],'succeeded')
            unbound = root/'unbound-source'
            (unbound/'inputs').mkdir(parents=True)
            (unbound/'simion').mkdir()
            shutil.copyfile(source/'inputs/resolved_model.json',unbound/'inputs/resolved_model.json')
            shutil.copyfile(source/'simion/events.csv',unbound/'simion/events.csv')
            config_doc=json.loads((source/'run_config.json').read_text());config_doc['run_id']=unbound.name
            (unbound/'run_config.json').write_text(json.dumps(config_doc),encoding='utf-8')
            unbound_manifest=dict(manifest,run_id=unbound.name,run_config=file_record(unbound/'run_config.json'),
                inputs={'model':file_record(unbound/'inputs/resolved_model.json')},outputs=[])
            (unbound/'run_manifest.json').write_text(json.dumps(unbound_manifest),encoding='utf-8')
            original_raw=(unbound/'simion/events.csv').read_bytes()
            with self.assertRaisesRegex(ValueError,'bound input'):
                analyze_recorded_ion_processor(IonProcessorRecordedAnalysisRequest(file_record(unbound/'run_manifest.json')),
                    artifact_store=store,budget_bytes=64*1024**2)
            self.assertEqual((unbound/'simion/events.csv').read_bytes(),original_raw)
            with self.assertRaises(TypeError):
                IonProcessorRecordedAnalysisRequest(file_record(path), source / "new-analysis")
            with self.assertRaisesRegex(ValueError, "outside"):
                analyze_recorded_ion_processor(
                    IonProcessorRecordedAnalysisRequest(file_record(path)),
                    artifact_store=ArtifactStore(source/'nested-store'), budget_bytes=64*1024**2,
                )
            with self.assertRaises(AssertionError):
                analyze_recorded_ion_processor(
                    IonProcessorRecordedAnalysisRequest(dict(file_record(path),sha256='0'*64)), artifact_store=store,
                    budget_bytes=64*1024**2,
                )
            for budget in (True,0,-1,1.0):
                with self.assertRaises(ValueError):
                    analyze_recorded_ion_processor(IonProcessorRecordedAnalysisRequest(file_record(path)),
                        artifact_store=store,budget_bytes=budget)
            self.assertEqual({item:item.read_bytes() for item in before},before)


    def test_current_cold_analysis_pins_exact_typed_authority_without_copies(self):
        from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS
        from msplatform.results.ip_particle_state import FORMAT, read_particle_state, write_particle_state

        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / "store")
            budget = 64 * 1024**2
            def seal_source(label, *, bind_summary=True):
                run_id = "20261202_120002__test__python__" + label
                with store.inplace_asset("native_stage", label, run_id=run_id) as (asset, base, _, seal):
                    run = base / "runs" / run_id
                    (run / "inputs").mkdir(parents=True)
                    model = run / "inputs/resolved_model.json"
                    config = {"particle_state_format": FORMAT,
                              "source": {"particle_count": 1, "species": {"mass_amu": 524.0}},
                              "baseline": {"clock": {"frame_id": "test_ip_frame"}}}
                    model.write_text(json.dumps(config), encoding="utf-8")
                    row = dict.fromkeys(PARTICLE_STATE_COLUMNS, 0.0)
                    row.update(particle_id=37, event="source", status="alive", terminal_reason="none", time_us=2.5)
                    state = write_particle_state(run, [row], config)
                    summary = run / "summary.json"
                    scientific = {"status": "success", "source_count": 1}
                    summary.write_text(json.dumps(scientific), encoding="utf-8")
                    owner = {"schema_version": 2, "run_id": run_id, "project": "ion_processor",
                             "mode": "native_electrode_functional", "inputs": {}}
                    run_config = run / "run_config.json"
                    run_config.write_text(json.dumps(owner), encoding="utf-8")
                    records = [file_record(state)]
                    if bind_summary:
                        records.append(file_record(summary))
                    manifest = run / "run_manifest.json"
                    manifest.write_text(json.dumps(dict(owner, role="simulation_run_manifest", status="success",
                        run_config=file_record(run_config), inputs={"model": file_record(model)}, outputs=records)),
                        encoding="utf-8")
                    seal()
                    return asset, manifest, state, summary, row, scientific

            asset, manifest, state, summary, row, scientific = seal_source("current-ip-recorded")
            request = IonProcessorRecordedAnalysisRequest(file_record(manifest))
            result = calculate(request, artifact_store=store, budget_bytes=budget)
            output = store.inspect_run(result["store_run_id"])
            self.assertEqual((result["status"], result["scientific_status"]), ("success", scientific["status"]))
            self.assertEqual({p.name for p in output.iterdir()}, {"recorded_analysis.json", "run_manifest.json"})
            report = json.loads((output / "recorded_analysis.json").read_bytes())
            self.assertEqual((report["schema_version"], report["kind"]), (3, "ip_recorded_analysis"))
            self.assertEqual((report["native_field_solve_count"], report["native_fly_count"]), (0, 0))
            self.assertEqual(report["outputs"], [])
            self.assertEqual(report["source_manifest"], file_record(manifest))
            self.assertEqual(report["summary"], file_record(summary))
            self.assertEqual(report["particle_state"], {**file_record(state), "format": FORMAT})
            self.assertEqual(result["summary"], report["summary"])
            self.assertEqual(result["particle_state"], report["particle_state"])
            self.assertEqual(json.loads(summary.read_bytes()), scientific)
            self.assertEqual(read_particle_state(state), [row])
            self.assertEqual(json.loads((output / "run_manifest.json").read_bytes())["required_assets"], [asset])

            original = state.read_bytes()
            state.write_bytes(original + b"TAMPER")
            try:
                with self.assertRaisesRegex(ValueError, "published asset is incomplete or modified"):
                    calculate(request, artifact_store=store, budget_bytes=budget)
            finally:
                state.write_bytes(original)
            _, unbound, _, _, _, _ = seal_source("unbound-ip-recorded", bind_summary=False)
            with self.assertRaisesRegex(ValueError, "bound input"):
                calculate(IonProcessorRecordedAnalysisRequest(file_record(unbound)),
                          artifact_store=store, budget_bytes=budget)

            store.collect(10**6)
            self.assertFalse(unbound.exists())
            self.assertTrue(manifest.is_file())
            self.assertEqual(store.asset_status(asset)["state"], "ready")
            self.assertEqual(state.read_bytes(), original)
            self.assertEqual(store.inspect_run(result["store_run_id"]), output)


    def test_public_recorded_request_does_not_import_native_application(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source,_,_,manifest=historical_source(root)
            before={p:p.read_bytes() for p in source.rglob("*") if p.is_file()}
            store=ArtifactStore(root/"store")
            with patch.dict(sys.modules,{"msplatform.applications.ion_processor":None}):
                result=calculate(IonProcessorRecordedAnalysisRequest(file_record(manifest)),
                    artifact_store=store,budget_bytes=64*1024**2)
            self.assertEqual(result["status"],"success")
            self.assertEqual(store.inspect_run(result["store_run_id"]),Path(result["store_run_path"]))
            self.assertEqual(before,{p:p.read_bytes() for p in before})

    def test_actual_analysis_failure_seals_failed_run_without_changing_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source,_,_,manifest=historical_source(root,"missing_terminal")
            before={p:p.read_bytes() for p in source.rglob("*") if p.is_file()}
            store=ArtifactStore(root/"store")
            with self.assertRaisesRegex(AssertionError,"lacks source or terminal event") as failure:
                analyze_recorded_population(IonProcessorRecordedAnalysisRequest(file_record(manifest)),
                    artifact_store=store,budget_bytes=64*1024**2)
            self.assertEqual(str(failure.exception), "particle 100 lacks source or terminal event")
            note=next(n for n in failure.exception.__notes__ if n.startswith("Store run_id: "))
            run_id=note.removeprefix("Store run_id: ")
            self.assertEqual(store.run_status(run_id)["execution_status"],"failed")
            self.assertEqual(before,{p:p.read_bytes() for p in before})

    def test_shared_bound_input_preserves_identity_and_refuses_conflicts(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/"input.json";path.write_text("{}")
            record=file_record(path)
            self.assertEqual(require_bound_input({"a":record,"b":record},root,path),record)
            with self.assertRaisesRegex(ValueError,"one consistent bound input"):
                require_bound_input({"a":record,"b":dict(record,sha256="0"*64)},root,path)
            with self.assertRaisesRegex(ValueError,"one consistent bound input"):
                require_bound_input({},root,path)
            with self.assertRaises(AssertionError):
                require_bound_input({"a":dict(record,sha256="0"*64)},root,path)

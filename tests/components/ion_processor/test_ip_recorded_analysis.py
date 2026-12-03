"""Frozen observation reanalysis and ordinary Store publication; no native authority."""
from __future__ import annotations

import base64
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


def recorded_source(root: Path, case="complete"):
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
    # The current control declares only its canonical format; frozen witness
    # payloads in the fixture JSON remain exact and are never rewritten.
    config=json.loads(config_path.read_text(encoding="utf-8"))
    config["particle_state_format"]="ip_event_parquet_v1"
    config_path.write_text(json.dumps(config),encoding="utf-8")
    owner=dict(schema_version=2,run_id=source.name,project="ion_processor",
               mode="native_electrode_functional",inputs={})
    (source/"run_config.json").write_text(json.dumps(owner),encoding="utf-8")
    manifest=dict(schema_version=2,role="simulation_run_manifest",project="ion_processor",
        mode="native_electrode_functional",run_id=source.name,status="success",
        run_config=file_record(source/"run_config.json"),
        inputs={"model":file_record(source/"inputs/resolved_model.json")},
        outputs=[file_record(source/"simion/events.csv")])
    path=source/"run_manifest.json";path.write_text(json.dumps(manifest),encoding="utf-8")
    return source,config,manifest,path


class RecordedAnalysisStoreTests(unittest.TestCase):
    def test_cold_analysis_reuses_actual_math_and_publishes_separate_identical_parquet(self):
        from msplatform.results.ip_particle_state import read_particle_state
        from msplatform.applications.ip_population_analysis import analyze

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, config, manifest, path = recorded_source(root)
            reference = root / "reference"
            shutil.copytree(source, reference)
            expected = analyze(reference)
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
                (reference / "results/particle_state.parquet").read_bytes(),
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


    def test_public_recorded_request_does_not_import_native_application(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source,_,_,manifest=recorded_source(root)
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
            root=Path(directory);source,_,_,manifest=recorded_source(root,"missing_terminal")
            before={p:p.read_bytes() for p in source.rglob("*") if p.is_file()}
            store=ArtifactStore(root/"store")
            with self.assertRaisesRegex(AssertionError,"lacks source or terminal event") as failure:
                analyze_recorded_population(IonProcessorRecordedAnalysisRequest(file_record(manifest)),
                    artifact_store=store,budget_bytes=64*1024**2)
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

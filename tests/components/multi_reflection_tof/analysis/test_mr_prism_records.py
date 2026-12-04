"""Inert exact prism record fixtures; no voltage search or native execution."""
from __future__ import annotations
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from msplatform.execution.retention import file_record, classify_file
from msplatform.results.mr_prism_records import read_prism_records
from msplatform.execution.manifest_verification import verify_run_manifest

ROOT = Path(__file__).resolve().parents[4]
CURRENT = ROOT / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json"
LEGACY = Path(__file__).with_name("fixtures") / "mr_physical_model_v1.json"


def prism_record_fixture(root: Path, *, current=True, continuation=False):
    root.mkdir(parents=True)
    parent = prism_record_fixture(root / "coverage", current=current) if continuation else None
    inputs = root / "inputs"
    inputs.mkdir()
    model = inputs / ("mr_physical_model_v2.json" if current else "simion_candidate_two_zone.json")
    model.write_bytes((CURRENT if current else LEGACY).read_bytes())
    key = "physical_model" if current else "downstream_contract"
    records = {key:file_record(model)}
    stripe = inputs / "fixed_stripe.json"
    stripe.write_text(json.dumps(dict(schema_version=2,run_id="stripe-k24p5",status="success",project="multi_reflection_tof",mode="dual_stripe_fixed_grid_native_downstream_seed")))
    records["parent_fixed_mirror_stripe_run_manifest"] = file_record(stripe)
    kind = "continuation" if continuation else "coverage"
    model_doc = json.loads(model.read_bytes())
    summary_inputs = dict(contract_sha256=file_record(model)["sha256"],
        stripe_seed=dict(source_stripe_run_id="stripe-k24p5"),
        accelerator_exit_source_receipt=dict(pair_identity=dict(
            target_drift_period_ratio=model_doc["nominal"]["target_drift_period_ratio"],
            accelerator_y_anchor_mm=model_doc["accelerator"]["focus_y_anchor"]["project_y_mm"])))
    if parent:
        for role, name in (("parent_coverage_run_manifest","parent_coverage_run_manifest.json"),("parent_coverage_summary","parent_coverage_summary.json")):
            path=inputs/name
            shutil.copyfile(parent["manifest" if role.endswith("manifest") else "summary"],path)
            records[role]=file_record(path)
        summary_inputs["coverage_summary_sha256"] = records["parent_coverage_summary"]["sha256"]
    summary = root / "summary.json"
    summary.write_text(json.dumps(dict(schema_version=1,role="mrtof_two_prism_segmented_voltage_branch_"+kind,
        status=kind+"_complete",inputs=summary_inputs)))
    if current:
        managed = json.loads(summary.read_bytes())
        managed['scientific_status'] = managed['status']
        managed['status'] = 'success'
        summary.write_text(json.dumps(managed))
    mode="two_prism_segmented_voltage_branch_"+kind
    project="multi_reflection_tof" if current else "parallel_mirror_dual_stripe_mr_tof"
    retention=dict(policy_version=1, **{"class":"compact"},reason=None)
    config=root/"run_config.json"
    config.write_text(json.dumps(dict(schema_version=2,run_id=root.name,project=project,mode=mode,
        artifact_retention=retention,inputs={name:record["path"] for name,record in records.items()})))
    manifest=root/"run_manifest.json"
    manifest.write_text(json.dumps(dict(schema_version=2,role="simulation_run_manifest",run_id=root.name,
        project=project,mode=mode,status="success",artifact_retention=retention,run_config=file_record(config),
        inputs=records,outputs=[file_record(summary, classify_file(summary))])))
    return dict(manifest=manifest,model=model,summary=summary,stripe=stripe,parent=parent)


class PrismModelRecordTests(unittest.TestCase):
    def test_current_coverage_and_continuation_match_whole_manifest_verification(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture=prism_record_fixture(Path(directory)/"continuation",continuation=True)
            for item in (fixture,fixture["parent"]):
                before={p:p.read_bytes() for p in Path(item["manifest"]).parent.rglob("*") if p.is_file()}
                with contextlib.redirect_stdout(io.StringIO()):
                    verify_run_manifest(item["manifest"],require_project="multi_reflection_tof")
                records=read_prism_records(item["manifest"],require_current=True)
                self.assertEqual(records["model_input_version"],2)
                self.assertEqual(records["model_record"]["path"],str(item["model"].resolve()))
                self.assertEqual(before,{p:p.read_bytes() for p in before})

    def test_original_v1_is_exact_cold_read_and_never_a_current_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);fixture=prism_record_fixture(root/"old",current=False,continuation=True)
            before={p:p.read_bytes() for p in root.rglob("*") if p.is_file()}
            records=read_prism_records(fixture["manifest"])
            self.assertEqual(records["model_input_version"],1)
            self.assertEqual(fixture["model"].read_bytes(),LEGACY.read_bytes())
            with self.assertRaisesRegex(ValueError,"historical source is read-only"):
                read_prism_records(fixture["manifest"],require_current=True)
            env={**os.environ,"PYTHONPATH":str(ROOT/"src")}
            args=[sys.executable,"-B","-m","msplatform.results.mr_prism_records","--manifest",str(fixture["manifest"])]
            cold=subprocess.run(args,cwd=root,env=env,capture_output=True,text=True,timeout=30)
            self.assertEqual(cold.returncode,0,cold.stderr)
            self.assertEqual(json.loads(cold.stdout),records)
            current=subprocess.run([*args,"--require-current"],cwd=root,env=env,capture_output=True,text=True,timeout=30)
            self.assertNotEqual(current.returncode,0)
            self.assertIn("historical source is read-only",current.stderr)
            self.assertEqual(before,{p:p.read_bytes() for p in before})

    def test_actual_coverage_preflight_reads_v2_and_refuses_v1_without_freezing(self):
        from msplatform.applications.mr_prism_coverage import _coverage_inputs
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            observation = root / 'accelerator_exit_observation.json'
            receipt = root / 'accelerator_exit_source_receipt.json'
            observation.write_text('{}'); receipt.write_text('{}')
            manifest = root / 'run_manifest.json'
            manifest.write_text(json.dumps(dict(schema_version=2, project='instrument_assembly',
                mode='oa_mr', status='success', outputs=[file_record(observation), file_record(receipt)])))
            stripe = root / 'stripe.json'; stripe.write_text('{}')
            args = dict(ContractPath=str(CURRENT), FixedMirrorStripeRunManifest=str(stripe),
                AcceleratorExitRunManifest=str(manifest), AcceleratorComponentContractPath=str(stripe))
            before = {p: p.read_bytes() for p in root.iterdir()}
            selected = _coverage_inputs(args)
            self.assertEqual(selected['physical_model'][0]['sha256'], file_record(CURRENT)['sha256'])
            with self.assertRaisesRegex(ValueError, 'requires schema 2'):
                _coverage_inputs(dict(args, ContractPath=str(LEGACY)))
            self.assertEqual(before, {p: p.read_bytes() for p in root.iterdir()})

    def test_raw_current_model_summary_is_cold_only_and_managed_completion_is_strict(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = prism_record_fixture(Path(directory) / 'record')
            manifest = json.loads(fixture['manifest'].read_bytes())
            original = json.loads(fixture['summary'].read_bytes())
            def publish(summary):
                fixture['summary'].write_text(json.dumps(summary))
                manifest['outputs'] = [file_record(fixture['summary'])]
                fixture['manifest'].write_text(json.dumps(manifest))
            historical = dict(original, status=original['scientific_status'])
            del historical['scientific_status']
            publish(historical)
            self.assertEqual(read_prism_records(fixture['manifest'])['model_input_version'], 2)
            with self.assertRaisesRegex(ValueError, 'Historical scientific summary is read-only'):
                read_prism_records(fixture['manifest'], require_current=True)
            for malformed in (dict(original, scientific_status='wrong'),
                              {key:value for key,value in original.items() if key != 'scientific_status'},
                              dict(original, status='coverage_complete'),
                              dict(original, status='failed')):
                with self.subTest(summary=malformed):
                    publish(malformed)
                    with self.assertRaisesRegex(ValueError, 'scientific identity'):
                        read_prism_records(fixture['manifest'], require_current=True)

    def test_mixed_model_roles_and_disguised_version_refuse(self):
        for mutation in ("mixed","wrong_bytes","wrong_name","config_path"):
            with self.subTest(mutation=mutation),tempfile.TemporaryDirectory() as directory:
                f=prism_record_fixture(Path(directory)/"current")
                m=json.loads(f["manifest"].read_bytes())
                if mutation=="mixed":m["inputs"]["downstream_contract"]=m["inputs"]["physical_model"]
                elif mutation=="wrong_name":m["inputs"]["physical_model"]["path"]=str(f["model"].with_name("simion_candidate_two_zone.json"))
                elif mutation=="config_path":
                    config=Path(m["run_config"]["path"]);document=json.loads(config.read_bytes())
                    document["inputs"]["physical_model"]=str(CURRENT)
                    config.write_text(json.dumps(document));m["run_config"]=file_record(config)
                else:
                    f["model"].write_bytes(LEGACY.read_bytes());m["inputs"]["physical_model"]=file_record(f["model"])
                f["manifest"].write_text(json.dumps(m))
                with self.assertRaises(ValueError):read_prism_records(f["manifest"],require_current=True)

    def test_model_tamper_fails_both_readers_and_rehashed_ancestry_still_refuses(self):
        with tempfile.TemporaryDirectory() as directory:
            f=prism_record_fixture(Path(directory)/"current",continuation=True)
            original=f["model"].read_bytes();f["model"].write_bytes(b"tamper")
            with self.assertRaises((ValueError,AssertionError)):read_prism_records(f["manifest"])
            with self.assertRaises((ValueError,AssertionError)),contextlib.redirect_stdout(io.StringIO()):verify_run_manifest(f["manifest"])
            f["model"].write_bytes(original)
            m=json.loads(f["manifest"].read_bytes());record=m["inputs"]["parent_coverage_run_manifest"]
            p=Path(record["path"]);parent=json.loads(p.read_bytes());parent["inputs"]["physical_model"]["sha256"]="A"*64
            p.write_text(json.dumps(parent));m["inputs"]["parent_coverage_run_manifest"]=file_record(p);f["manifest"].write_text(json.dumps(m))
            with self.assertRaisesRegex(ValueError,"coverage ancestry"):read_prism_records(f["manifest"])

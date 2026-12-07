"""Published-data reading across processes; these fixtures are not native evidence."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.results.artifacts import OpenedArtifact, open_artifact
from msplatform.io.manifest_records import file_record
from msplatform.io.file_identity import file_sha256
from msplatform.execution.terminal_publication import publish_terminal_state
from msplatform.io.manifest_records import TERMINAL_JOURNAL_NAME


class ArtifactReaderTests(unittest.TestCase):
    def test_reopen_relocated_snapshot_rechecks_manifest_and_data(self):
        moved = self.root / 'moved locations'
        shutil.move(str(self.run), moved)
        resolver = lambda record, base: moved / Path(record['path']).name if base is None else base / record['path']
        original = open_artifact(self.reference, expected_kind='trajectory_result', resolver=resolver)
        reopened = open_artifact(original, expected_kind='trajectory_result')
        self.assertEqual(reopened.reference, original.reference)
        self.assertEqual(reopened.data_records, original.data_records)
        self.assertEqual(reopened.data_locations, original.data_locations)
        with self.assertRaisesRegex(ValueError, 'resolver is ambiguous'):
            open_artifact(original, expected_kind='trajectory_result', resolver=resolver)
        payload = moved / self.data.name
        saved = payload.read_bytes()
        payload.write_bytes(b'tampered')
        with self.assertRaises(AssertionError):
            open_artifact(original, expected_kind='trajectory_result')
        payload.write_bytes(saved)
        (moved / 'run_manifest.json').write_bytes(b'tampered')
        with self.assertRaises(AssertionError):
            open_artifact(original, expected_kind='trajectory_result')

    def test_reopen_rejects_same_record_with_distinct_locations(self):
        document = copy.deepcopy(self.manifest)
        document['products']['flight']['data']['duplicate'] = copy.deepcopy(
            document['products']['flight']['data']['observations'])
        reference = self.reference_after_manifest_edit(document)
        opened = open_artifact(reference, expected_kind='trajectory_result')
        other = self.root / 'same bytes.csv'
        shutil.copyfile(self.data, other)
        locations = opened.data_locations
        locations['duplicate'] = other
        ambiguous = OpenedArtifact(kind=opened.kind, product_id=opened.product_id,
            reference=opened.reference, metadata=opened.metadata, records=opened.data_records,
            paths=locations, producer=opened.producer, manifest_location=opened.manifest_location)
        with self.assertRaisesRegex(ValueError, 'ambiguous locations'):
            open_artifact(ambiguous, expected_kind='trajectory_result')

    def test_resolved_location_snapshot_survives_relocation_and_cannot_mutate_reader(self):
        moved = self.root/'moved locations'
        shutil.move(str(self.run), moved)
        resolver = lambda record, base: moved/Path(record['path']).name if base is None else base/record['path']
        result = open_artifact(self.reference, expected_kind='trajectory_result', resolver=resolver)
        self.assertFalse(self.run.exists())
        self.assertEqual(result.manifest_location, moved/'run_manifest.json')
        self.assertEqual(result.reference, self.reference)
        locations = result.data_locations
        self.assertEqual(locations['observations'], moved/self.data.name)
        locations['observations'] = self.root/'injected'
        locations.clear()
        self.assertEqual(result.data_locations, {'observations':moved/self.data.name})
        bound_record = result.data_record('observations')
        self.assertEqual(bound_record, dict(result.data_records['observations'],
                                            path=str(moved/self.data.name)))
        self.assertEqual(result.data_record('observations', recheck=True), bound_record)
        bound_record['sha256'] = 'injected'
        with self.assertRaises(KeyError):
            result.data_record('missing')
        self.assertEqual(result.data_record('observations')['sha256'], file_sha256(moved/self.data.name))
        (moved/self.data.name).write_bytes(b'changed after opening')
        # A location is a verified-at-open snapshot, never a later integrity proof.
        self.assertEqual(result.data_locations['observations'], moved/self.data.name)
        with self.assertRaises(AssertionError):
            result.data_path('observations')
        (moved/'run_manifest.json').write_bytes(b'changed manifest')
        with self.assertRaises(AssertionError):
            open_artifact(self.reference, expected_kind='trajectory_result', resolver=resolver)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="artifact reader ")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.run = self.root / "producer"
        self.run.mkdir()
        self.data = self.run / "observations.csv"
        self.data.write_text("particle_id,time_us\n7,10\n42,12\n", encoding="utf-8", newline="\n")
        record = file_record(self.data, recorded_path=Path(self.data.name))
        self.manifest = dict(schema_version=2, role="simulation_run_manifest", run_id="reader-fixture",
            project="software_fixture", mode="completed_observation", status="failed",
            inputs={"unused_execution_code":dict(path="missing-old-source.py", exists=True, bytes=1, sha256="0"*64)},
            outputs=[record], products={"flight":dict(schema_version=1, kind="trajectory_result",
                status="complete", metadata=dict(scientific_status="FAIL", mother_ids=[7,42]),
                data={"observations":record})})
        publish_terminal_state(self.run, {"status":"failed"}, self.manifest)
        self.reference = {"manifest":file_record(self.run / "run_manifest.json"), "product_id":"flight"}

    def reference_after_manifest_edit(self, document):
        path = self.run / "run_manifest.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return {"manifest":file_record(path), "product_id":"flight"}

    def test_complete_scientific_failure_can_be_read_without_execution_closure_or_tools(self):
        original = copy.deepcopy(self.reference)
        with patch("subprocess.Popen", side_effect=AssertionError("native process")), \
             patch.object(Path, "write_text", side_effect=AssertionError("data write")), \
             patch.object(Path, "mkdir", side_effect=AssertionError("directory creation")):
            result = open_artifact(self.reference, expected_kind="trajectory_result")
            self.assertEqual(result.data_path("observations").read_text(encoding="utf-8"),
                             "particle_id,time_us\n7,10\n42,12\n")
        self.assertEqual(result.producer["status"], "failed")
        self.assertEqual(result.metadata["scientific_status"], "FAIL")
        result.metadata["mother_ids"].clear()
        result.data_records.clear()
        result.reference.clear()
        self.reference.clear()
        self.assertEqual(result.metadata["mother_ids"], [7,42])
        self.assertEqual(result.reference, original)
        self.assertFalse((self.run / "missing-old-source.py").exists())

    def test_new_process_new_cwd_and_no_tool_path_read_the_same_product(self):
        reference_path = self.root / "reference.json"
        reference_path.write_text(json.dumps(self.reference), encoding="utf-8")
        other = self.root / "other cwd"
        other.mkdir()
        program = """
import json,sys
from pathlib import Path
import importlib.abc
class RejectExecutionImports(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'msplatform.execution' or fullname.startswith('msplatform.execution.') or fullname.split('.')[0] in {'common', 'projects', 'integrations'}:
            raise AssertionError('data reader imported execution or a repository owner: '+fullname)
sys.meta_path.insert(0, RejectExecutionImports())
from msplatform.results import open_artifact
result=open_artifact(json.loads(Path(sys.argv[1]).read_text()),expected_kind='trajectory_result')
assert result.metadata['mother_ids']==[7,42]
assert result.data_path('observations').read_text().splitlines()[2]=='42,12'
print(result.producer['status'])
assert not any(name == 'msplatform.execution' or name.startswith('msplatform.execution.') for name in sys.modules)
"""
        completed = subprocess.run([sys.executable,"-I","-c",program,str(reference_path)], cwd=other,
            env=dict(os.environ, PATH="", PYTHONPATH="", SIMION_HOME=""), capture_output=True,
            text=True, encoding="utf-8", timeout=30, check=False)
        self.assertEqual(completed.returncode, 0, completed.stdout+completed.stderr)
        self.assertEqual(completed.stdout.strip(), "failed")

    def test_bundle_relative_members_survive_move_and_historical_paths_use_explicit_resolver(self):
        old_manifest = self.reference["manifest"]["path"]
        moved = self.root / "moved"
        shutil.move(str(self.run), moved)
        with self.assertRaises(AssertionError):
            open_artifact(self.reference, expected_kind="trajectory_result")
        resolver = lambda record, base: moved / Path(record["path"]).name if base is None else base / record["path"]
        result = open_artifact(self.reference, expected_kind="trajectory_result", resolver=resolver)
        self.assertEqual(result.data_path("observations"), moved / self.data.name)
        self.assertEqual(result.reference["manifest"]["path"], old_manifest)

    def test_manifest_and_payload_tamper_missing_members_and_unbound_records_fail(self):
        self.data.write_text("particle_id,time_us\n7,11\n42,12\n", encoding="utf-8", newline="\n")
        with self.assertRaisesRegex(AssertionError, "SHA-256 changed"):
            open_artifact(self.reference, expected_kind="trajectory_result")
        self.data.unlink()
        with self.assertRaisesRegex(AssertionError, "missing"):
            open_artifact(self.reference, expected_kind="trajectory_result")
        document = copy.deepcopy(self.manifest)
        document["products"]["flight"]["data"]["observations"] = dict(
            path="unbound.csv", exists=True, bytes=0, sha256="0"*64)
        with self.assertRaisesRegex(ValueError, "not bound"):
            open_artifact(self.reference_after_manifest_edit(document), expected_kind="trajectory_result")
        (self.run / "run_manifest.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(AssertionError):
            open_artifact(self.reference, expected_kind="trajectory_result")

    def test_journal_partial_unknown_version_and_kind_are_rejected_without_replay(self):
        journal = self.run / TERMINAL_JOURNAL_NAME
        journal.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "publication is incomplete"):
            open_artifact(self.reference, expected_kind="trajectory_result")
        self.assertTrue(journal.exists())
        journal.unlink()
        for key, value in (("status","running"),("schema_version",99),("schema_version",True)):
            document = copy.deepcopy(self.manifest)
            document[key] = value
            with self.subTest(key=key,value=value), self.assertRaises(ValueError):
                open_artifact(self.reference_after_manifest_edit(document), expected_kind="trajectory_result")
        for key, value in (("status","partial"),("schema_version",99),("schema_version",True),("kind","field_bundle")):
            document = copy.deepcopy(self.manifest)
            document["products"]["flight"][key] = value
            with self.subTest(product_key=key,value=value), self.assertRaises(ValueError):
                open_artifact(self.reference_after_manifest_edit(document), expected_kind="trajectory_result")

    def test_data_member_is_revalidated_before_later_consumption(self):
        result = open_artifact(self.reference, expected_kind="trajectory_result")
        self.data.write_text("particle_id,time_us\n7,11\n42,12\n", encoding="utf-8", newline="\n")
        with self.assertRaisesRegex(AssertionError, "SHA-256 changed"):
            result.data_path("observations")
        with self.assertRaisesRegex(AssertionError, "SHA-256 changed"):
            result.data_record("observations", recheck=True)
        with self.assertRaisesRegex(ValueError, "no declared data member"):
            result.data_path("unrecorded")
        with self.assertRaises(KeyError):
            result.data_record("unrecorded", recheck=True)

    def oa_product_fixture(self, kind, product_id, status, metadata, members, *, version=1):
        root = self.root / kind
        root.mkdir()
        records = {}
        for name in members:
            filename = {'detector_events': 'detector_events.parquet', 'analysis_request': 'analysis_request.json'}.get(name, name)
            path = root / filename
            path.write_text("software evidence\n", encoding="utf-8", newline="\n")
            records[name] = file_record(path, recorded_path=Path(filename))
        manifest = dict(schema_version=2, role="simulation_run_manifest", run_id=root.name,
                        project="single_reflection_oa_tof_mass_analyzer", mode=kind, status=status,
                        inputs={}, outputs=list(records.values()), products={product_id: dict(
                            schema_version=version, kind=kind, status="complete", metadata=metadata, data=records)})
        publish_terminal_state(root, {"status": status}, manifest)
        path = root / "run_manifest.json"
        return {"manifest": file_record(path), "product_id": product_id}, manifest

    def test_oa_saved_model_retains_failed_phase_evidence_and_checks_its_identity(self):
        kind = "oa_two_zone_saved_model"
        metadata = dict(field_solver="comsol", particle_tracer="comsol", accelerator_variant="two_zone",
                        particle_count=100, solution_tag="sol2", dataset_tag="pdset1", native_particle_solve_count=1,
                        scientific_qualification="not_granted", model_save_state="raw_complete",
                        export_status="complete", analysis_status="failed", sync_status="not_run")
        members = ("model", "saved_context", "resolved_contract", "source", "source_validation", "analysis_contract",
                   "build_report", "build_completion", "detector_events", "analysis_request")
        reference, manifest = self.oa_product_fixture(kind, "saved_model", "failed", metadata, members, version=2)
        result = open_artifact(reference, expected_kind=kind)
        self.assertEqual(result.producer["status"], "failed")
        self.assertEqual(result.metadata["analysis_status"], "failed")
        self.assertEqual(set(result.data_records), set(members))
        path = result.data_path("model")
        actual = path.read_bytes()
        path.write_bytes(b"!" + actual[1:])
        with self.assertRaisesRegex(AssertionError, "SHA-256 changed"):
            open_artifact(reference, expected_kind=kind)
        path.write_bytes(actual)

        manifest_path = result.manifest_location
        for error in ("stage outcomes", "model metadata", "model evidence", "unknown-version", "canonical typed"):
            with self.subTest(error=error):
                altered = copy.deepcopy(manifest)
                product = altered["products"]["saved_model"]
                if error == "stage outcomes":
                    altered["status"] = "success"
                elif error == "model metadata":
                    product["metadata"]["solution_tag"] = "sol1"
                elif error == "model evidence":
                    del product["data"]["detector_events"]
                elif error == "unknown-version":
                    product["schema_version"] = 1
                else:
                    product["data"]["detector_events"]["path"] = "events.csv"
                manifest_path.write_text(json.dumps(altered), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, error):
                    open_artifact(dict(reference, manifest=file_record(manifest_path)), expected_kind=kind)

    def test_oa_transport_and_cad_cold_read_enforce_their_own_scope(self):
        cases = (
            ("oa_two_zone_simion_evaluation", "evaluation", dict(particle_tracer="simion",
                accelerator_variant="two_zone", particle_count=100, trajectory_quality=8,
                scientific_qualification="not_granted", execution_scope="functional_transport"),
             ("source", "source_validation", "resolved_contract", "baseline", "template_iob", "template_con",
              "template_registration", "component_pa_plan", "implementation", "native_iob", "native_runtime_receipt",
              "runtime_structure_report", "build_summary", "build_completion", "flight_completion", "particles",
              "diagnostics", "transport_summary"), "trajectory_quality", 7, "completed functional evidence"),
            ("solidworks_saved_model_cad", "cad", dict(cad_system="SolidWorks", cad_major_revision=30,
                native_field_solve_count=0, native_particle_solve_count=0, native_reopen_status="not_verified",
                scientific_qualification="not_granted", component_count=1,
                source_model_reference={"manifest": self.reference["manifest"], "product_id": "saved_model"}),
             ("source_model", "source_context", "report", "cad_report", "assembly", "step", "component_manifest",
              "part_0001", "part_step_0001"), "component_count", True, "component count differs"),
        )
        for kind, product_id, metadata, members, key, wrong_value, error in cases:
            with self.subTest(kind=kind):
                reference, manifest = self.oa_product_fixture(kind, product_id, "success", metadata, members)
                result = open_artifact(reference, expected_kind=kind)
                self.assertEqual(result.producer["status"], "success")
                self.assertEqual(set(result.data_records), set(members))
                manifest["products"][product_id]["metadata"][key] = wrong_value
                manifest_path = result.manifest_location
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, error):
                    open_artifact(dict(reference, manifest=file_record(manifest_path)), expected_kind=kind)

    def test_explicit_native_record_uses_the_shared_unbuffered_tier_without_policy_lookup(self):
        # Reduce the byte threshold for this dispatch oracle; no native PA or
        # real large-file I/O qualification is claimed by the small fixture.
        document = copy.deepcopy(self.manifest)
        record = document["outputs"][0]
        record["retention_role"] = "solver_native_binary"
        document["products"]["flight"]["data"]["observations"] = copy.deepcopy(record)
        reference = self.reference_after_manifest_edit(document)
        reference["manifest"]["retention_role"] = "scientific_metadata"
        with patch("msplatform.io.manifest_records._UNBUFFERED_SOLVER_PAYLOAD_BYTES",8), \
             patch("msplatform.io.manifest_records.file_sha256_unbuffered",wraps=file_sha256) as unbuffered, \
             patch("msplatform.execution.resources.resource_path",side_effect=AssertionError("policy lookup")):
            result = open_artifact(reference,expected_kind="trajectory_result")
            self.assertEqual(result.data_path("observations"),self.data)
        self.assertEqual(unbuffered.call_count,2)
        self.assertTrue(all(call.args == (self.data,) for call in unbuffered.call_args_list))


if __name__ == "__main__":
    unittest.main()

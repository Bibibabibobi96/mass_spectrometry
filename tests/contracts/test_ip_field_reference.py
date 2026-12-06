"""Existing owner-manifest projections; every PA here is inert test data."""
from __future__ import annotations

import copy
import os
from contextlib import ExitStack
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch
import json
from pathlib import Path
import tempfile
import unittest

from msplatform.applications import ip_field_adoption as reference
from tests.components.ion_processor import test_functional as fixtures


class IpFieldReferenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ip_field_reference_")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def fixture(self, name: str = "case", status: str = "success") -> tuple:
        root = self.root / name
        root.mkdir()
        return fixtures.NativeFieldReferenceTests().make_family_fixture(root, status)

    def store_fixture(self, name="current", *, status="success", failure_reason=None):
        from msplatform.storage import ArtifactStore
        store = ArtifactStore(self.root/name/"store")
        run_id = "20261029_120000__test__simion__field-owner-fixture"
        with store.inplace_asset("native_stage", "INERT_FIELD_ADOPTION_" + name, run_id=run_id) as (asset, base, claim, seal):
            parent, child, model, family = fixtures.NativeFieldReferenceTests().make_family_fixture(
                self.root/name/"working", status,
                parent_directory=base/"runs"/run_id)
            (child/"inputs/resolved_model.json").write_text(json.dumps(model), encoding="utf-8")
            (child/"inputs/source.csv").write_bytes(b"INERT MOTHER ID/SEED INPUT; DO NOT RESAMPLE\n")
            (child/"run_config.json").write_text(json.dumps({"inputs": {"existing": "preserved"}}), encoding="utf-8")
            seal(failure_reason=failure_reason)
        return store, asset, parent, child, model, family

    def test_adoption_updates_existing_inputs_with_the_original_owner_reference(self) -> None:
        store, asset, parent, child, model, family = self.store_fixture("adopt")
        (child / "inputs/resolved_model.json").write_text(json.dumps(model), encoding="utf-8")
        (child / "run_config.json").write_text(json.dumps({"inputs": {"existing": "preserved"}}), encoding="utf-8")
        before = {path: path.read_bytes() for path in family}
        reference.main(["--run", str(child), "--native-field-run", str(parent), "--store-root", str(store.root)])
        config = json.loads((child / "inputs/resolved_model.json").read_text())
        self.assertEqual(config["native_field"]["directory"], str(parent / "simion"))
        self.assertIn('ion_processor_native_field_v1', (child / "simion/frozen_config.lua").read_text())
        inputs = json.loads((child / "run_config.json").read_text())["inputs"]
        self.assertEqual(inputs["existing"], "preserved")
        self.assertEqual(inputs["native_field_manifest"], str(parent / "run_manifest.json"))
        self.assertEqual({path: path.read_bytes() for path in family}, before)
        self.assertFalse(any((child / "simion").glob("*.pa*")))

    def test_original_failed_owner_with_completed_refine_remains_explicitly_usable(self) -> None:
        parent, child, model, family = self.fixture(status="failed")
        result = reference.bind_native_field(child, model, parent)
        self.assertEqual(result["native_field_manifest"], str(parent / "run_manifest.json"))
        self.assertEqual(len(json.loads((child / "inputs/native_field_consumption.json").read_text())["family_records"]), len(family))

    def test_adoption_refuses_same_nested_and_junction_source_before_writes(self) -> None:
        parent, child, _, _ = self.fixture("directory-alias")
        before = {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()}
        for target in (parent, parent/"nested-consumer", parent.parent):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "distinct nonnested"):
                reference.adopt_native_field(target, parent)
        if os.name == "nt":
            alias = child.parent/"parent-junction"
            result = subprocess.run(["cmd", "/c", "mklink", "/J", str(alias), str(parent)],
                cwd=child.parent, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            try:
                with self.assertRaisesRegex(ValueError, "distinct nonnested"):
                    reference.adopt_native_field(alias, parent)
            finally:
                alias.rmdir()
            consumer = child.parent/"output-junction-consumer"
            consumer.mkdir()
            alias = consumer/"inputs"
            result = subprocess.run(["cmd", "/c", "mklink", "/J", str(alias), str(parent/"inputs")],
                cwd=child.parent, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            try:
                with self.assertRaisesRegex(ValueError, "aliases an immutable source record"):
                    reference.adopt_native_field(consumer, parent)
            finally:
                alias.rmdir()
        self.assertEqual(before, {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()})

    def test_adoption_refuses_hardlinked_outputs_to_explicit_source_records(self) -> None:
        for index, relative in enumerate(("inputs/resolved_model.json", "run_config.json",
                "simion/frozen_config.lua", "inputs/native_field_consumption.json")):
            with self.subTest(output=relative):
                parent, child, model, _ = self.fixture("hardlink-" + str(index))
                (child/"inputs/resolved_model.json").write_text(json.dumps(model), encoding="utf-8")
                target = child/relative
                target.unlink(missing_ok=True)
                os.link(parent/"inputs/resolved_model.json", target)
                before = {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()}
                with self.assertRaisesRegex(ValueError, "aliases an immutable source record"):
                    reference.adopt_native_field(child, parent)
                self.assertEqual(before, {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()})
                self.assertEqual(target.read_bytes(), (parent/"inputs/resolved_model.json").read_bytes())

    def test_ready_store_field_holds_scope_without_pa_rehash(self) -> None:
        from msplatform.applications import ion_processor as application
        from msplatform.compute.api import calculate
        from msplatform.compute.ion_processor import IonProcessorNativeRequest
        from msplatform.io import manifest_records
        import msplatform.storage.store as store_module
        store, asset, parent, child, _, family = self.store_fixture("held", status="failed")
        simion = self.root/"simion.exe";simion.write_bytes(b"INERT EXECUTABLE; NEVER RUN")
        context = SimpleNamespace(tools={"simion": simion})
        scope = dict(store=store, required_source_assets=set())
        mother = (child/"inputs/source.csv").read_bytes()
        parent_before = {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()}
        real_hash = manifest_records.file_sha256
        def no_pa_hash(path):
            self.assertNotIn(Path(path).resolve(), family)
            return real_hash(path)
        def submitted(*args, **kwargs):
            self.assertEqual(kwargs["action"].keywords["field_source_asset"], asset)
            with store._db() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM claims WHERE asset_id=?", (asset,)).fetchone()[0], 1)
            with self.assertRaises(PermissionError):
                (parent/"run_manifest.json").write_bytes(b"blocked")
            reference.adopt_native_field(child, parent)
            return {"status": "CONTROLLED_ADMISSION_ONLY"}
        with patch.object(application, "current_managed_native_store", return_value=scope), \
                patch.object(application, "run_managed_stage", side_effect=submitted), \
                patch.object(store_module, "_records", side_effect=AssertionError("no full PA rescan")), \
                patch.object(reference, "file_sha256", side_effect=no_pa_hash), \
                patch.object(manifest_records, "file_sha256", side_effect=no_pa_hash):
            calculate(IonProcessorNativeRequest(native_field_run=parent),
                context=context, artifact_store=store, run_id="controlled-no-process")
        self.assertEqual(scope["required_source_assets"], {asset})
        with store._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM claims WHERE asset_id=?", (asset,)).fetchone()[0], 0)
        self.assertEqual(parent_before, {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()})
        self.assertEqual((child/"inputs/source.csv").read_bytes(), mother)
        self.assertEqual(store.asset_status(asset)["state"], "ready")

    def test_native_field_requires_this_ready_store_and_sealed_identity(self) -> None:
        from msplatform.applications import ion_processor as application
        from msplatform.storage import ArtifactStore
        store, _, parent, _, _, _ = self.store_fixture("ready-refusal")
        foreign = ArtifactStore(self.root/"other-store")
        _, _, failed, _, _, _ = self.store_fixture("failed", status="failed", failure_reason="INERT failure evidence; no native solve")
        failed_store = ArtifactStore(self.root/"failed/store")
        raw, _, _, _ = self.fixture("bare")
        for selected_store, source, message in ((foreign, parent, "explicit Store"),
                (store, raw, "explicit Store"), (failed_store, failed, "ready Store")):
            with self.subTest(source=source), ExitStack() as held, self.assertRaisesRegex(ValueError, message):
                application.guard_native_field_source(held, selected_store, source/"run_manifest.json")
        # Same Store directory and a ready flag cannot replace the sealed catalogue hash.
        manifest = parent/"run_manifest.json"
        original = manifest.read_bytes()
        document = json.loads(original);document["status"] = "failed"
        manifest.write_text(json.dumps(document), encoding="utf-8")
        try:
            with ExitStack() as held, self.assertRaisesRegex(ValueError, "sealed Store identity"):
                application.guard_native_field_source(held, store, manifest)
        finally:
            manifest.write_bytes(original)

    def test_action_retains_only_actually_adopted_field_even_on_native_failure(self) -> None:
        from msplatform.applications import ion_processor as application
        store, asset, parent, _, _, _ = self.store_fixture("failure-retention")
        before = {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()}
        profile = self.root/"profile.json";profile.write_text("{}", encoding="utf-8")
        for adopted in (False, True):
            with self.subTest(adopted=adopted):
                inputs = self.root/("action-" + str(adopted));inputs.mkdir()
                session = SimpleNamespace(input_dir=inputs, add_input=lambda *args: None)
                consumption = inputs/"native_field_consumption.json"
                scope = dict(store=store, required_source_assets=set())
                failure = RuntimeError("CONTROLLED native failure; no process was launched")
                def failed_leaf(*args, **kwargs):
                    if adopted:
                        consumption.write_text("INERT consumption marker; no PA measured", encoding="utf-8")
                    raise failure
                with patch.object(application, "_launch_native_evaluation", side_effect=failed_leaf), \
                        patch.object(application, "current_managed_native_store", return_value=scope), \
                        patch.object(application, "declare_stage_payload", return_value=[consumption] if adopted else []), \
                        self.assertRaisesRegex(RuntimeError, "CONTROLLED native failure"):
                    application._execute(session, inputs={"configuration_directory": None},
                        profile={"source_path": str(profile)}, launcher_record={}, adapter_record={}, field_source_asset=asset)
                self.assertEqual(scope["required_source_assets"], {asset} if adopted else set())
                self.assertEqual(failure.failure_output_paths, [consumption] if adopted else [])
        self.assertEqual(before, {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()})

    def test_replay_logical_owner_does_not_require_unused_pa_but_adoption_does(self) -> None:
        from msplatform.applications import ion_processor as application
        store, asset, parent, child, _, family = self.store_fixture("unused-pa")
        original = family[0].read_bytes();family[0].unlink()
        scope = dict(store=store, required_source_assets=set())
        try:
            with patch.object(application, "current_managed_native_store", return_value=scope), ExitStack() as held:
                record, actual = application._guard_replay_field_owner(held, store, parent/"run_manifest.json")
                self.assertEqual(actual, asset)
                self.assertEqual(Path(record["path"]), parent/"run_manifest.json")
                self.assertFalse(scope["required_source_assets"])
                # Classification may still select the original complete data (zero-native path).
                with store._db() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM claims WHERE asset_id=?", (asset,)).fetchone()[0], 1)
            with ExitStack() as held, self.assertRaisesRegex(ValueError, "member metadata differs"):
                application.guard_native_field_source(held, store, parent/"run_manifest.json")
            with self.assertRaisesRegex(ValueError, "member metadata differs"):
                reference.main(["--run", str(child), "--native-field-run", str(parent), "--store-root", str(store.root)])
            self.assertFalse((child/"simion/frozen_config.lua").exists())
        finally:
            family[0].write_bytes(original)

    def test_scientific_refine_gem_and_member_metadata_mismatches_reject(self) -> None:
        for mode in ("projection", "refine", "gem", "missing_member", "duplicate_member"):
            with self.subTest(mode=mode):
                parent, child, model, family = self.fixture(mode)
                if mode == "projection":
                    model["native_projection"]["electrode_ids"] = [1]
                elif mode == "refine":
                    model["numerics"]["refine_convergence_v"] = 1e-3
                elif mode == "gem":
                    (child / "simion/processor.gem").write_text("different geometry", encoding="utf-8")
                elif mode == "missing_member":
                    family[-1].unlink()
                else:
                    manifest_path = parent / "run_manifest.json"
                    manifest = json.loads(manifest_path.read_text())
                    manifest["outputs"].append(copy.deepcopy(manifest["outputs"][0]))
                    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                with self.assertRaises(ValueError):
                    reference.bind_native_field(child, model, parent)
                self.assertFalse((child / "inputs/native_field_consumption.json").exists())

    def test_incomplete_terminal_publication_propagates_actual_verifier_error(self) -> None:
        parent, child, model, _ = self.fixture()
        (parent / ".run_terminal_publication.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "run terminal publication is incomplete; replay its journal"):
            reference.bind_native_field(child, model, parent)
        self.assertFalse((child / "inputs/native_field_consumption.json").exists())

    def test_detached_private_adoption_uses_only_frozen_reader_and_refuses_old_entry(self) -> None:
        from msplatform.execution.inputs import enumerate_python_sources, freeze_python_package
        repo = Path(__file__).resolve().parents[2]
        code = self.root/"detached-code"
        freeze_python_package(repo, code, relative_paths=enumerate_python_sources(repo,
            package_roots=("src/msplatform",), provider_root="src/msplatform", resource_suffixes=(".json",)))
        store, _, parent, child, _, family = self.store_fixture("frozen")
        before = {path: path.read_bytes() for path in family}
        mother = (child/"inputs/source.csv").read_bytes()
        bootstrap = (
            "import sys,runpy,importlib.util;from pathlib import Path;"
            "root=Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root)];"
            "module=sys.argv[2];spec=importlib.util.find_spec(module);"
            "assert spec is None or Path(spec.origin).resolve()==(root/'src'/Path(*module.split('.'))).with_suffix('.py').resolve();"
            "sys.argv=[module,*sys.argv[3:]];runpy.run_module(module,run_name='__main__')")
        def invoke(module, *args):
            return subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap,
                str(code), module, *args], cwd=self.root, capture_output=True,
                text=True, encoding="utf-8", timeout=60)
        current = "msplatform.applications.ip_field_adoption"
        args = ("--run", str(child), "--native-field-run", str(parent), "--store-root", str(store.root))
        result = invoke(current, *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({path: path.read_bytes() for path in family}, before)
        self.assertEqual((child/"inputs/source.csv").read_bytes(), mother)
        self.assertFalse(any((child/"simion").glob("*.pa*")))
        old = invoke("msplatform.workflows.ion_processor.functional", "--run", str(child),
                     "--action", "adopt-native-field", "--native-field-run", str(parent))
        self.assertNotEqual(old.returncode, 0)
        self.assertEqual(old.stderr.splitlines()[-1], "ModuleNotFoundError: No module named 'msplatform.workflows'")
        self.assertFalse((code/"src/msplatform/workflows/ion_processor/field_reference.py").exists())
        (code/"src/msplatform/results/ip_native_field.py").unlink()
        denied = invoke(current, *args)
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn("ModuleNotFoundError", denied.stderr)
        self.assertIn("msplatform.results.ip_native_field", denied.stderr)
        self.assertTrue((repo/"src/msplatform/results/ip_native_field.py").is_file())

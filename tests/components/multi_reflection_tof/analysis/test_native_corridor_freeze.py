from __future__ import annotations

import json
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tests.components.multi_reflection_tof.test_support.mr_geometry_inputs import geometry_authority
from tests.simion.test_pa_family_cache import write_historical_family
from msplatform.adapters.simion.native_corridor_plan import derive_native_corridor_plan
from msplatform.applications.mr_geometry_admission import mr_geometry_sources_sha256, resolve_mr_geometry
from msplatform.applications.mr_corridor_preparation import freeze_native_corridor_inputs, require_current_corridor_builder
from msplatform.contracts.mr_corridor_freeze import FROZEN_NAMES, IDENTITY_NAME, MANIFEST_NAME
from msplatform.adapters.simion.mr_corridor_geometry import (
    build_native_corridor_gem,
)
from msplatform.adapters.simion.mr_corridor_identity import (
    build_native_corridor_identity,
    native_corridor_family_filenames,
)
from msplatform.adapters.simion.pa_identity import PAFamilyCacheError
from msplatform.applications.pa_family_store import advance_store_pa_family_transaction
from msplatform.applications.mr_geometry_admission import (
    read_accelerator_geometry_authority,
)
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import file_record
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.storage import ArtifactStore


PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof"
CONTRACT = PROJECT / "config/mr_physical_model_v2.json"


def _identity(role: str) -> dict[str, object]:
    return {
        "geometry": {"role": role},
        "gem": {"sha256": "a" * 64},
        "basis_namespace": {"ids": [1]},
        "mesh": {"mm_per_gu": [1, 1, 1]},
        "grid_phase": {"origin_mm": [0, 0, 0]},
        "surface": "none",
        "simion_identity": {"release": "fixture", "executable_sha256": "b" * 64},
        "refine_policy": {"mode": "fixture"},
        "builder_identity": {"fixture": "v1"},
    }


class NativeCorridorFreezeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.physical_model = read_current_physical_model(CONTRACT)
        expected = geometry_authority(cls.physical_model.document)
        cls.geometry_authority = read_accelerator_geometry_authority(
            cls.physical_model.document,
            component_contract_path=Path(expected["source_refs"][0]["path"]),
            geometry_profile_id=expected["geometry_profile_id"],
        )
        geometry = resolve_mr_geometry(cls.physical_model.document, accelerator_geometry_authority=cls.geometry_authority)
        cls.canonical_plan = derive_native_corridor_plan(cls.physical_model.document, resolved_geometry=geometry)
        cls.canonical_gem = build_native_corridor_gem(cls.canonical_plan, geometry, CONTRACT)

    def setUp(self) -> None:
        self.temporary = TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.physical_ids = sorted(
            int(physical)
            for physical, local in self.canonical_plan[
                "physical_to_local_electrode_id"
            ].items()
            if int(local) > 0
        )
        self.store = ArtifactStore(self.root / "store")
        self.coarse_manifest = self._publish_inert_generation(
            _identity("coarse"), {"mrtof_analyzer.pa#": b"coarse-raw-fixture"}
        )
        self.coarse_raw = self.coarse_manifest.with_name("mrtof_analyzer.pa#")
        self.simion = self.root / "simion.exe"
        self.simion.write_bytes(b"synthetic-simion")
        self.gem = self.root / "mrtof_analyzer_corridor.gem"
        self.gem.write_text(self.canonical_gem, encoding="utf-8", newline="\n")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _governed_output(
        self, owner_kind: str = "component", legacy: bool = False
    ) -> tuple[Path, Path]:
        owner = "instrument_assembly" if owner_kind == "assembly" else "multi_reflection_tof"
        store = self.root / "store"
        run_id = "20260923_120000__build__simion__mrtof-native-corridor-response-bank"
        if legacy:
            run = self.root / "artifacts/projects" / owner / "runs" / run_id
        else:
            run = store / "assets/native_stage/aa" / ("a" * 32) / "runs" / run_id
        inputs = run / "inputs"
        logs = run / "logs"
        inputs.mkdir(parents=True, exist_ok=True)
        logs.mkdir(exist_ok=True)
        config = {
            "schema_version": 2,
            "run_id": run.name,
            "project": owner,
            "mode": "native_corridor_detached_response_bank",
            "inputs": {},
            "paths": {"artifact_root": str(store)},
            "artifact_retention": {"policy_version": 1, "class": "compact", "reason": None},
        }
        if legacy:
            config["capacity_ledger_lifecycle"] = {"schema_version": 1, "enabled": True}
        config_path = run / "run_config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        if not legacy:
            (logs / "capacity_session.json").write_text(json.dumps({
                "role": "store_native_stage_capacity", "status": "active", "artifact_root": str(store),
            }), encoding="utf-8")
        manifest = {
            "schema_version": 2,
            "role": "simulation_run_manifest",
            "status": "checkpoint",
            "run_id": run.name,
            "project": owner,
            "mode": "native_corridor_detached_response_bank",
            "run_config": file_record(config_path),
        }
        (run / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return config_path, inputs / "native_corridor_freeze"

    def _freeze(
        self, output: Path | None = None, run_config: Path | None = None
    ) -> dict[str, object]:
        if run_config is None:
            run_config, governed_output = self._governed_output()
            output = governed_output if output is None else output
        elif output is None:
            raise AssertionError("explicit governed run config requires an output")

        return freeze_native_corridor_inputs(
            physical_model=self.physical_model,
            coarse_generation_manifest=self.coarse_manifest,
            simion_executable=self.simion,
            simion_release="SIMION fixture",
            output_directory=output,
            run_config_path=run_config,
            canonical_gem_path=self.gem,
            accelerator_geometry_authority=self.geometry_authority,
        )

    def test_old_frozen_inputs_remain_readable_but_changed_writer_cannot_resume(self) -> None:
        from msplatform.adapters.simion.mr_corridor_identity import native_corridor_builder_hashes
        from msplatform.results.mr_corridor_inputs import read_frozen_corridor_inputs

        _, output = self._governed_output()
        self._freeze(output)
        require_current_corridor_builder(output)
        frozen = read_frozen_corridor_inputs(output)
        changed = native_corridor_builder_hashes()
        name = "native_corridor_geometry_generator_sha256"
        changed[name] = ("0" if changed[name][0] != "0" else "1") + changed[name][1:]
        with patch("msplatform.applications.mr_corridor_preparation.native_corridor_builder_hashes",
                   return_value=changed):
            with self.assertRaisesRegex(ModelContractError, "writer sources differ"):
                require_current_corridor_builder(output)
            self.assertEqual(read_frozen_corridor_inputs(output), frozen)

    def test_freeze_is_four_files_and_identical_rerun_is_hit(self) -> None:
        _, output = self._governed_output()
        first = self._freeze(output)
        first_bytes = {name: (output / name).read_bytes() for name in FROZEN_NAMES}
        second = self._freeze(output)
        self.assertEqual(first["disposition"], "published")
        self.assertEqual(second["disposition"], "hit")
        self.assertEqual({item.name for item in output.iterdir()}, set(FROZEN_NAMES))
        self.assertEqual(
            first_bytes, {name: (output / name).read_bytes() for name in FROZEN_NAMES}
        )
        for name in FROZEN_NAMES:
            self.assertEqual((output / name).stat().st_mode & stat.S_IWRITE, 0)
        manifest = json.loads((output / FROZEN_NAMES[-1]).read_text(encoding="utf-8"))
        self.assertEqual(manifest["role"], "mrtof_native_corridor_frozen_inputs")
        self.assertEqual(len(manifest["files"]), 3)
        self.assertEqual(
            sorted(record["name"] for record in manifest["files"]),
            sorted(FROZEN_NAMES[:3]),
        )
        recipe = json.loads((output / FROZEN_NAMES[2]).read_text(encoding="utf-8"))
        self.assertEqual(len(recipe["response_recipes"]), 8)
        self.assertEqual(recipe["response_recipes"][0]["physical_ids"], [2, 7])
        self.assertEqual(recipe["response_recipes"][-1]["physical_ids"], [17])
        self.assertEqual(
            recipe["response_recipes"][0]["scratch_basis_names"],
            ["mrtof_analyzer.pa2", "mrtof_analyzer.pa7"],
        )
        self.assertNotIn("source_generation_identity", recipe)
        self.assertEqual(
            set(manifest["inputs"]),
            {
                "baseline_contract",
                "canonical_gem",
                "simion_identity",
                "coarse_raw_generation",
                "accelerator_geometry_authority",
            },
        )
        self.assertEqual(
            manifest["inputs"]["accelerator_geometry_authority"],
            self.geometry_authority,
        )
        self.assertEqual(
            manifest["inputs"]["baseline_contract"],
            {"bytes": CONTRACT.stat().st_size, "sha256": file_sha256(CONTRACT).lower()},
        )
        identity = json.loads((output / IDENTITY_NAME).read_text(encoding="utf-8"))
        self.assertIn(
            "physical_basis_builder_sha256", identity["builder_identity"]
        )
        self.assertNotIn(
            "source_generation",
            identity["refine_policy"]["response_recipe_identity"],
        )

    def test_freeze_never_hashes_large_pa_payloads(self) -> None:
        from msplatform.adapters.simion import pa_family_records as cache_module
        from msplatform.adapters.simion import mr_corridor_identity as identity
        from msplatform.applications import mr_corridor_preparation as module

        original = module.file_sha256

        def guarded(path: Path) -> str:
            if Path(path).suffix.lower().startswith(".pa") or Path(path).name.endswith(".pa#"):
                raise AssertionError("freeze must not hash PA payloads")
            return original(path)

        with (
            patch.object(module, "file_sha256", side_effect=guarded),
            patch.object(cache_module, "file_sha256", side_effect=guarded),
            patch.object(identity, "file_sha256", side_effect=guarded),
        ):
            result = self._freeze()
        self.assertEqual(result["disposition"], "published")

    def _publish_inert_generation(self, identity: dict, members: dict[str, bytes]) -> Path:
        names = tuple(members)
        build = advance_store_pa_family_transaction(self.store, identity, names)
        self.assertEqual(build.action_required, "build")
        for name, payload in members.items():
            (build.build_directory / name).write_bytes(payload)
        sealed = advance_store_pa_family_transaction(self.store, identity, names)
        self.assertEqual(sealed.action_required, "verify")
        verifier = self.root / "inert_reopen.lua"
        verifier.write_text("-- software fixture only", encoding="utf-8")
        log = self.root / "inert_reopen.log"
        log.write_text("NATIVE_REOPEN=PASS", encoding="utf-8")
        evidence = {
            "schema_version": 1,
            "role": "simion_pa_family_verification",
            "status": "pass",
            "cache_key": sealed.cache_key,
            "inventory_sha256": sealed.inventory_sha256,
            "solver_release": "SIMION 2020",
            "verifier_path": str(verifier),
            "verifier_sha256": file_sha256(verifier),
            "verification_output_path": str(log),
            "verification_output_sha256": file_sha256(log),
        }
        published = advance_store_pa_family_transaction(
            self.store, identity, names, verification_evidence=evidence
        )
        return published.generation_directory / "cache_manifest.json"

    def _replace_coarse_generation(self, names: list[str]) -> None:
        self.coarse_manifest = self._publish_inert_generation(
            _identity("variant"), {name: name.encode("ascii") for name in names}
        )

    def test_historical_coarse_generation_cannot_prepare_a_new_run(self) -> None:
        payload = self.root / "old_payload"
        payload.mkdir()
        (payload / self.coarse_raw.name).write_bytes(b"recorded-coarse")
        historical = write_historical_family(
            self.root / "old_cache",
            _identity("old"),
            payload,
            [self.coarse_raw.name],
            recovery_policy="none",
        )
        self.coarse_manifest = historical.generation_directory / "cache_manifest.json"
        before = self.coarse_manifest.read_bytes()
        _, output = self._governed_output()
        with self.assertRaisesRegex(ModelContractError, "requires a current Store generation"):
            self._freeze(output)
        self.assertFalse(output.exists())
        self.assertEqual(self.coarse_manifest.read_bytes(), before)
        self.assertEqual(self.coarse_manifest.with_name(self.coarse_raw.name).read_bytes(), b"recorded-coarse")

    def test_private_cli_builds_and_freezes_current_inputs_from_outside_checkout(self) -> None:
        authority = self.geometry_authority
        component_path = Path(authority["source_refs"][0]["path"])
        common = [
            "--contract", str(CONTRACT),
            "--accelerator-component-contract", str(component_path),
            "--accelerator-geometry-profile-id", authority["geometry_profile_id"],
        ]
        executable = [
            sys.executable, "-B", "-m", "msplatform.applications.mr_corridor_preparation"
        ]
        run_config, freeze = self._governed_output()
        gem = self.root / "generated.gem"
        geometry = subprocess.run(
            [*executable, "geometry", *common, "--output", str(gem)],
            cwd=self.root, capture_output=True, text=True, timeout=30
        )
        self.assertEqual(geometry.returncode, 0, geometry.stderr)
        self.assertEqual(gem.read_bytes(), self.gem.read_bytes())
        result = subprocess.run(
            [
                *executable, "freeze", *common, "--coarse-generation-manifest",
                str(self.coarse_manifest), "--simion-executable", str(self.simion),
                "--simion-release", "SIMION fixture", "--output-directory", str(freeze),
                "--run-config", str(run_config), "--canonical-gem", str(gem),
            ],
            cwd=self.root, capture_output=True, text=True, timeout=30
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["disposition"], "published")
        self.assertEqual(self._freeze(freeze, run_config)["disposition"], "hit")
        self.assertEqual({member.name for member in freeze.iterdir()}, set(FROZEN_NAMES))

        manifest_path = freeze / MANIFEST_NAME
        frozen_before = manifest_path.read_bytes()
        bound_gem = self.root / "bound.gem"
        bound = subprocess.run(
            [*executable, "geometry", *common, "--frozen-input-manifest", str(manifest_path),
             "--output", str(bound_gem)],
            cwd=self.root, capture_output=True, text=True, timeout=30
        )
        self.assertEqual(bound.returncode, 0, bound.stderr)
        self.assertEqual(bound_gem.read_bytes(), self.gem.read_bytes())

        rejected_gem = self.root / "rejected.gem"
        changed_author = self.root / CONTRACT.name
        changed_author.write_bytes(CONTRACT.read_bytes() + b"\n")
        changed = subprocess.run(
            [*executable, "geometry", *common, "--contract", str(changed_author),
             "--frozen-input-manifest", str(manifest_path), "--output", str(rejected_gem)],
            cwd=self.root, capture_output=True, text=True, timeout=30
        )
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn("physical model differs from its corridor freeze", changed.stderr)
        self.assertFalse(rejected_gem.exists())
        self.assertEqual(manifest_path.read_bytes(), frozen_before)

        recorded = Path(__file__).with_name("fixtures") / "mr_physical_model_v1.json"
        rejected = subprocess.run(
            [*executable, "geometry", *common, "--contract", str(recorded),
             "--output", str(rejected_gem)],
            cwd=self.root, capture_output=True, text=True, timeout=30
        )
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("mrtof_physical_model_input", rejected.stderr)
        self.assertFalse(rejected_gem.exists())
        for module in ("native_corridor_geometry", "native_corridor_freeze", "native_corridor_identity"):
            retired = subprocess.run(
                [sys.executable, "-B", "-m", f"msplatform.backends.simion.{module}", "--help"],
                cwd=self.root, capture_output=True, text=True, timeout=30
            )
            self.assertNotEqual(retired.returncode, 0, retired.stdout)
            self.assertIn("No module named", retired.stderr)

    def test_qualification_binds_only_the_frozen_author_before_managed_admission(self) -> None:
        from msplatform.applications import native_pa_stages
        from msplatform.execution.run_session import RunSession

        run_store_corridor_action = native_pa_stages.run_store_corridor_action
        package = Path(native_pa_stages.__file__).resolve().parents[1]
        qualification_script = package / "applications/resources/run_native_corridor_qualification.ps1"
        response_script = package / "applications/resources/run_native_corridor_response_bank.ps1"
        config, frozen = self._governed_output()
        self._freeze(frozen, config)
        author = self.root / CONTRACT.name
        author.write_bytes(CONTRACT.read_bytes() + b"\n")
        request = self.root / "request.json"
        mode = "native_corridor_pa_family_qualification"
        document = {
            "kind": mode,
            "parameters": {
                "RunId": config.parent.name,
                "StoreRoot": str(self.store.root),
                "ArtifactRoot": str(self.root),
                "FrozenInputDirectory": str(frozen),
                "ContractPath": str(author),
                "SimionExe": str(self.simion),
            },
        }
        request.write_text(json.dumps(document), encoding="utf-8")
        context = {
            "store": self.store, "kind": mode, "request_path": request, "workspace": self.root,
            "python_executable": Path(sys.executable), "powershell_executable": self.simion,
            "host_state_path": self.root / "host.sqlite3", "policy_path": self.root / "policy.json",
            "execution_root": self.root / "execution",
        }
        def verify_held_generation(execution, **kwargs):
            with self.store._db() as db:
                claims = db.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
            self.assertEqual(claims, 1)
            descriptor = kwargs["descriptor"]
            qualification = descriptor["mode"] == mode
            script = qualification_script if qualification else response_script
            option = "-FrozenInputDirectory" if qualification else "-CoarseRawGenerationManifest"
            argument = frozen if qualification else self.coarse_manifest
            authority = frozen / MANIFEST_NAME if qualification else self.coarse_manifest
            with TemporaryDirectory(dir=self.root) as temporary:
                stage = Path(temporary)
                for folder in ("inputs", "logs", "results"):
                    (stage / folder).mkdir()
                session = RunSession(execution, self.store.root, kwargs["run_id"],
                    descriptor["project"], descriptor["mode"],
                    {"run_dir": str(stage), "artifact_run_dir": str(stage)}, {},
                    stage / "inputs" / "request.json", stage / "result.json")
                session.run_config.write_text('{"inputs": {}}', encoding="utf-8")

                def inert_process(operation, *, arguments, immutable_input_records, **_options):
                    self.assertEqual(operation, "native_action")
                    self.assertEqual(arguments[3], str(script))
                    self.assertEqual(arguments[arguments.index(option) + 1], str(argument))
                    self.assertFalse({"-PreparedIdentityPath", "-PreparedGemPath"} & set(arguments))
                    selected = {Path(record["path"]): record["sha256"] for record in immutable_input_records}
                    self.assertEqual(selected[authority], file_sha256(authority))
                    (stage / "summary.json").write_text('{"status": "success"}', encoding="utf-8")

                with patch.object(session, "run_process", side_effect=inert_process) as worker:
                    self.assertEqual(kwargs["action"](session)["status"], "success")
                worker.assert_called_once()
            return {"admitted": True}

        with patch("msplatform.execution.owner.run_managed_stage", side_effect=verify_held_generation) as managed:
            with self.assertRaisesRegex(ModelContractError, "differs from its corridor freeze"):
                run_store_corridor_action(**context)
            managed.assert_not_called()
            document["parameters"]["ContractPath"] = str(CONTRACT)
            request.write_text(json.dumps(document), encoding="utf-8")
            self.assertEqual(run_store_corridor_action(**context), {"admitted": True})
            selected = {
                Path(record["path"]): record for record
                in managed.call_args.kwargs["commitment_inputs"]
            }
            self.assertEqual(selected[CONTRACT]["sha256"], file_sha256(CONTRACT))
            self.assertEqual(selected[qualification_script]["sha256"], file_sha256(qualification_script))
            self.assertEqual(managed.call_args.kwargs["action"].keywords["script"], qualification_script)
            for name in FROZEN_NAMES:
                self.assertEqual(selected[frozen / name]["sha256"], file_sha256(frozen / name))
            self.assertEqual(selected[self.coarse_manifest]["sha256"], file_sha256(self.coarse_manifest))
            with self.store._db() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM claims").fetchone()[0], 0)
            managed.side_effect = RuntimeError("controlled stage failure")
            with self.assertRaisesRegex(RuntimeError, "controlled stage failure"):
                run_store_corridor_action(**context)
            with self.store._db() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM claims").fetchone()[0], 0)
        self.assertFalse((self.root / "host.sqlite3").exists())

        response_kind = "native_corridor_detached_response_bank"
        copied_manifest = self.root / self.coarse_manifest.name
        copied_manifest.write_bytes(self.coarse_manifest.read_bytes())
        response = {
            "kind": response_kind,
            "parameters": {
                key: value for key, value in document["parameters"].items()
                if key not in {"ContractPath", "FrozenInputDirectory"}
            },
        }
        response["parameters"]["CoarseRawGenerationManifest"] = str(copied_manifest)
        request.write_text(json.dumps(response), encoding="utf-8")
        response_context = {**context, "kind": response_kind}
        with patch("msplatform.execution.owner.run_managed_stage", side_effect=verify_held_generation) as managed:
            with self.assertRaisesRegex(ValueError, "exact ready Store generation manifest"):
                run_store_corridor_action(**response_context)
            managed.assert_not_called()
            response["parameters"]["CoarseRawGenerationManifest"] = str(self.coarse_manifest)
            request.write_text(json.dumps(response), encoding="utf-8")
            self.assertEqual(run_store_corridor_action(**response_context), {"admitted": True})
            self.assertEqual(managed.call_args.kwargs["committed_new_bytes"], 128 * self.coarse_raw.stat().st_size + 1048576)
            self.assertEqual(managed.call_args.kwargs["action"].keywords["script"], response_script)
        request.write_text(json.dumps(document), encoding="utf-8")

        # A ready target family makes the missing upstream generation irrelevant.
        self.coarse_manifest.rename(self.coarse_manifest.with_suffix(".missing"))
        with patch("msplatform.execution.owner.run_managed_stage") as managed:
            with self.assertRaises(PAFamilyCacheError):
                run_store_corridor_action(**context)
            managed.assert_not_called()
        identity = json.loads((frozen / "native_corridor_identity.json").read_text(encoding="utf-8"))
        target = self._publish_inert_generation(
            identity, {name: name.encode("ascii") for name in native_corridor_family_filenames()}
        )
        target_before = target.read_bytes()
        with patch("msplatform.execution.owner.run_managed_stage", side_effect=verify_held_generation):
            self.assertEqual(run_store_corridor_action(**context), {"admitted": True})
        self.assertEqual(target.read_bytes(), target_before)
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM claims").fetchone()[0], 0)

    def test_missing_extra_and_wrong_coarse_members_fail(self) -> None:
        cases = (
            (["mrtof_analyzer.pa#", "extra.pa"], "coarse generation must contain only"),
            (["wrong-name.pa"], "coarse generation must contain only"),
        )
        for index, (names, message) in enumerate(cases):
            with self.subTest(case=index):
                self._replace_coarse_generation(names)
                _, output = self._governed_output()
                with self.assertRaisesRegex(ModelContractError, message):
                    self._freeze(output)
                self.assertFalse(output.exists())

    def test_identity_rejects_physical_groups_that_differ_from_plan(self) -> None:
        _, output = self._governed_output()
        self._freeze(output)
        recipe_path = output / FROZEN_NAMES[2]
        recipe = json.loads(recipe_path.read_text(encoding="utf-8"))
        recipe["response_recipes"][0]["physical_ids"] = [2]
        recipe["response_recipes"][0]["scratch_basis_names"] = [
            "mrtof_analyzer.pa2"
        ]
        recipe_path.chmod(recipe_path.stat().st_mode | stat.S_IWRITE)
        recipe_path.write_text(json.dumps(recipe), encoding="utf-8")
        with self.assertRaisesRegex(ModelContractError, "groups differ"):
            build_native_corridor_identity(
                self.canonical_plan,
                self.canonical_gem.encode("utf-8"),
                self.gem,
                self.simion,
                "SIMION fixture",
                recipe_path,
                self.coarse_raw,
                geometry_sources_sha256=mr_geometry_sources_sha256(),
            )

    def test_existing_nonidentical_freeze_fails_closed(self) -> None:
        _, output = self._governed_output()
        self._freeze(output)
        target = output / FROZEN_NAMES[0]
        target.chmod(target.stat().st_mode | stat.S_IWRITE)
        target.write_text("{}\n", encoding="utf-8")
        with self.assertRaisesRegex(ModelContractError, "differs"):
            self._freeze(output)

    def test_rejects_arbitrary_or_incomplete_artifact_scope_before_writing(self) -> None:
        run_config, output = self._governed_output()
        for target, message in (
            (self.root / "arbitrary", "pre-registered response-bank input range"),
            (self.root / "artifacts" / "components" / "multi_reflection_tof" / "cache" / "native_corridor_frozen_inputs" / "new", "pre-registered response-bank input range"),
        ):
            with self.subTest(target=target):
                with self.assertRaisesRegex(ModelContractError, message):
                    self._freeze(target, run_config)
                self.assertFalse(target.exists())
        (run_config.parent / "logs/capacity_session.json").unlink()
        with self.assertRaisesRegex(ModelContractError, "active Store native-stage identity"):
            self._freeze(output, run_config)
        self.assertFalse(output.exists())

    def test_assembly_owner_uses_explicit_assembly_root(self) -> None:
        run_config, output = self._governed_output(owner_kind="assembly")
        result = self._freeze(output, run_config)
        self.assertEqual(result["disposition"], "published")
        manifest = json.loads((output / MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(manifest["owner_run"]["project"], "instrument_assembly")

    def test_legacy_project_run_is_not_a_new_freeze_owner(self) -> None:
        run_config, output = self._governed_output(legacy=True)
        with self.assertRaisesRegex(ModelContractError, "active Store native-stage identity"):
            self._freeze(output, run_config)
        self.assertFalse(output.exists())

    def test_invalid_store_receipt_root_or_legacy_field_fails_without_output(self) -> None:
        cases = (("status", "inactive"), ("role", "artifact_workflow_capacity_session"),
                 ("artifact_root", str(self.root / "other-store")))
        for field, value in cases:
            with self.subTest(field=field):
                run_config, output = self._governed_output()
                receipt = run_config.parent / "logs/capacity_session.json"
                document = json.loads(receipt.read_text(encoding="utf-8"))
                document[field] = value
                receipt.write_text(json.dumps(document), encoding="utf-8")
                with self.assertRaisesRegex(ModelContractError, "Store"):
                    self._freeze(output, run_config)
                self.assertFalse(output.exists())
        run_config, output = self._governed_output()
        config = json.loads(run_config.read_text(encoding="utf-8"))
        config["capacity_ledger_lifecycle"] = {"schema_version": 1, "enabled": True}
        run_config.write_text(json.dumps(config), encoding="utf-8")
        with self.assertRaisesRegex(ModelContractError, "Store lifecycle"):
            self._freeze(output, run_config)
        self.assertFalse(output.exists())

    def test_failed_attempt_leaves_no_output_and_replay_publishes_once(self) -> None:
        _, output = self._governed_output()
        original_manifest = self.coarse_manifest
        self._replace_coarse_generation(["wrong-name.pa"])
        with self.assertRaisesRegex(ModelContractError, "coarse generation must contain only"):
            self._freeze(output)
        self.assertFalse(output.exists())
        self.coarse_manifest = original_manifest
        first = self._freeze(output)
        second = self._freeze(output)
        self.assertEqual(first["disposition"], "published")
        self.assertEqual(second["disposition"], "hit")


if __name__ == "__main__":
    unittest.main()

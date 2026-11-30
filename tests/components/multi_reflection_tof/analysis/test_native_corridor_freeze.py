from __future__ import annotations
from tests.components.multi_reflection_tof.test_support.mr_geometry_inputs import geometry_authority

import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tests.simion.test_pa_family_cache import write_historical_family
from msplatform.backends.simion.native_corridor_plan import (
    derive_native_corridor_plan,
)
from msplatform.backends.simion.native_corridor_freeze import (
    FROZEN_NAMES,
    MANIFEST_NAME,
    freeze_native_corridor_inputs,
)
from msplatform.backends.simion.native_corridor_geometry import (
    build_native_corridor_gem,
)
from msplatform.backends.simion.native_corridor_identity import (
    build_native_corridor_identity,
)
from msplatform.components.multi_reflection_tof.candidate_contract import (
    CandidateContractError,
)
from msplatform.io.manifest_records import file_record


PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof"
CONTRACT = PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/simion_candidate_two_zone.json"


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
        cls.canonical_plan = derive_native_corridor_plan(CONTRACT, accelerator_geometry_authority=geometry_authority(CONTRACT))
        cls.canonical_gem = build_native_corridor_gem(CONTRACT, accelerator_geometry_authority=geometry_authority(CONTRACT))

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
        self.coarse_payload = self.root / "coarse_payload"
        self.coarse_payload.mkdir()
        self.coarse_raw = self.coarse_payload / "mrtof_analyzer.pa#"
        self.coarse_raw.write_bytes(b"coarse-raw-fixture")
        coarse_publication = write_historical_family(
            self.root / "coarse_cache",
            _identity("coarse"),
            self.coarse_payload,
            [self.coarse_raw.name],
            recovery_policy="none",
        )
        self.coarse_manifest = coarse_publication.generation_directory / "cache_manifest.json"
        self.coarse_raw = coarse_publication.generation_directory / self.coarse_raw.name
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
        from msplatform.backends.simion import (
            native_corridor_freeze as freeze_module,
            native_corridor_geometry as geometry_module,
        )

        if run_config is None:
            run_config, governed_output = self._governed_output()
            output = governed_output if output is None else output
        elif output is None:
            raise AssertionError("explicit governed run config requires an output")

        with (
            patch.object(
                freeze_module,
                "derive_native_corridor_plan",
                return_value=self.canonical_plan,
            ),
            patch.object(
                geometry_module,
                "build_native_corridor_gem",
                return_value=self.canonical_gem,
            ),
        ):
            return freeze_native_corridor_inputs(
                contract_path=CONTRACT,
                coarse_generation_manifest=self.coarse_manifest,
                simion_executable=self.simion,
                simion_release="SIMION fixture",
                output_directory=output,
                run_config_path=run_config,
                canonical_gem_path=self.gem,
            accelerator_geometry_authority=geometry_authority(CONTRACT))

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
            geometry_authority(CONTRACT),
        )
        identity = json.loads((output / FROZEN_NAMES[1]).read_text(encoding="utf-8"))
        self.assertIn(
            "physical_basis_builder_sha256", identity["builder_identity"]
        )
        self.assertNotIn(
            "source_generation",
            identity["refine_policy"]["response_recipe_identity"],
        )

    def test_freeze_never_hashes_large_pa_payloads(self) -> None:
        from msplatform.backends.simion import pa_family_cache as cache_module
        from msplatform.backends.simion import (
            native_corridor_freeze as module,
            native_corridor_identity as identity,
        )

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

    def _replace_coarse_generation(self, names: list[str]) -> None:
        payload = self.root / ("variant_" + str(len(list(self.root.glob("variant_*")))))
        payload.mkdir()
        for name in names:
            (payload / name).write_bytes(name.encode("ascii"))
        publication = write_historical_family(
            self.root / (payload.name + "_cache"),
            _identity(payload.name),
            payload,
            names,
            recovery_policy="none",
        )
        self.coarse_manifest = publication.generation_directory / "cache_manifest.json"

    def test_missing_extra_and_wrong_coarse_members_fail(self) -> None:
        cases = (
            (["mrtof_analyzer.pa#", "extra.pa"], "coarse generation must contain only"),
            (["wrong-name.pa"], "coarse generation must contain only"),
        )
        for index, (names, message) in enumerate(cases):
            with self.subTest(case=index):
                self._replace_coarse_generation(names)
                _, output = self._governed_output()
                with self.assertRaisesRegex(CandidateContractError, message):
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
        with self.assertRaisesRegex(CandidateContractError, "groups differ"):
            build_native_corridor_identity(
                CONTRACT,
                self.gem,
                self.simion,
                "SIMION fixture",
                recipe_path,
                self.coarse_raw,
            accelerator_geometry_authority=geometry_authority(CONTRACT))

    def test_existing_nonidentical_freeze_fails_closed(self) -> None:
        _, output = self._governed_output()
        self._freeze(output)
        target = output / FROZEN_NAMES[0]
        target.chmod(target.stat().st_mode | stat.S_IWRITE)
        target.write_text("{}\n", encoding="utf-8")
        with self.assertRaisesRegex(CandidateContractError, "differs"):
            self._freeze(output)

    def test_rejects_arbitrary_or_incomplete_artifact_scope_before_writing(self) -> None:
        run_config, output = self._governed_output()
        for target, message in (
            (self.root / "arbitrary", "pre-registered response-bank input range"),
            (self.root / "artifacts" / "components" / "multi_reflection_tof" / "cache" / "native_corridor_frozen_inputs" / "new", "pre-registered response-bank input range"),
        ):
            with self.subTest(target=target):
                with self.assertRaisesRegex(CandidateContractError, message):
                    self._freeze(target, run_config)
                self.assertFalse(target.exists())
        (run_config.parent / "logs/capacity_session.json").unlink()
        with self.assertRaisesRegex(CandidateContractError, "active Store native-stage identity"):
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
        with self.assertRaisesRegex(CandidateContractError, "active Store native-stage identity"):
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
                with self.assertRaisesRegex(CandidateContractError, "Store"):
                    self._freeze(output, run_config)
                self.assertFalse(output.exists())
        run_config, output = self._governed_output()
        config = json.loads(run_config.read_text(encoding="utf-8"))
        config["capacity_ledger_lifecycle"] = {"schema_version": 1, "enabled": True}
        run_config.write_text(json.dumps(config), encoding="utf-8")
        with self.assertRaisesRegex(CandidateContractError, "Store lifecycle"):
            self._freeze(output, run_config)
        self.assertFalse(output.exists())

    def test_failed_attempt_leaves_no_output_and_replay_publishes_once(self) -> None:
        _, output = self._governed_output()
        original_manifest = self.coarse_manifest
        self._replace_coarse_generation(["wrong-name.pa"])
        with self.assertRaisesRegex(CandidateContractError, "coarse generation must contain only"):
            self._freeze(output)
        self.assertFalse(output.exists())
        self.coarse_manifest = original_manifest
        first = self._freeze(output)
        second = self._freeze(output)
        self.assertEqual(first["disposition"], "published")
        self.assertEqual(second["disposition"], "hit")


if __name__ == "__main__":
    unittest.main()

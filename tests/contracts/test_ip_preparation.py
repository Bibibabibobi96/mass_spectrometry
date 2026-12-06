"""Explicit IP input compilation; all native-looking unit data are inert."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.inputs.ip_native_inputs import validate_native_config
from msplatform.components.ion_processor.native_geometry import native_projection
from msplatform.applications import ip_native_preparation as materializer
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.adapters.simion.collision_hs1 import adapt_hs1_for_repeat_fly
from msplatform.adapters.simion.ip_geometry import render_gem
from msplatform.particle_release.release import generate_release_states
from tests.components.ion_processor.test_functional import load_config, HS1_SOURCE_FIXTURE


class IpPreparationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ip_scientific_inputs_")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.run = self.root / "run"
        self.run.mkdir()
        self.config = load_config()
        self.authorities = {}
        for name in ("baseline", "gas_environment", "numerics", "source", "acceptance", "native_operating_point"):
            path = self.root / (name + ".json")
            path.write_text(json.dumps(self.config[name]), encoding="utf-8")
            self.authorities[name] = path
        self.vendor = self.root / "official_shape_inert_unit_fixture.lua"
        self.vendor.write_text(HS1_SOURCE_FIXTURE, encoding="utf-8")

    def materialize(self) -> dict:
        return materializer.materialize_inputs(self.run, self.config,
            configuration_files=self.authorities, hs1_source=self.vendor)

    def test_materializer_is_the_actual_application_and_old_method_is_absent(self) -> None:
        self.assertFalse((Path(materializer.__file__).parents[1] / "workflows/ion_processor").exists())
        self.assertEqual(validate_native_config.__module__, "msplatform.inputs.ip_native_inputs")
        self.assertEqual(materializer.materialize_inputs.__module__, "msplatform.applications.ip_native_preparation")
        self.assertEqual(materializer.compile_source.__module__, "msplatform.applications.ip_native_preparation")
        source = Path(materializer.__file__).parents[2]
        refused = subprocess.run([sys.executable, "-I", "-B", "-c",
            "import sys,runpy;sys.path.insert(0,sys.argv[1]);"
            "runpy.run_module('msplatform.workflows.ion_processor.preparation',run_name='__main__')",
            str(source)], cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("ModuleNotFoundError", refused.stderr)
        self.assertEqual(list(self.run.iterdir()), [])

    def test_actual_private_cli_prepares_from_detached_source_and_missing_resource_refuses(self) -> None:
        from tests.components.ion_processor.test_frozen_prepare_resources import FrozenPrepareResourceTests
        author, vendor = FrozenPrepareResourceTests().make_author(self.root/"detached")
        project = author/"src/msplatform/components/ion_processor"
        before = {p: p.read_bytes() for p in (project/"config").iterdir() if p.is_file()}
        bootstrap = (
            "import sys,runpy,importlib.util;from pathlib import Path;root=Path(sys.argv[1]);"
            "sys.path[:0]=[str(root/'src'),str(root)];"
            "module='msplatform.applications.ip_native_preparation';spec=importlib.util.find_spec(module);"
            "assert Path(spec.origin).resolve()==(root/'src/msplatform/applications/ip_native_preparation.py').resolve();"
            "live=sys.argv[2];sys.argv=[module,*sys.argv[3:]];runpy.run_module(module,run_name='__main__');"
            "assert all(not str(getattr(m,'__file__','')).startswith(live) for n,m in tuple(sys.modules.items()) if n=='msplatform' or n.startswith('msplatform.'));"
            "print('DETACHED_PRIVATE_PREPARE=PASS NATIVE=0')")
        repo = Path(__file__).resolve().parents[2]
        def invoke(name):
            run = self.root/name;run.mkdir();(run/"inputs").mkdir()
            (run/"run_config.json").write_text('{"schema_version":1}', encoding="utf-8")
            result = subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap, str(author), str(repo),
                "--run", str(run), "--simion-dir", str(vendor), "--project-root", str(project)],
                cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=60)
            return run, result
        run, result = invoke("actual-cli")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("DETACHED_PRIVATE_PREPARE=PASS NATIVE=0", result.stdout)
        from msplatform.particle_release.release import validate_materialized_release

        release_table = run / "inputs/release.parquet"
        release_receipt = run / "inputs/release_receipt.json"
        self.assertTrue(release_table.is_file())
        self.assertEqual(list((run / "inputs").glob("release.*")), [release_table])
        frozen_inputs = json.loads((run / "run_config.json").read_text(encoding="utf-8"))["inputs"]
        from msplatform.execution.inputs import guard_frozen_python_package
        inventory_path = run / "inputs/analysis_code_inventory.json"
        self.assertIn(str(inventory_path), frozen_inputs.values())
        inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
        self.assertEqual(Path(inventory["code_root"]), (run / "inputs/code").resolve())
        render_path = run / "inputs/code/src/msplatform/visualization/ip_field_diagnostics.py"
        with guard_frozen_python_package(inventory) as (_, records):
            self.assertIn(str(render_path.resolve()), {record["path"] for record in records})
        original = render_path.read_bytes()
        render_path.write_bytes(original + b"\n")
        try:
            with self.assertRaises((ValueError, AssertionError)):
                with guard_frozen_python_package(inventory):
                    self.fail("restating current file hashes is not a preparation seal")
        finally:
            render_path.write_bytes(original)
        self.assertIn(release_table, {Path(path) for path in frozen_inputs.values()})
        receipt = validate_materialized_release(release_receipt)
        self.assertEqual(Path(receipt["state_table"]["path"]), release_table)
        original = release_table.read_bytes()
        release_table.write_bytes(original[:4] + bytes([original[4] ^ 1]) + original[5:])
        with self.assertRaises((ValueError, AssertionError)):
            validate_materialized_release(release_receipt)
        release_table.write_bytes(original)
        self.assertFalse((run/"simion/processor.iob").exists())
        self.assertFalse(any((run/"simion").glob("*.pa*")))
        self.assertTrue((run/"inputs/code/src/msplatform/applications/ip_native_preparation.py").is_file())
        self.assertTrue((run/"inputs/code/src/msplatform/inputs/ip_native_inputs.py").is_file())
        frozen_package = run / "inputs/code/src"
        collision_codec = frozen_package / "msplatform/io/ip_collision_observations.py"
        self.assertEqual(collision_codec.read_bytes(),
                         (author/"src/msplatform/io/ip_collision_observations.py").read_bytes())
        merge_loader = ("import sys;sys.path.insert(0,sys.argv[1]);"
                        "import msplatform.applications.ip_batch_merge")
        def import_frozen_merge():
            return subprocess.run([sys.executable, "-I", "-B", "-c", merge_loader, str(frozen_package)],
                                  cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertEqual(import_frozen_merge().returncode, 0)
        collision_codec.unlink()
        failure = import_frozen_merge()
        self.assertNotEqual(failure.returncode, 0)
        self.assertIn("ip_collision_observations", failure.stderr)
        self.assertFalse((run/"inputs/code/src/msplatform/workflows/ion_processor").exists())
        (author/"src/msplatform/adapters/simion/resources/collision_hs1_gas.lua").unlink()
        refused, failure = invoke("missing-cli")
        self.assertNotEqual(failure.returncode, 0)
        self.assertIn("IP prepare required resource is missing", failure.stderr)
        self.assertFalse((refused/"simion").exists())
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_environment_and_baseline_use_the_captured_author_bytes(self) -> None:
        original = {name: self.authorities[name].read_bytes() for name in ("baseline", "gas_environment")}
        real_compile = materializer.compile_source
        def mutate_after_snapshot(config):
            self.authorities["gas_environment"].write_text("{}", encoding="utf-8")
            return real_compile(config)
        with patch.object(materializer, "compile_source", side_effect=mutate_after_snapshot):
            result = self.materialize()
        for name in original:
            self.assertEqual((self.run / "inputs" / (name + ".json")).read_bytes(), original[name])
        self.assertEqual(result["config"]["baseline"]["gas"]["mass_amu"], 28.0134)

    def test_source_compilation_needs_no_vendor_seed_field_or_file_writes(self) -> None:
        before = copy.deepcopy(self.config)
        with patch.object(materializer, "native_resource_path", side_effect=AssertionError("unexpected native lookup")):
            compiled = materializer.compile_source(self.config)
        self.assertEqual(self.config, before)
        self.assertEqual(compiled["states"], generate_release_states(self.config["source"]))
        self.assertEqual(compiled["clock_epoch_id"], "ion_processor_epoch_zero_v1")
        self.assertEqual(list(self.run.iterdir()), [])
        self.assertNotIn("workbench_seed_path", compiled["config"])
        self.assertNotIn("native_field", compiled["config"])
        self.assertEqual(render_gem(compiled["config"]["native_projection"]), render_gem(native_projection(self.config["baseline"], self.config["numerics"])))

    def test_materialization_binds_explicit_authorities_and_unsolved_resources(self) -> None:
        compiled = self.materialize()
        self.assertEqual((self.run / "simion/processor.fly2").read_text(), compiled["fly2"])
        self.assertEqual((self.run / "simion/source_states.lua").read_text(), compiled["source_states"])
        self.assertEqual((self.run / "inputs/collision_hs1_original.lua").read_bytes(), self.vendor.read_bytes())
        self.assertEqual((self.run / "simion/collision_hs1.lua").read_text(), adapt_hs1_for_repeat_fly(HS1_SOURCE_FIXTURE))
        for name in ("runtime.lua", "build_workbench.lua", "probe_native_field.lua", "extraction_force_audit.lua"):
            self.assertEqual((self.run / "simion" / name).read_bytes(), native_resource_path("ip_" + name).read_bytes())
        for name, source in self.authorities.items():
            self.assertEqual((self.run / "inputs" / (name + ".json")).read_bytes(), source.read_bytes())
        self.assertFalse((self.run / "simion/processor.iob").exists())
        self.assertFalse(any((self.run / "simion").glob("*.pa*")))
        self.assertFalse((self.run / "simion/iob_seed").exists())
        self.assertEqual(json.loads((self.run / "inputs/clock_validation.json").read_text())["status"], "PASS")
        gas = compiled["config"]["gas_runtime"]
        self.assertEqual(gas["sampling_policy"], "legacy_callback_sampling_v1")
        self.assertEqual(gas["source_kind"], "prescribed_proxy")
        self.assertEqual(Path(gas["runtime"]["path"]).read_bytes(), (self.run / "simion/gas_field.lua").read_bytes())
        self.assertEqual((self.run / "simion/collision_hs1_gas.lua").read_bytes(), native_resource_path("collision_hs1_gas.lua").read_bytes())

    def test_missing_vendor_or_resource_refuses_before_outputs(self) -> None:
        self.vendor.unlink()
        with self.assertRaisesRegex(ValueError, "required resource is missing"):
            self.materialize()
        self.assertEqual(list(self.run.iterdir()), [])
        self.vendor.write_text(HS1_SOURCE_FIXTURE, encoding="utf-8")
        with patch.object(materializer, "native_resource_path", side_effect=FileNotFoundError("ip_runtime.lua")):
            with self.assertRaisesRegex(FileNotFoundError, "ip_runtime.lua"):
                self.materialize()
        self.assertEqual(list(self.run.iterdir()), [])

    def test_invalid_hs1_and_missing_or_different_research_authority_refuse_before_outputs(self) -> None:
        self.vendor.write_text("-- INERT NOT A SUPPORTED OFFICIAL MODULE", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "official HS1 reset contract missing"):
            self.materialize()
        self.assertEqual(list(self.run.iterdir()), [])
        self.vendor.write_text(HS1_SOURCE_FIXTURE, encoding="utf-8")
        source = self.authorities.pop("source")
        with self.assertRaisesRegex(ValueError, "missing explicit research authorities.*source"):
            self.materialize()
        self.assertEqual(list(self.run.iterdir()), [])
        self.authorities["source"] = source
        source.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "research authority differs.*source"):
            self.materialize()
        self.assertEqual(list(self.run.iterdir()), [])

    def test_supplied_diagnostic_controls_are_validated_before_output(self) -> None:
        for key in ("diagnostics", "field_diagnostics"):
            with self.subTest(control=key):
                self.config[key] = {"schema_version": 1}
                try:
                    with self.assertRaisesRegex(ValueError, "unsupported .*diagnostics"):
                        self.materialize()
                    self.assertEqual(list(self.run.iterdir()), [])
                finally:
                    del self.config[key]

    def test_explicit_research_edit_is_applied_when_authority_and_request_agree(self) -> None:
        original = self.config["source"]["species"]["mass_amu"]
        self.config["source"]["species"]["mass_amu"] = original + 17
        self.authorities["source"].write_text(json.dumps(self.config["source"]), encoding="utf-8")
        compiled = self.materialize()
        self.assertEqual(compiled["config"]["source"]["species"]["mass_amu"], original + 17)
        self.assertEqual(json.loads((self.run / "inputs/resolved_model.json").read_text())["source"], self.config["source"])
        self.assertEqual(compiled["states"], generate_release_states(self.config["source"]))
        self.assertEqual({row["mass_amu"] for row in compiled["states"]}, {original + 17})

    def test_removed_injected_admission_cannot_prepare_a_new_native_source(self) -> None:
        with self.assertRaises(TypeError):
            materializer.compile_source(self.config, admission={})
        injected = {**self.config, 'source_profile': 'upstream', 'injected_source': {}}
        with self.assertRaisesRegex(ValueError, 'independent local particle release'):
            materializer.compile_source(injected)
        self.assertEqual(list(self.run.iterdir()), [])

    def test_explicit_zero_pressure_materializes_without_relaxing_other_gas_constraints(self) -> None:
        self.config["gas_environment"]["regions"][0]["pressure_pa"] = 0
        self.authorities["gas_environment"].write_text(json.dumps(self.config["gas_environment"]), encoding="utf-8")
        compiled = self.materialize()
        self.assertEqual(compiled["config"]["baseline"]["gas"]["hp_pressure_pa"], 0)
        for key in ("temperature_k",):
            broken = copy.deepcopy(self.config)
            broken["gas_environment"][key] = 0
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_native_config(broken)
        for pressure in (-1, float("nan"), float("inf")):
            broken = copy.deepcopy(self.config)
            broken["gas_environment"]["regions"][1]["pressure_pa"] = pressure
            with self.subTest(pressure=pressure), self.assertRaises(ValueError):
                validate_native_config(broken)

    def test_missing_hs1_gas_binding_refuses_before_any_output(self) -> None:
        real = materializer.native_resource_path
        def selected(name):
            if name == "collision_hs1_gas.lua":
                raise FileNotFoundError(name)
            return real(name)
        with patch.object(materializer, "native_resource_path", side_effect=selected):
            with self.assertRaisesRegex(FileNotFoundError, "collision_hs1_gas"):
                self.materialize()
        self.assertEqual(list(self.run.iterdir()), [])

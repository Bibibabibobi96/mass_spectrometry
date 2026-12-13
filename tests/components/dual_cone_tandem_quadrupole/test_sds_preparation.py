"""Pure current C0/uniform preparation; inert official-SDS fixture files only."""
import json
from pathlib import Path
import sys
import subprocess
import os
import tempfile
import unittest

from msplatform.applications.sds_preparation import prepare_collisionless_inputs, prepare_uniform_inputs
from msplatform.inputs.sds_preparation import C0InputPreparationRequest, SDSUniformInputPreparationRequest
from msplatform.adapters.simion.dual_cone_input_files import SDS_FILES
from msplatform.applications.sds_runtime_source import validate_runtime_manifest
from tests.contracts.test_support.dual_cone_transport import CONFIG


def prepare_current_cfd_fixture(output_dir, *, reference, resolved_path, numerics_path, science_path,
                                interface_path, gas_science_path, environment_path, source_spec_path, collision_sds_dir):
    """Use actual current admission/model/source wire over explicitly inert sealed test records."""
    from msplatform.applications.sds_preparation import prepare_saved_fly_files
    from msplatform.adapters.simion.dual_cone_model_projection import plan_geometry_stage
    from msplatform.applications.dual_cone_native import plan_model_stage
    from msplatform.adapters.simion.prepared_model import RF_PHYSICS
    from msplatform.applications.dual_cone_native import admit_sds_gas_field
    from tests.components.dual_cone_tandem_quadrupole.test_dual_cone_stages import CLOCK
    resolved = json.loads(resolved_path.read_bytes())
    science = json.loads(science_path.read_bytes())
    geometry = plan_geometry_stage(resolved=resolved, numerics=json.loads(numerics_path.read_bytes()))["projection"]
    model = plan_model_stage(geometry, electric_field=science["electric_field"], clock=CLOCK, physics=RF_PHYSICS)["projection"]
    opened, gas_field, gas_metadata, _ = admit_sds_gas_field(reference, environment_bytes=environment_path.read_bytes(),
                                        resolved=resolved, interface=json.loads(interface_path.read_bytes()))
    with tempfile.TemporaryDirectory() as directory:
        science["electric_field"] = model["electric_field"]
        selected_science = Path(directory) / "science.json"
        selected_science.write_text(json.dumps(science), encoding="utf8")
        return prepare_saved_fly_files(output_dir, resolved_path=resolved_path, numerics_path=numerics_path,
            science_path=selected_science, interface_path=interface_path, gas_science_path=gas_science_path,
            environment_path=environment_path, source_spec_path=source_spec_path,
            admitted_gas=opened, gas_field=gas_field, gas_metadata=gas_metadata,
            collision_sds_dir=collision_sds_dir, model_projection=model)


class CurrentSDSPreparationTests(unittest.TestCase):
    def common(self, root):
        return dict(output_dir=root, resolved_path=CONFIG / "resolved_geometry.json",
            numerics_path=CONFIG / "simion_solver_numerics.json", science_path=CONFIG / "ion_transport_science.json",
            interface_path=CONFIG / "gas_field_interface.json", environment_path=CONFIG / "gas_environment.json")

    def test_two_explicit_physical_models_keep_real_control_outputs_and_cold_wire(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sds = root / "sds"
            sds.mkdir()
            for name in SDS_FILES:
                (sds / name).write_bytes(b"INERT_PREPARATION_ONLY")
            c0_request = C0InputPreparationRequest(**self.common(root / "c0"), simion_exe=Path(sys.executable))
            uniform_request = SDSUniformInputPreparationRequest(**self.common(root / "uniform"),
                gas_science_path=CONFIG / "gas_flow_science.json", source_spec_path=CONFIG / "cylindrical_particle_source.json",
                uniform_spec_path=CONFIG / "uniform_rear_gas_field.json", collision_sds_dir=sds)
            c0 = prepare_collisionless_inputs(c0_request)
            from unittest.mock import patch
            with patch("msplatform.applications.sds_preparation.TemporaryDirectory",
                       wraps=tempfile.TemporaryDirectory) as scratch:
                uniform = prepare_uniform_inputs(uniform_request)
            scratch.assert_called_once_with(prefix="sds-uniform-wire-", dir=uniform_request.output_dir)
            self.assertFalse(any(uniform_request.output_dir.glob("sds-uniform-wire-*")))
            for receipt, physical_model in ((c0, "collisionless_c0"), (uniform, "prescribed_uniform_rear_sds")):
                self.assertEqual(receipt["schema_version"], 2)
                self.assertEqual(receipt["physical_model"], physical_model)
                self.assertNotIn("mode", receipt)
                self.assertFalse(receipt["qualified_evidence"])
            self.assertIn("pa_cache_identity", c0["inputs"])
            self.assertEqual(c0["collision_model"], "none")
            self.assertEqual(uniform["inputs"]["cylindrical_particle_source_receipt"]["identity"]["particle_count"], 100)
            self.assertEqual(list(root.rglob("*.pa*")), [])
            manifest, runtime = validate_runtime_manifest(root / "uniform/input/gas_field_manifest.json",
                json.loads((CONFIG / "gas_field_interface.json").read_bytes()))
            self.assertEqual(runtime, root / "uniform/solver/simion/gas_field_runtime.lua")
            self.assertEqual(manifest["source"]["kind"], "prescribed_uniform_rear_gas")
            self.assertEqual(len(list((root / "uniform").rglob("gas_field_runtime.lua"))), 1)
            from msplatform.compute.api import calculate
            for name, request in (("collisionless", c0_request), ("uniform", uniform_request)):
                with self.subTest(public_entry=name):
                    # No source checkout/cwd/PYTHONPATH support is supplied to the
                    # isolated, workspace-bound interpreter's actual public CLI.
                    cli_dir = root / (name + "-cli")
                    command = [sys.executable, "-I", "-B", "-m", "msplatform", "sds-prepare-" + name]
                    flags = {"resolved_path": "resolved", "numerics_path": "numerics", "science_path": "science",
                        "interface_path": "interface", "environment_path": "environment", "gas_science_path": "gas-science",
                        "source_spec_path": "source-spec", "uniform_spec_path": "uniform-spec",
                        "collision_sds_dir": "collision-sds-dir", "simion_exe": "simion-exe"}
                    command.extend(["--output-dir", str(cli_dir)])
                    for key, value in vars(request).items():
                        if key in flags and value is not None:
                            command.extend(["--" + flags[key], str(value)])
                    child = subprocess.run(command, cwd=root,
                        env={**os.environ, "PYTHONPATH": str(root / "POISON_NO_PACKAGE")},
                        capture_output=True, text=True, encoding="utf8", timeout=30)
                    self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
                    cli_receipt = json.loads(child.stdout)
                    self.assertEqual(cli_receipt["physical_model"],
                        "collisionless_c0" if name == "collisionless" else "prescribed_uniform_rear_sds")
                    computed_dir = root / (name + "-calculate")
                    computed = calculate(type(request)(**dict(vars(request), output_dir=computed_dir)))
                    self.assertEqual(json.loads(json.dumps(computed))["physical_model"], cli_receipt["physical_model"])
                    for source in (request.output_dir / "solver/simion").rglob("*"):
                        if not source.is_file():
                            continue
                        expected = source.read_bytes().replace(str(request.output_dir).encode(), b"<PREPARATION>")
                        for target in (cli_dir, computed_dir):
                            actual = (target / source.relative_to(request.output_dir)).read_bytes()
                            self.assertEqual(actual.replace(str(target).encode(), b"<PREPARATION>"), expected)

    def test_selected_nonempty_output_is_unchanged_and_empty_output_remains_legal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sds = root / "sds"
            sds.mkdir()
            for name in SDS_FILES:
                (sds / name).write_bytes(b"INERT_PREPARATION_ONLY")
            selections = (
                (C0InputPreparationRequest, prepare_collisionless_inputs, {}),
                (SDSUniformInputPreparationRequest, prepare_uniform_inputs,
                 dict(gas_science_path=CONFIG / "gas_flow_science.json",
                      source_spec_path=CONFIG / "cylindrical_particle_source.json",
                      uniform_spec_path=CONFIG / "uniform_rear_gas_field.json", collision_sds_dir=sds)),
            )
            for index, (request_type, prepare, extra) in enumerate(selections):
                with self.subTest(physical_model=request_type.__name__):
                    selected = root / ("nonempty-" + str(index))
                    sentinel = selected / "solver/simion/dual_cone_tandem.gem"
                    sentinel.parent.mkdir(parents=True)
                    sentinel.write_bytes(b"EXISTING_SELECTED_NATIVE_BYTES_MUST_SURVIVE")
                    (selected / "keep.txt").write_bytes(b"UNRELATED_USER_EVIDENCE")
                    before = {path.relative_to(selected): path.read_bytes() if path.is_file() else None
                              for path in selected.rglob("*")}
                    with self.assertRaisesRegex(FileExistsError, "absent or empty output directory"):
                        prepare(request_type(**self.common(selected), **extra))
                    after = {path.relative_to(selected): path.read_bytes() if path.is_file() else None
                             for path in selected.rglob("*")}
                    self.assertEqual(after, before)
                    empty = root / ("empty-" + str(index))
                    empty.mkdir()
                    receipt = prepare(request_type(**self.common(empty), **extra))
                    self.assertEqual(receipt["schema_version"], 2)
                    self.assertTrue((empty / "preparation_receipt.json").is_file())

    def test_native_wire_has_no_execution_or_source_materialization_authority(self):
        import ast
        from msplatform.adapters.simion import dual_cone_input_files as wire
        from msplatform.applications import sds_preparation as app
        tree=ast.parse(Path(wire.__file__).read_text(encoding='utf-8'))
        imports=[node.module for node in ast.walk(tree) if isinstance(node,ast.ImportFrom)]
        self.assertFalse(any(name and name.startswith(('msplatform.execution','msplatform.applications',
            'msplatform.particle_release')) for name in imports),imports)
        for name in ('_materialize_preparation','_materialize_gas_source','prepare_saved_fly_files'):
            self.assertFalse(hasattr(wire,name),name)
            self.assertTrue(callable(getattr(app,name)),name)

    def test_retired_executable_and_ps_are_absent(self):
        import importlib.util
        from tests.contracts.test_support.dual_cone_transport import ROOT
        self.assertIsNone(importlib.util.find_spec("msplatform.backends"))
        self.assertIsNone(importlib.util.find_spec("msplatform.adapters.simion.sds_runtime_source"))
        self.assertFalse((ROOT / "src/msplatform/workflows/resources/dual_cone_prepare.ps1").exists())

    def test_explicit_requests_refuse_old_mode_raw_selector_and_unconsumed_registration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for old in ({"mode": "c0_gem_smoke"}, {"gas_field_manifest": root / "old.json"},
                        {"source_to_device_path": root / "registration.json"}):
                with self.assertRaises(TypeError):
                    C0InputPreparationRequest(**self.common(root / "rejected"), **old)
            with self.assertRaises(TypeError):
                C0InputPreparationRequest(**dict(self.common(root / "rejected"), numerics_path=None))
            with self.assertRaises(TypeError):
                prepare_collisionless_inputs({"mode": "c0_gem_smoke"})
            self.assertFalse((root / "rejected").exists())

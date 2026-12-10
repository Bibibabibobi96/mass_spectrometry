from __future__ import annotations

import json
import subprocess
import sys
import unittest
import tempfile
from pathlib import Path

from msplatform.results.mr_bunch_source import read_bunch_source_state_table
from msplatform.particle_release.cylinder import generate_center_axis_pair_halton_cylinder_phase_space
from msplatform.components.multi_reflection_tof.bunch_timing import (
    derive_bunch_pulse_schedule,
    solver_problem_identity_from_trial_receipt,
    validate_fixed_global_pulse_events,
)
from msplatform.components.multi_reflection_tof.bunch_source import bunch_identity, deterministic_ideal_bunch_states
from msplatform.applications.mr_bunch_source import materialize_bunch_source, materialize_bunch_source_from_definition
from msplatform.applications.mr_bunch_source import freeze_bunch_pulse_schedule_from_files, load_verified_bunch_source_receipt, resolve_bunch_source_interval
from msplatform.adapters.simion.particle_source_wire import render_bunch_fly2
from msplatform.results.mr_bunch_source import source_cohort_identity
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.components.multi_reflection_tof.physical_model import derive_two_zone_placement
from msplatform.io.mr_event_wire import parse_events


def _states(count: int, mother: int = 1000):
    return deterministic_ideal_bunch_states(
        particle_count=count,
        mother_particle_count=mother,
        center_workbench_mm=(0.0, -55.0, -60.0),
        aperture_plane_axes=(0, 1),
        acceleration_axis=2,
        position_radius_mm=0.1,
        acceleration_axis_full_width_mm=0.2,
        kinetic_energy_center_ev=5.0,
        kinetic_energy_full_width_ev=0.1,
        nominal_direction_workbench=(0.0, 1.0, 0.0),
        angular_full_width_deg=0.2,
        mass_th=524.0,
        charge_e=1,
    )


def _focus_pair():
    """The known z±0.1-mm diagnostic pair declared by _states' 0.2-mm axial width."""
    return {"coordinate": "z_mm", "negative_particle_id": 2, "positive_particle_id": 3,
            "coordinate_span_mm": 0.2,
            "fixed_variables": "position_x_y__kinetic_energy__direction__mass__charge__birth_time"}


PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof"
GEOMETRY_CONTRACT = PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json"
CANDIDATE_DEFINITION = PROJECT / "config" / "candidate_bunch_source_n100.json"


class BunchSourceAndScheduleTest(unittest.TestCase):
    def test_isolated_private_interval_entry_and_retired_worker_verbs(self) -> None:
        import shutil
        source_root = Path(__file__).resolve().parents[4] / "src"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            library = root / "installed"
            shutil.copytree(source_root / "msplatform", library / "msplatform",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            receipt = root / "receipt.json"
            materialize_bunch_source(controlled_focus_pair=_focus_pair(), states=_states(100), mother_particle_count=1000,
                source_profile_id="installed-births", frame_id="mr-workbench",
                state_table_path=root / "states.parquet", fly2_path=root / "source.fly2",
                receipt_path=receipt)
            frozen = {path: path.read_bytes() for path in (receipt, root / "states.parquet", root / "source.fly2")}
            output = root / "selected.fly2"
            code = "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module(sys.argv.pop(1),run_name='__main__')"
            def invoke(module, *arguments):
                return subprocess.run([sys.executable, "-I", "-B", "-c", code,
                    str(library), module, *map(str, arguments)], cwd=root,
                    timeout=30, capture_output=True, text=True, check=False)
            result = invoke("msplatform.applications.mr_bunch_source", "materialize",
                "--receipt", receipt, "--particle-id-min", 97, "--particle-id-max", 98,
                "--output", output)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout)["simion_particle_id_offset"], 96)
            expected = resolve_bunch_source_interval(receipt_path=receipt,
                particle_id_min=97, particle_id_max=98)
            self.assertEqual(output.read_bytes(), expected["fly2"].encode("utf-8"))
            provider = self._write_provider_receipt(root / "provider.json")
            created = invoke("msplatform.applications.mr_bunch_source", "materialize-source",
                "--definition", CANDIDATE_DEFINITION, "--geometry-contract", GEOMETRY_CONTRACT,
                "--accelerator-provider-receipt", provider, "--state-table", root / "created.parquet",
                "--fly2", root / "created.fly2", "--receipt", root / "created.receipt.json")
            self.assertEqual(created.returncode, 0, created.stdout + created.stderr)
            self.assertIn("MRTOF_BUNCH_SOURCE_MATERIALIZE=PASS N=100", created.stdout)
            self.assertEqual(load_verified_bunch_source_receipt(root / "created.receipt.json")["particle_count"], 100)
            for module, verb in (("msplatform.backends.simion.mr_bunch_source", "freeze-schedule"),
                                 ("msplatform.backends.simion.mrtof_batch_flight", "materialize")):
                refused = invoke(module, verb)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("No module named", refused.stderr)
            changed = json.loads(receipt.read_text(encoding="utf-8"))
            changed["clock_basis"] = "different_epoch"
            receipt.write_text(json.dumps(changed), encoding="utf-8")
            refused = invoke("msplatform.applications.mr_bunch_source", "materialize",
                "--receipt", receipt, "--particle-id-min", 97, "--particle-id-max", 98,
                "--output", root / "refused.fly2")
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("receipt identity is invalid", refused.stderr)
            self.assertFalse((root / "refused.fly2").exists())
            receipt.write_bytes(frozen[receipt])
            self.assertEqual({path: path.read_bytes() for path in frozen}, frozen)

    @unittest.skipUnless(sys.platform == "win32", "Windows source guards")
    def test_frozen_source_reads_preserve_held_file_identity(self) -> None:
        from contextlib import ExitStack
        from msplatform.io.file_identity import guarded_file_identity
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            receipt_path = root / "receipt.json"
            materialize_bunch_source(controlled_focus_pair=_focus_pair(), states=_states(100), mother_particle_count=1000,
                source_profile_id="held-births", frame_id="mr-workbench",
                state_table_path=root / "states.parquet", fly2_path=root / "source.fly2",
                receipt_path=receipt_path)
            paths = [receipt_path, root / "states.parquet", root / "source.fly2"]
            original = {path: path.read_bytes() for path in paths}
            with ExitStack() as held:
                for path in paths:
                    held.enter_context(guarded_file_identity(path))
                verified = load_verified_bunch_source_receipt(receipt_path)
                self.assertEqual(verified["particle_count"], 100)
                selected = resolve_bunch_source_interval(receipt_path=receipt_path,
                    particle_id_min=97, particle_id_max=98)
                self.assertEqual(selected["particle_ids"], [97, 98])
                for path in paths:
                    with self.assertRaises(PermissionError):
                        with path.open("ab"):
                            pass
                    with self.assertRaises(PermissionError):
                        path.unlink()
                    self.assertEqual(path.read_bytes(), original[path])
            self.assertEqual({path: path.read_bytes() for path in paths}, original)

    def test_timing_science_imports_without_execution_or_vendor_modules(self) -> None:
        source_root = Path(__file__).resolve().parents[4] / "src"
        code = """
import importlib.abc
import sys
sys.path.insert(0, sys.argv[1])
class RejectRuntime(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith(("msplatform.backends", "msplatform.adapters",
                                "msplatform.applications", "msplatform.execution",
                                "msplatform.workflows", "msplatform.store")):
            raise AssertionError(fullname)
sys.meta_path.insert(0, RejectRuntime())
from msplatform.components.multi_reflection_tof import bunch_timing
assert bunch_timing.derive_bunch_pulse_schedule.__module__ == bunch_timing.__name__
assert bunch_timing.validate_fixed_global_pulse_events.__module__ == bunch_timing.__name__
assert bunch_timing.solver_problem_identity_from_trial_receipt.__module__ == bunch_timing.__name__
"""
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", code, str(source_root)],
            cwd=source_root.parent, timeout=15, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_new_source_creation_rejects_retired_versions_and_placement_shapes(self) -> None:
        import copy
        source = json.loads(CANDIDATE_DEFINITION.read_text(encoding="utf-8"))
        cases = []
        for version in (1, 2, 3, 4.0, True):
            value = copy.deepcopy(source)
            value["schema_version"] = version
            cases.append((str(version), value, "definition identity is invalid"))
        for field in ("center_workbench_mm", "center_offset_workbench_mm", "center_authority"):
            value = copy.deepcopy(source)
            value[field] = [0, -55, -60]
            cases.append((field, value, "retired bunch source placement"))
        value = copy.deepcopy(source)
        value["undefined_source_option"] = 1
        cases.append(("unknown", value, "unknown bunch source definition fields"))
        for label, definition, message in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                path = root / "definition.json"
                path.write_text(json.dumps(definition), encoding="utf-8")
                with self.assertRaisesRegex(ModelContractError, message):
                    materialize_bunch_source_from_definition(definition_path=path,
                        geometry_contract_path=GEOMETRY_CONTRACT,
                        accelerator_provider_receipt_path=self._write_provider_receipt(root / "provider.json"),
                        state_table_path=root / "states.parquet", fly2_path=root / "source.fly2",
                        receipt_path=root / "receipt.json")
                for name in ("states.parquet", "source.fly2", "receipt.json"):
                    self.assertFalse((root / name).exists())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ModelContractError, "explicit current sentinel metadata"):
                materialize_bunch_source(states=_states(100), mother_particle_count=1000,
                    source_profile_id="undefined-mode", frame_id="mr-workbench",
                    state_table_path=root / "states.parquet", fly2_path=root / "source.fly2",
                    receipt_path=root / "receipt.json")
            self.assertFalse((root / "states.parquet").exists())

    def test_original_legacy_source_bytes_remain_read_only(self) -> None:
        import hashlib
        fixture_path = Path(__file__).with_name("fixtures") / "mr_bunch_source_legacy_read.json"
        original_bytes = fixture_path.read_bytes()
        fixture = json.loads(original_bytes)
        original_receipt = fixture["original_receipt_utf8"].encode("utf-8")
        self.assertEqual(hashlib.sha256(original_receipt).hexdigest(), fixture["original_receipt_sha256"])
        receipt = json.loads(original_receipt)
        self.assertEqual(receipt["sampling_method"], "center_first_halton_position_energy_angle_v1")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # Relocate only the declared paths in a private copy; keep original receipt and payload bytes sealed.
            for key, name in (("state_table", "states.csv"), ("fly2", "source.fly2")):
                path = root / name
                path.write_bytes(fixture["payloads"][name].encode("utf-8"))
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), receipt[key]["sha256"])
                receipt[key]["path"] = str(path)
            path = root / "receipt.json"
            path.write_text(json.dumps(receipt), encoding="utf-8", newline="\n")
            with self.assertRaisesRegex(ModelContractError, "current bunch source state table must be Parquet"):
                load_verified_bunch_source_receipt(path)
            self.assertEqual(receipt["particle_count"], 100)
        self.assertEqual(fixture_path.read_bytes(), original_bytes)

    def test_controlled_slow_energy_list_publishes_seven_pure_probe_states(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            definition = self._definition()
            definition.update(particle_count=7, angular_full_width_deg=0.0,
                              controlled_slow_energy_half_spans_ev_per_charge=[0.1, 0.2, 0.3])
            path = root / "definition.json"
            path.write_text(json.dumps(definition), encoding="utf-8")
            receipt = materialize_bunch_source_from_definition(geometry_contract_path=GEOMETRY_CONTRACT, accelerator_provider_receipt_path=self._write_provider_receipt(root / "provider.json"),
                definition_path=path, state_table_path=root / "states.parquet",
                fly2_path=root / "source.fly2", receipt_path=root / "receipt.json",
            )
            verified = load_verified_bunch_source_receipt(root / "receipt.json")
            self.assertEqual(verified, receipt)
            self.assertEqual(receipt["particle_count"], 7)
            self.assertEqual(receipt["mother_particle_count"], 1000)
            self.assertEqual(receipt["controlled_head_particle_count"], 7)
            self.assertNotIn("volume_particle_id_min", receipt)
            self.assertNotIn("controlled_slow_energy_pair", receipt)
            self.assertNotIn("controlled_focus_pair", receipt)
            self.assertEqual([(p["negative_particle_id"], p["positive_particle_id"])
                              for p in receipt["controlled_slow_energy_pairs"]], [(2, 3), (4, 5), (6, 7)])
            rows = read_bunch_source_state_table(root / "states.parquet")
            self.assertEqual([float(r["kinetic_energy_ev"]) for r in rows],
                             [5.0, 4.9, 5.1, 4.8, 5.2, 4.7, 5.3])
            fixed = set(rows[0]) - {"particle_id", "kinetic_energy_ev"}
            self.assertTrue(all(all(row[k] == rows[0][k] for k in fixed) for row in rows))
            damaged = dict(receipt)
            damaged["controlled_slow_energy_pairs"] = [dict(p) for p in receipt["controlled_slow_energy_pairs"]]
            damaged["controlled_slow_energy_pairs"][2]["positive_particle_id"] = 5
            (root / "receipt.json").write_text(json.dumps(damaged), encoding="utf-8")
            with self.assertRaisesRegex(ModelContractError, "slow-energy pairs"):
                load_verified_bunch_source_receipt(root / "receipt.json")

    def test_controlled_slow_energy_list_rejects_mixed_or_invalid_heads(self) -> None:
        mutations = [
            {"controlled_slow_energy_half_spans_ev_per_charge": []},
            {"controlled_slow_energy_half_spans_ev_per_charge": [0.1, 0.1, 0.3]},
            {"controlled_slow_energy_half_spans_ev_per_charge": [0.2, 0.1, 0.3]},
            {"controlled_slow_energy_half_spans_ev_per_charge": [0.1, float("nan"), 0.3]},
            {"controlled_slow_energy_half_span_ev_per_charge": 0.05},
            {"controlled_focus_half_span_mm": 0.1},
            {"controlled_envelope_half_span_fraction": 1.0},
            {"particle_count": 100},
        ]
        for mutation in mutations:
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                definition = self._definition()
                definition.update(particle_count=7,
                                  controlled_slow_energy_half_spans_ev_per_charge=[0.1, 0.2, 0.3])
                definition.update(mutation)
                path = root / "definition.json"
                path.write_text(json.dumps(definition), encoding="utf-8")
                with self.assertRaises(ModelContractError):
                    materialize_bunch_source_from_definition(geometry_contract_path=GEOMETRY_CONTRACT, accelerator_provider_receipt_path=self._write_provider_receipt(root / "provider.json"),
                        definition_path=path, state_table_path=root / "states.parquet",
                        fly2_path=root / "source.fly2", receipt_path=root / "receipt.json",
                    )

    def _inert_source_session(self, root):
        """Software action fixture only: no Store, ready Stage, host or native authority."""
        from types import SimpleNamespace
        from msplatform.execution.processes import ProcessExecutionError
        root.mkdir(exist_ok=True)
        session = SimpleNamespace(artifact_run_dir=root, run_dir=root, input_dir=root / "inputs",
            result_dir=root / "results", log_dir=root / "logs", run_config=root / "run_config.json",
            context=SimpleNamespace(python_executable=Path(sys.executable).resolve()), file_roles={}, calls=[])
        for path in (session.input_dir, session.result_dir, session.log_dir):
            path.mkdir(exist_ok=True)
        session.run_config.write_text(json.dumps({"inputs": {}, "parameters": {}}))
        def declare(path, role):
            session.file_roles[str(path)] = role
            return path
        def add_input(name, record):
            config = json.loads(session.run_config.read_text())
            config["inputs"][name] = record["path"]
            session.run_config.write_text(json.dumps(config))
        def run_process(operation_id, **kwargs):
            session.calls.append((operation_id, kwargs))
            result = subprocess.run([str(kwargs["executable"]), *kwargs["arguments"]], cwd=root,
                timeout=30, capture_output=True, check=False)
            (session.log_dir / "operation_0001.stdout.log").write_bytes(result.stdout)
            (session.log_dir / "operation_0001.stderr.log").write_bytes(result.stderr)
            if result.returncode:
                raise ProcessExecutionError("actual installed software worker failed", {"exit_code": result.returncode})
            return {"software_fixture": True, "returncode": result.returncode}
        session.declare_file, session.add_input, session.run_process = declare, add_input, run_process
        return session

    def test_publisher_uses_parent_store_without_capacity_owner(self) -> None:
        from msplatform.applications import mr_bunch_source as owner
        from unittest.mock import patch
        from msplatform.execution import owner as lifecycle
        from types import SimpleNamespace
        resource = PROJECT.parents[3] / "src/msplatform/workflows/resources/run_publish_bunch_source.ps1"
        self.assertFalse(resource.exists())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            provider = self._write_provider_receipt(root / "provider.json")
            store, context = object(), SimpleNamespace(python_executable=Path(sys.executable).resolve())
            arguments = dict(SourceDefinitionPath=str(CANDIDATE_DEFINITION), GeometryContractPath=str(GEOMETRY_CONTRACT),
                AcceleratorProviderReceiptPath=str(provider), RunId="same-run", PythonExe=sys.executable,
                WorkspaceRoot=str(root), ArtifactRoot=str(root))
            with patch.object(lifecycle, "current_managed_native_store", return_value={"store": store}), \
                    patch.object(lifecycle, "run_managed_stage", return_value={"software_fixture": True}) as managed:
                actual = owner.execute_source(context, artifact_store=store, run_id="same-run", arguments=arguments,
                    policy={"policy": 1}, retention={"class": "solver_review"}, limits={"threads": 1}, committed_new_bytes=12345)
            self.assertEqual(actual, {"software_fixture": True})
            launch = managed.call_args.kwargs
            self.assertEqual(launch["expected_operation_ids"], ["source_action"])
            self.assertEqual(launch["operation_dependencies"], {})
            self.assertEqual(launch["descriptor"], dict(project="multi_reflection_tof",
                mode="deterministic_bunch_source_materialization", software=["Python 3.11"]))
            self.assertEqual(launch["run_id"], "same-run")
            self.assertEqual(launch["committed_new_bytes"], 12345)
            self.assertEqual(launch["protected_paths"], [CANDIDATE_DEFINITION.resolve(), GEOMETRY_CONTRACT.resolve(), provider.resolve()])
            self.assertIs(launch["action"].func, owner._source_action)
            self.assertIs(launch["artifact_store"], store)

    def test_source_action_real_installed_worker_matches_original_materializer_bytes(self):
        from msplatform.applications import mr_bunch_source as owner
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            provider = self._write_provider_receipt(root / "provider.json")
            session = self._inert_source_session(root / "software-action")
            inputs = {path: path.read_bytes() for path in (CANDIDATE_DEFINITION, GEOMETRY_CONTRACT, provider)}
            result = owner._source_action(session, definition=CANDIDATE_DEFINITION,
                geometry=GEOMETRY_CONTRACT, provider_receipt=provider, limits={"threads": 1})
            self.assertEqual(result["status"], "success")
            receipt = session.artifact_run_dir / result["summary"]["source_receipt"]
            self.assertEqual(owner.load_verified_bunch_source_receipt(receipt)["particle_count"], 100)
            self.assertEqual(result["summary"]["qualification"], "deterministic_source_materialized")
            self.assertEqual(result["summary"]["schema_version"], 2)
            self.assertEqual(result["summary"]["source_receipt"], "results/bunch_source_receipt.json")
            call = session.calls[0]
            self.assertEqual(call[0], "source_action")
            self.assertEqual(call[1]["arguments"][:5], ["-I", "-B", "-m", "msplatform.applications.mr_bunch_source", "materialize-source"])
            self.assertEqual(call[1]["role"], "GATE")
            self.assertEqual(call[1]["stage"], "mr_native_condition")
            outputs = [session.result_dir / name for name in ("bunch_source_states.parquet", "bunch_source.fly2", "bunch_source_receipt.json")]
            expected = {path: path.read_bytes() for path in outputs}
            for path in outputs:
                self.assertIn(path, result["required_output_paths"])
                path.unlink()
            owner.materialize_bunch_source_from_definition(
                definition_path=session.input_dir / "bunch_source_definition.json",
                geometry_contract_path=session.input_dir / "geometry_contract.json",
                accelerator_provider_receipt_path=session.input_dir / "accelerator_provider_receipt.json",
                state_table_path=outputs[0], fly2_path=outputs[1], receipt_path=outputs[2])
            self.assertEqual({path: path.read_bytes() for path in outputs}, expected)
            self.assertEqual({path: path.read_bytes() for path in inputs}, inputs)
            self.assertEqual(len(session.calls), 1)

    def test_source_action_wrong_authority_preserves_original_bytes_and_failure_logs(self):
        from msplatform.applications import mr_bunch_source as owner
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            provider = self._write_provider_receipt(root / "provider.json")
            data = json.loads(provider.read_text())
            data["mrtof_projection"]["geometry"]["acceleration_direction"] = "+z"
            provider.write_text(json.dumps(data))
            original = provider.read_bytes()
            session = self._inert_source_session(root / "refused-action")
            result = owner._source_action(session, definition=CANDIDATE_DEFINITION,
                geometry=GEOMETRY_CONTRACT, provider_receipt=provider, limits={"threads": 1})
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["summary"]["failure_stage"], "materialize_source")
            self.assertEqual(result["summary"]["reason"], "Bunch source materialization failed.")
            self.assertEqual(provider.read_bytes(), original)
            self.assertFalse((session.result_dir / "bunch_source_receipt.json").exists())
            self.assertTrue((session.log_dir / "operation_0001.stderr.log").read_bytes())
            self.assertIn(session.log_dir / "operation_0001.stderr.log", result["output_paths"])
            self.assertEqual(len(session.calls), 1)

    def test_source_publication_guards_current_inputs_and_refuses_foreign_requests(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.applications import mr_bunch_source as owner
        from msplatform.execution import owner as lifecycle
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            provider = self._write_provider_receipt(root / "provider.json")
            original = provider.read_bytes()
            context, store = SimpleNamespace(python_executable=Path(sys.executable).resolve()), object()
            arguments = dict(SourceDefinitionPath=str(CANDIDATE_DEFINITION), GeometryContractPath=str(GEOMETRY_CONTRACT),
                AcceleratorProviderReceiptPath=str(provider), RunId="same-run", PythonExe=sys.executable,
                WorkspaceRoot=str(root), ArtifactRoot=str(root / "not-created"))
            def stopped(*args, **kwargs):
                with self.assertRaises(PermissionError):
                    provider.write_bytes(b"changed")
                raise RuntimeError("original stopped publication")
            with patch.object(lifecycle, "current_managed_native_store", return_value={"store": store}), \
                    patch.object(lifecycle, "run_managed_stage", side_effect=stopped):
                with self.assertRaisesRegex(RuntimeError, "original stopped publication"):
                    owner.execute_source(context, artifact_store=store, run_id="same-run", arguments=arguments,
                        policy={}, retention={}, limits={}, committed_new_bytes=1)
            self.assertEqual(provider.read_bytes(), original)
            provider.write_bytes(original)  # Its read guard was released after the failure.
            for scope, changes in ((None, {}), ({"store": object()}, {}), ({"store": store}, {"RunId": "wrong"}),
                                    ({"store": store}, {"script_name": "retired.ps1"}),
                                    ({"store": store}, {"PythonExe": str(root / "wrong-python")})):
                with self.subTest(scope=scope, changes=changes), \
                        patch.object(lifecycle, "current_managed_native_store", return_value=scope), \
                        patch.object(lifecycle, "run_managed_stage") as managed:
                    with self.assertRaises(ValueError):
                        owner.execute_source(context, artifact_store=store, run_id="same-run",
                            arguments=dict(arguments, **changes), policy={}, retention={}, limits={}, committed_new_bytes=1)
                    managed.assert_not_called()
            self.assertFalse((root / "not-created").exists())

    def test_gaussian_formal_energy_receipt_and_pairing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            provider = self._write_provider_receipt(root / "provider.json")
            definition = json.loads(CANDIDATE_DEFINITION.read_text(encoding="utf-8"))
            definition.update(cohort_role="formal_volume", kinetic_energy_distribution="gaussian",
                              kinetic_energy_full_width_ev=0., angular_full_width_deg=0.)
            for name in list(definition):
                if name.startswith("controlled_"):
                    definition.pop(name)
            receipts, tables = [], []
            for sigma in (0.1, 0.2, 0.3):
                definition["kinetic_energy_sigma_ev"] = sigma
                path = root / f"definition_{sigma}.json"
                path.write_text(json.dumps(definition), encoding="utf-8")
                receipt = materialize_bunch_source_from_definition(
                    definition_path=path, geometry_contract_path=GEOMETRY_CONTRACT,
                    accelerator_provider_receipt_path=provider,
                    state_table_path=root / f"states_{sigma}.parquet",
                    fly2_path=root / f"source_{sigma}.fly2", receipt_path=root / f"receipt_{sigma}.json",
                )
                load_verified_bunch_source_receipt(root / f"receipt_{sigma}.json")
                self.assertEqual(receipt["release_energy_distribution"]["sigma_ev"], sigma)
                self.assertEqual(receipt["sampling_method"], "halton_volume_position_gaussian_release_ey_v1")
                self.assertNotIn("center_particle_state", receipt)
                receipts.append(receipt)
                tables.append(read_bunch_source_state_table(Path(receipt["state_table"]["path"])))
            self.assertEqual(len({r["particle_states_sha256"] for r in receipts}), 3)
            self.assertEqual(receipts[0]["latent_mother_sequence"], receipts[1]["latent_mother_sequence"])
            self.assertEqual(receipts[0]["latent_mother_sequence"], receipts[2]["latent_mother_sequence"])
            selected = resolve_bunch_source_interval(receipt_path=root / "receipt_0.2.json",
                                                    particle_id_min=1, particle_id_max=10)
            self.assertEqual(selected["source_cohort"]["release_energy_distribution"]["sigma_ev"], 0.2)
            for rows in zip(*tables):
                for row in rows[1:]:
                    self.assertEqual({k: v for k, v in row.items() if k != "kinetic_energy_ev"},
                                     {k: v for k, v in rows[0].items() if k != "kinetic_energy_ev"})
            definition["angular_full_width_deg"] = 0.1
            path.write_text(json.dumps(definition), encoding="utf-8")
            with self.assertRaisesRegex(ModelContractError, "zero-angle"):
                materialize_bunch_source_from_definition(
                    definition_path=path, geometry_contract_path=GEOMETRY_CONTRACT,
                    accelerator_provider_receipt_path=provider,
                    state_table_path=root / "invalid.parquet", fly2_path=root / "invalid.fly2",
                    receipt_path=root / "invalid.json",
                )

    @staticmethod
    def _write_provider_receipt(path: Path) -> Path:
        path.write_text(json.dumps({
            "schema_version": 1,
            "role": "orthogonal_accelerator_mrtof_runtime_receipt",
            "status": "published_standalone_response_bank",
            "mrtof_projection": {"geometry": {
                "acceleration_direction": "-z",
                "repeller_to_exit_mm": 34.0,
                "release_position_in_gap_1_mm": 2.0,
            }},
        }), encoding="utf-8")
        return path

    def _definition(self) -> dict:
        return {
            "schema_version": 4,
            "role": "mrtof_ideal_bunch_source_definition",
            "status": "frozen",
            "source_profile_id": "full_mrtof_ideal_bunch_v4",
            "frame_id": read_current_physical_model(GEOMETRY_CONTRACT).document["coordinate_system"]["frame_id"],
            "particle_count": 100,
            "mother_particle_count": 1000,
            "center_rule": "resolved_provider_accelerator_release_position",
            "source_y_offset_mm": -55.0 - derive_two_zone_placement(read_current_physical_model(GEOMETRY_CONTRACT).document).focus_y_mm,
            "field_cache_dependency": "none",
            "cohort_role": "controlled_diagnostic",
            "coordinate_semantics": {
                "x": "transverse_mirror_focusing", "y": "slow_drift_positive_stripe_function_argument",
                "z": "fast_reflection_and_acceleration_axis", "workbench_from_project": "identity",
            },
            "aperture_plane_axes": [0, 1],
            "acceleration_axis": 2,
            "position_radius_mm": 0.1,
            "acceleration_axis_full_width_mm": 0.2,
            "kinetic_energy_center_ev": 5.0,
            "kinetic_energy_full_width_ev": 0.1,
            "nominal_direction_workbench": [0.0, 1.0, 0.0],
            "angular_full_width_deg": 0.2,
            "mass_th": 524.0,
            "charge_e": 1,
            "common_time_of_birth_us": 0.0,
        }

    def test_solver_identity_rejects_removed_legacy_flight_switches(self) -> None:
        trial = {
            "selected_axial_energy_per_charge_v": 4000.0,
            "mirror_voltages_v": [0.0, 1000.0, 2000.0, 3000.0, 4100.0],
            "stripe_biases_v": [-25.0, 50.0],
            "prism_voltages_v": [190.0, -190.0],
            "accelerator_endpoint_voltages_v": [4000.0, 1000.0, 0.0],
            "accelerator_ring_voltages_v": [3500.0, 3000.0, 2500.0],
            "trajectory_profile": {"profile_id": "pilot", "maximum_step_us": 0.002},
            "inputs": {"reviewed_contract_sha256": "a" * 64},
            "target_drift_period_ratio": 25.5,
            "target_half_oscillation_count": 51,
            "continue_main_drift": True,
            "x_symmetry_plane_constraint": False,
        }
        with self.assertRaisesRegex(ModelContractError, "complete 3-D flight scope"):
            solver_problem_identity_from_trial_receipt(trial)

    def test_solver_identity_requires_target_k_and_derived_half_count(self) -> None:
        trial = {
            "selected_axial_energy_per_charge_v": 4000.0,
            "mirror_voltages_v": [0.0, 1000.0, 2000.0, 3000.0, 4100.0],
            "stripe_biases_v": [-25.0, 50.0],
            "prism_voltages_v": [190.0, -190.0],
            "accelerator_endpoint_voltages_v": [4000.0, 1000.0, 0.0],
            "accelerator_ring_voltages_v": [3500.0, 3000.0, 2500.0],
            "trajectory_profile": {"profile_id": "pilot", "maximum_step_us": 0.002},
            "inputs": {"reviewed_contract_sha256": "a" * 64},
            "flight_scope": "complete_three_dimensional_static_return",
        }
        with self.assertRaisesRegex(ModelContractError, "target_drift_period_ratio"):
            solver_problem_identity_from_trial_receipt(trial)

    def test_bunch_sampler_projects_the_common_cylinder_phase_space(self) -> None:
        states = _states(100)
        common_samples = generate_center_axis_pair_halton_cylinder_phase_space(
            particle_count=100, center_mm=[0.0, -55.0, -60.0],
            transverse_axes=(0, 1), axis=2, radius_mm=0.1, height_mm=0.2,
            controlled_axis=2,
            kinetic_energy_center_ev=5.0, kinetic_energy_full_width_ev=0.1,
            nominal_direction=[0.0, 1.0, 0.0], angular_full_width_deg=0.2,
        )
        self.assertEqual(
            [
                (state["particle_id"], state["position_workbench_mm"],
                 state["kinetic_energy_ev"], state["direction_workbench"])
                for state in states
            ],
            [
                (sample["particle_id"], sample["position_mm"],
                 sample["kinetic_energy_ev"], sample["direction"])
                for sample in common_samples
            ],
        )

    def test_n100_is_exact_mother_prefix_and_center_particle_is_nominal(self) -> None:
        n100 = _states(100)
        n1000 = _states(1000)
        self.assertEqual(n100, n1000[:100])
        self.assertEqual(n100[0]["position_workbench_mm"], [0.0, -55.0, -60.0])
        self.assertEqual(n100[0]["kinetic_energy_ev"], 5.0)
        self.assertEqual(n100[0]["direction_workbench"], [0.0, 1.0, 0.0])
        self.assertEqual(n100[1]["position_workbench_mm"], [0.0, -55.0, -60.1])
        self.assertEqual(n100[2]["position_workbench_mm"], [0.0, -55.0, -59.9])
        for row in n100[:3]:
            self.assertEqual(row["kinetic_energy_ev"], 5.0)
            self.assertEqual(row["direction_workbench"], [0.0, 1.0, 0.0])
        self.assertEqual([row["particle_id"] for row in n100], list(range(1, 101)))

    def test_source_identity_and_fly2_are_byte_stable(self) -> None:
        first = _states(100)
        second = _states(100)
        self.assertEqual(bunch_identity(first, 1000), bunch_identity(second, 1000))
        self.assertEqual(render_bunch_fly2(first), render_bunch_fly2(second))
        self.assertEqual(render_bunch_fly2(first).count("standard_beam {"), 100)
        self.assertNotIn("circle_distribution", render_bunch_fly2(first))

    def test_materialized_n100_parquet_is_exact_prefix_of_n1000(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = {}
            for count in (100, 1000):
                states = _states(count)
                table = root / f"n{count}.parquet"
                receipt = materialize_bunch_source(controlled_focus_pair=_focus_pair(),
                    states=states, mother_particle_count=1000,
                    source_profile_id="full_mrtof_ideal_bunch_v1",
                    frame_id="mrtof_workbench_v2",
                    state_table_path=table, fly2_path=root / f"n{count}.fly2",
                    receipt_path=root / f"n{count}.json",
                )
                self.assertEqual(receipt["particle_count"], count)
                self.assertEqual(receipt["center_particle_state"], states[0])
                self.assertEqual(receipt["state_table"]["bytes"], table.stat().st_size)
                paths[count] = table
                self.assertEqual(
                    load_verified_bunch_source_receipt(root / f"n{count}.json")["particle_count"],
                    count,
                )
            self.assertEqual(
                read_bunch_source_state_table(paths[100]),
                read_bunch_source_state_table(paths[1000])[:100],
            )

    def test_detector_focus_receipt_must_match_canonical_original_births(self):
        from contextlib import nullcontext
        from unittest.mock import patch
        from msplatform.applications import mr_bunch_source
        from msplatform.contracts.clock import ClockIdentity
        from msplatform.contracts.particle_physics import speed_m_s_from_kinetic_energy_ev
        from msplatform.io.manifest_records import file_record

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            states = _states(100)
            receipt = materialize_bunch_source(
                controlled_focus_pair=_focus_pair(), states=states, mother_particle_count=1000,
                source_profile_id='fixture', frame_id='mrtof_workbench_v2',
                state_table_path=root/'source.parquet', fly2_path=root/'source.fly2',
                receipt_path=root/'receipt.json')
            rows = mr_bunch_source._verify_bunch_source_payload(receipt)
            births = [dict(particle_id=row['particle_id'], frame_id=receipt['frame_id'],
                           mass_amu=row['mass_th'], charge_state=row['charge_e'],
                           parent_particle_id=None, instrument_time_us=row['tob_us'],
                           **{f'position_{a}_mm': row[f'{a}_mm'] for a in 'xyz'},
                           **{f'velocity_{a}_m_s': row[f'direction_{a}'] *
                              speed_m_s_from_kinetic_energy_ev(row['mass_th'], row['kinetic_energy_ev'])
                              for a in 'xyz'}) for row in rows]
            clock = ClockIdentity('fixture', 'A'*64)
            record = file_record(root/'receipt.json')
            kwargs = dict(expected_half_span_mm=receipt['controlled_focus_pair']['coordinate_span_mm']/2,
                          expected_clock=clock)
            with (
                patch('msplatform.execution.native_source_guard.guard_ready_store_evidence', return_value=nullcontext()),
                patch.object(mr_bunch_source, '_read_published_bunch_source', return_value=({'receipt': receipt}, rows)),
                patch('msplatform.particle_release.birth_admission.validate_birth_source',
                      return_value=(births, None, clock)),
            ):
                admit = mr_bunch_source.admit_controlled_detector_births
                self.assertEqual(admit(None, record, record, **kwargs), (2,1,3))
                with self.assertRaisesRegex(ValueError, 'span'):
                    admit(None, record, record, **dict(kwargs, expected_half_span_mm=999.))
                with self.assertRaisesRegex(ValueError, 'clock'):
                    admit(None, record, record, **dict(kwargs, expected_clock=ClockIdentity('fixture','B'*64)))
                births[2]['position_z_mm'] += 1.
                with self.assertRaisesRegex(ValueError, 'canonical original birth state'):
                    admit(None, record, record, **kwargs)

    def test_source_receipt_fails_closed_after_payload_change(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            table, fly2, receipt_path = root / "source.parquet", root / "source.fly2", root / "source.json"
            materialize_bunch_source(controlled_focus_pair=_focus_pair(),
                states=_states(100), mother_particle_count=1000,
                source_profile_id="full_mrtof_ideal_bunch_v1", frame_id="mrtof_workbench_v2",
                state_table_path=table, fly2_path=fly2, receipt_path=receipt_path,
            )
            original = table.read_bytes()
            table.unlink()
            with self.assertRaisesRegex(ModelContractError, "state_table identity changed"):
                load_verified_bunch_source_receipt(receipt_path)
            table.write_bytes(original[:4] + bytes([original[4] ^ 1]) + original[5:])
            with self.assertRaisesRegex(ModelContractError, "state_table identity changed"):
                load_verified_bunch_source_receipt(receipt_path)
            table.write_bytes(original)
            self.assertEqual(load_verified_bunch_source_receipt(receipt_path)["particle_count"], 100)
            fly2.write_text(fly2.read_text(encoding="utf-8") + "-- changed\n", encoding="utf-8")
            with self.assertRaisesRegex(ModelContractError, "fly2 identity changed"):
                load_verified_bunch_source_receipt(receipt_path)

    def test_complete_frozen_definition_is_the_only_source_materialization_authority(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            definition_path = root / "definition.json"
            definition_path.write_text(
                json.dumps(self._definition()), encoding="utf-8"
            )
            receipt = materialize_bunch_source_from_definition(geometry_contract_path=GEOMETRY_CONTRACT, accelerator_provider_receipt_path=self._write_provider_receipt(root / "provider.json"),
                definition_path=definition_path,
                state_table_path=root / "source.parquet",
                fly2_path=root / "source.fly2",
                receipt_path=root / "source.json",
            )
            self.assertEqual(receipt["particle_count"], 100)
            self.assertEqual(receipt["controlled_focus_pair"]["negative_particle_id"], 2)
            self.assertEqual(receipt["controlled_focus_pair"]["positive_particle_id"], 3)
            self.assertIn("definition", receipt)
            incomplete = self._definition()
            del incomplete["angular_full_width_deg"]
            definition_path.write_text(json.dumps(incomplete), encoding="utf-8")
            with self.assertRaisesRegex(ModelContractError, "angular_full_width_deg"):
                materialize_bunch_source_from_definition(geometry_contract_path=GEOMETRY_CONTRACT, accelerator_provider_receipt_path=self._write_provider_receipt(root / "provider.json"),
                    definition_path=definition_path,
                    state_table_path=root / "bad.parquet",
                    fly2_path=root / "bad.fly2",
                    receipt_path=root / "bad.json",
                )

    def test_slow_energy_triplet_has_independent_receipt_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            definition = self._definition()
            definition["charge_e"] = 2
            definition["controlled_slow_energy_half_span_ev_per_charge"] = 0.05
            definition_path = root / "definition.json"
            definition_path.write_text(json.dumps(definition), encoding="utf-8")
            receipt_path = root / "source.json"
            receipt = materialize_bunch_source_from_definition(geometry_contract_path=GEOMETRY_CONTRACT, accelerator_provider_receipt_path=self._write_provider_receipt(root / "provider.json"),
                definition_path=definition_path,
                state_table_path=root / "source.parquet",
                fly2_path=root / "source.fly2",
                receipt_path=receipt_path,
            )
            self.assertNotIn("controlled_focus_pair", receipt)
            self.assertEqual(
                receipt["controlled_slow_energy_pair"]["coordinate_span_ev"], 0.2,
            )
            rows = read_bunch_source_state_table(root / "source.parquet")
            self.assertEqual([row["kinetic_energy_ev"] for row in rows[:3]], [5.0, 4.9, 5.1])
            load_verified_bunch_source_receipt(receipt_path)

    def test_current_candidate_definition_matches_resolved_accelerator_release(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            provider = self._write_provider_receipt(root / "provider.json")
            receipt = materialize_bunch_source_from_definition(
                definition_path=CANDIDATE_DEFINITION,
                geometry_contract_path=GEOMETRY_CONTRACT,
                accelerator_provider_receipt_path=provider,
                state_table_path=root / "source.parquet",
                fly2_path=root / "source.fly2",
                receipt_path=root / "source.json",
            )
            contract = read_current_physical_model(GEOMETRY_CONTRACT).document
            placement = derive_two_zone_placement(contract)
            definition = json.loads(CANDIDATE_DEFINITION.read_text(encoding="utf-8"))
            expected = [
                0.0,
                placement.focus_y_mm + definition["source_y_offset_mm"],
                34.0 - 2.0,
            ]
            self.assertEqual(
                definition["center_rule"], "resolved_provider_accelerator_release_position"
            )
            self.assertEqual(definition["source_y_offset_mm"], -1.71093484735312)
            self.assertEqual(
                definition["kinetic_energy_center_ev"], 4.961131691875479
            )
            self.assertEqual(definition["field_cache_dependency"], "none")
            self.assertEqual(definition["cohort_role"], "controlled_diagnostic")
            self.assertEqual(receipt["cohort_role"], "controlled_diagnostic")
            self.assertEqual(definition["aperture_plane_axes"], [0, 2])
            self.assertEqual(definition["acceleration_axis"], 1)
            self.assertEqual(
                definition["controlled_focus_half_span_fraction_of_radius"], 0.2
            )
            self.assertEqual(definition["controlled_envelope_half_span_fraction"], 1.0)
            self.assertEqual(receipt["controlled_focus_pair"]["coordinate_span_mm"], 0.2)
            self.assertEqual(
                receipt["sampling_method"],
                "center_local_and_envelope_position_slow_energy_pairs_then_halton_v1",
            )
            self.assertEqual(
                receipt["controlled_slow_energy_pair"]["negative_particle_id"], 4,
            )
            self.assertEqual(
                receipt["controlled_transverse_x_pair"],
                {
                    "coordinate": "x_mm",
                    "negative_particle_id": 6,
                    "positive_particle_id": 7,
                    "coordinate_span_mm": 0.2,
                    "fixed_variables": (
                        "position_y_z__kinetic_energy__direction__mass__charge__birth_time"
                    ),
                },
            )
            sentinel_rows = read_bunch_source_state_table(Path(receipt["state_table"]["path"]))[:13]
            self.assertEqual(
                [float(row["z_mm"]) for row in sentinel_rows[:3]],
                [32.0, 31.9, 32.1],
            )
            self.assertEqual(
                [float(row["kinetic_energy_ev"]) for row in sentinel_rows[3:5]],
                [definition["kinetic_energy_center_ev"] - 0.05,
                 definition["kinetic_energy_center_ev"] + 0.05],
            )
            self.assertEqual(
                [float(row["x_mm"]) for row in sentinel_rows[5:7]], [-0.1, 0.1],
            )
            self.assertEqual(
                [float(row["y_mm"]) for row in sentinel_rows[7:9]],
                [expected[1] - 0.5, expected[1] + 0.5],
            )
            self.assertEqual(
                [float(row["x_mm"]) for row in sentinel_rows[9:11]], [-0.5, 0.5],
            )
            self.assertEqual(
                [float(row["z_mm"]) for row in sentinel_rows[11:13]], [31.5, 32.5],
            )
            self.assertEqual(receipt["controlled_head_particle_count"], 13)
            self.assertEqual(receipt["volume_particle_id_min"], 14)
            self.assertEqual(
                [pair["name"] for pair in receipt["controlled_position_pairs"]],
                ["local_z", "local_x", "envelope_y", "envelope_x", "envelope_z"],
            )
            self.assertEqual(receipt["particle_count"], 100)
            self.assertEqual(receipt["mother_particle_count"], 1000)
            self.assertEqual(receipt["geometry_contract"]["derived_center_workbench_mm"], expected)
            self.assertEqual(expected[0:1] + expected[2:3], [0.0, 32.0])
            self.assertEqual(receipt["accelerator_provider_receipt"]["derived_release_z_mm"], 32.0)
            self.assertEqual(receipt["field_cache_dependency"], "none")
            self.assertEqual(receipt["common_time_of_birth_us"], 0.0)
            self.assertEqual(receipt["species"], {"mass_th": 524.0, "charge_e": 1})
            self.assertEqual(len(read_bunch_source_state_table(Path(receipt["state_table"]["path"]))), 100)
            self.assertEqual(Path(receipt["fly2"]["path"]).read_text().count("standard_beam {"), 100)
            load_verified_bunch_source_receipt(root / "source.json")
            frozen_definition = root / "definition.json"
            frozen_definition.write_text(CANDIDATE_DEFINITION.read_text(encoding="utf-8"), encoding="utf-8")
            frozen_receipt = materialize_bunch_source_from_definition(
                definition_path=frozen_definition,
                geometry_contract_path=GEOMETRY_CONTRACT,
                accelerator_provider_receipt_path=provider,
                state_table_path=root / "bound.parquet",
                fly2_path=root / "bound.fly2",
                receipt_path=root / "bound.json",
            )
            self.assertEqual(frozen_receipt["particle_count"], 100)
            frozen_definition.write_text("{}\n", encoding="utf-8")
            with self.assertRaisesRegex(ModelContractError, "definition identity changed"):
                load_verified_bunch_source_receipt(root / "bound.json")

    def test_schema4_formal_volume_source_contains_no_controlled_head(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            provider = self._write_provider_receipt(root / "provider.json")
            definition = json.loads(CANDIDATE_DEFINITION.read_text(encoding="utf-8"))
            definition["source_profile_id"] += "__formal_volume"
            definition["cohort_role"] = "formal_volume"
            for name in (
                "controlled_focus_half_span_fraction_of_radius",
                "controlled_envelope_half_span_fraction",
                "controlled_slow_energy_half_span_ev_per_charge",
            ):
                definition.pop(name)
            definition_path = root / "formal_definition.json"
            definition_path.write_text(json.dumps(definition), encoding="utf-8")
            receipt = materialize_bunch_source_from_definition(
                definition_path=definition_path,
                geometry_contract_path=GEOMETRY_CONTRACT,
                accelerator_provider_receipt_path=provider,
                state_table_path=root / "formal.parquet",
                fly2_path=root / "formal.fly2",
                receipt_path=root / "formal.json",
            )
            self.assertEqual(receipt["cohort_role"], "formal_volume")
            self.assertEqual(
                receipt["sampling_method"], "halton_volume_position_energy_angle_v1",
            )
            self.assertNotIn("center_particle_state", receipt)
            self.assertNotIn("controlled_focus_pair", receipt)
            self.assertNotIn("controlled_position_pairs", receipt)
            self.assertNotIn("volume_particle_id_min", receipt)
            nominal = receipt["nominal_center_state"]
            rows = read_bunch_source_state_table(root / "formal.parquet")
            first_position = [float(rows[0][name]) for name in ("x_mm", "y_mm", "z_mm")]
            self.assertNotEqual(first_position, nominal["position_workbench_mm"])
            self.assertEqual([int(row["particle_id"]) for row in rows], list(range(1, 101)))
            load_verified_bunch_source_receipt(root / "formal.json")
    def test_schema4_definition_rejects_coupled_placement_or_wrong_frame(self) -> None:
        source = json.loads(CANDIDATE_DEFINITION.read_text(encoding="utf-8"))
        cases = (
            ("rule", lambda value: value.__setitem__("center_rule", "absolute"), "provider release position"),
            ("cache", lambda value: value.__setitem__("field_cache_dependency", "geometry"), "field-cache independent"),
            ("axis", lambda value: value["coordinate_semantics"].__setitem__("y", "wrong"), "identity project/workbench"),
        )
        for label, mutate, message in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                provider = self._write_provider_receipt(root / "provider.json")
                definition = json.loads(json.dumps(source))
                mutate(definition)
                path = root / "definition.json"
                path.write_text(json.dumps(definition), encoding="utf-8")
                with self.assertRaisesRegex(ModelContractError, message):
                    materialize_bunch_source_from_definition(
                        definition_path=path,
                        geometry_contract_path=GEOMETRY_CONTRACT,
                        accelerator_provider_receipt_path=provider,
                        state_table_path=root / "source.parquet",
                        fly2_path=root / "source.fly2",
                        receipt_path=root / "source.json",
                    )

    def test_file_schedule_binds_complete_cohort_and_solver_problem(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_receipt_path = root / "source.json"
            materialize_bunch_source(controlled_focus_pair=_focus_pair(),
                states=_states(100), mother_particle_count=1000,
                source_profile_id="full_mrtof_ideal_bunch_v1",
                frame_id="mrtof_workbench_v2",
                state_table_path=root / "source.parquet",
                fly2_path=root / "source.fly2",
                receipt_path=source_receipt_path,
            )
            source = load_verified_bunch_source_receipt(source_receipt_path)
            trial = {
                "source_particle_count": 100,
                "source_cohort": source_cohort_identity(source),
                "fly2_sha256": source["fly2"]["sha256"],
                "selected_axial_energy_per_charge_v": 4000.0,
                "mirror_voltages_v": [0.0, 100.0, 200.0, 300.0, 4500.0],
                "stripe_biases_v": [-25.0, 51.0],
                "prism_voltages_v": [177.0, -179.0],
                "accelerator_endpoint_voltages_v": [4000.0, 1000.0, 0.0],
                "accelerator_ring_voltages_v": [3500.0, 3000.0, 2500.0, 2000.0, 1500.0],
                "trajectory_profile": {"profile_id": "pilot", "maximum_step_us": 0.002},
                "inputs": {"reviewed_contract_sha256": "a" * 64},
                "flight_scope": "complete_three_dimensional_static_return",
                "target_drift_period_ratio": 25.5,
                "target_half_oscillation_count": 51,
                "accelerator_pulse": {
                    "mode": "static",
                    "qualification": "static_accelerator",
                    "fixed_global_time_applied": False,
                },
            }
            trial_path = root / "trial.json"
            trial_path.write_text(json.dumps(trial), encoding="utf-8")
            log_path = root / "pilot.log"
            log_path.write_text("".join(
                "MRTOF_EVENT accelerator_safe_exit "
                f"ion={particle_id} t_us={1.8 + particle_id * 1e-5:.12g} "
                "from_instance=3 to_instance=1 x_mm=0 y_mm=-55 z_mm=-6 "
                "vx_mm_us=0 vy_mm_us=1 vz_mm_us=-10\n"
                for particle_id in range(1, 101)
            ), encoding="utf-8")
            schedule = freeze_bunch_pulse_schedule_from_files(
                source_receipt_path=source_receipt_path,
                pilot_log_path=log_path,
                pilot_trial_receipt_path=trial_path,
                guard_us=0.002,
                output_path=root / "schedule.json",
            )
            self.assertEqual(schedule["safe_exit_definition"]["event_count"], 100)
            self.assertEqual(schedule["source_cohort"], source_cohort_identity(source))
            self.assertIn("canonical_sha256", schedule["solver_problem_identity"])
            self.assertAlmostEqual(schedule["pulse_off_time_us"], 1.803)
            trial["accelerator_pulse"]["mode"] = "fixed_global_time"
            trial_path.write_text(json.dumps(trial), encoding="utf-8")
            with self.assertRaisesRegex(ModelContractError, "static accelerator"):
                freeze_bunch_pulse_schedule_from_files(
                    source_receipt_path=source_receipt_path,
                    pilot_log_path=log_path,
                    pilot_trial_receipt_path=trial_path,
                    guard_us=0.002,
                    output_path=root / "invalid_schedule.json",
                )

    def test_file_schedule_accepts_explicit_source_intervals(self) -> None:
        for count, profile in ((25, "interval_schedule_test"), (100, "complete_interval_schedule_test")):
            with self.subTest(count=count, profile=profile), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source_receipt_path = root / "source.json"
                materialize_bunch_source(controlled_focus_pair=_focus_pair(),
                    states=_states(100), mother_particle_count=1000,
                    source_profile_id=profile,
                    frame_id="mrtof_workbench_v2",
                    state_table_path=root / "source.parquet",
                    fly2_path=root / "source.fly2",
                    receipt_path=source_receipt_path,
                )
                interval = resolve_bunch_source_interval(
                    receipt_path=source_receipt_path, particle_id_min=1, particle_id_max=count,
                )
                trial = {
                    "source_particle_count": count,
                    "source_cohort": interval["source_cohort"],
                    "source_selection": interval["source_cohort"]["selection"],
                    "fly2_sha256": interval["fly2_sha256"],
                    "selected_axial_energy_per_charge_v": 4000.0,
                    "mirror_voltages_v": [0.0, 100.0, 200.0, 300.0, 4500.0],
                    "stripe_biases_v": [-25.0, 51.0],
                    "prism_voltages_v": [177.0, -179.0],
                    "accelerator_endpoint_voltages_v": [4000.0, 1000.0, 0.0],
                    "accelerator_ring_voltages_v": [3500.0, 3000.0, 2500.0, 2000.0, 1500.0],
                    "trajectory_profile": {"profile_id": "pilot", "maximum_step_us": 0.002},
                    "inputs": {"reviewed_contract_sha256": "a" * 64},
                    "flight_scope": "complete_three_dimensional_static_return",
                    "target_drift_period_ratio": 25.5,
                    "target_half_oscillation_count": 51,
                    "accelerator_pulse": {
                        "mode": "static", "qualification": "static_accelerator",
                        "fixed_global_time_applied": False,
                    },
                }
                trial_path = root / "trial.json"
                trial_path.write_text(json.dumps(trial), encoding="utf-8")
                log_path = root / "pilot.log"
                log_path.write_text("".join(
                    "MRTOF_EVENT accelerator_safe_exit "
                    f"ion={particle_id} t_us={1.8 + particle_id * 1e-5:.12g} "
                    "from_instance=3 to_instance=1 x_mm=0 y_mm=-55 z_mm=-6 "
                    "vx_mm_us=0 vy_mm_us=1 vz_mm_us=-10\n"
                    for particle_id in range(1, count + 1)
                ), encoding="utf-8")
                schedule = freeze_bunch_pulse_schedule_from_files(
                    source_receipt_path=source_receipt_path,
                    pilot_log_path=log_path,
                    pilot_trial_receipt_path=trial_path,
                    guard_us=0.002,
                    output_path=root / "schedule.json",
                )
                self.assertEqual(schedule["source_cohort"], interval["source_cohort"])
                self.assertEqual(schedule["safe_exit_definition"]["event_count"], count)

    def test_schedule_uses_last_unique_safe_exit_plus_explicit_guard(self) -> None:
        events = [
            {"kind": "accelerator_safe_exit", "ion": 1, "t_us": 1.80,
             "from_instance": 3, "to_instance": 1, "vz_mm_us": -10.0},
            {"kind": "accelerator_safe_exit", "ion": 2, "t_us": 1.84,
             "from_instance": 3, "to_instance": 1, "vz_mm_us": -9.9},
        ]
        schedule = derive_bunch_pulse_schedule(
            events=events,
            expected_particle_ids=[1, 2],
            guard_us=0.002,
            pilot_maximum_step_us=0.002,
            source_cohort_identity={"particle_states_sha256": "a" * 64},
            solver_problem_identity={"geometry_sha256": "b" * 64},
        )
        self.assertEqual(schedule["schema_version"], 2)
        self.assertEqual(schedule["safe_exit_definition"]["last_safe_exit_particle_id"], 2)
        self.assertAlmostEqual(schedule["pulse_off_time_us"], 1.842)
        self.assertEqual(schedule["pulse_off_authority"], "cohort_last_safe_exit_plus_guard")
        self.assertAlmostEqual(schedule["minimum_pulse_off_time_us"], 1.842)

    def test_schedule_accepts_native_accelerator_slot(self) -> None:
        schedule = derive_bunch_pulse_schedule(
            events=[{
                "kind": "accelerator_safe_exit", "ion": 1, "t_us": 1.8,
                "from_instance": 3, "to_instance": 1, "vz_mm_us": -10.0,
            }],
            expected_particle_ids=[1], guard_us=0.002,
            pilot_maximum_step_us=0.002,
            source_cohort_identity={"state": "x"},
            solver_problem_identity={"solver": "x"},
            accelerator_instance=3,
        )
        self.assertEqual(schedule["safe_exit_definition"]["from_instance"], 3)

    def test_schedule_accepts_one_later_common_time_and_rejects_an_early_one(self) -> None:
        events = [
            {"kind": "accelerator_safe_exit", "ion": 1, "t_us": 1.80,
             "from_instance": 3, "to_instance": 1, "vz_mm_us": -10.0},
            {"kind": "accelerator_safe_exit", "ion": 2, "t_us": 1.84,
             "from_instance": 3, "to_instance": 1, "vz_mm_us": -9.9},
        ]
        arguments = {
            "events": events, "expected_particle_ids": [1, 2], "guard_us": 0.002,
            "pilot_maximum_step_us": 0.002,
            "source_cohort_identity": {"particle_states_sha256": "a" * 64},
            "solver_problem_identity": {"geometry_sha256": "b" * 64},
        }
        schedule = derive_bunch_pulse_schedule(**arguments, pulse_off_time_us=1.9)
        self.assertEqual(
            schedule["pulse_off_authority"],
            "caller_common_envelope_verified_against_this_cohort",
        )
        self.assertAlmostEqual(schedule["pulse_off_time_us"], 1.9)
        self.assertAlmostEqual(schedule["additional_common_envelope_margin_us"], 0.058)
        with self.assertRaisesRegex(ModelContractError, "precedes"):
            derive_bunch_pulse_schedule(**arguments, pulse_off_time_us=1.841)

    def test_safe_exit_event_is_accepted_by_the_production_log_parser(self) -> None:
        line = (
            "MRTOF_EVENT accelerator_safe_exit ion=1 t_us=1.8 from_instance=3 "
            "to_instance=1 x_mm=0 y_mm=-55 z_mm=-6 vx_mm_us=0 "
            "vy_mm_us=1 vz_mm_us=-10"
        )
        event = parse_events(line)[0]
        self.assertEqual(event["kind"], "accelerator_safe_exit")
        self.assertEqual(event["from_instance"], 3.0)

    def test_schedule_rejects_missing_duplicate_wrong_direction_and_small_guard(self) -> None:
        valid = [
            {"kind": "accelerator_safe_exit", "ion": 1, "t_us": 1.8,
             "from_instance": 3, "to_instance": 1, "vz_mm_us": -10.0},
        ]
        arguments = {
            "expected_particle_ids": [1],
            "guard_us": 0.002,
            "pilot_maximum_step_us": 0.002,
            "source_cohort_identity": {"state": "x"},
            "solver_problem_identity": {"solver": "x"},
        }
        with self.assertRaisesRegex(ModelContractError, "exactly one"):
            derive_bunch_pulse_schedule(events=[], **arguments)
        with self.assertRaisesRegex(ModelContractError, "exactly one"):
            derive_bunch_pulse_schedule(events=valid + valid, **arguments)
        wrong = [{**valid[0], "vz_mm_us": 1.0}]
        with self.assertRaisesRegex(ModelContractError, "non-injection"):
            derive_bunch_pulse_schedule(events=wrong, **arguments)
        with self.assertRaisesRegex(ModelContractError, "at least one"):
            derive_bunch_pulse_schedule(events=valid, **{**arguments, "guard_us": 0.001})

    def test_schedule_rejects_pre_exit_terminal(self) -> None:
        events = [
            {"kind": "terminal", "ion": 1, "t_us": 1.0},
            {"kind": "accelerator_safe_exit", "ion": 1, "t_us": 1.8,
             "from_instance": 3, "to_instance": 1, "vz_mm_us": -10.0},
        ]
        with self.assertRaisesRegex(ModelContractError, "terminated before"):
            derive_bunch_pulse_schedule(
                events=events, expected_particle_ids=[1], guard_us=0.002,
                pilot_maximum_step_us=0.002,
                source_cohort_identity={"state": "x"},
                solver_problem_identity={"solver": "x"},
            )

    def test_schedule_accepts_pilot_stop_at_the_safe_exit_timestamp(self) -> None:
        events = [
            {"kind": "accelerator_safe_exit", "ion": 1, "t_us": 1.8,
             "from_instance": 3, "to_instance": 1, "vz_mm_us": -10.0},
            {"kind": "splat", "ion": 1, "t_us": 1.8},
            {"kind": "terminal", "ion": 1, "t_us": 1.8},
        ]
        schedule = derive_bunch_pulse_schedule(
            events=events, expected_particle_ids=[1], guard_us=0.002,
            pilot_maximum_step_us=0.002,
            source_cohort_identity={"state": "x"},
            solver_problem_identity={"solver": "x"},
        )
        self.assertAlmostEqual(schedule["pulse_off_time_us"], 1.802)

    def test_declared_accelerator_instances_freeze_and_validate(self) -> None:
        for accelerator in (3,):
            with self.subTest(accelerator=accelerator):
                schedule = derive_bunch_pulse_schedule(
                    events=[{"kind": "accelerator_safe_exit", "ion": 1, "t_us": 1.8,
                             "from_instance": accelerator, "to_instance": 1, "vz_mm_us": -10.0}],
                    expected_particle_ids=[1], guard_us=0.002, pilot_maximum_step_us=0.002,
                    source_cohort_identity={"state": "x"}, solver_problem_identity={"solver": "x"},
                    accelerator_instance=accelerator,
                )
                self.assertEqual(schedule["safe_exit_definition"]["from_instance"], accelerator)
                args = {"expected_particle_ids": [1], "pulse_off_time_us": 1.802,
                        "time_tolerance_us": 1e-12, "accelerator_instance": accelerator}
                event = {"kind": "accelerator_global_pulse_applied", "ion": 1,
                         "t_us": 1.802, "scheduled_t_us": 1.802, "instance": 1.0,
                         "trigger": "fixed_global_time"}
                self.assertEqual(validate_fixed_global_pulse_events(events=[event], **args)["status"], "pass")
                with self.assertRaisesRegex(ModelContractError, "remained in the accelerator"):
                    validate_fixed_global_pulse_events(events=[{**event, "instance": accelerator}], **args)
                for invalid in (None, -1, True, 1.5):
                    with self.assertRaisesRegex(ModelContractError, "valid pulse-off instance"):
                        validate_fixed_global_pulse_events(events=[{**event, "instance": invalid}], **args)
                with self.assertRaisesRegex(ModelContractError, "accelerator instance"):
                    validate_fixed_global_pulse_events(events=[event], **{**args, "accelerator_instance": 2})

    def test_fixed_global_pulse_requires_one_same_time_event_per_particle(self) -> None:
        events = [
            {"kind": "accelerator_global_pulse_applied", "ion": particle_id,
             "t_us": 1.842, "scheduled_t_us": 1.842, "instance": 1,
             "trigger": "fixed_global_time"}
            for particle_id in (1, 2)
        ]
        result = validate_fixed_global_pulse_events(
            events=events, expected_particle_ids=[1, 2], pulse_off_time_us=1.842,
            time_tolerance_us=1e-12,
        )
        self.assertEqual(result["event_count"], 2)
        with self.assertRaisesRegex(ModelContractError, "exactly one"):
            validate_fixed_global_pulse_events(
                events=events[:1], expected_particle_ids=[1, 2], pulse_off_time_us=1.842,
                time_tolerance_us=1e-12,
            )
        with self.assertRaisesRegex(ModelContractError, "remained in the accelerator"):
            validate_fixed_global_pulse_events(
                events=[{**event, "instance": 3} for event in events],
                expected_particle_ids=[1, 2], pulse_off_time_us=1.842,
                time_tolerance_us=1e-12,
            )


if __name__ == "__main__":
    unittest.main()

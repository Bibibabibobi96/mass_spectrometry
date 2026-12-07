"""Pure voltage compilation and existing sealed-source provider contract tests."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.adapters.comsol.corridor_field import TASK_SOURCE
from msplatform.applications.mr_corridor_field import (
    compile_request, prepare, finalize, resolve_completed_provider, samples_product,
)
from msplatform.applications.mr_field_authority import derive_reference_field_authority
from msplatform.components.multi_reflection_tof.voltage_authority import resolve_voltage_authority
from msplatform.applications.static_field_binding import load_binding
from msplatform.execution.retention import build_run_manifest
from msplatform.execution.terminal_publication import publish_terminal_state


def _simulate_stopped_wire(run, plan, private):
    """Emit tiny native-shaped fixtures without obtaining a real solver receipt."""
    from msplatform.execution.recorded_file_removal import write_json_atomic
    inputs = run / "inputs"
    write_json_atomic(inputs / "provider_usage.json", {"outcome": "success", "test_fixture": True})
    write_json_atomic(inputs / "corridor.launcher.json", {
        "role": "comsol_launcher_completion", "schema_version": 1, "run_id": run.name,
        "operations": [{"operation_id": "software-test", "observation": {
            "exit_confirmed": True, "returncode": 0, "process_id": 123, "process_started_at_utc_ticks": 456}}],
        "host_release": {"error": None, "inherited": False, "token": "software",
                         "result": {"status": "released", "token": "software"}},
    })
    (inputs / "bootstrap_report.txt").write_text("STATUS=PASS\n", encoding="utf-8")
    levels = [(inputs, plan["export_grid"], "parent")]
    levels.extend((Path(window["output_directory"]), window["export_grid"], f"window-{i:03d}")
                  for i, window in enumerate(plan["refinement_windows"], start=1))
    for local, grid, name in levels:
        count = grid["point_count"]
        assert count < 10_000
        target = private / name
        target.mkdir(parents=True)
        (target / "potential.f64").write_bytes(struct.pack("<d", 5.0) * count)
        (target / "validity.f64").write_bytes(struct.pack("<d", 1.0) * count)
        write_json_atomic(local / "result.json", dict(grid, status="success", field_units="V",
            field_qualification=False, points=count, active_mesh_tag=plan["active_mesh_tag"],
            fem_valid=count, strict_conductor_filled=0, remaining_invalid=0))


def _typed_product(run, summary):
    return (dict(products=dict(samples=samples_product(summary["result"], run / "inputs/field_samples.h5")))
            if summary["status"] == "success" else None)


class CandidateAuthorityTest(unittest.TestCase):
    def test_installed_provider_imports_from_public_root_context(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mrtof-provider-import-") as directory:
            environment = dict(os.environ)
            environment.pop("PYTHONPATH", None)
            command = (
                "& '" + sys.executable.replace("'", "''") + "' -I -B -m msplatform.applications.mr_corridor_field --help; "
                "if ($LASTEXITCODE -ne 0) { throw 'Installed provider import failed' }"
            )
            result = subprocess.run(["pwsh", "-NoProfile", "-Command", command],
                                    cwd=directory, env=environment, timeout=30,
                                    capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("--resolve-completed-request", result.stdout)

    def test_runner_uses_explicit_installed_execution_context(self) -> None:
        repo = Path(__file__).resolve().parents[4]
        runner = (repo / "src/msplatform/applications/resources/run_corridor_field_provider.ps1").read_text(encoding="utf-8-sig")
        self.assertFalse((repo / "src/msplatform/adapters/comsol/launcher/run_corridor_field_provider.ps1").exists())
        self.assertIn("adapters/comsol/launcher/run_comsol_r2025b.ps1", runner)
        for parameter in ("WorkspaceRoot", "ArtifactRoot", "PythonExe", "PackagePath"):
            self.assertIn(f"[Parameter(Mandatory=$true)][string]${parameter}", runner)
        self.assertIn("& $python -I -B -m msplatform.applications.mr_corridor_field", runner)
        self.assertIn("-WorkspaceRoot \"'+$repo+'\"", runner)
        self.assertIn("-ArtifactRoot \"'+$artifactWorkspaceRoot+'\"", runner)
        self.assertIn("-PythonExe \"'+$python+'\"", runner)
        self.assertIn("-Child -PackagePath \"'+$PackagePath+'\"", runner)
        self.assertNotIn("ArtifactWorkflowCapacitySession", runner)
        self.assertIn("Resolve-WorkspacePaths -SourceRoot $repo -ArtifactRoot $artifactWorkspaceRoot", runner)
        self.assertIn("host_state_path=[string]$pathContext.host_resource_state_path", runner)
        for retired in ("SIMULATION_PYTHON_EXE", "PYTHONPATH", "Invoke-RunToolRootContext"):
            self.assertNotIn(retired, runner)

    def setUp(self) -> None:
        self.authority = {"analyzer_electrode_voltages_v": list(range(20)),
                          "component_voltages_v": [{"voltage_v": 1}], "assembly": {"pose": [0,1,2]}}
        self.candidate = dict(s1=-27.1,s2=54.7,p1=191.2,p2=-190.6)

    def test_old_voltage_authority_module_is_not_importable(self) -> None:
        from importlib.util import find_spec

        self.assertIsNone(find_spec("msplatform.components.multi_reflection_tof.candidate_voltage"))

    def test_only_four_physical_groups_change(self) -> None:
        result = resolve_voltage_authority(self.authority,self.candidate)
        self.assertEqual(result["analyzer_electrode_voltages_v"][10:14],[-27.1,-27.1,54.7,54.7])
        self.assertEqual(result["analyzer_electrode_voltages_v"][15:17],[191.2,-190.6])
        self.assertEqual(result["analyzer_electrode_voltages_v"][:10],list(range(10)))
        self.assertEqual(result["analyzer_electrode_voltages_v"][17:],list(range(17,20)))
        self.assertEqual(result["component_voltages_v"],self.authority["component_voltages_v"])
        self.assertEqual(result["assembly"],self.authority["assembly"])
        self.assertEqual(self.authority["analyzer_electrode_voltages_v"],list(range(20)))

    def test_missing_or_extra_voltage_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError,"exactly"):
            resolve_voltage_authority(self.authority,dict(s1=0,s2=0,p1=0))
        with self.assertRaisesRegex(ValueError,"exactly"):
            resolve_voltage_authority(self.authority,dict(self.candidate,mirror=0))

    def test_nonfinite_candidate_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError,"finite"):
            resolve_voltage_authority(self.authority,dict(self.candidate,p2=float("nan")))

    def test_absolute_mirror_target_is_repeated_not_accumulated(self) -> None:
        target = [0,100,200,300,5000]
        first = resolve_voltage_authority(self.authority,self.candidate,mirror_voltages_v=target)
        second = resolve_voltage_authority(first,dict(self.candidate,p1=192),mirror_voltages_v=target)
        self.assertEqual(first["analyzer_electrode_voltages_v"][:10],target*2)
        self.assertEqual(second["analyzer_electrode_voltages_v"][:10],target*2)
        self.assertEqual(second["component_voltages_v"],self.authority["component_voltages_v"])
        for bad in ([0,1], [0,1,2,3,float("nan")]):
            with self.assertRaisesRegex(ValueError,"five finite"):
                resolve_voltage_authority(self.authority,self.candidate,mirror_voltages_v=bad)

    def test_incomplete_authority_rejected(self) -> None:
        bad = copy.deepcopy(self.authority)
        bad["analyzer_electrode_voltages_v"].pop()
        with self.assertRaisesRegex(ValueError,"twenty"):
            resolve_voltage_authority(bad,self.candidate)

    def test_authority_derivation_does_not_read_field_solve_metadata(self) -> None:
        request = dict(schema_version=1, role="mrtof_same_mesh_field_provider_request",
                       candidate_voltages_v=self.candidate)
        module = "msplatform.applications.mr_field_authority"
        with patch(module+".read_json_object", side_effect=AssertionError("No unconsumed model metadata")):
            actual, references = derive_reference_field_authority(request, self.authority)
        self.assertEqual(actual, resolve_voltage_authority(self.authority, self.candidate))
        self.assertEqual(references, {})

    def test_admitted_mirror_authority_is_pure_and_scales_absolute_values_once(self) -> None:
        from msplatform.components.multi_reflection_tof.voltage_authority import candidate_from_mirror_reference
        state = "msplatform.components.multi_reflection_tof.operating_authority"
        source = copy.deepcopy(self.authority)
        source['analyzer_electrode_voltages_v'][:10] = [0, 2, 4, 6, 8] * 2
        documents = dict(trajectory={'simion': {'nonaccelerator_scale': 2}},
                         contract={'simion': {'nonaccelerator_scale': 2}},
                         reference_authority={}, mirror_summary={}, dual_summary={},
                         reference_trial={'selected_axial_energy_per_charge_v': 100,
                                          'analyzer_electrode_voltages_v': [0, 2, 4, 6, 8] * 2},
                         variation={})
        before = copy.deepcopy((source, documents))
        with patch(state+'.fixed_mirror_stripe_source_state', return_value=(None, None, 100, [0, 1, 2, 3, 4], None)), \
             patch(state+'.apply_terminal_mirror_variation', return_value=([0, 2, 3, 4, 5], {})) as variation, \
             patch.object(Path, 'read_text', side_effect=AssertionError('pure authority read evidence')), \
             patch('subprocess.Popen', side_effect=AssertionError('pure authority launched process')):
            first = candidate_from_mirror_reference(source, self.candidate, **documents)
            repeated = candidate_from_mirror_reference(source, dict(self.candidate, p1=192), **documents)
            self.assertEqual(first['analyzer_electrode_voltages_v'][:10], [0, 4, 6, 8, 10] * 2)
            self.assertEqual(repeated['analyzer_electrode_voltages_v'][:10], first['analyzer_electrode_voltages_v'][:10])
            self.assertEqual(first['analyzer_electrode_voltages_v'][15:17], [191.2, -190.6])
            variation.assert_called_with(variation={}, base_voltages=[0, 1, 2, 3, 4],
                                         contract=documents['contract'], axial_energy_v=100)
            for change in ('scale', 'source', 'energy'):
                invalid = copy.deepcopy(documents)
                invalid_source = copy.deepcopy(source)
                if change == 'scale': invalid['trajectory']['simion']['nonaccelerator_scale'] = 1
                elif change == 'source': invalid_source['analyzer_electrode_voltages_v'][0] = 1
                else: invalid['reference_trial']['selected_axial_energy_per_charge_v'] = 101
                with self.subTest(change=change), self.assertRaises(ValueError):
                    candidate_from_mirror_reference(invalid_source, self.candidate, **invalid)
        self.assertEqual((source, documents), before)

    def test_authority_derivation_rejects_missing_mirror_reference(self) -> None:
        request = dict(schema_version=1, role="mrtof_same_mesh_field_provider_request",
                       candidate_voltages_v=self.candidate, mirror_voltage_variation_path="variation.json")
        with self.assertRaises((KeyError, ValueError)):
            derive_reference_field_authority(request, self.authority)

    def test_saved_solver_and_selected_mesh_are_consumed(self) -> None:
        self.assertIn("stats.selection().geom('geom1',3).set",TASK_SOURCE)
        self.assertIn("model.sol(char(p.export_grid.solution_tag)).runAll",TASK_SOURCE)
        self.assertNotIn("createAutoSequence",TASK_SOURCE)
        self.assertNotIn("mesh.run",TASK_SOURCE)
        self.assertNotIn("geom.run",TASK_SOURCE)
        self.assertIn("getenv('MRTOF_COMSOL_RESOURCE_DIRECTORY')", TASK_SOURCE)
        self.assertIn("addpath(task)", TASK_SOURCE)

    def test_only_reviewed_cg_and_manual_fgmres_paths_are_generated(self) -> None:
        # Source contract only; this does not execute or qualify a COMSOL field.
        readback = TASK_SOURCE.split("function out = solverReadback(model)", 1)[1]
        self.assertIn('if method=="cg"\n    mg = i.feature(\'mg1\');', readback)
        self.assertIn('elseif method=="fgmres"\n    mg = i.feature(\'gmg1\');', readback)
        self.assertIn("error('MRTOF:SolverPath'", readback)
        self.assertIn('out.mg_prefun=="amg"', readback)
        self.assertIn('out.mg_prefun=="gmg" && out.mg_casegen=="manual"', readback)
        self.assertIn("isequal(out.iterative_active_children,{'gmg1'})", readback)
        for forbidden in (".set(", ".create(", ".active("):
            self.assertNotIn(forbidden, readback)

    def test_updated_voltage_clears_only_selected_solution_data_before_run(self) -> None:
        # COMSOL 6.4 clearSolutionData preserves solver and result features.
        clear = "model.sol(char(p.export_grid.solution_tag)).clearSolutionData;"
        run = "model.sol(char(p.export_grid.solution_tag)).runAll;"
        self.assertEqual(TASK_SOURCE.count(clear), 1)
        self.assertLess(TASK_SOURCE.index("update_corridor_workpoint_voltages(model,source,target)"),
                        TASK_SOURCE.index(clear))
        self.assertLess(TASK_SOURCE.index("saveJson(fullfile(task,'voltage_readback.json')"),
                        TASK_SOURCE.index(clear))
        self.assertLess(TASK_SOURCE.index(clear), TASK_SOURCE.index(run))
        self.assertNotIn(".clearSolution;", TASK_SOURCE)
        self.assertNotIn("model.sol().clear", TASK_SOURCE)

    def test_manual_hierarchy_and_smoothers_are_read_back_before_and_after(self) -> None:
        # Match actual stored fine/coarse bindings, not the mere existence of a node.
        for guard in (
            'out.fine_order=="2" && out.fine_discretization=="physics"',
            "isequal(out.manual_levels,{'mgl1'})",
            'out.coarse_mesh=="mesh1"',
            'out.coarse_discretization=="disc1" && out.coarse_order=="1"',
            "isequal(out.mg_caseuse,{'mgl1'}) && isequal(out.mg_caseassem,{'mgl1'})",
            'out.mg_levels==1 && out.mg_prefermatfree && out.mg_assemble=="on"',
            'out.mg_keep=="on" && out.matrix_format=="matrixfree"',
            "isequal(record.active_children,{'kr1'})",
            'record.solver=="gmres"',
            'record.termination=="iter" && record.iterations==2 && isempty(record.preconditioners)',
            "isequal(out.coarse_active_children,{'amg1'})",
            'out.coarse_solver=="amg"',
        ):
            with self.subTest(guard=guard):
                self.assertIn(guard, TASK_SOURCE)
        self.assertIn("cell(step.mglevel().tags())", TASK_SOURCE)
        self.assertIn("level.mesh('geom1')", TASK_SOURCE)
        self.assertIn("level.discretization('es')", TASK_SOURCE)
        self.assertEqual(TASK_SOURCE.count("solverReadback(model);"), 2)
        self.assertIn("assert(isequaln(before,after)", TASK_SOURCE)
        self.assertLess(TASK_SOURCE.index("before = solverReadback"),
                        TASK_SOURCE.index("update_corridor_workpoint_voltages"))
        self.assertLess(TASK_SOURCE.index("model.sol(char(p.export_grid.solution_tag)).runAll"),
                        TASK_SOURCE.index("after = solverReadback"))
        self.assertLess(TASK_SOURCE.index("assert(isequaln(before,after)"),
                        TASK_SOURCE.index("export_corridor_scalar_field"))


class SourceMeshAndExportPlanTest(unittest.TestCase):
    """Small sealed-receipt fixtures; never load COMSOL or read large assets."""

    def compile_fixture(self, *, mesh="mesh2", plan_name="diagnostic_plan.json",
                        legacy=False, mismatch=None, pitch=(.25,.25,.25), launcher_options=None):
        module = "msplatform.applications.mr_corridor_field"
        root = Path("/provider-fixture")
        field, export = root / "field", root / "export"
        model = field / "source.mph"
        authority = dict(analyzer_electrode_voltages_v=list(range(20)),
                         component_voltages_v=[], assembly={})
        geometry = {"frozen_geometry": True}
        dimensions = [21, int(610 / pitch[1]) + 1, 2321]
        grid = dict(origin_mm=[-2.5,-147,-290], maximum_mm=[2.5,463,290],
                    pitch_mm=list(pitch), dimensions=dimensions,
                    point_count=21 * dimensions[1] * 2321, block_points=65536)
        dataset = dict(dataset_tag="dset1", solution_tag="sol1", dataset_type="Solution")
        export_plan = dict(grid, source_mph=str(model), dataset_tag="dset1", solution_tag="sol1")
        result = dict(field_solved=True, tetrahedra=20840828 if mesh=="mesh2" else 15903593,
                      vacuum_domain_count=31)
        if not legacy:
            result["active_mesh_tag"] = mesh
            export_plan["active_mesh_tag"] = mesh
        if mismatch == "mesh":
            export_plan["active_mesh_tag"] = "mesh1"
        elif mismatch == "model":
            export_plan["source_mph"] = str(field / "other.mph")
        elif mismatch == "grid":
            export_plan["pitch_mm"] = [.25,.125,.25]
        elif mismatch == "dataset":
            export_plan["dataset_tag"] = "dset2"
        plan_path = export / "inputs" / plan_name
        solver_path = field / "results/solver_configured.json"
        source_manifest = dict(outputs=[dict(path=str(solver_path))])
        if mismatch == "duplicate_solver":
            source_manifest["outputs"].append(dict(path=str(field / "alternate/solver_configured.json")))
        export_manifest = dict(inputs={plan_name: dict(path=str(plan_path))})
        if mismatch == "ambiguous":
            export_manifest["inputs"]["other"] = dict(path=str(export / "inputs/plan.json"))
        properties = [] if mismatch == "missing_study" else [
            dict(name="mesh", value=["geom1",mesh], read_error="")]
        documents = {
            field / "summary.json": dict(status="success", result=result, model_path=str(model)),
            field / "run_manifest.json": source_manifest,
            field / "results/dataset_readback.json": dataset,
            field / "inputs/frozen_input.json": authority,
            field / "inputs/resolved_geometry.json": geometry,
            solver_path: dict(study_step=dict(properties=properties)),
            export / "run_manifest.json": export_manifest,
            plan_path: export_plan,
        }
        binding = dict(export_manifest=str(export / "run_manifest.json"), authority=authority,
                       geometry=geometry, grid=grid, assembly_manifest="assembly", collision_manifest="collision")
        request = dict(schema_version=1, role="mrtof_same_mesh_field_provider_request",
                       source_binding_path=str(root / "binding.json"),
                       source_field_manifest=str(field / "run_manifest.json"),
                       candidate_voltages_v=dict(s1=-27,s2=54,p1=191,p2=-190),
                       resource_threshold_action="warn", solve_memory_bytes=1,
                       solve_seconds=1, artifact_budget_bytes=1,
                       artifact_retention=dict(policy_version=1, **{"class":"solver_review"},
                                               reason="Pure mesh binding fixture"))
        request.update(launcher_options or {})
        with patch(module+".load_json_object", side_effect=lambda path: copy.deepcopy(documents[path])), \
             patch(module+".load_binding", return_value=binding), \
             patch(module+"._record", return_value={"bytes":1,"sha256":"fixture"}):
            return compile_request(request)

    def test_old_mesh1_uses_sealed_study_readback_and_named_plan(self):
        plan = self.compile_fixture(mesh="mesh1", plan_name="plan.json", legacy=True)
        self.assertEqual(plan["active_mesh_tag"], "mesh1")
        self.assertEqual(plan["expected_tetrahedra"],15903593)
        self.assertTrue(plan["source_study_mesh_readback"].endswith("solver_configured.json"))
        self.assertEqual(Path(plan["source_export_plan"]).name,"plan.json")

    def test_allocator_override_is_frozen_without_changing_common_default(self):
        self.assertNotIn("comsol_allocator", self.compile_fixture())
        for allocator in ("auto", "scalable", "native"):
            self.assertEqual(self.compile_fixture(launcher_options={"comsol_allocator": allocator})[
                "comsol_allocator"], allocator)
        with self.assertRaisesRegex(ValueError, "comsol_allocator"):
            self.compile_fixture(launcher_options={"comsol_allocator": "unknown"})
        repo = Path(__file__).resolve().parents[4]
        runner = (repo / "src/msplatform/applications/resources/run_corridor_field_provider.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("$launcherOptions.Allocator=[string]$plan.comsol_allocator", runner)
        self.assertIn("@launcherOptions", runner)

    def test_two_mesh_source_uses_mesh2_and_diagnostic_plan(self):
        plan = self.compile_fixture()
        self.assertEqual(plan["active_mesh_tag"], "mesh2")
        self.assertEqual(plan["expected_tetrahedra"],20840828)
        self.assertIsNone(plan["source_study_mesh_readback"])
        self.assertEqual(Path(plan["source_export_plan"]).name,"diagnostic_plan.json")
        self.assertEqual(plan["export_grid"]["dimensions"],[21,2441,2321])

    def test_mismatched_export_or_missing_study_is_rejected(self):
        for mismatch in ("mesh","model","grid","dataset","ambiguous","missing_study"):
            with self.subTest(mismatch=mismatch), self.assertRaises(ValueError):
                self.compile_fixture(legacy=mismatch=="missing_study", mismatch=mismatch)

    def test_legacy_mesh_rejects_an_ambiguous_named_solver_record(self):
        with self.assertRaisesRegex(ValueError, "exactly one source Study mesh readback record"):
            self.compile_fixture(legacy=True, mismatch="duplicate_solver")

    def test_prepare_rejects_duplicate_author_keys_before_compiling(self):
        from msplatform.applications import mr_corridor_field
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request = root / "request.json"
            original = b'{"schema_version":1,"role":"first","role":"second"}'
            request.write_bytes(original)
            with patch.object(mr_corridor_field, "compile_request") as compile_plan:
                with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
                    mr_corridor_field.prepare(request, root / "run", repository_root=root, runner_path=root / "runner.ps1")
            compile_plan.assert_not_called()
            self.assertEqual(request.read_bytes(), original)
            self.assertFalse((root / "run").exists())

    def test_per_axis_spacing_and_dimensions_are_preserved(self):
        plan = self.compile_fixture(pitch=(.25,.125,.25))
        self.assertEqual(plan["export_grid"]["pitch_mm"], [.25,.125,.25])
        self.assertEqual(plan["export_grid"]["dimensions"], [21,4881,2321])
        self.assertEqual(plan["export_grid"]["point_count"], 237904821)

    def test_task_reads_actual_study_mesh_without_switch_or_rebuild(self):
        self.assertIn("'active_mesh_tag',string(step.mesh('geom1'))",TASK_SOURCE)
        self.assertIn("mesh(char(before.active_mesh_tag))",TASK_SOURCE)
        self.assertIn("before.active_mesh_tag==string(p.active_mesh_tag)",TASK_SOURCE)
        self.assertIn("assert(mesh.isLocked() && stats.isComplete()",TASK_SOURCE)
        self.assertIn("result.active_mesh_tag = char(after.active_mesh_tag)",TASK_SOURCE)
        self.assertIn("assert(isequaln(before,after)",TASK_SOURCE)
        self.assertNotIn("mesh('mesh1').stat()",TASK_SOURCE)
        self.assertNotIn("step.mesh('geom1',",TASK_SOURCE)
        self.assertNotIn("mesh.run",TASK_SOURCE)
        self.assertNotIn("geom.run",TASK_SOURCE)
        self.assertLess(TASK_SOURCE.index("before.active_mesh_tag=="),
                        TASK_SOURCE.index("update_corridor_workpoint_voltages"))

    def test_warning_memory_is_not_solver_admission_override(self):
        repo = Path(__file__).resolve().parents[4]
        runner = (repo / "src/msplatform/applications/resources/run_corridor_field_provider.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("Get-HostResourceBudget -Role COMSOL -Stage solver",runner)
        self.assertNotIn("$budget.memory_bytes=",runner)
        self.assertIn("$peak -gt $plan.solve_memory_bytes",runner)


class SealedSourceCompileTest(unittest.TestCase):
    def setUp(self) -> None:
        # Reuse the public tiny-asset fixture; historical mirror metadata does
        # not make retired PA payloads a static test dependency.
        root = Path(__file__).resolve().parents[5] / "artifacts/projects/parallel_mirror_dual_stripe_mr_tof/runs"
        self.reference = root / "20261006_014633__sim__simion__mrtof-comsol-static-center-entry__r02"
        source = root / "20261005_212938__analysis__comsol__mrtof-c0-p1-intermediate-field"
        self.external_authority_path = source / "inputs/frozen_input.json"
        self.fixture = RefinementWindowProviderTest()
        if self.external_authority_path.is_file():
            self.fixture.initial_voltages = json.loads(self.external_authority_path.read_text(encoding="utf-8"))["analyzer_electrode_voltages_v"]
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def mirror_request(self) -> dict:
        from msplatform.io.manifest_records import named_manifest_record
        manifest = self.reference / "run_manifest.json"
        variation = self.reference / "src/msplatform/adapters/simion/resources/terminal_time_mirror_voltage_variation.json"
        contract = self.reference / "src/msplatform/adapters/simion/resources/trajectory_contract.json"
        required = [manifest, variation, contract, self.external_authority_path]
        if any(not path.is_file() for path in required):
            self.skipTest("External sealed mirror metadata is not installed; tiny source compile/publication tests remain active")
        reference = json.loads(manifest.read_text(encoding="utf-8"))
        for name in ("fixed_mirror_stripe_downstream_authority.json", "mirror_exact_k_summary.json",
                     "dual_stripe_exact_k_summary.json", "trajectory_contract.json",
                     "two_prism_trial_materialization.json"):
            # Present-but-invalid manifests still fail; only missing payload
            # files are a clean-checkout skip, never retired PA assets.
            path = Path(named_manifest_record(reference["inputs"], name)["path"])
            if not path.is_file():
                self.skipTest("External sealed mirror metadata file is not installed: " + name)
        request = self.source_request()
        request.update(mirror_reference_trial_manifest=str(manifest),
                       mirror_voltage_variation_path=str(variation),
                       mirror_contract_path=str(contract))
        return request

    def test_frozen_original_mirror_reference_and_absolute_target(self) -> None:
        request = self.mirror_request()
        variation = json.loads(Path(request["mirror_voltage_variation_path"]).read_text(encoding="utf-8"))
        plan = compile_request(request)
        expected = variation["target_mirror_voltages_v"]*2
        self.assertEqual(plan["voltage_authority"]["analyzer_electrode_voltages_v"][:10],expected)
        self.assertEqual(len(plan["mirror_reference_paths"]),7)
        request["candidate_voltages_v"]["p1"] += 1
        repeated = compile_request(request)
        self.assertEqual(repeated["voltage_authority"]["analyzer_electrode_voltages_v"][:10],expected)
        scalar_source = load_binding(Path(request["source_binding_path"]))
        authority, paths = derive_reference_field_authority(request, scalar_source["authority"])
        self.assertEqual(authority, repeated["voltage_authority"])
        self.assertEqual(paths, repeated["mirror_reference_paths"])

    def test_existing_variation_validator_rejects_wrong_base_delta_and_range(self) -> None:
        request = self.mirror_request()
        original = json.loads(Path(request["mirror_voltage_variation_path"]).read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="mrtof-mirror-variation-") as directory:
            path = Path(directory) / "variation.json"
            request["mirror_voltage_variation_path"] = str(path)
            cases = []
            bad = copy.deepcopy(original);bad["base_mirror_voltages_v"][1] += 1;cases.append(bad)
            bad = copy.deepcopy(original);bad["voltage_delta_v"][0] += 1;cases.append(bad)
            bad = copy.deepcopy(original);bad["target_mirror_voltages_v"][1] = 1e9
            bad["voltage_delta_v"][0] = bad["target_mirror_voltages_v"][1]-bad["base_mirror_voltages_v"][1];cases.append(bad)
            for variation in cases:
                path.write_text(json.dumps(variation),encoding="utf-8")
                with self.assertRaises(ValueError):
                    compile_request(request)

    def test_nonunit_scale_applies_once_only_to_absolute_mirror_target(self) -> None:
        # Existing P/S request values are physical V0; source MPH values are already scaled.
        import msplatform.applications.mr_field_authority as provider
        request = self.mirror_request()
        real_read, real_load = provider.read_json_object, provider.admit_recorded_mr_model
        binding = load_binding(Path(request["source_binding_path"]))
        binding["authority"]["analyzer_electrode_voltages_v"][:10] = [v*2 for v in binding["authority"]["analyzer_electrode_voltages_v"][:10]]
        def read_scaled(path):
            value = real_read(path)
            if path.name in ("frozen_input.json","two_prism_trial_materialization.json"):
                value["analyzer_electrode_voltages_v"][:10] = [v*2 for v in value["analyzer_electrode_voltages_v"][:10]]
            return value
        def contract_scaled(path,**kwargs):
            value = real_load(path,**kwargs)
            value["simion"]["nonaccelerator_scale"] = 2
            return value
        with patch.object(provider,"read_json_object",side_effect=read_scaled), \
             patch("msplatform.applications.mr_corridor_field.read",side_effect=read_scaled), \
             patch("msplatform.applications.mr_corridor_field.load_binding",return_value=binding), \
             patch.object(provider,"admit_recorded_mr_model",side_effect=contract_scaled):
            plan = compile_request(request)
        variation = real_read(Path(request["mirror_voltage_variation_path"]))
        self.assertEqual(plan["voltage_authority"]["analyzer_electrode_voltages_v"][:10],
                         [v*2 for v in variation["target_mirror_voltages_v"]]*2)
        self.assertEqual(plan["voltage_authority"]["analyzer_electrode_voltages_v"][15],request["candidate_voltages_v"]["p1"])

    def test_source_mirror_mismatch_rejected_before_field_solve(self) -> None:
        import msplatform.applications.mr_field_authority as provider
        request = self.mirror_request()
        real_read = provider.read_json_object
        binding = load_binding(Path(request["source_binding_path"]))
        binding["authority"]["analyzer_electrode_voltages_v"][1] += 1
        def mismatch(path):
            value = real_read(path)
            if path.name == "frozen_input.json":
                value["analyzer_electrode_voltages_v"][1] += 1
            return value
        with patch.object(provider,"read_json_object",side_effect=mismatch), \
             patch("msplatform.applications.mr_corridor_field.read",side_effect=mismatch), \
             patch("msplatform.applications.mr_corridor_field.load_binding",return_value=binding):
            with self.assertRaisesRegex(ValueError,"source MPH mirror voltages"):
                compile_request(request)

    def source_request(self) -> dict:
        request = copy.deepcopy(self.fixture.request)
        request["candidate_voltages_v"] = dict(s1=-27.07,s2=54.62,p1=191.12,p2=-190.52)
        return request
    def test_real_manifest_compile_without_model_load_or_hash(self) -> None:
        plan = compile_request(self.source_request())
        self.assertEqual(plan["expected_tetrahedra"],123)
        self.assertEqual(plan["expected_vacuum_domain_count"],1)
        self.assertEqual(plan["source_dataset"]["dataset_tag"],"dset1")
        self.assertTrue(plan["source_model_not_copied_or_rehashed"])
        self.assertEqual(plan["voltage_authority"]["assembly"],plan["source_authority"]["assembly"])

    def test_public_manifest_finalize_to_consumer_binding(self) -> None:
        # Lifecycle/consumer integration only: tiny byte fixtures, never a claimed solved field.
        with tempfile.TemporaryDirectory(prefix="mrtof-provider-test-") as temporary:
            base = Path(temporary)
            run = base / "artifacts/components/multi_reflection_tof/runs/20261006_000000__test__python__provider-binding-fixture"
            run.parent.mkdir(parents=True)
            request = base / "request.json"
            request.write_text(json.dumps(self.source_request()),encoding="utf-8")
            repo = Path(__file__).resolve().parents[4]
            prepared = prepare(
                request,
                run,
                repository_root=repo,
                runner_path=repo / "src/msplatform/applications/resources/run_corridor_field_provider.ps1",
            )
            self.assertEqual(prepared["status"],"prepared_not_executed")
            inputs = run / "inputs"
            plan = json.loads((inputs / "plan.json").read_text(encoding="utf-8"))
            private = base / "private"
            _simulate_stopped_wire(run, plan, private)
            summary = finalize(run, private_work=private)
            self.assertEqual(summary["status"], "success", summary.get("publication_failure"))
            manifest = build_run_manifest(run / "run_config.json", "success",
                software=["COMSOL=6.4", "MATLAB=R2025b"],
                output_paths=[p for p in run.rglob("*") if p.is_file() and p != run / "run_manifest.json"],
                virtual_documents={run / "summary.json": summary}, extra_fields=_typed_product(run, summary))
            publish_terminal_state(run, summary, manifest)
            binding = load_binding(inputs / "field_binding.json")
            self.assertEqual(summary["status"],"success")
            self.assertEqual(binding["authority"]["analyzer_electrode_voltages_v"][10],-27.07)
            self.assertEqual(binding["instances"][1]["origin_mm"],[0,0,0])
            self.assertTrue((inputs / "field_samples.h5").is_file())
            self.assertEqual(manifest["products"]["samples"]["metadata"]["scalar_grid_role"], "filled")



class RefinementWindowProviderTest(unittest.TestCase):
    """Real public manifest/consumer integration with tiny, explicitly fake PA/MPH bytes."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="mrtof-window-provider-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.runs = self.root / "artifacts/components/multi_reflection_tof/runs"
        self.runs.mkdir(parents=True)
        self.retention = dict(policy_version=1, **{"class":"solver_review"}, reason="Tiny contract fixture")
        self.authority = dict(analyzer_electrode_voltages_v=getattr(self, "initial_voltages", list(range(20))), component_voltages_v=[],
            assembly=dict(accelerator_iob_origin_mm=[0,0,0], detector=dict(box={}),
                accelerator_resolved_electrodes=dict(local_to_pa_translation_mm=[0,0,0],
                    grounded_enclosure=dict(outer_box_mm=dict(z_min_mm=-1)),
                    repeller=dict(solid_box_mm=dict(z_min_mm=0)), grid_supports=[], rings=[])))
        self.geometry = dict(detector=dict(box={}), frame_id="astral.xyz.reflection_z.drift_y.transverse_x.v2")
        assembly = self.runs / "20261007_000001__test__python__assembly-fixture"
        pa = assembly / "inputs/collision.pa0"
        gui = dict(pa_dependencies=[dict(role=role, path=str(pa), bytes=4,
                    source=dict(sha256="fixture")) for role in ("global_fallback","accelerator","detector")])
        self.seal(assembly, {"results/resolved_iob_pose.json":dict(origins_mm={
            role:[0,0,0] for role in ("analyzer","accelerator","detector")}),
            "results/gui_workbench_receipt.json":gui}, {"inputs/collision.pa0":b"fake"})
        collision = self.runs / "20261007_000002__test__python__collision-fixture"
        self.seal(collision, {"inputs/plan.json":dict(collision_mask=dict(origin_mm=[0,0,0])),
            "inputs/candidate_resolved_geometry.json":self.geometry}, {"inputs/new_p1_collision.pa0":b"fake"})
        field = self.runs / "20261007_000003__test__python__field-fixture"
        self.model = field / "comsol/source.mph"
        self.dataset = dict(dataset_tag="dset1", solution_tag="sol1", dataset_type="Solution")
        self.seal(field, {"inputs/frozen_input.json":self.authority,
            "inputs/resolved_geometry.json":self.geometry, "results/dataset_readback.json":self.dataset},
            {"comsol/source.mph":b"fake"}, summary=dict(status="success", model_path=str(self.model),
                result=dict(field_solved=True, active_mesh_tag="mesh3", tetrahedra=123, vacuum_domain_count=1)))
        base = self.runs / "20261007_000004__test__python__base-fixture"
        self.export(base, self.grid(5,.5), self.authority)
        self.windows = []
        for number, (name, count, pitch, box) in enumerate((
                ("second-name-first",7,.25,.25), ("first-name-second",9,.125,.125)), start=5):
            local = self.runs / f"20261007_00000{number}__test__python__local-fixture"
            self.export(local, self.grid(count,pitch), self.authority)
            self.windows.append(dict(name=name, export_manifest=str(local / "run_manifest.json"),
                                     active_box_mm=[[-box,box]]*3))
        self.binding = self.root / "binding.json"
        self.write(self.binding, dict(schema_version=1, role="mrtof_static_comsol_field_binding",
            export_manifest=str(base / "run_manifest.json"), assembly_manifest=str(assembly / "run_manifest.json"),
            collision_manifest=str(collision / "run_manifest.json"), refinement_windows=self.windows))
        self.request = dict(schema_version=1, role="mrtof_same_mesh_field_provider_request",
            source_binding_path=str(self.binding), source_field_manifest=str(field / "run_manifest.json"),
            candidate_voltages_v=dict(s1=-27,s2=54,p1=191,p2=-190), resource_threshold_action="warn",
            solve_memory_bytes=1, solve_seconds=1, artifact_budget_bytes=1000000,
            artifact_retention=self.retention)
        self.addCleanup(self.unlock)

    def unlock(self):
        for path in self.root.rglob("*.pa"):
            path.chmod(0o666)

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def grid(self, count, pitch):
        edge = (count-1)*pitch/2
        return dict(origin_mm=[-edge]*3, maximum_mm=[edge]*3, pitch_mm=[pitch]*3,
                    dimensions=[count]*3, point_count=count**3, block_points=8,
                    dataset_tag="dset1", solution_tag="sol1")

    def seal(self, run, documents, binaries=None, summary=None):
        for name, value in documents.items():
            self.write(run / name, value)
        for name, value in (binaries or {}).items():
            path = run / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value)
        inputs = {p.name:str(p) for p in (run / "inputs").iterdir() if p.is_file()} if (run / "inputs").exists() else {}
        self.write(run / "run_config.json", dict(schema_version=2, run_id=run.name,
            project="multi_reflection_tof", mode="tiny_contract_fixture",
            artifact_retention=self.retention, inputs=inputs))
        summary = summary or dict(status="success", test_fixture=True)
        manifest = build_run_manifest(run / "run_config.json", "success",
            output_paths=[run / "summary.json", *[p for p in run.rglob("*") if p.is_file()]],
            virtual_documents={run / "summary.json":summary})
        publish_terminal_state(run, summary, manifest)

    def export(self, run, grid, authority):
        self.seal(run, {"inputs/plan.json":dict(grid, source_mph=str(self.model), active_mesh_tag="mesh3"),
            "inputs/frozen_input.json":authority, "inputs/resolved_geometry.json":self.geometry,
            "inputs/result.json":dict(grid, status="success", field_units="V", active_mesh_tag="mesh3")},
            {"inputs/field_v.pa":b"fake", "inputs/field_valid.pa":b"fake", "inputs/simion_pa_save.m":b"% fixture"})

    def candidate(self, number=10):
        request_path = self.root / f"request{number}.json"
        self.write(request_path, self.request)
        run = self.runs / f"20261007_0000{number}__test__python__provider-fixture"
        repo = Path(__file__).resolve().parents[4]
        prepare(
            request_path,
            run,
            repository_root=repo,
            runner_path=repo / "src/msplatform/applications/resources/run_corridor_field_provider.ps1",
        )
        plan = json.loads((run / "inputs/plan.json").read_text())
        _simulate_stopped_wire(run, plan, self.private_for(run))
        return run, plan

    def test_prepare_rejects_injected_derived_voltage_authority(self):
        repo = Path(__file__).resolve().parents[4]
        runner = repo / "src/msplatform/applications/resources/run_corridor_field_provider.ps1"
        request_path = self.root / "provider-request.json"
        run = self.runs / "20261007_001121__test__python__inadmissible-provider"
        for key in ("candidate_authority", "voltage_authority"):
            request = dict(self.request, **{key: self.authority})
            self.write(request_path, request)
            original = request_path.read_bytes()
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "cannot supply a derived voltage authority"):
                prepare(request_path, run, repository_root=repo, runner_path=runner)
            self.assertFalse(run.exists())
            self.assertEqual(request_path.read_bytes(), original)

    def test_managed_store_prepare_preserves_owner_metadata_without_legacy_capacity(self):
        from contextlib import contextmanager
        from msplatform.applications import mr_field_execution as execution
        from msplatform.execution import owner
        from msplatform.execution.capacity_policy import load_capacity_policy
        from msplatform.execution.context import ExecutionContext
        from msplatform.io.manifest_records import file_record, verify_record
        from msplatform.io.strict_json import load_json_object
        from msplatform.storage import ArtifactStore

        request_path = self.root / "managed-request.json"
        self.request["artifact_budget_bytes"] = 64 * 1024 * 1024
        self.write(request_path, self.request)
        policy = self.root / "capacity.json"
        self.write(policy, dict(load_capacity_policy(), minimum_free_gib=0))
        workspace = Path(__file__).resolve().parents[4]
        context = ExecutionContext(workspace=workspace, python_executable=Path(sys.executable),
            powershell_executable=Path(sys.executable), tools={}, host_state_path=self.root / "host.sqlite3",
            policy_path=self.root / "not_used_host_policy.json", capacity_policy_path=policy)
        store = ArtifactStore(self.root / "store")
        run_id = "20261007_000020__test__python__managed-provider"
        projected = compile_request(self.request)
        authority = projected["voltage_authority"]
        launched = []

        @contextmanager
        def verify_bytes(path, *, expected_bytes, expected_sha256):
            record = dict(path=str(path), bytes=expected_bytes, sha256=expected_sha256)
            verify_record("inert corridor request", record)
            yield
            verify_record("inert corridor request", record)

        def inert_invoke(session, *, operation_id, script, arguments, after_process, source_records, **_):
            run = session.artifact_run_dir
            route = load_json_object(session.execution_request)
            checkpoint = (run / "run_manifest.json").read_bytes()
            config = load_json_object(session.run_config)
            persisted = load_json_object(run / "inputs/plan.json")
            for name in ("request.json", "plan.json", "run_corridor_field_provider.ps1"):
                record, = [record for record in source_records if Path(record["path"]) == run / "inputs" / name]
                verify_record("prepared corridor authority", record)
            self.assertEqual(json.loads(checkpoint)["status"], "checkpoint")
            self.assertNotIn("RequestPath", arguments)
            self.assertIs(arguments["ManagedPrepared"], True)
            self.assertTrue(config["parameters"]["store_managed"])
            self.assertEqual(config["inputs"]["execution_request"], str(session.execution_request))
            self.assertIn("owner_authority_0", config["inputs"])
            self.assertEqual(config["paths"]["artifact_root"], str(store.root))
            self.assertNotIn("capacity_ledger_lifecycle", config)
            self.assertEqual(route["payload"]["scientific_child"], "same_mesh_ps_field_provider")
            self.assertEqual(config["artifact_retention"], self.retention)
            self.assertNotIn("candidate_authority", persisted)
            self.assertNotIn("voltage_authority", persisted)
            self.assertEqual(load_json_object(run / "inputs/frozen_input.json"), authority)
            self.assertEqual(load_json_object(run / "inputs/request.json"), self.request)
            self.assertEqual(load_json_object(run / "windows/window-001/run_config.json")["project"],
                             "multi_reflection_tof")
            with self.assertRaisesRegex(ValueError, "already has prepared inputs"):
                prepare(request_path, run, repository_root=workspace, runner_path=script,
                        managed_session=session, compiled_plan=projected)
            # A foreign or terminal receipt is not a Store checkpoint, even in this real session.
            for mutation in ({"project": "another"}, {"status": "success"}):
                self.write(run / "run_manifest.json", {**json.loads(checkpoint), **mutation})
                try:
                    with self.assertRaisesRegex(ValueError, "checkpoint identity differs"):
                        finalize(run, private_work=Path(arguments["PrivateScalarWork"]), managed_session=session)
                finally:
                    (run / "run_manifest.json").write_bytes(checkpoint)
            # A deterministic Python decoy reports its own PID, then is waited.
            child = subprocess.run([sys.executable, "-c", "import os,time;print(os.getpid(),time.time_ns())"],
                                   cwd=run, check=True, capture_output=True, text=True, timeout=15)
            pid, ns = map(int, child.stdout.split())
            ticks = ns // 100 + 621355968000000000
            private = Path(arguments["PrivateScalarWork"])
            _simulate_stopped_wire(run, persisted, private)
            receipt = run / "inputs/corridor.launcher.json"
            observed = load_json_object(receipt)
            observed["operations"][0]["observation"].update(process_id=pid, process_started_at_utc_ticks=ticks)
            self.write(receipt, observed)
            session._active.add(operation_id)
            session._record_process(operation_id, dict(observation=dict(exit_code=0, root_process_id=pid,
                root_process_started_at_utc_ticks=ticks), host_release=observed["host_release"]))
            after_process()
            self.assertEqual((run / "run_manifest.json").read_bytes(), checkpoint)
            launched.append((run, private))
            return load_json_object(run / "summary.json")

        with (patch.object(execution, "guarded_file_identity", side_effect=verify_bytes),
              patch.object(owner, "path_capacity", return_value={"legacy_windows_compatible": True}),
              patch.object(owner, "create_execution_alias",
                           side_effect=lambda _context, path, **_: {"execution_alias": str(path)}),
              patch.object(owner, "remove_execution_alias"),
              patch.object(execution._powershell, "invoke", side_effect=inert_invoke),
              owner.standalone_native_store(store, task_key="inert-corridor", budget=96 * 1024 * 1024)):
            result = execution.run_provider(context, artifact_store=store, kind="field_comsol",
                arguments=dict(RequestPath=str(request_path), RunId=run_id, Approved=True, PythonExe=sys.executable,
                               WorkspaceRoot=str(workspace), ArtifactRoot=str(store.root)),
                policy=file_record(policy, "required_evidence"), limits={})

        self.assertEqual(result["status"], "success")
        (run, private), = launched
        self.assertFalse(private.exists())
        parent = load_json_object(run / "run_manifest.json")
        self.assertEqual(parent["status"], "success")
        self.assertEqual(parent["products"]["samples"]["data"]["scalar_grid"]["path"],
                         str(run / "inputs/field_samples.h5"))
        self.assertEqual(len(list(run.rglob("*.h5"))), 3)

    def test_forged_managed_config_without_store_checkpoint_cannot_prepare(self):
        request_path = self.root / "managed-request.json"
        self.write(request_path, self.request)
        run = self.root / "store/native-stage/runs/20261007_000020__test__python__managed-provider"
        (run / "inputs").mkdir(parents=True)
        execution_request = run / "inputs/execution_request.json"
        self.write(execution_request, {"owner": "fixture"})
        self.write(run / "run_config.json", dict(schema_version=2, run_id=run.name,
            project="multi_reflection_tof", mode="same_mesh_ps_field_provider",
            inputs={"execution_request": str(execution_request)}, parameters={"store_managed": True}))
        workspace = Path(__file__).resolve().parents[4]
        with self.assertRaisesRegex(ValueError, "new manual run or its active managed Store package"):
            prepare(request_path, run, repository_root=workspace,
                    runner_path=workspace / "src/msplatform/applications/resources/run_corridor_field_provider.ps1")
        self.assertFalse((run / "inputs/plan.json").exists())

    def private_for(self, run):
        return self.root / ("private-" + run.name)

    def publish(self, run):
        summary = finalize(run, private_work=self.private_for(run))
        manifest = build_run_manifest(run / "run_config.json", summary["status"],
            software=["COMSOL=6.4", "MATLAB=R2025b"],
            output_paths=[p for p in run.rglob("*") if p.is_file() and p != run / "run_manifest.json"],
            virtual_documents={run / "summary.json": summary}, extra_fields=_typed_product(run, summary))
        publish_terminal_state(run, summary, manifest)
        return summary

    def verify(self, manifest, status="success"):
        repo = Path(__file__).resolve().parents[4]
        result = subprocess.run([sys.executable, str(repo / "src/msplatform/execution/manifest_verification.py"),
            str(manifest), "--require-status", status, "--require-local-run-config"],
            cwd=repo, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

    def test_ordered_grids_and_two_absolute_candidates_publish_consumable_windows(self):
        for number in (10,11):
            self.request["candidate_voltages_v"]["p1"] += 1
            compiled = compile_request(self.request)
            self.assertEqual([w["name"] for w in compiled["refinement_windows"]],
                             [w["name"] for w in self.windows])
            self.assertEqual([w["export_grid"]["pitch_mm"] for w in compiled["refinement_windows"]],
                             [[.25]*3,[.125]*3])
            run, plan = self.candidate(number)
            self.assertEqual(self.publish(run)["status"], "success")
            binding = load_binding(run / "inputs/field_binding.json")
            self.assertEqual([w["name"] for w in binding["refinement_windows"]],
                             [w["name"] for w in self.windows])
            self.verify(run / "run_manifest.json")
            for window in plan["refinement_windows"]:
                receipt = run / window["receipt_directory"]
                self.verify(receipt / "run_manifest.json")
                local_plan = json.loads((receipt / "inputs/plan.json").read_text())
                for key in ("source_mph","active_mesh_tag"):
                    self.assertEqual(local_plan[key], plan[key])
                for key, value in window["export_grid"].items():
                    self.assertEqual(local_plan[key], value)
                authority = json.loads((receipt / "inputs/frozen_input.json").read_text())
                self.assertEqual(authority, binding["authority"])
                self.assertEqual(authority["analyzer_electrode_voltages_v"][15],
                                 self.request["candidate_voltages_v"]["p1"])
            self.unlock()

    def test_local_failure_does_not_publish_binding(self):
        run, plan = self.candidate()
        local = Path(plan["refinement_windows"][1]["output_directory"])
        self.write(local / "result.json", dict(status="failed"))
        self.assertEqual(self.publish(run)["status"], "failed")
        self.assertFalse((run / "inputs/field_binding.json").exists())
        self.verify(run / "run_manifest.json", "failed")
        for window in plan["refinement_windows"]:
            self.verify(run / window["receipt_directory"] / "run_manifest.json", "failed")

    def test_old_voltage_local_is_rejected_before_success_binding(self):
        run, plan = self.candidate()
        self.write(Path(plan["refinement_windows"][0]["output_directory"]) / "frozen_input.json", self.authority)
        self.assertEqual(self.publish(run)["status"], "failed")
        self.assertFalse((run / "inputs/field_binding.json").exists())

    def test_old_voltage_sealed_source_window_and_wrong_mesh_are_rejected(self):
        local = Path(self.windows[0]["export_manifest"]).parent
        authority = copy.deepcopy(self.authority)
        authority["analyzer_electrode_voltages_v"][10] += 1
        self.write(local / "inputs/frozen_input.json", authority)
        with self.assertRaisesRegex(ValueError, "voltage authority or geometry differs"):
            compile_request(self.request)
        self.write(local / "inputs/frozen_input.json", self.authority)
        plan = json.loads((local / "inputs/plan.json").read_text())
        plan["active_mesh_tag"] = "mesh2"
        self.write(local / "inputs/plan.json", plan)
        with self.assertRaisesRegex(ValueError, "solved active mesh differ"):
            compile_request(self.request)

    def test_one_solve_exports_all_windows_without_pa_hash_in_compile(self):
        with patch("msplatform.io.file_identity.file_sha256", side_effect=AssertionError("No source hash")):
            self.assertEqual(len(compile_request(self.request)["refinement_windows"]), 2)
        self.assertEqual(TASK_SOURCE.count(".runAll;"), 1)
        self.assertIn("for k = 1:numel(p.refinement_windows)", TASK_SOURCE)
        self.assertIn("window.export_grid,string(fullfile(wireRoot,", TASK_SOURCE)

    def test_local_hdf5_is_hashed_for_window_receipt_and_parent_store_manifest(self):
        from msplatform.io.file_identity import file_sha256
        run, plan = self.candidate()
        with patch("msplatform.io.manifest_records.file_sha256", wraps=file_sha256) as hashing:
            self.assertEqual(self.publish(run)["status"], "success")
        paths = [Path(call.args[0]) for call in hashing.call_args_list]
        outer = json.loads((run / "run_manifest.json").read_text())
        for window in plan["refinement_windows"]:
            local = run / window["receipt_directory"]
            target = local / "inputs/field_samples.h5"
            self.assertGreaterEqual(paths.count(target), 2)
            receipt = json.loads((local / "run_manifest.json").read_text())
            record = receipt["products"]["samples"]["data"]["scalar_grid"]
            self.assertEqual((record["bytes"], record["sha256"]), (target.stat().st_size, file_sha256(target)))
            self.assertIn(record, receipt["outputs"])
            self.assertIn(record, outer["outputs"])
        compact, _ = self.candidate(12)
        cfg = compact / "run_config.json"
        config = json.loads(cfg.read_text())
        config["artifact_retention"] = dict(policy_version=1, **{"class": "compact"})
        self.write(cfg, config)
        self.assertEqual(self.publish(compact)["status"], "success")
        manifest = json.loads((compact / "run_manifest.json").read_text())
        self.assertEqual(manifest["artifact_retention"]["class"], "compact")
        samples = manifest["products"]["samples"]["data"]["scalar_grid"]
        self.assertEqual(samples["retention_role"], "required_evidence")
        self.assertIn(samples, manifest["outputs"])

    def test_local_missing_wire_and_wrong_dataset_are_failed_not_bindings(self):
        for number, fault in ((10,"missing"),(11,"dataset")):
            run, plan = self.candidate(number)
            local = Path(plan["refinement_windows"][0]["output_directory"])
            if fault == "missing":
                (self.private_for(run) / "window-001/validity.f64").unlink()
            else:
                result = json.loads((local / "result.json").read_text())
                result["dataset_tag"] = "dset2"
                self.write(local / "result.json", result)
            self.assertEqual(self.publish(run)["status"], "failed")
            self.assertFalse((run / "inputs/field_binding.json").exists())

    def test_parent_exit_waits_for_healthy_provider_before_finalization(self):
        repo = Path(__file__).resolve().parents[4]
        runner = (repo / "src/msplatform/applications/resources/run_corridor_field_provider.ps1").read_text(encoding="utf-8-sig")
        finalizer = runner.split("}finally{", 1)[1]
        self.assertIn("awaiting natural completion", finalizer)
        self.assertIn("$process.WaitForExit()", finalizer)
        self.assertNotIn("$process.Kill($true)", finalizer)
        self.assertNotIn("--finalize", finalizer)
        self.assertIn("corridor.launcher.json", runner)
        self.assertNotIn("Invoke-RunToolRootContext", finalizer)

    def test_run_finalizes_without_original_resources_or_installed_python_code(self):
        resource_names = (
            "solve_mr_corridor_field.m", "update_corridor_workpoint_voltages.m",
            "export_corridor_scalar_field.m", "sample_scalar_grid_blocks.m",
            "classify_corridor_conductor_voltage.m",
        )
        with tempfile.TemporaryDirectory(prefix="mrtof-original-resources-") as directory:
            original = Path(directory)
            resource_bytes = {name: (Path(__file__).resolve().parents[4] /
                              "src/msplatform/adapters/comsol/matlab" / name).read_bytes()
                              for name in resource_names}
            for name in resource_names:
                (original / name).write_bytes(resource_bytes[name])
            with patch("msplatform.adapters.comsol.resources.native_resource_path", side_effect=lambda name: original / name):
                run, plan = self.candidate()
        inputs = run / "inputs"
        self.assertEqual(Path(plan["matlab_resource_directory"]), inputs)
        self.assertEqual(Path(plan["python_code_root"]), inputs / "code")
        self.assertFalse(original.exists())
        for name in resource_names:
            self.assertTrue((inputs / name).is_file())
            self.assertEqual((inputs / name).read_bytes(), resource_bytes[name])
        bootstrap = (
            "import json,sys;"
            "from pathlib import Path;"
            "root=Path(sys.argv[1]);sys.path.insert(0,str(root/'src'));"
            "from msplatform.applications.mr_corridor_field import finalize;"
            "print(json.dumps(finalize(Path(sys.argv[2]), private_work=Path(sys.argv[3]))))"
        )
        retired = subprocess.run(
            [sys.executable, "-I", "-B", "-c",
             "import runpy,sys; from pathlib import Path; "
             "sys.path.insert(0,str(Path(sys.argv[1])/'src')); "
             "sys.argv=['corridor_field','--run-directory',sys.argv[2],'--finalize']; "
             "runpy.run_module('msplatform.applications.mr_corridor_field',run_name='__main__')",
             str(inputs / "code"), str(run)],
            cwd=self.root, capture_output=True, text=True, timeout=30,
        )
        self.assertNotEqual(retired.returncode, 0)
        self.assertIn("unrecognized arguments: --finalize", retired.stderr)
        self.assertFalse((inputs / "field_binding.json").exists())
        self.assertFalse(list(run.rglob("*.h5")))
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", bootstrap,
             str(inputs / "code"), str(run), str(self.private_for(run))],
            cwd=self.root, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "success")
        config = json.loads((run / "run_config.json").read_text(encoding="utf-8"))
        frozen_module = inputs / "code/src/msplatform/adapters/comsol/corridor_field.py"
        frozen_key = frozen_module.relative_to(inputs).as_posix()
        self.assertIn(frozen_key, config["inputs"])
        self.assertEqual(Path(config["inputs"][frozen_key]), frozen_module)
        frozen_app = inputs / "code/src/msplatform/applications/mr_corridor_field.py"
        self.assertEqual(Path(config["inputs"][frozen_app.relative_to(inputs).as_posix()]), frozen_app)

    def test_prepare_rejects_missing_scalar_sampling_helper(self):
        from msplatform.adapters.comsol import resources
        lookup = resources.native_resource_path
        missing = self.root / "missing" / "sample_scalar_grid_blocks.m"
        with patch.object(resources, "native_resource_path",
                          side_effect=lambda name: missing if name == missing.name else lookup(name)):
            with self.assertRaises(FileNotFoundError) as caught:
                self.candidate()
        self.assertIn(missing.name, str(caught.exception))

    def test_warning_artifact_observation_includes_nested_window_payload(self):
        repo = Path(__file__).resolve().parents[4]
        runner = (repo / "src/msplatform/applications/resources/run_corridor_field_provider.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("Get-ChildItem -LiteralPath @($RunDirectory,$PrivateScalarWork) -File -Recurse", runner)

    def test_explicit_completed_provider_match_and_voltage_nonmatch_without_hash(self):
        run, _ = self.candidate()
        self.assertEqual(self.publish(run)["status"], "success")
        manifest = run / "run_manifest.json"
        from msplatform.io.file_identity import file_sha256

        def no_vendor_payload_hash(path):
            self.assertNotRegex(Path(path).suffix.lower(), r"^\.(mph|pa\d*)$")
            return file_sha256(path)

        with patch("msplatform.io.file_identity.file_sha256", side_effect=no_vendor_payload_hash):
            self.assertEqual(resolve_completed_provider(self.request, manifest),
                             str((run / "inputs/field_binding.json").resolve()))
            changed = copy.deepcopy(self.request)
            changed["candidate_voltages_v"]["s1"] += .1
            self.assertIsNone(resolve_completed_provider(changed, manifest))

    def test_explicit_completed_provider_rejects_failed_or_other_mode(self):
        run, _ = self.candidate()
        self.publish(run)
        manifest = run / "run_manifest.json"
        sealed = json.loads(manifest.read_text())
        for key, value in (("status","failed"),("mode","tiny_contract_fixture")):
            self.write(manifest, dict(sealed, **{key:value}))
            with self.assertRaisesRegex(ValueError, "successful same_mesh"):
                resolve_completed_provider(self.request, manifest)

    def test_explicit_completed_provider_rejects_source_grid_and_ordered_window_changes(self):
        for number, change in enumerate(("source_mph", "active_mesh_tag", "dataset", "grid",
                                         "order", "box", "window_grid", "geometry", "missing_binding"), start=10):
            run, _ = self.candidate(number)
            self.publish(run)
            path = run / "inputs/plan.json"
            plan = json.loads(path.read_text())
            if change == "source_mph":
                plan["source_mph"] = str(self.root / "other.mph")
            elif change == "active_mesh_tag":
                plan["active_mesh_tag"] = "mesh2"
            elif change == "dataset":
                plan["source_dataset"]["dataset_tag"] = "dset2"
            elif change == "grid":
                plan["export_grid"]["pitch_mm"][0] *= 2
            elif change == "order":
                plan["refinement_windows"].reverse()
            elif change == "window_grid":
                plan["refinement_windows"][0]["export_grid"]["pitch_mm"][0] *= 2
            elif change == "geometry":
                self.write(run / "inputs/resolved_geometry.json", dict(changed_geometry=True))
            elif change == "missing_binding":
                summary = json.loads((run / "summary.json").read_text())
                summary["field_binding"] = None
                self.write(run / "summary.json", summary)
            else:
                plan["refinement_windows"][0]["active_box_mm"][0][0] += .01
            self.write(path, plan)
            # Public writer seals this malformed small plan, so identity checks
            # (not accidental size drift) must reject the supplied provider.
            config = run / "run_config.json"
            summary = json.loads((run / "summary.json").read_text())
            manifest = build_run_manifest(config, "success",
                output_paths=[p for p in run.rglob("*") if p.is_file() and p != run / "run_manifest.json"],
                virtual_documents={run / "summary.json":summary})
            self.write(run / "run_manifest.json", manifest)
            with self.subTest(change=change), self.assertRaises(ValueError):
                resolve_completed_provider(self.request, run / "run_manifest.json")
            self.unlock()

    def test_completed_resolution_cli_and_legacy_no_window_provider(self):
        binding = json.loads(self.binding.read_text())
        binding.pop("refinement_windows")
        self.write(self.binding, binding)
        run, _ = self.candidate()
        self.publish(run)
        repo = Path(__file__).resolve().parents[4]
        request_path = self.root / "request10.json"
        command = [sys.executable, "-m", "msplatform.applications.mr_corridor_field",
                   "--resolve-completed-request", str(request_path),
                   "--completed-provider-manifest", str(run / "run_manifest.json")]
        result = subprocess.run(command, cwd=repo, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout),
                         {"binding":str((run / "inputs/field_binding.json").resolve())})
        self.request["candidate_voltages_v"]["s1"] += .1
        self.write(request_path, self.request)
        result = subprocess.run(command, cwd=repo, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"binding":None})
        sealed = json.loads((run / "run_manifest.json").read_text())
        self.write(run / "run_manifest.json", dict(sealed, status="failed"))
        result = subprocess.run(command, cwd=repo, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout.strip())


if __name__ == "__main__":
    unittest.main()

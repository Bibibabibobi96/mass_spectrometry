"""Typed RF admission and current layout consumption; no native execution."""
from importlib.resources import files
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications import rf_transport as app
from msplatform.inputs.rf_transport import (
    FiniteRFTransportRequest, RFInterfaceTransportRequest, RFMassFilterRequest,
)
from msplatform.compute.rf_transport import (
    calculate_finite_rf_transport, calculate_rf_interface_transport, calculate_rf_mass_filter,
)
from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore
from tests.contracts.test_simion_layout_registration import registered_layout_fixture


class RFTransportRequestTests(unittest.TestCase):
    def test_request_authority_is_immutable_inputs_without_compute_exports(self):
        from dataclasses import FrozenInstanceError
        from msplatform.compute import rf_transport as compute
        for name in ("FiniteRFTransportRequest", "RFInterfaceTransportRequest", "RFMassFilterRequest"):
            self.assertFalse(hasattr(compute, name))
        request = FiniteRFTransportRequest("comsol", Path("runtime"))
        self.assertEqual(type(request).__module__, "msplatform.inputs.rf_transport")
        with self.assertRaises(FrozenInstanceError):
            request.solver = "simion"

    def interface(self, solver):
        fields = {name: Path(name) for name in ("scientific_mode", "interface_contract", "particle_table",
            "particle_bundle_metadata", "source_family", "particle_distribution", "solver_numerics_contract")}
        if solver == "comsol":
            fields.update(official_solver_numerics_contract=Path("official"), solver_numerics_profile_id="selected", limits=Path("limits"))
        else:
            fields["layout_template_reference"] = Path("layout")
        return RFInterfaceTransportRequest(solver=solver, operating_point="selected", **fields)

    def test_three_scientific_requests_project_all_six_native_workers(self):
        for solver in ("comsol", "simion"):
            layout = Path("layout") if solver == "simion" else None
            requests = (
                (FiniteRFTransportRequest(solver, Path("runtime"), layout), calculate_finite_rf_transport, "finite-"),
                (self.interface(solver), calculate_rf_interface_transport, "interface-"),
                (RFMassFilterRequest(solver, Path("source.ion"), Path("numerics"), layout,
                    solver_numerics_profile_id="selected" if solver == "comsol" else None), calculate_rf_mass_filter, "mass-filter-"),
            )
            for request, handler, prefix in requests:
                with self.subTest(solver=solver, capability=prefix), patch.object(app, "_run_native", return_value={"status": "fixture"}) as owner:
                    self.assertEqual(handler(request, context="selected-context", artifact_store="selected-store",
                        run_id="20261202_120000__sim__python__typed-rf"), {"status": "fixture"})
                    route, arguments = owner.call_args.args
                    self.assertEqual(route, prefix+solver)
                    self.assertEqual(owner.call_args.kwargs["context"], "selected-context")
                    self.assertEqual(owner.call_args.kwargs["artifact_store"], "selected-store")
                    self.assertEqual(Path(owner.call_args.kwargs["caller_record"]["path"]).name, "rf_transport.py")
                    if isinstance(request, RFInterfaceTransportRequest):
                        for option, field in (("ScientificModePath", "scientific_mode"),
                            ("InterfaceContractPath", "interface_contract"), ("ParticleTablePath", "particle_table"),
                            ("ParticleBundleMetadataPath", "particle_bundle_metadata"), ("SourceFamilyPath", "source_family"),
                            ("ParticleDistributionPath", "particle_distribution"), ("SolverNumericsContractPath", "solver_numerics_contract")):
                            self.assertIs(arguments[option], getattr(request, field))
                        self.assertEqual(arguments["OperatingPoint"], request.operating_point)
                        self.assertIs(arguments["Exploration"], False)
                        if solver == "comsol":
                            self.assertEqual(arguments["OfficialSolverNumericsContractPath"], Path("official"))
                            self.assertEqual(arguments["LimitsPath"], Path("limits"))
                            self.assertEqual(arguments["SolverNumericsProfileId"], "selected")
                        self.assertEqual(arguments["LayoutTemplateReferencePath"], layout)
                    else:
                        from msplatform.applications.rf_transport import _project_options
                        if isinstance(request, RFMassFilterRequest):
                            self.assertIs(arguments["SourceIonPath"], request.source_ion)
                            self.assertIs(arguments["SolverNumericsContractPath"], request.solver_numerics_contract)
                            self.assertIs(arguments["Exploration"], False)
                        else:
                            self.assertIs(arguments["ResolvedRuntimeProfilePath"], request.resolved_runtime_profile)
                        self.assertEqual(arguments["LayoutTemplateReferencePath"], layout)
                        argv = _project_options(arguments)
                        self.assertEqual("-LayoutTemplateReferencePath" in argv, solver == "simion")
                        self.assertNotIn("-Exploration", argv)
                    for retired in ("HistoricalWorkspaceRoot", "LayoutTemplateRegistryPath"):
                        self.assertNotIn(retired, arguments)
                        self.assertNotIn("-"+retired, arguments)

    def test_finite_and_mass_request_vectors_keep_paths_switches_and_omissions(self):
        from msplatform.applications.rf_transport import _project_options

        run = "20261202_120000__sim__python__typed-rf"
        profile = Path("试验 目录") / "runtime profile.json"
        layout = profile.with_name("layout.json")
        source = profile.with_name("source ions.ion")
        nums = profile.with_name("numerics.json")
        for solver in ("comsol", "simion"):
            finite = FiniteRFTransportRequest(solver, profile, layout if solver == "simion" else None)
            mass = RFMassFilterRequest(solver, source, nums, layout if solver == "simion" else None,
                solver_numerics_profile_id="requested" if solver == "comsol" else None, exploration=solver == "simion")
            for handler, request, exact in (
                (app.execute_finite_transport, finite, ["-ResolvedRuntimeProfilePath", str(profile)]),
                (app.execute_mass_filter, mass, ["-SourceIonPath", str(source), "-SolverNumericsContractPath", str(nums)]
                    + (["-Exploration"] if solver == "simion" else ["-SolverNumericsProfileId", "requested"])),
            ):
                with self.subTest(solver=solver, handler=handler.__name__), patch.object(app, "_run_native", return_value={}) as route:
                    handler(request, context=None, artifact_store=None, run_id=run)
                options = route.call_args.args[1]
                expected = ["-RunId", run] + (["-LayoutTemplateReferencePath", str(layout)] if solver == "simion" else []) + exact
                self.assertEqual(_project_options(options), expected)
                self.assertEqual(_project_options(dict(options, zero_fixture=0, absent_fixture=None, false_fixture=False)),
                                 [*expected, "-zero_fixture", "0"])
                self.assertIsNone(options["ContinuationPredecessorManifestPath"])
                if handler is app.execute_mass_filter:
                    self.assertIs(options["Exploration"], solver == "simion")

    def test_interface_typed_parameters_are_projected_only_for_powershell(self):
        from dataclasses import replace
        from msplatform.applications.rf_transport import _project_options

        request = replace(self.interface("simion"), particle_table=Path("a path")/"particle table.parquet",
            exploration=True, trajectory_quality=1, rf_steps_per_period=8,
            native_field_manifest=Path("field")/"run_manifest.json")
        with patch.object(app, "_run_native", return_value={"status": "inert"}) as owner:
            app.execute_interface_transport(request, context=None, artifact_store=None,
                run_id="20261202_120000__sim__python__typed-rf")
        options = owner.call_args.args[1]
        self.assertIs(options["ParticleTablePath"], request.particle_table)
        self.assertIs(type(options["TrajectoryQuality"]), int)
        manifest_dir = request.native_field_manifest.parent
        self.assertEqual(options["NativeFieldRunPath"], manifest_dir)
        self.assertIs(options["Exploration"], True)
        wire = _project_options(options)
        self.assertEqual(wire[wire.index("-TrajectoryQuality")+1], "1")
        self.assertEqual(wire[wire.index("-ParticleTablePath")+1], str(request.particle_table))
        self.assertEqual(wire[wire.index("-NativeFieldRunPath")+1], str(manifest_dir))
        self.assertEqual(wire[-1], "-Exploration")
        self.assertNotIn("-ReleaseConstructionGate", wire)
        self.assertNotIn("-ContinuationPredecessorManifestPath", wire)

    def test_interface_owner_guards_typed_paths_and_records_json_safe_options(self):
        from dataclasses import replace

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            limit = root/"limits with spaces.json"
            limit.write_text(json.dumps(dict(wall_clock_seconds=60, transient_run_directory_bytes=4096,
                process_tree_working_set_bytes=2048, minimum_system_available_memory_bytes=1024)), encoding="utf-8")
            context = ExecutionContext(workspace=root/"workspace", python_executable=Path(sys.executable),
                powershell_executable=Path(sys.executable), tools={}, host_state_path=root/"host.sqlite3",
                policy_path=resource_path("host_resource_policy.json"))
            store = ArtifactStore(root/"store")
            request = replace(self.interface("comsol"), limits=limit, release_construction_gate=True)
            with patch.object(app, "run_managed_stage", return_value={"status": "inert"}) as owner:
                app.execute_interface_transport(request, context=context, artifact_store=store,
                    run_id="20261202_120000__sim__python__typed-rf")
            supplied = owner.call_args.kwargs
            self.assertEqual(supplied["committed_new_bytes"], 4096)
            self.assertIn(file_record(limit, "required_evidence"), supplied["commitment_inputs"])
            self.assertIn(limit, supplied["action"].keywords["input_paths"])
            options = supplied["action"].keywords["arguments"]
            self.assertIs(options["LimitsPath"], limit)
            self.assertIsInstance(options["WorkspaceRoot"], Path)
            self.assertIs(options["ReleaseConstructionGate"], True)
            evidence = supplied["payload"]["arguments"]
            self.assertEqual(json.loads(json.dumps(evidence)), evidence)
            self.assertEqual(evidence["LimitsPath"], str(limit))
            self.assertIs(evidence["ReleaseConstructionGate"], True)
            self.assertNotIn("TrajectoryQuality", evidence)

    def test_simion_trajectory_quality_matches_both_native_launchers(self):
        from dataclasses import replace

        requests = (self.interface("simion"),
            RFMassFilterRequest("simion", Path("particles.ion"), Path("numerics"), Path("layout")))
        for request in requests:
            self.assertEqual(replace(request, trajectory_quality=1).trajectory_quality, 1)
            for value in (0, -1, True):
                with self.subTest(route=type(request).__name__, quality=value), \
                        self.assertRaisesRegex(ValueError, "trajectory_quality must be a positive integer"):
                    replace(request, trajectory_quality=value)

    def test_explicit_simion_integers_keep_the_native_parameter_bounds(self):
        from dataclasses import replace

        requests = (self.interface("simion"),
            RFMassFilterRequest("simion", Path("particles.ion"), Path("numerics"), Path("layout")))
        boundary = (1 << 31) - 1
        for request in requests:
            with self.subTest(route=type(request).__name__):
                self.assertIsNone(request.rf_steps_per_period)
                self.assertIsNone(request.trajectory_quality)
                self.assertEqual(replace(request, rf_steps_per_period=4).rf_steps_per_period, 4)
                self.assertEqual(replace(request, rf_steps_per_period=boundary,
                    trajectory_quality=boundary).trajectory_quality, boundary)
                with self.assertRaisesRegex(ValueError, "rf_steps_per_period"):
                    replace(request, rf_steps_per_period=3)
                for field in ("trajectory_quality", "rf_steps_per_period"):
                    with self.assertRaisesRegex(ValueError, field):
                        replace(request, **{field: boundary + 1})

    def test_invalid_or_obsolete_source_combinations_fail_before_owner(self):
        for construct in (
            lambda: FiniteRFTransportRequest("simion", Path("runtime")),
            lambda: FiniteRFTransportRequest("comsol", Path("runtime"), Path("layout")),
            lambda: FiniteRFTransportRequest("comsol", "untyped-runtime"),
            lambda: FiniteRFTransportRequest("comsol", Path("runtime"), source_family=Path("family")),
            lambda: RFMassFilterRequest("comsol", Path("source"), Path("numerics")),
            lambda: RFMassFilterRequest("simion", Path("source"), Path("numerics"), Path("layout"), rf_steps_per_period=True),
            lambda: RFMassFilterRequest("simion", Path("source"), Path("numerics"), historical_workspace_root=Path("old")),
        ):
            with self.subTest(construct=construct), patch.object(app, "run_managed_stage") as owner:
                with self.assertRaises((ValueError, TypeError)):
                    construct()
                owner.assert_not_called()

    def test_analysis_uses_explicit_manifest_selection_for_its_direct_scientific_routes(self):
        from msplatform.applications import rf_transport_analysis as analysis
        from msplatform.cli import main
        from msplatform.inputs.rf_recorded_comparison import RFMassResponseComparisonRequest

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = (root / "comsol/run_manifest.json", root / "simion/run_manifest.json")
            l1 = root / "l1/run_manifest.json"
            common = dict(context="context", artifact_store="store", run_id="20261202_120010__analysis__python__comparison")
            with patch("msplatform.cli._rf_cli_context", return_value=("context", "store")), \
                    patch("msplatform.compute.api.calculate", return_value={"status": "success"}) as recorded:
                code = main(["rf-response-comparison", "--comsol-manifest", str(sources[0]),
                    "--simion-manifest", str(sources[1]), "--l1-manifest", str(l1),
                    "--execution-environment", str(root / "environment.json"),
                    "--workspace", str(root), "--artifact-root", str(root / "store"),
                    "--environment-profile", "fixture", "--run-id", common["run_id"]])
                self.assertEqual(code, 0)
                recorded.assert_called_once_with(RFMassResponseComparisonRequest(*sources, l1), **common)
            with self.assertRaisesRegex(ValueError, "unsupported"):
                analysis.compare_rf_cross_solver("unknown", *sources, **common)
            with patch("msplatform.applications.rf_cross_solver.execute_cross_solver", return_value={"status":"fixture"}) as current:
                self.assertEqual(analysis.compare_rf_cross_solver("transport_no_collision", *sources, **common), {"status":"fixture"})
                self.assertEqual(current.call_args.args, ("transport_no_collision", *sources))
                self.assertEqual(current.call_args.kwargs["artifact_store"], "store")

    def test_same_solver_uses_one_application_and_explicit_current_manifests(self):
        from contextlib import nullcontext
        from msplatform.applications import rf_numerical_convergence as convergence
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = []
            for name in ("baseline", "refined"):
                path = root/name/"run_manifest.json"
                path.parent.mkdir()
                path.write_text(json.dumps(dict(role="simulation_run_manifest", status="success",
                    project="rf_multipole_ion_optics", run_id=name)))
                sources.append(path)
            common = dict(context="context", artifact_store="store", run_id="20261202_120010__analysis__python__comparison")
            with patch.object(convergence, "read_stage_policy", return_value=(dict(limits=dict(transient_run_directory_bytes=100), artifact_retention={}), {})), \
                    patch.object(convergence, "guard_store_manifests", return_value=nullcontext(("source-a", "source-b"))), \
                    patch.object(convergence, "run_managed_stage", return_value={"status": "fixture"}) as owner:
                self.assertEqual(convergence.run_numerical_convergence("simion", *sources, **common), {"status": "fixture"})
                self.assertEqual(owner.call_count, 1)
                self.assertEqual(owner.call_args.kwargs["payload"]["calculation"], "rf_same_solver_convergence")
                self.assertIs(owner.call_args.kwargs["action"].func, convergence._action)
                sources[0].write_text(json.dumps(dict(role="simulation_run_manifest", status="success", project="wrong")))
                with self.assertRaisesRegex(ValueError, "identity differs"):
                    convergence.run_numerical_convergence("simion", *sources, **common)
                with self.assertRaisesRegex(ValueError, "explicit simion or comsol"):
                    convergence.run_numerical_convergence("unknown", *sources, **common)
                self.assertEqual(owner.call_count, 1)

    def test_explicit_finite_requests_dispatch_independently_without_followup(self):
        import importlib.util
        from msplatform.compute.api import calculate
        from tests.components.rf_multipole_ion_optics.analysis.test_comsol_finite_request import (
            PROJECT, author, copy_rf_tree, named_authors,
        )
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store,reference,context,_stage=self.fixture(root)
            tree = root / "source"
            copy_rf_tree(tree)
            cases = named_authors(tree, [author("comsol"), author("simion")])
            authority = [tree / PROJECT / "config/runtime_profiles.json", *(path for _, path, _ in cases)]
            before = {path: path.read_bytes() for path in authority}
            with patch.object(app,"_run_native",return_value={"status":"fixture_no_native_result"}) as submit:
                for index,(row, _, resolved) in enumerate(cases):
                    snapshot=root/f"runtime-{index}.json";snapshot.write_text(json.dumps(resolved))
                    science=FiniteRFTransportRequest(row["solver"],snapshot,reference if row["solver"]=="simion" else None)
                    self.assertEqual(calculate(science,context=context,artifact_store=store,run_id=row["run_id"])["status"],"fixture_no_native_result")
                self.assertEqual(submit.call_count,2)
                self.assertEqual([call.args[0] for call in submit.call_args_list],["finite-comsol","finite-simion"])
            self.assertEqual({path: path.read_bytes() for path in authority}, before)
            self.assertIsNone(importlib.util.find_spec("msplatform.applications.rf_campaign"))
            from contextlib import redirect_stdout
            from io import StringIO
            from msplatform.cli import main
            with patch("msplatform.execution.context.load_environment",return_value=context), \
                    patch.object(app,"_run_native",return_value={"status":"success","qualification":"REQUEST_ONLY_NO_NATIVE"}) as submit, \
                    redirect_stdout(StringIO()):
                for index,(row, _, _) in enumerate(cases):
                    inputs=dict(solver=row["solver"],resolved_runtime_profile=str(root/f"runtime-{index}.json"))
                    if row["solver"]=="simion":inputs["layout_template_reference"]=str(reference)
                    path=root/f"request-{index}.json";path.write_text(json.dumps(inputs))
                    self.assertEqual(main(["rf-finite-transport","--request",str(path),"--run-id",row["run_id"],
                        "--workspace",str(context.workspace),"--execution-environment",str(root/"selected-environment.json"),
                        "--environment-profile","selected","--artifact-root",str(store.root)]),0)
                self.assertEqual([call.args[0] for call in submit.call_args_list],["finite-comsol","finite-simion"])
            self.assertEqual({path: path.read_bytes() for path in authority}, before)

    def fixture(self, root):
        store = ArtifactStore(root/"store")
        reference = registered_layout_fixture(root, store)
        numerics = files("msplatform").joinpath(
            "components/rf_multipole/variants/quadrupole/config/simion_solver_numerics.json")
        (root/"numerics.json").write_bytes(numerics.read_bytes())
        policy = root/"policy.json"; policy.write_text("{}")
        context = ExecutionContext(workspace=root/"workspace", python_executable=Path(sys.executable),
            powershell_executable=Path(sys.executable), tools={}, host_state_path=root/"host.sqlite3",
            policy_path=resource_path("host_resource_policy.json"))
        stage = {"limits": {"transient_run_directory_bytes": 1024*1024},
                 "artifact_retention": {"policy_version": 1, "class": "solver_review", "reason": "inert dispatch fixture"}}
        return store, reference, context, (stage, file_record(policy))

    def test_current_layout_is_held_through_native_owner_admission(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store, reference, context, stage = self.fixture(root)
            original = {p:p.read_bytes() for p in (store.root/"assets/native_stage").rglob("*") if p.is_file()}
            def admitted(_context, **arguments):
                action = arguments["action"]
                self.assertEqual(Path(arguments["action_record"]["path"]),
                    Path(action.func.__code__.co_filename).resolve())
                self.assertIn(reference, action.keywords["input_paths"])
                contract_path = Path(app.request_contract.__file__).resolve()
                self.assertIn(contract_path, action.keywords["input_paths"])
                self.assertIn(file_record(contract_path, "required_evidence"), arguments["commitment_inputs"])
                manifest = Path(json.loads(reference.read_text())["manifest"]["path"])
                self.assertIn(manifest, action.keywords["input_paths"])
                self.assertIs(action.keywords["arguments"]["LayoutTemplateReferencePath"], reference)
                if os.name == "nt":
                    with self.assertRaises(PermissionError):
                        reference.unlink()
                    iob = next((store.root/"assets/native_stage").rglob("*.iob"))
                    with self.assertRaises(PermissionError):
                        iob.write_bytes(b"not allowed while admitted")
                return {"status": "admitted_fixture"}
            request = RFMassFilterRequest("simion", root/"source.ion", root/"numerics.json", reference)
            with patch.object(app, "_stage_policy", return_value=stage), patch.object(app, "run_managed_stage", side_effect=admitted) as owner:
                result = calculate_rf_mass_filter(request, context=context, artifact_store=store,
                    run_id="20261202_120001__sim__simion__current-layout")
            self.assertEqual(result["status"], "admitted_fixture")
            owner.assert_called_once()
            self.assertEqual(original, {p:p.read_bytes() for p in original})

    def test_foreign_or_invalid_layout_never_creates_a_native_run(self):
        for scenario in ("foreign", "legacy", "unknown_product", "wrong_replay_product"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                store, reference, context, stage = self.fixture(root)
                if scenario == "foreign":
                    store = ArtifactStore(root/"other-store")
                elif scenario == "legacy":
                    reference.write_text(json.dumps({"historical_run": "old"}))
                elif scenario == "unknown_product":
                    value = json.loads(reference.read_text()); value["product_id"] = "not-layout"
                    reference.write_text(json.dumps(value))
                predecessor = Path(json.loads(reference.read_text())["manifest"]["path"]) if scenario == "wrong_replay_product" else None
                request = RFMassFilterRequest("simion", root/"source.ion", root/"numerics.json", reference,
                                              continuation_predecessor=predecessor)
                with patch.object(app, "_stage_policy", return_value=stage), patch.object(app, "run_managed_stage") as owner:
                    with self.assertRaises((ValueError, KeyError)):
                        calculate_rf_mass_filter(request, context=context, artifact_store=store,
                            run_id="20261202_120002__sim__simion__bad-layout")
                    owner.assert_not_called()


if __name__ == "__main__":
    unittest.main()

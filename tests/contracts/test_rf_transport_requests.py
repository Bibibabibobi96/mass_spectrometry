"""Typed RF admission and current layout consumption; no native execution."""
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
                    projected = dict(zip(arguments[::2], arguments[1::2]))
                    if isinstance(request, RFInterfaceTransportRequest):
                        for option, field in (("ScientificModePath", "scientific_mode"),
                            ("InterfaceContractPath", "interface_contract"), ("ParticleTablePath", "particle_table"),
                            ("ParticleBundleMetadataPath", "particle_bundle_metadata"), ("SourceFamilyPath", "source_family"),
                            ("ParticleDistributionPath", "particle_distribution"), ("SolverNumericsContractPath", "solver_numerics_contract")):
                            self.assertEqual(projected["-"+option], str(getattr(request, field)))
                        self.assertEqual(projected["-OperatingPoint"], request.operating_point)
                        if solver == "comsol":
                            self.assertEqual(projected["-OfficialSolverNumericsContractPath"], "official")
                            self.assertEqual(projected["-LimitsPath"], "limits")
                            self.assertEqual(projected["-SolverNumericsProfileId"], "selected")
                    elif isinstance(request, RFMassFilterRequest):
                        self.assertEqual(projected["-SourceIonPath"], "source.ion")
                        self.assertEqual(projected["-SolverNumericsContractPath"], "numerics")
                    else:
                        self.assertEqual(projected["-ResolvedRuntimeProfilePath"], "runtime")
                    self.assertNotIn("-HistoricalWorkspaceRoot", arguments)
                    self.assertNotIn("-LayoutTemplateRegistryPath", arguments)
                    if solver == "simion":
                        self.assertEqual(arguments[arguments.index("-LayoutTemplateReferencePath")+1], "layout")
                    else:
                        self.assertNotIn("-LayoutTemplateReferencePath", arguments)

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
        from msplatform.applications.rf_response_comparison import run_response_comparison
        from msplatform.applications import rf_transport_analysis as analysis
        from msplatform.cli import _rf_analysis_actions

        self.assertEqual(_rf_analysis_actions()["rf-response-comparison"], (
            run_response_comparison, ("comsol-manifest", "simion-manifest", "l1-manifest")))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sources = (root / "comsol/run_manifest.json", root / "simion/run_manifest.json")
            common = dict(context="context", artifact_store="store", run_id="20261202_120010__analysis__python__comparison")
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
        policy = root/"policy.json"; policy.write_text("{}")
        context = ExecutionContext(workspace=root/"workspace", python_executable=Path(sys.executable),
            powershell_executable=Path(sys.executable), tools={}, host_state_path=root/"host.sqlite3",
            policy_path=resource_path("host_resource_policy.json"))
        stage = {"limits": {"transient_run_directory_bytes": 1024*1024},
                 "artifact_retention": {"policy_version": 1, "class": "solver_review", "reason": "inert dispatch fixture"}}
        return store, reference, context, (stage, file_record(policy))

    def test_explicit_report_refuses_overwrite_before_dispatch_and_at_publication(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO

        from msplatform.cli import main

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            author = root / "request.json"
            author.write_text(json.dumps({"solver": "comsol", "resolved_runtime_profile": str(root / "profile.json")}))
            before = author.read_bytes()
            store = root / "store"
            flags = ["rf-finite-transport", "--request", str(author), "--execution-environment", str(root / "env.json"),
                     "--environment-profile", "test", "--workspace", str(root / "workspace"),
                     "--artifact-root", str(store), "--run-id", "test-1", "--output"]
            with patch("msplatform.execution.context.load_environment", return_value="context"), \
                    patch("msplatform.compute.api.calculate", return_value={"status": "success"}) as submit, \
                    redirect_stderr(StringIO()), redirect_stdout(StringIO()):
                for target in (author, store / "report.json"):
                    with self.subTest(target=target), self.assertRaises(SystemExit) as caught:
                        main([*flags, str(target)])
                    self.assertEqual(caught.exception.code, 2)
                submit.assert_not_called()
                self.assertEqual(author.read_bytes(), before)
                report = root / "report.json"
                self.assertEqual(main([*flags, str(report)]), 0)
                self.assertEqual(json.loads(report.read_bytes()), {"status": "success"})

                raced = root / "already-claimed.json"

                def complete_and_claim_target(*_args, **_kwargs):
                    raced.write_bytes(b"competing report")
                    return {"status": "success"}

                submit.side_effect = complete_and_claim_target
                with self.assertRaises(SystemExit) as caught:
                    main([*flags, str(raced)])
                self.assertEqual(caught.exception.code, 2)
                self.assertEqual(raced.read_bytes(), b"competing report")
                self.assertFalse(list(root.glob(".already-claimed.json.*")))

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
                self.assertIn("-LayoutTemplateReferencePath", action.keywords["arguments"])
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

"""MR CAD source admission, publication and shared recovery; software fixtures only."""
from __future__ import annotations
from contextlib import ExitStack
from dataclasses import replace
from importlib.resources import files
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from msplatform.applications import mr_cad_delivery
from msplatform.compute.api import calculate
from msplatform.inputs.mr_operations import ManagedMrCadRequest
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import recover_store_stage
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.storage import ArtifactStore
PWSH=shutil.which('pwsh')
RUN_ID='20261128_120000__analysis__python__mirror-l0-l1-family'

@unittest.skipUnless(os.name == 'nt' and PWSH, 'Windows PowerShell 7 required')
class MrCadStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="mr-calculation-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = ArtifactStore(self.root / "store")
        simion = self.root / "simion.exe"
        simion.write_bytes(b"inert identity; never launched")
        self.context = ExecutionContext(
            workspace=self.root / "workspace",
            python_executable=Path(sys.executable),
            powershell_executable=Path(PWSH),
            tools={"simion": simion},
            host_state_path=self.root / "private-host.sqlite3",
            policy_path=resource_path("host_resource_policy.json"),
            stage_policy_path=Path(str(files('msplatform.components.multi_reflection_tof').joinpath('config/mr_study_store_policy.json'))),
            execution_root=self.root / "aliases",
        )
        self.context.workspace.mkdir(parents=True)
        self.contract = self.root / "contract.json"
        self.contract.write_text("{}\n", encoding="utf-8")
        self.script = self.root / "inert_mr_action.ps1"
        self.script.write_text(
            r"""param([Parameter(Mandatory)][string]$PackagePath)
    Set-StrictMode -Version Latest
    $ErrorActionPreference='Stop'
    $package=Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    $run=$package['artifact_run_dir']
    Write-Output 'independent scientific stdout'
    [Console]::Error.WriteLine('independent scientific stderr')
    $result=Join-Path $package['result_dir'] 'science.json'
    [IO.File]::WriteAllText($result,'{"role":"inert_science"}')
    $failed=[bool]$package['parameters']['Fail']
    $proposal=[bool]$package['parameters']['ProposalOnly']
    $scientificStatus=if($failed){'failed'}elseif($proposal){'no_local_gamma_bracket__additional_fixed_grid_secant_required'}else{'success'}
    $summary=@{schema_version=1;role='inert_mr_science';status=$scientificStatus}
    [IO.File]::WriteAllText($package['summary'],($summary|ConvertTo-Json -Depth 10 -Compress))
    if($package['parameters']['Tamper']){
     [IO.File]::WriteAllText($package['parameters']['ContractPath'],'tampered')
    }
    if($failed){exit 7}
    """,
            encoding="utf-8",
        )
        self.calls = 0


    def stage_asset(self, store=None, run_id=RUN_ID):
        with (store or self.store)._db() as database:
            return database.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (run_id,)).fetchone()[0]


    def recover_stage(self, asset_id, store=None, *, mode="analytic_mirror_family"):
        return recover_store_stage(
            self.context, artifact_store=store or self.store, stage_asset_id=asset_id,
            project="multi_reflection_tof", modes={mode}
        )["stage_recovered"]


    def _seal_run(
        self,
        run: Path,
        mode: str,
        outputs: list[Path],
        *,
        inputs: dict[str, str] | None = None,
        parameters: dict | None = None,
        status: str = "success",
    ) -> Path:
        from msplatform.adapters.simion.native_completion import retention_api
        from msplatform.execution.manifest_publication import publish_run_manifest

        run.mkdir(parents=True, exist_ok=True)
        config = dict(
            schema_version=2,
            run_id=run.name,
            project="multi_reflection_tof",
            mode=mode,
            project_root=str(run),
            inputs=inputs or {},
            parameters=parameters or {},
            paths={"artifact_root": str(self.root)},
            artifact_retention={"policy_version": 1, "class": "compact"},
        )
        (run / "run_config.json").write_text(json.dumps(config), encoding="utf-8")
        manifest = run / "run_manifest.json"
        if manifest.exists():
            manifest.unlink()
        publish_run_manifest(
            run / "run_config.json", status, software=["Python 3.11"], output_paths=outputs, retention_api=retention_api
        )
        return manifest


    def _cad_sources(self, *, publication: bool = False) -> dict:
        field = self.root / "20261129_040000__build__simion__cad-field"
        (field / "inputs").mkdir(parents=True, exist_ok=True)
        geometry = field / "inputs/resolved_geometry.json"
        authority = field / "inputs/frozen_input.json"
        geometry.write_text("{}\n", encoding="utf-8")
        authority.write_text("{}\n", encoding="utf-8")
        field_summary = field / "summary.json"
        field_summary.write_text('{"status":"success"}\n', encoding="utf-8")
        self._seal_run(field, "native_static_field", [field_summary, geometry, authority])
        assembly = self.root / "20261129_040001__sim__simion__cad-assembly"
        (assembly / "results").mkdir(parents=True, exist_ok=True)
        materialization = assembly / "results/two_prism_trial_materialization.json"
        materialization.write_text("{}\n", encoding="utf-8")
        assembly_summary = assembly / "summary.json"
        assembly_summary.write_text('{"status":"success"}\n', encoding="utf-8")
        self._seal_run(assembly, "finite_3d_two_prism_voltage_trial", [assembly_summary, materialization])
        arguments = {"FieldRunPath": str(field), "AssemblyRunPath": str(assembly), "ExchangeFormat": "step"}
        if publication:
            publish = self.root / "20261129_040002__build__cad__publication-source"
            publish.mkdir(exist_ok=True)
            validation = publish / "cad_validation.json"
            validation.write_text(json.dumps({"exchange_format": "step"}), encoding="utf-8")
            archive = publish / "mrtof_step_delivery.zip"
            archive.write_bytes(b"x" * 100)
            publish_summary = publish / "summary.json"
            publish_summary.write_text('{"status":"success"}\n', encoding="utf-8")
            self._seal_run(publish, "resolved_engineering_cad_export", [publish_summary, validation, archive])
            arguments["PublishCadRunPath"] = str(publish)
        return arguments


    @staticmethod
    def cad_request(arguments, **extra):
        names = {
            "FieldRunPath": "field_run",
            "AssemblyRunPath": "assembly_run",
            "ReuseCadRunPath": "reuse_cad_run",
            "PublishCadRunPath": "publish_cad_run",
            "EnglishOverviewPath": "english_overview",
            "OverviewManifestPath": "overview_manifest",
        }
        return ManagedMrCadRequest(
            **{names[name]: Path(value) for name, value in arguments.items() if name != "ExchangeFormat"},
            exchange_format=arguments["ExchangeFormat"], **extra)


    def smoke_cad_request(self, **options):
        from msplatform.components.multi_reflection_tof.cad_parts import compile_parts
        from tests.components.multi_reflection_tof.analysis.test_resolved_cad_export import fixture

        arguments = self._cad_sources()
        field, assembly = (Path(arguments[name]) for name in ("FieldRunPath", "AssemblyRunPath"))
        geometry, authority = fixture()
        for key in ("mirror_slot", "mirror_inner_shield_slot", "stripe_slot"):
            geometry[key] = []
        materialization = {
            "analyzer_electrode_voltages_v": authority["analyzer_electrode_voltages_v"],
            "detector_box_mm": geometry["detector"]["box"],
            "collision_geometry": geometry,
        }
        geometry_path = field / "inputs/resolved_geometry.json"
        authority_path = field / "inputs/frozen_input.json"
        materialization_path = assembly / "results/two_prism_trial_materialization.json"
        for path, value in ((geometry_path, geometry), (authority_path, authority),
                            (materialization_path, materialization)):
            path.write_text(json.dumps(value), encoding="utf-8")
        self._seal_run(field, "native_static_field", [field / "summary.json", geometry_path, authority_path])
        self._seal_run(assembly, "finite_3d_two_prism_voltage_trial", [assembly / "summary.json", materialization_path])
        return self.cad_request(arguments, smoke=True, smoke_part=compile_parts(geometry, authority)[0]["name"], **options)


    def test_cad_check_has_no_store_run_and_actual_requires_approval(self):
        request = self.smoke_cad_request(check_only=True)
        with patch.object(RunSession, "run_process", side_effect=AssertionError("check-only started a worker")):
            result = calculate(
                request,
                context=self.context,
                artifact_store=self.store,
                run_id="20261129_040003__build__cad__check-only",
            )
        self.assertFalse(result["store_run_created"])
        with self.store._db() as database:
            self.assertEqual(database.execute("SELECT count(*) FROM runs").fetchone()[0], 0)
        with self.assertRaisesRegex(ValueError, "requires approved"):
            calculate(
                replace(request, check_only=False), context=self.context, artifact_store=self.store, run_id=RUN_ID
            )


    def test_cad_failed_reuse_source_remains_admissible(self):
        arguments = self._cad_sources()
        reuse = self.root / "20261129_040007__build__cad__failed-reuse"
        reuse.mkdir()
        summary = reuse / "summary.json"
        summary.write_text('{"status":"failed"}\n', encoding="utf-8")
        self._seal_run(reuse, "resolved_engineering_cad_export", [summary], status="failed")
        arguments["ReuseCadRunPath"] = str(reuse)
        with ExitStack() as guards:
            records = mr_cad_delivery._guard_cad_sources(guards, arguments)
        self.assertTrue(any(Path(record["path"]).parent == reuse for record in records))


    def _publication_sources(self, kind):
        from tests.components.multi_reflection_tof.analysis import test_resolved_cad_export as fixtures
        import zipfile

        directory=self.root/("published-"+kind);directory.mkdir()
        if kind=="step":
            helper=fixtures.CompletedStepPublicationTests()
            source,physical=helper.make_source(directory, "20261203_000001__build__cad__source-step")
            overview=document=None
        else:
            source,overview,physical,_manifest,document=fixtures.publication_fixture(directory, "20261203_000002__build__cad__source-native")
        geometry,authority=fixtures.fixture()
        for key in ("mirror_slot","mirror_inner_shield_slot","stripe_slot"):geometry.setdefault(key,[])
        if kind=="step":authority["analyzer_electrode_voltages_v"]=[0]*20
        materialization=dict(analyzer_electrode_voltages_v=authority["analyzer_electrode_voltages_v"],
            detector_box_mm=geometry["detector"]["box"],collision_geometry=geometry)
        for key,data in (("geometry",geometry),("authority",authority),("materialization",materialization)):
            physical[key].write_text(json.dumps(data))
        validation=json.loads((source/"cad_validation.json").read_text())
        if kind=="native":
            validation["exchange_format"]="parasolid"
            (source/"cad_validation.json").write_text(json.dumps(validation))
            with zipfile.ZipFile(source/"mrtof_cad_delivery.zip","w") as archive:
                for path in fixtures.delivery_paths(validation,source,original_curves=True):archive.write(path,path.relative_to(source).as_posix())
        outputs=[path for path in source.rglob("*") if path.is_file() and path.name not in ("run_manifest.json","run_config.json")]
        self._seal_run(source,"resolved_engineering_cad_export",outputs,inputs={k:str(v) for k,v in physical.items()})
        previous=self.root
        try:
            self.root=directory
            arguments=self._cad_sources()
        finally:
            self.root=previous
        field,assembly=Path(arguments["FieldRunPath"]),Path(arguments["AssemblyRunPath"])
        for name,key in (("resolved_geometry.json","geometry"),("frozen_input.json","authority")):
            (field/"inputs"/name).write_bytes(physical[key].read_bytes())
        material=assembly/"results/two_prism_trial_materialization.json";material.write_bytes(physical["materialization"].read_bytes())
        self._seal_run(field,"native_static_field",[field/"summary.json",field/"inputs/resolved_geometry.json",field/"inputs/frozen_input.json"])
        self._seal_run(assembly,"finite_3d_two_prism_voltage_trial",[assembly/"summary.json",material])
        arguments["PublishCadRunPath"]=str(source)
        if overview is not None:arguments.update(EnglishOverviewPath=str(overview),OverviewManifestPath=str(document))
        return self.cad_request(arguments,approved=True),source


    def test_current_cad_publication_uses_same_store_and_original_bytes_without_process(self):
        import zipfile
        from msplatform.results import mr_cad_delivery as product
        from msplatform.contracts.stage_wire import request_stage_action

        for kind in ("step","native"):
            with self.subTest(kind=kind):
                request,source=self._publication_sources(kind)
                original={p:p.read_bytes() for p in self.root.rglob("*") if p.is_file() and not p.is_relative_to(self.store.root)}
                archive=source/("mrtof_step_delivery.zip" if kind=="step" else "mrtof_cad_delivery.zip")
                writer_name="publish_validated_step_delivery" if kind=="step" else "publish_validated_delivery"
                writer=getattr(product,writer_name)
                def published(*args,**kwargs):
                    if os.name=="nt":
                        with self.assertRaises(PermissionError):(source/"run_manifest.json").unlink()
                        with self.assertRaises(PermissionError):archive.write_bytes(b"not allowed")
                    return writer(*args,**kwargs)
                with patch.object(product,writer_name,side_effect=published), \
                        patch.object(RunSession,"run_process",side_effect=AssertionError("no native operation")), \
                        patch("msplatform.adapters.solidworks.resolved_geometry.export_parts",side_effect=AssertionError("no CAD")):
                    result=calculate(request,context=self.context,artifact_store=self.store,
                        run_id="20261203_010001__build__cad__republish-"+kind)
                run=Path(result["run_directory"])
                self.assertTrue(run.is_relative_to(self.store.root))
                self.assertTrue((run/"run_manifest.json").is_file())
                wire=json.loads((run/"inputs/execution_request.json").read_text())
                self.assertEqual(request_stage_action(wire)[0]["mode"],"validated_engineering_cad_publication")
                self.assertEqual(wire["capacity"]["committed_new_bytes"],2*archive.stat().st_size+16777216)
                self.assertEqual(wire["retention"]["class"],"solver_review")
                self.assertEqual(wire["expected_operation_ids"],[])
                summary=json.loads((run/"summary.json").read_text());self.assertFalse(summary["commercial_cad_performed"])
                self.assertEqual(summary["source_run_id"],source.name)
                if kind=="step":self.assertEqual((run/archive.name).read_bytes(),archive.read_bytes())
                else:
                    with zipfile.ZipFile(archive) as before,zipfile.ZipFile(run/archive.name) as after:
                        self.assertEqual(set(after.namelist()),set(before.namelist())|{"CAD_OVERVIEW.docx"})
                        for name in before.namelist():self.assertEqual(after.read(name),before.read(name))
                self.assertEqual(original,{p:p.read_bytes() for p in original})


    def test_current_publication_check_only_has_no_store_run_or_child(self):
        request,source=self._publication_sources("step")
        original={p:p.read_bytes() for p in source.rglob("*") if p.is_file()}
        with patch.object(mr_cad_delivery,"run_managed_stage",side_effect=AssertionError("no Store stage")), \
                patch.object(RunSession,"run_process",side_effect=AssertionError("no child")):
            result=calculate(replace(request,check_only=True,approved=False),context=self.context,artifact_store=self.store,
                run_id="20261203_010003__build__cad__publication-check")
        self.assertFalse(result["store_run_created"])
        self.assertEqual(original,{p:p.read_bytes() for p in original})


    def test_current_cad_publication_rejects_bad_source_and_conflicting_physics_without_cad(self):
        for fault in ("missing","role","physical"):
            with self.subTest(fault=fault):
                # Each fresh source is defined in this software fixture, never a rewritten historical result.
                directory=self.root/("case-"+fault);directory.mkdir();previous=self.root;self.root=directory
                try:
                    request,source=self._publication_sources("step")
                    if fault=="missing":(source/"mrtof_step_delivery.zip").unlink()
                    elif fault=="role":
                        path=source/"run_manifest.json";owner=json.loads(path.read_text());owner["project"]="another_project";path.write_text(json.dumps(owner))
                    else:
                        assembly=request.assembly_run;path=assembly/"results/two_prism_trial_materialization.json"
                        data=json.loads(path.read_text());data["analyzer_electrode_voltages_v"][0]=1;path.write_text(json.dumps(data))
                        self._seal_run(assembly,"finite_3d_two_prism_voltage_trial",[assembly/"summary.json",path])
                    with patch.object(RunSession,"run_process",side_effect=AssertionError("no native operation")), \
                            self.assertRaises((ValueError,FileNotFoundError)):
                        calculate(request,context=self.context,artifact_store=self.store,
                            run_id="20261203_010002__build__cad__refuse-"+fault)
                finally:self.root=previous


    def test_native_cad_store_budget_failure_and_shared_recovery(self):
        original_process = RunSession.run_process
        stages = []

        def transport(session, operation_id, **kwargs):
            stages.append(kwargs["stage"])
            failed = "failed" in session.run_id
            summary = {"schema_version": 1, "role": "inert_mr_cad_fixture", "status": "failed" if failed else "success"}
            code = (
                "import json,pathlib,sys;pathlib.Path(sys.argv[1]).write_text(json.dumps("
                + repr(summary)
                + "));sys.exit("
                + ("7" if failed else "0")
                + ")"
            )
            kwargs.update(
                executable=Path(sys.executable), arguments=["-c", code, str(session.artifact_run_dir / "summary.json")]
            )
            return original_process(session, operation_id, **kwargs)

        from msplatform.contracts.stage_wire import request_stage_action

        with patch.object(RunSession, "run_process", new=transport):
            store = ArtifactStore(self.root / "export")
            request = self.smoke_cad_request(approved=True)
            result = calculate(request, context=self.context, artifact_store=store,
                               run_id="20261129_040004__build__cad__export")
            frozen = json.loads(
                (Path(result["run_directory"]) / "inputs/execution_request.json").read_text(encoding="utf-8-sig")
            )
            self.assertEqual(frozen["capacity"]["committed_new_bytes"], 536870912)
            self.assertEqual(frozen["retention"]["class"], "solver_review")
            self.assertEqual(request_stage_action(frozen)[0]["mode"], "resolved_engineering_cad_export")
            failed_store = ArtifactStore(self.root / "cad-failed-store")
            failed_id = "20261129_040006__build__cad__export-failed"
            with self.assertRaisesRegex(Exception, "Observed process failed") as caught:
                calculate(
                    request,
                    context=self.context,
                    artifact_store=failed_store,
                    run_id=failed_id,
                )
            store_id = next(
                note.rsplit(": ", 1)[1] for note in caught.exception.__notes__ if note.startswith("Store run_id: ")
            )
            self.assertEqual(failed_store.run_status(store_id)["execution_status"], "failed")
            self.assertFalse(self.recover_stage(self.stage_asset(failed_store, failed_id), failed_store,
                                                mode="resolved_engineering_cad_export"))
        self.assertEqual(stages, ["cad_export", "cad_export"])


    def test_real_cli_check_only_and_approval_refusal_preserve_sources(self):
        from contextlib import redirect_stdout, redirect_stderr
        from dataclasses import fields
        from io import StringIO
        from msplatform.cli import main
        request = self.smoke_cad_request(check_only=True)
        document = {f.name: str(getattr(request, f.name)) if isinstance(getattr(request, f.name), Path)
                    else getattr(request, f.name) for f in fields(request)}
        request_path = self.root / 'cad-request.json'
        request_path.write_text(json.dumps(document))
        context = self.context
        names = ('workspace', 'python_executable', 'powershell_executable', 'host_state_path',
                 'policy_path', 'execution_root', 'stage_policy_path')
        host = {name: str(getattr(context, name)) for name in names}
        host['tools'] = {name: str(path) for name, path in context.tools.items()}
        host_path = self.root / 'host-context.json'
        host_path.write_text(json.dumps(host))
        before = {p: p.read_bytes() for root in (request.field_run, request.assembly_run)
                  for p in root.rglob('*') if p.is_file()}
        args = ['mr-cad-delivery', '--request', str(request_path), '--host-context', str(host_path),
                '--artifact-root', str(self.store.root), '--run-id', '20261204_120000__build__cad__cli-preflight']
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(args), 0)
        self.assertIn('MRTOF_CAD_CHECK_ONLY=PASS', output.getvalue())
        document['check_only'] = False
        request_path.write_text(json.dumps(document))
        with redirect_stderr(StringIO()) as errors, self.assertRaises(SystemExit) as refused:
            main(args)
        self.assertEqual(refused.exception.code, 2)
        self.assertIn('approved=True', errors.getvalue())
        with self.store._db() as database:
            self.assertEqual(database.execute('SELECT count(*) FROM runs').fetchone()[0], 0)
        self.assertEqual(before, {p: p.read_bytes() for p in before})

"""Explicit gas Store selection and strict resume admission before execution seams."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform import cli
from msplatform.compute.api import calculate
from msplatform.compute.gas_flow import GasFlowRequest
from msplatform.storage import ArtifactStore


class PublicGasFlowStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.selected=self.root/'explicit store'
        self.workspace=self.root/'workspace'
        self.paths=tuple(self.root/(name+'.json') for name in ('baseline','geometry','science','numerics','environment'))
        for path in self.paths:path.write_text('{}')
        self.arguments=['gas-flow',*[item for name,path in zip(('baseline','geometry','science','numerics','environment'),self.paths,strict=True) for item in ('--'+name,str(path))],
            '--deployment',str(self.root/'deployment.json'),'--workspace',str(self.workspace),
            '--engineering-profile','software','--artifact-root',str(self.selected)]

    def test_cli_and_calculate_pass_the_same_explicit_store_and_scientific_paths(self):
        observed=[]
        context=object()
        product=SimpleNamespace(reference={'kind':'gas_field','scope':'software_dispatch_fixture'})
        def solver(*paths,**options):
            observed.append((paths,options))
            self.assertEqual(options['artifact_store'].root,self.selected.resolve())
            self.assertIs(options['context'],context)
            return product
        with patch('msplatform.execution.context.load_environment',return_value=context),\
             patch('msplatform.applications.comsol_gas_flow.solve_axisymmetric_gas_flow',side_effect=solver),\
             patch('msplatform.storage.ArtifactStore',wraps=ArtifactStore) as constructor,redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(self.arguments),0)
            constructor.assert_called_once_with(self.selected.absolute())
            api_store=ArtifactStore(self.selected)
            direct=calculate(GasFlowRequest(*self.paths),context=context,artifact_store=api_store)
        self.assertIs(direct,product)
        self.assertEqual(len(observed),2)
        self.assertEqual(observed[0][0],observed[1][0])
        self.assertEqual(observed[0][0],self.paths)
        self.assertEqual(observed[0][1]['artifact_store'].root,observed[1][1]['artifact_store'].root)
        self.assertFalse((self.workspace/'store').exists())

    def test_invalid_resume_is_rejected_before_environment_resources_store_compute_or_native(self):
        payloads=[b'{"model":"first","model":"second"}',b'{"nested":{"model":1,"model":2}}',
                  b'[]',b'{"model":NaN}',b'{"model":1e999}',b'{',None]
        for number,payload in enumerate(payloads):
            with self.subTest(payload=payload):
                path=self.root/f'resume_{number}.json'
                if payload is not None:path.write_bytes(payload)
                stderr=io.StringIO()
                with ExitStack() as held:
                    boundaries=[held.enter_context(patch(name,side_effect=AssertionError(name+' must not run'))) for name in (
                        'msplatform.execution.context.load_environment','msplatform.execution.resources.resource_path',
                        'msplatform.storage.ArtifactStore','msplatform.compute.api.calculate',
                        'msplatform.applications.comsol_gas_flow.solve_axisymmetric_gas_flow',
                        'msplatform.execution.run_session.RunSession.run_process')]
                    held.enter_context(redirect_stderr(stderr))
                    with self.assertRaises(SystemExit) as failure:
                        cli.main([*self.arguments,'--resume-reference',str(path)])
                    self.assertEqual(failure.exception.code,2)
                    for boundary in boundaries:boundary.assert_not_called()
                if number==0:self.assertIn("duplicate JSON key 'model'",stderr.getvalue())
                self.assertFalse(self.selected.exists())
                self.assertFalse((self.workspace/'store').exists())

    def test_artifact_root_is_required_instead_of_workspace_default(self):
        arguments=list(self.arguments);position=arguments.index('--artifact-root');del arguments[position:position+2]
        with patch('msplatform.execution.context.load_environment') as environment,\
             patch('msplatform.storage.ArtifactStore') as store,redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaises(SystemExit) as failure:cli.main(arguments)
        self.assertEqual(failure.exception.code,2)
        self.assertIn('--artifact-root',stderr.getvalue())
        environment.assert_not_called();store.assert_not_called()

    def test_valid_resume_object_is_forwarded_without_rewrite_or_legacy_field_translation(self):
        source=self.root/'recorded-reference.json'
        payload=b'\xef\xbb\xbf{"schema_version":1,"model":{"path":"recorded/model.mph"},"note":"frozen"}\n'
        source.write_bytes(payload)
        expected=json.loads(payload.decode('utf-8-sig'))
        with patch('msplatform.execution.context.load_environment',return_value=object()),\
             patch('msplatform.applications.comsol_gas_flow.solve_axisymmetric_gas_flow',return_value=SimpleNamespace(reference={})) as solver,\
             redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main([*self.arguments,'--resume-reference',str(source)]),0)
        self.assertEqual(solver.call_args.kwargs['resume'],expected)
        self.assertEqual(source.read_bytes(),payload)


    def test_sds_api_and_cli_read_ready_asset_without_changing_its_sealed_payload(self):
        from msplatform.inputs.sds_collision_source import SDSCollisionSourceRequest
        from tests.contracts.test_support.dual_cone_current_gas import current_gas_fixture
        from tests.contracts.test_support.dual_cone_transport import CONFIG, write_published_gas_fixture

        for has_sealed_lock in (False, True):
            with self.subTest(has_sealed_lock=has_sealed_lock):
                root = self.root / str(has_sealed_lock)
                root.mkdir()
                store = ArtifactStore(root / "store")
                # The InstalledCore producer uses current_gas_fixture. Preserve
                # that real lock-free fixture for assets sealed before the fix.
                if not has_sealed_lock:
                    fixture = current_gas_fixture(store, cover_transport_domain=True)
                else:
                    with store.inplace_asset("native_stage", "inert-cfd-locked", run_id="inert-cfd-locked") as (_, asset, _, seal):
                        run = asset / "runs" / "inert-cfd-locked"
                        fixture = write_published_gas_fixture(run, cover_transport_domain=True)
                        (run / ".run_terminal_publication.lock").touch()
                        seal()
                reference = fixture["reference"]
                run = Path(reference["manifest"]["path"]).parent

                def snapshot():
                    return {path.relative_to(run).as_posix(): path.read_bytes()
                            for path in run.rglob("*") if path.is_file()}

                sealed = snapshot()
                self.assertEqual(".run_terminal_publication.lock" in sealed, has_sealed_lock)
                ref = root / "reference.json"
                ref.write_text(json.dumps(reference), encoding="utf-8")
                interface = CONFIG / "gas_field_interface.json"
                out = root / "runtime"
                out.mkdir()
                request = SDSCollisionSourceRequest(ref, interface, out)
                source_args = ["--source-reference", str(ref), "--interface", str(interface),
                               "--output-dir", str(out), "--artifact-root", str(store.root)]
                with patch("msplatform.execution.run_session.RunSession.run_process",
                           side_effect=AssertionError("SDS projection started a native process")):
                    first = calculate(request, artifact_store=store)
                    self.assertEqual(snapshot(), sealed)
                    second = calculate(request, artifact_store=ArtifactStore(store.root))
                    self.assertEqual(first, second)
                    self.assertEqual(snapshot(), sealed)
                    with redirect_stdout(io.StringIO()) as stdout:
                        self.assertEqual(cli.main(["sds-collision-source", *source_args]), 0)
                    self.assertEqual(json.loads(stdout.getvalue()), dict(first, manifest=str(first["manifest"])))
                    self.assertEqual(snapshot(), sealed)
                    self.assertEqual(json.loads((out / "gas_field_manifest.json").read_text(encoding="utf-8"))
                                     ["source"]["producer_reference"], reference)

                    csv = fixture["csv_path"]
                    original = csv.read_bytes()
                    csv.write_bytes(bytes([original[0] ^ 1]) + original[1:])
                    with self.assertRaisesRegex(ValueError, "published asset is incomplete or modified"):
                        calculate(request, artifact_store=ArtifactStore(store.root))
                    csv.write_bytes(original)
                    self.assertEqual(snapshot(), sealed)


if __name__=='__main__':unittest.main()

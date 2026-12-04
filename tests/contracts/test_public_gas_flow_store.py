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


if __name__=='__main__':unittest.main()

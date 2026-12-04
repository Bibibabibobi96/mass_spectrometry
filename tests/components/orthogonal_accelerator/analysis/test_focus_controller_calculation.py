from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import oa_focus_controller as app
from msplatform.compute.api import calculate
from msplatform.compute.oa_focus import FocusControllerRequest
from tests.components.orthogonal_accelerator.analysis import test_focus_flight_calculation as fixture


class FocusControllerCalculationTests(unittest.TestCase):
    def setUp(self):fixture.FocusFlightCalculationTests.setUp(self)

    def test_independent_controller_and_explicit_private_runtime_use_same_owner(self):
        stage=dict(limits=dict(transient_run_directory_bytes=100),artifact_retention={})
        for private,mode in ((False,'focus_controller'),(True,'component_focus_pa_build')):
            with self.subTest(private=private),patch.object(app,'read_stage_policy',return_value=(stage,{})),patch.object(app,'run_managed_stage',return_value={'status':'success'}) as submit:
                request=FocusControllerRequest(self.request.campaign,(.25,.25,.1),materialize_private_runtime=private)
                result=calculate(request,context=SimpleNamespace(),artifact_store=self.store,run_id='explicit')
            self.assertEqual(result['status'],'success')
            self.assertIs(submit.call_args.kwargs['artifact_store'],self.store)
            self.assertEqual(submit.call_args.kwargs['descriptor']['mode'],mode)
            self.assertEqual(submit.call_args.kwargs['expected_operation_ids'],['focus_controller'])
        with patch.object(app,'read_stage_policy',return_value=(stage,{})),patch.object(app,'run_managed_stage') as submit,self.assertRaisesRegex(ValueError,'enrolled policy'):
            calculate(request,context=SimpleNamespace(),artifact_store=self.store,run_id='bad',committed_new_bytes=101)
        submit.assert_not_called()

    def test_private_runtime_metadata_survives_execution_alias_removal(self):
        alias=self.root/'alias';canonical=self.root/'canonical'
        for root in (alias,canonical):
            (root/'inputs/runtime').mkdir(parents=True);(root/'results').mkdir()
            (root/'inputs/runtime/orthogonal_accelerator_focus.pa0').write_bytes(b'INERT_NOT_PA')
        generation=self.root/'bank';generation.mkdir();(generation/'focus_manifest.json').write_text('{}')
        def canonical_path(path):return canonical/Path(path).relative_to(alias)
        session=SimpleNamespace(result_dir=alias/'results',artifact_root=self.root/'store',
            canonical_path=canonical_path,declare_file=lambda path,role:path)
        @contextmanager
        def materialize(*args,**kwargs):
            yield dict(controller=dict(path=str(alias/'inputs/runtime/orthogonal_accelerator_focus.pa0')),
                members=[dict(path=str(alias/'inputs/runtime/orthogonal_accelerator_focus.pa0'),bytes=12)])
        result=dict(legacy_cache_key='key',generation_sha256='generation',asset_id='asset',
            asset_directory=str(generation),cache_disposition='miss')
        with patch.object(app,'materialize_focus_runtime',side_effect=materialize):
            app._publish_runtime_projection(session,result=result,plan={},plan_bytes=b'{}',resources={})
        checkpoint=json.loads((alias/'results/accelerator_runtime_checkpoint.json').read_text())
        publication=json.loads((alias/'results/component_focus_pa_result.json').read_text())
        self.assertEqual(checkpoint['directory'],str(canonical/'inputs/runtime'))
        self.assertEqual(publication['runtime_controller_path'],str(canonical/'inputs/runtime/orthogonal_accelerator_focus.pa0'))
        self.assertEqual(publication['runtime_checkpoint_path'],str(canonical/'results/accelerator_runtime_checkpoint.json'))
        self.assertNotIn(str(alias),json.dumps(publication))


if __name__=='__main__':unittest.main()

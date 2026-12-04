"""Inert native command and private-copy checks; no host lease, Store or vendor process."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import oa_focus_controller_worker as worker
from msplatform.adapters.simion.oa_focus_identity import identity
from msplatform.adapters.simion.oa_focus_runtime import copy_focus_runtime
from msplatform.io.file_identity import canonical_json_sha256,file_sha256
from msplatform.io.manifest_records import file_record


class FocusNativeWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.run=self.root/'run';(self.run/'results').mkdir(parents=True)
        self.resources={name:self.root/(name+'.lua') for name in ('builder','exporter','verifier')}
        for name,path in self.resources.items():path.write_text('INERT '+name,encoding='utf8')
        self.plan=dict(role='orthogonal_accelerator_component_focus_pa_plan',electrode_count=4,
            layout=dict(ring_count=0),gem='INERT_GEM',numerical_domain=dict(mesh_mm_per_gu=[1.,1.,1.],
                span_mm=[2.,2.,2.],stored_span_mm=[1.,2.,2.],mirror_axes=['x'],iob_origin_mm=[0.,-1.,0.]))
        self.context=SimpleNamespace(tools={'simion':Path(sys.executable)})
        science=identity(self.plan,self.resources['builder'],self.context.tools['simion'])
        key=canonical_json_sha256(dict(schema_version=1,science=science,
            exporter_sha256=file_sha256(self.resources['exporter']),verifier_sha256=file_sha256(self.resources['verifier'])))
        self.request=dict(parameters=dict(run_directory=str(self.run),log_directory=str(self.run/'logs/focus'),
            execution_directory=str(self.run/'logs/focus/native'),receipt_path=str(self.run/'results/receipt.json'),
            resources={name:str(path) for name,path in self.resources.items()},plan=self.plan,identity=science,
            cache_key=key,disposition='miss',limits={}),inputs=[file_record(p) for p in self.resources.values()])

    def test_exact_native_miss_order_count_and_response_metadata(self):
        calls=[]
        def native(context,**kwargs):
            calls.append(kwargs)
            argv=kwargs['arguments']
            if kwargs['name']=='focus_build':
                raw=Path(argv[5]);outputs=[raw]+[raw.with_suffix('.pa'+str(i)) for i in range(int(argv[6])+1)]
            elif kwargs['name'].startswith('focus_export_'):outputs=[Path(argv[-1])]
            else:outputs=[]
            for path in outputs:path.write_bytes(b'INERT_NOT_PA')
        with patch.object(worker,'inherited_host_token',return_value='explicit-inherited-token'),patch.object(worker,'_run_native',side_effect=native):
            result=worker._worker(self.context,self.request)
        self.assertEqual([row['name'] for row in calls],['focus_build','focus_export_1','focus_export_2','focus_export_3','focus_export_4','focus_verify'])
        self.assertEqual(result['native_count'],6)
        self.assertTrue(all(row['arguments'][:3]==['--nogui','--noprompt','lua'] for row in calls))
        self.assertEqual(calls[-1]['arguments'][-3:],['2','3','3'])
        receipt=self.run/'logs/focus/native/orthogonal_accelerator_focus.standalone_responses.json'
        self.assertTrue(receipt.is_file())
        self.assertEqual(json.loads((self.run/'results/receipt.json').read_text())['native_count'],6)

    def test_hit_has_zero_native_calls_and_missing_lease_fails_before_work(self):
        self.request['parameters']['disposition']='hit'
        with patch.object(worker,'inherited_host_token',return_value='explicit-inherited-token'),patch.object(worker,'_run_native') as native:
            result=worker._worker(self.context,self.request)
        native.assert_not_called();self.assertEqual(result['native_count'],0)
        with patch.object(worker,'inherited_host_token',side_effect=ValueError('missing inherited lease')),patch.object(worker,'_run_native') as native,self.assertRaisesRegex(ValueError,'missing inherited lease'):
            worker._worker(self.context,self.request)
        native.assert_not_called()
        self.assertEqual(json.loads((self.run/'results/receipt.json').read_text())['status'],'failed')

    def test_private_copy_is_bytes_only_with_explicit_accounting(self):
        source=self.root/'source';source.mkdir();inputs=self.run/'inputs';inputs.mkdir()
        original={}
        for i in range(5):
            name=f'orthogonal_accelerator_focus.pa{i}';original[name]=('INERT '+name).encode();(source/name).write_bytes(original[name])
        counts=[];records={}
        session=SimpleNamespace(input_dir=inputs,declare_file=lambda path,role:path,
            add_input=lambda name,value:records.update({name:value}))
        with copy_focus_runtime(session,source_directory=source,electrode_count=4,after_copy=lambda:counts.append(1)) as copied:
            self.assertEqual(len(copied['members']),5)
            for record in copied['members']:
                self.assertEqual(Path(record['path']).read_bytes(),original[Path(record['path']).name])
                self.assertNotIn('source_path',record)
        self.assertEqual(len(counts),5);self.assertEqual(len(records),5)
        for name,value in original.items():self.assertEqual((source/name).read_bytes(),value)

    def test_worker_entry_is_application_owned_without_adapter_alias(self):
        self.assertEqual(worker.__name__, "msplatform.applications.oa_focus_controller_worker")
        self.assertIsNone(importlib.util.find_spec("msplatform.adapters.simion.oa_focus_controller"))

    def test_retired_backend_worker_and_identity_are_absent(self):
        self.assertIsNone(importlib.util.find_spec('msplatform.backends.simion.oa_focus_controller_store'))
        self.assertIsNone(importlib.util.find_spec('msplatform.backends.simion.oa_focus_identity'))


if __name__=='__main__':unittest.main()

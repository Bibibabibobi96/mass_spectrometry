"""Finite selection and real ordinary Store writes with explicit software admissions.

These admission fixtures authenticate tiny Store records. They do not claim a
native Stage, stopped native writer, OA provider qualification or solver result.
"""
from __future__ import annotations
from contextlib import contextmanager, ExitStack
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import mr_condition_grid as app
from msplatform.components.multi_reflection_tof.condition_grid import condition_points, condition_attempt_id
from msplatform.inputs.mr_condition_grid import MrConditionGridRequest
from msplatform.execution.owner import managed_native_store, store_growth_accountant
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.storage import ArtifactStore


class SoftwareSession:
    def __init__(self,work):
        self.input_dir=work/'inputs';self.input_dir.mkdir()
        self.result_dir=work/'results';self.result_dir.mkdir()
        self.context=object();self.roles={};self.inputs={}
    def declare_file(self,path,role):
        self.roles[str(path)]=role
        return path
    def add_input(self,name,record):self.inputs[name]=record


class MrConditionGridTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.store=ArtifactStore(self.root/'store',safety_bytes=0,high_water_bytes=50_000_000,low_water_bytes=40_000_000)
        self.author=self.root/'grid.json'
        self.author.write_text(json.dumps(dict(schema_version=1,role='mr_condition_grid_input',conditions=[
            {'K':25.5,'accelerator_y':-50.},{'K':24.5,'accelerator_y':-50.},{'K':25.5,'accelerator_y':-55.}])))
        self.context=self.root/'context.json';self.context.write_text('{"relative_source":"kept_relative.json"}')
        self.plan=self.root/'composition_plan.json';self.plan.write_text('{"software_fixture":true}')
        self.calls=[];self.conditions={};self.providers={};self.statuses={};self.resumes=[]
        self.fail_admission=False;self.previous=None
        self.admission=app.MrConditionAdmissions(self.initial,self.checkpoint,self.provider,self.condition,self.resume)
        self.request=MrConditionGridRequest(self.author,self.context,self.plan,'20261203_120000')

    def tiny_run(self,document):
        run,work=self.store.begin_run()
        with self.store.run_writer(run):
            self.store.mark_running(run)
            result=work/'fact.json';result.write_text(json.dumps(document))
            _,root=self.store.publish_run(work,run_id=run)
        return root,file_record(root/'run_manifest.json','required_evidence'),file_record(root/'fact.json','required_evidence')

    def provider_fact(self,k):
        if k not in self.providers:
            _,manifest,receipt=self.tiny_run(dict(role='software_provider_fact',K=k))
            self.providers[k]=app.MrProviderReuse(k,manifest,receipt,1.,2.)
        return self.providers[k]

    @contextmanager
    def initial(self,request,points):
        yield app.MrGridReuse()

    @contextmanager
    def checkpoint(self,record,request,records):
        # Real ordinary Store publication and member binding; no native authority.
        manifest=record['manifest'];record=record['checkpoint']
        root=Path(manifest['path']).parent
        with guarded_input_records((manifest,record)):
            doc=json.loads((root/'run_manifest.json').read_text())
            name=Path(record['path']).relative_to(root).as_posix()
            self.assertEqual(doc['files'][name]['sha256'].lower(),record['sha256'].lower())
            self.assertEqual(self.store.inspect_run(doc['run_id']),root)
            yield json.loads(Path(record['path']).read_text())

    @contextmanager
    def provider(self,point,entry):
        with guarded_input_records((entry.manifest,entry.runtime_receipt)):
            self.assertEqual(entry,self.providers[point.K])
            self.assertEqual(json.loads(Path(entry.runtime_receipt['path']).read_text())['K'],point.K)
            yield entry

    @contextmanager
    def condition(self,point,record,expected_run_id):
        entry=self.conditions[record['path']]
        if self.fail_admission:raise ValueError('explicit software evidence refusal')
        with guarded_input_records((record,entry['fact'])):
            doc=json.loads(Path(entry['fact']['path']).read_text())
            self.assertEqual(doc['run_id'],expected_run_id)
            self.assertEqual((doc['K'],doc['accelerator_y']),(point.K,point.accelerator_y))
            root=Path(record['path']).parent
            manifest=json.loads(Path(record['path']).read_text())
            self.assertEqual(self.store.inspect_run(manifest['run_id']),root)
            status=doc['status'];outcome=doc['workflow_outcome']
            packet=dict(row=dict(ordinal=len(self.calls),K=point.K,accelerator_y_mm=point.accelerator_y,
                workflow_outcome=outcome,condition_run_manifest=record['path'],evaluation_run_manifest=None),
                baseline=None,focused=None)
            yield app.MrConditionTerminal(expected_run_id,record,status,outcome,entry['provider'],packet)

    @contextmanager
    def resume(self,point,prior):
        self.resumes.append(dict(prior))
        # Four named records, each held; this is a toy complete software lineage.
        record=prior['run_manifest']
        with guarded_input_records((record,)):
            yield app.MrConditionResume(record,record,record,record,record)

    def owner(self,invocation,*,context,artifact_store):
        self.assertIs(artifact_store,self.store)
        self.assertEqual(invocation.context_path,self.context)
        self.assertTrue(invocation.condition_input_path.is_file())
        self.calls.append(invocation)
        status=self.statuses.get(len(self.calls),'success')
        outcome='warning_fixture__continue_parameter_scan' if status=='warning' else 'within_tolerance' if status=='success' else None
        if status=='warning':status='success'
        provider=invocation.provider_reuse or self.provider_fact(invocation.point.K)
        _,manifest,fact=self.tiny_run(dict(role='software_condition_fact',run_id=invocation.run_id,
            K=invocation.point.K,accelerator_y=invocation.point.accelerator_y,status=status,workflow_outcome=outcome))
        self.conditions[manifest['path']]=dict(provider=provider,fact=fact)
        return dict(status=status,manifest=manifest,run_directory=str(Path(manifest['path']).parent))

    def run_grid(self,request=None):
        run,work=self.store.begin_run()
        with self.store.run_writer(run),self.store.reserve(5_000_000) as reservation,ExitStack() as lifetime:
            self.store.mark_running(run)
            session=SoftwareSession(work)
            with managed_native_store(self.store,task_key='software-fixture-only',lifetime=lifetime,
                    account=store_growth_accountant(self.store,reservation,5_000_000,work)):
                result=app.evaluate_condition_grid(session,request or self.request,artifact_store=self.store,
                                                  condition_owner=self.owner,admission=self.admission)
            _,root=self.store.publish_run(work,run_id=run)
        return result,root,session

    def test_strict_named_author_and_original_distinct_attempt_id_math(self):
        doc=json.loads(self.author.read_text());points=condition_points(doc)
        self.assertEqual([(p.K,p.accelerator_y) for p in points],[(25.5,-50.),(24.5,-50.),(25.5,-55.)])
        ids=[condition_attempt_id('20261203_120000',index=i,count=3,attempt=a) for a in (1,2,3) for i in range(3)]
        self.assertEqual(len(set(ids)),9)
        self.assertTrue(ids[3].startswith('20261203_120003__'))
        for bad in ([{'K':25.5,'accelerator_y':-50}],dict(doc,schema_version=True),dict(doc,conditions=[{'K':True,'accelerator_y':0}]),dict(doc,conditions=[{'K':float('nan'),'accelerator_y':0}])):
            with self.assertRaises(ValueError):condition_points(bad)

    def test_real_ordinary_store_writes_order_warning_and_same_k_reuse(self):
        self.statuses={2:'warning'}
        result,root,session=self.run_grid()
        self.assertEqual(result['status'],'success');self.assertEqual(len(self.calls),3)
        self.assertIsNone(self.calls[0].provider_reuse)
        self.assertEqual(self.calls[2].provider_reuse,self.providers[25.5])
        self.assertEqual(len(self.providers),2)
        state=json.loads((root/'results/condition_grid_checkpoint.json').read_text())
        self.assertEqual([r['terminal_state'] for r in state['conditions']],['success','warning','success'])
        self.assertTrue(all(role=='required_evidence' for role in session.roles.values()))
        self.assertEqual(json.loads((root/'inputs/condition_001.json').read_text())['role'],'mr_condition_input')
        report=json.loads((root/'results/condition_grid_comparison.json').read_text())
        self.assertEqual((report['schema_version'],report['role']),(1,'mr_condition_grid_comparison'))
        self.assertEqual(len(report['conditions']),3)
        self.assertEqual(self.context.read_bytes(),b'{"relative_source":"kept_relative.json"}')

    def test_failure_and_explicit_admission_refusal_never_dispatch_successor(self):
        self.statuses={1:'failed'}
        result,root,_=self.run_grid()
        self.assertEqual(result['status'],'failed');self.assertEqual(len(self.calls),1)
        self.assertEqual(json.loads((root/'results/condition_grid_checkpoint.json').read_text())['conditions'][0]['terminal_state'],'failed')
        self.calls=[];self.fail_admission=True
        with self.assertRaisesRegex(ValueError,'evidence refusal'):self.run_grid()
        self.assertEqual(len(self.calls),1)

    def test_nonterminal_resume_uses_new_identity_and_completed_prefix_is_revalidated(self):
        self.statuses={2:'interrupted'}
        first,root,_=self.run_grid();self.previous=root
        self.assertEqual(first['status'],'checkpoint')
        record=file_record(root/'results/condition_grid_checkpoint.json','required_evidence')
        previous_ids=[c.run_id for c in self.calls]
        request=MrConditionGridRequest(self.author,self.context,self.plan,self.request.origin,prior_checkpoint_record={'manifest':file_record(root/'run_manifest.json','required_evidence'),'checkpoint':record})
        self.statuses={}
        second,_,_=self.run_grid(request)
        self.assertEqual(second['status'],'success');self.assertEqual(len(self.calls),4)
        self.assertNotEqual(self.calls[2].run_id,previous_ids[1])
        self.assertTrue(self.calls[2].run_id.startswith('20261203_120004__'))
        self.assertIsInstance(self.calls[2].resume,app.MrConditionResume)
        self.assertEqual(len(self.resumes),1)

    def test_completed_grid_reopens_all_units_without_new_child_and_keeps_original_ordinals(self):
        _,root,_=self.run_grid();self.previous=root
        record=file_record(root/'results/condition_grid_checkpoint.json','required_evidence')
        request=MrConditionGridRequest(self.author,self.context,self.plan,self.request.origin,prior_checkpoint_record={'manifest':file_record(root/'run_manifest.json','required_evidence'),'checkpoint':record})
        result,new_root,session=self.run_grid(request)
        self.assertIn('condition_grid_prior_manifest',session.inputs)
        self.assertIn('condition_grid_prior_checkpoint',session.inputs)
        checkpoint=json.loads((new_root/'results/condition_grid_checkpoint.json').read_text())
        self.assertEqual(checkpoint['prior_checkpoint']['checkpoint'],record)
        self.assertEqual(len(self.calls),3)
        self.assertEqual(result['status'],'success')
        report=json.loads((new_root/'results/condition_grid_comparison.json').read_text())
        self.assertEqual([row['ordinal'] for row in report['conditions']],[1,2,3])

    def test_missing_same_store_and_legacy_checkpoint_are_not_execution_options(self):
        with self.assertRaisesRegex(ValueError,'same Store'):
            app.evaluate_condition_grid(SimpleNamespace(),self.request,artifact_store=self.store,
                                        condition_owner=self.owner,admission=self.admission)
        self.statuses={1:'interrupted'}
        _,root,_=self.run_grid();self.previous=root
        record=file_record(root/'results/condition_grid_checkpoint.json','required_evidence')
        bad=json.loads(Path(record['path']).read_text());bad['schema_version']=1
        with patch.object(app,'_checkpoint_state',wraps=app._checkpoint_state):
            @contextmanager
            def old(*_):yield bad
            callbacks=app.MrConditionAdmissions(self.initial,old,self.provider,self.condition,self.resume)
            with patch.object(self,'admission',callbacks):
                with self.assertRaisesRegex(ValueError,'matching authenticated current'):
                    self.run_grid(MrConditionGridRequest(self.author,self.context,self.plan,self.request.origin,prior_checkpoint_record={'manifest':file_record(root/'run_manifest.json','required_evidence'),'checkpoint':record}))
        self.assertEqual(len(self.calls),1)


if __name__=='__main__':unittest.main()

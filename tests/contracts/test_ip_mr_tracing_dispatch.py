"""Focused actual execute_tracing dispatch with explicit source/owner doubles."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import simion_tracing_execution as subject
from msplatform.applications import tracing_field_binding as bindings
from msplatform.adapters.simion import model_types as artifacts_module
from msplatform.results import artifacts as results_module

class Session:
    def run_process(self, *, immutable_input_records):
        raise AssertionError('dispatch test must not start a process')

class SampledTracingDispatchTests(unittest.TestCase):
    def test_actual_dispatch_and_mismatches(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'model.json';path.write_text('{}',encoding='utf8')
            model=object();clock={'clock_epoch_id':'epoch','authority_sha256':'a'*64}
            doc={'model_identity_sha256':'b'*64,'drive':{'clock':clock}}
            meta=dict(backend='simion',field_status='available',source_status='not_requested',
                field_representation='assembly_sampled_basis_with_collision_geometry',
                model_identity_sha256=doc['model_identity_sha256'],clock=clock)
            source=SimpleNamespace(kind='field_bundle',metadata=meta,data_path=lambda name:path)
            geometry=SimpleNamespace(frontend_geometry={'role':'simion_ip_mr_complete_geometry'})
            marker=object();particles={'original':'cohort'};propagation={'scope':'continuous_assembly'}
            observations={'plane_observations':[]};numerics={'unchanged':True};hs1={'explicit':'gas'}
            def call(**changes):
                options=dict(fields_reference={'manifest':'fixture'},particles=particles,propagation=propagation,
                    observations=observations,numerics=numerics,limits={},hs1_request=hs1,ip_mr_field_binding=binder)
                options.update(changes);return subject.execute_tracing(Session(),**options)
            with patch.object(results_module,'open_artifact',return_value=source),\
                 patch.object(artifacts_module,'CompiledPreparedModel',return_value=model),\
                 patch.object(subject,'require_prepared_model',return_value=doc),\
                 patch.object(subject,'model_geometry',return_value=geometry),\
                 patch.object(bindings,'bind_ip_mr_tracing_fields',return_value={'source':source,'model':model,'document':doc}) as binder,\
                 patch.object(subject,'_execute_tracing_bound_source',return_value=marker) as run:
                self.assertIs(call(),marker)
                binder.assert_called_once()
                self.assertIs(binder.call_args.kwargs['source'], source)
                self.assertIs(binder.call_args.kwargs['model'], model)
                self.assertIs(binder.call_args.kwargs['document'], doc)
                with self.assertRaisesRegex(ValueError, 'explicit application admission callback'):
                    call(ip_mr_field_binding=None)
                kw=run.call_args.kwargs
                self.assertIs(kw['source'],source);self.assertIs(kw['model'],model)
                self.assertIs(kw['particles'],particles);self.assertIs(kw['propagation'],propagation)
                self.assertIs(kw['observations'],observations);self.assertIs(kw['hs1_request'],hs1)
                with self.assertRaisesRegex(ValueError,'already owns'):
                    call(scalar_field_basis={'unexpected':'override'})
                geometry.frontend_geometry['role']='simion_rf_ip_geometry'
                with self.assertRaisesRegex(ValueError,'matching complete geometry'):call()
                geometry.frontend_geometry['role']='simion_ip_mr_complete_geometry'
                meta['field_representation']='wrong'
                with self.assertRaisesRegex(ValueError,'published sampled FieldBundle'):call()
                meta['field_representation']='assembly_sampled_basis_with_collision_geometry';meta['clock']={}
                with self.assertRaisesRegex(ValueError,'model/clock identity'):call()
                self.assertEqual(run.call_count,1)

"""Ordinary Store seals and explicit native-guard/mirror software seams only."""
from contextlib import contextmanager
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from uuid import uuid4

from msplatform.applications import mr_condition_terminal as terminal
from msplatform.components.multi_reflection_tof.condition_grid import MrConditionPoint
from msplatform.components.multi_reflection_tof.fixed_mirror_stripe_operating_point import load_fixed_mirror_stripe_operating_point
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.storage import ArtifactStore

SCIENCE='fixed_grid_native_mirror_exact_K_slow_energy_and_spatial_return_inverse_complete'
CONFIG=Path(__file__).parents[2]/'src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json'


class MrReusableStripeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.store=ArtifactStore(self.root/'store',safety_bytes=0,high_water_bytes=50_000_000,low_water_bytes=40_000_000)
        self.document=json.loads(CONFIG.read_text(encoding='utf-8-sig'))
        self.point=MrConditionPoint(self.document['nominal']['target_drift_period_ratio'],
            self.document['accelerator']['focus_y_anchor']['project_y_mm'])
        self.mirror=SimpleNamespace(nominal_energy_per_charge_v=1000.,nominal_reduced_period_mm_per_sqrt_v=12.,
            nominal_axial_width_w_mm=20.,design=SimpleNamespace(electrode_voltages_v=(0.,1.,2.,3.,4.)),contract=self.document)

    def stage(self,*,scientific_status=SCIENCE,status='success',summary_status=None,old_author=False,bad_slow=False,bad_fixed_source=False,old_name=False,mixed_names=False):
        run_id='software-'+uuid4().hex
        with self.store.inplace_asset('native_stage','stripe-software:'+run_id,run_id=run_id) as (_,asset,_,seal):
            run=asset/'runs'/run_id;(run/'inputs').mkdir(parents=True);(run/'results').mkdir()
            contract=run/'inputs'/('simion_candidate_two_zone.json' if old_name else 'mr_physical_model_v2.json')
            doc=dict(self.document,schema_version=1) if old_author else self.document
            contract.write_text(json.dumps(doc),encoding='utf-8')
            inputs={'downstream_contract' if old_name else 'physical_model':file_record(contract,'required_evidence')}
            if mixed_names:
                legacy=run/'inputs'/'simion_candidate_two_zone.json'
                legacy.write_bytes(contract.read_bytes())
                inputs['recorded_name']=file_record(legacy,'required_evidence')
            config=run/'inputs/mirror_run_config.json';config.write_text('{"software_fact":true}',encoding='utf-8')
            facts=[]
            for name in ('fixed_grid_voltage_point.json','mirror_real_field_period_comparison.json',
                         'native_transverse_l1.json','native_transverse_l1_probe_contract.json'):
                path=run/'inputs'/name
                value={'software_fact':True}
                if name=='fixed_grid_voltage_point.json':
                    value['source_contract_sha256']='0'*64 if bad_fixed_source else file_record(contract)['sha256']
                path.write_text(json.dumps(value),encoding='utf-8');facts.append(file_record(path,'required_evidence'))
            parent=run/'inputs/parent_fixed_grid_run_manifest.json';parent.write_text(json.dumps(dict(
                run_id='software-mirror',run_config=file_record(config,'required_evidence'),outputs=facts)),encoding='utf-8')
            materialized=dict(stripe_biases_v=[1.,2.],source_slow_energy_per_charge_v=5.,
                axial_energy_per_charge_v=1000.,continuous_oscillation_count=self.point.K)
            summary=dict(schema_version=3,role='mrtof_dual_stripe_paper_theory_instance_specific_operating_seed_family',
                status=summary_status or status,run_id=run_id,fixed_grid_manifest_sha256=file_record(parent)['sha256'],
                selected_seed=dict(selected_axial_energy_per_charge_v=1000.,selected_exact_K_slow_energy_per_charge_v=6. if bad_slow else 5.,
                    target_drift_period_ratio=self.point.K,predicted_continuous_oscillation_count=self.point.K,
                    stripe_biases_v=[1.,2.],native_spatial_return_materialization=materialized))
            if scientific_status is not None:summary['scientific_status']=scientific_status
            output=run/'summary.json';output.write_text(json.dumps(summary),encoding='utf-8')
            manifest=dict(schema_version=2,project='multi_reflection_tof',mode='dual_stripe_fixed_grid_native_downstream_seed',
                status=status,run_id=run_id,run_config=file_record(config,'required_evidence'),
                inputs=dict(parent_fixed_grid_run_manifest=file_record(parent,'required_evidence'),**inputs),
                outputs=[file_record(output,'required_evidence')])
            path=run/'run_manifest.json';path.write_text(json.dumps(manifest),encoding='utf-8');seal()
        return file_record(path,'required_evidence')

    @contextmanager
    def software_guard(self,store,record):
        # Real Store catalog/seal checks are performed by the production holder.
        # This seam supplies no native qualification: only exact held tiny facts.
        path=Path(record['path']);manifest=json.loads(path.read_text(encoding='utf-8-sig'))
        records=[record,*manifest['inputs'].values(),*manifest['outputs']]
        with guarded_input_records(records):
            def hold(selected,**_):
                for value in selected:self.assertIn(value,records)
            yield manifest,hold

    @contextmanager
    def selected(self,record,point=None):
        with patch.object(terminal,'guard_ready_store_evidence',side_effect=self.software_guard),\
             patch.object(terminal,'load_fixed_grid_mirror_point',return_value=self.mirror):
            with terminal.hold_reusable_stripe(self.store,point or self.point,record) as value:yield value

    def test_current_normalized_execution_reads_explicit_science_and_contract_anchor(self):
        record=self.stage();before=Path(record['path']).read_bytes()
        with self.selected(record) as value:
            self.assertEqual(value.slow_energy_per_charge_v,5.)
            self.assertEqual(value.target_period_ratio,self.point.K)
            self.assertEqual(value.stripe_biases_v,(1.,2.))
            self.assertIs(value.mirror_design,self.mirror.design)
        self.assertEqual(Path(record['path']).read_bytes(),before)
        self.assertNotEqual(self.document['accelerator']['focus_project_position_mm'][1],self.point.accelerator_y)

    def test_current_missing_or_wrong_science_never_falls_back_to_execution_status(self):
        for science in (None,'success','obsolete_complete'):
            with self.subTest(science=science):
                with self.assertRaises(ValueError):
                    with self.selected(self.stage(scientific_status=science)):pass

    def test_wrong_k_y_current_author_and_slow_energy_are_refused(self):
        record=self.stage()
        for point in (MrConditionPoint(self.point.K+1,self.point.accelerator_y),
                      MrConditionPoint(self.point.K,self.point.accelerator_y+1)):
            with self.assertRaises(ValueError):
                with self.selected(record,point):pass
        for options in ({'old_author':True},{'bad_slow':True},{'bad_fixed_source':True}):
            with self.assertRaises(ValueError):
                with self.selected(self.stage(**options)):pass

    def test_foreign_store_and_changed_summary_are_refused(self):
        record=self.stage()
        foreign=ArtifactStore(self.root/'foreign',safety_bytes=0)
        with self.assertRaises(ValueError):
            with terminal.hold_reusable_stripe(foreign,self.point,record):pass
        summary=Path(record['path']).parent/'summary.json';summary.write_text('{}',encoding='utf-8')
        with self.assertRaisesRegex((AssertionError, ValueError), "byte count"):
            with self.selected(record):pass

    def test_both_readers_admit_only_the_same_current_model_member(self):
        module='msplatform.components.multi_reflection_tof.fixed_mirror_stripe_operating_point'
        current=self.stage()
        with patch(module+'.load_fixed_grid_mirror_point',return_value=self.mirror) as load_mirror:
            path=Path(current['path'])
            self.assertEqual(load_fixed_mirror_stripe_operating_point(path).slow_energy_per_charge_v,5.)
            self.assertEqual(load_mirror.call_args.args[1],path.parent/'inputs/mr_physical_model_v2.json')
            with self.assertRaises(ValueError):
                load_fixed_mirror_stripe_operating_point(path,historical=True)
        for options in ({'old_name':True},{'mixed_names':True}):
            with self.subTest(options=options):
                record=self.stage(**options)
                with self.assertRaises(ValueError):
                    with self.selected(record):pass
                with patch(module+'.load_fixed_grid_mirror_point') as load_mirror:
                    with self.assertRaises(ValueError):
                        load_fixed_mirror_stripe_operating_point(Path(record['path']))
                    load_mirror.assert_not_called()

    def test_historical_reader_keeps_original_status_and_new_store_state_is_not_upgraded(self):
        old=self.stage(summary_status=SCIENCE,scientific_status=None,old_name=True,old_author=True)
        before={file:file.read_bytes() for file in Path(old['path']).parent.rglob('*') if file.is_file()}
        with patch('msplatform.components.multi_reflection_tof.fixed_mirror_stripe_operating_point.load_fixed_grid_mirror_point',return_value=self.mirror):
            value=load_fixed_mirror_stripe_operating_point(Path(old['path']),historical=True)
        self.assertEqual(value.slow_energy_per_charge_v,5.)
        self.assertEqual({file:file.read_bytes() for file in before},before)
        with self.assertRaises(ValueError):
            with self.selected(old):pass


if __name__=='__main__':unittest.main()

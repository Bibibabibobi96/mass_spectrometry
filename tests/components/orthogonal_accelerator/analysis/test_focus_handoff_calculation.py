from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from msplatform.applications import oa_focus_handoff as app
from msplatform.applications.oa_mr_runtime import _private_runtime_record
from msplatform.assembly.models.oa_mr import project_accepted_focus_to_mr,FocusHandoffError
from msplatform.compute.api import calculate
from msplatform.compute.oa_focus import FocusMrHandoffRequest
from msplatform.io.manifest_records import file_record
from tests.components.orthogonal_accelerator.analysis import test_focus_adjustment_calculation as fixture


class FocusHandoffCalculationTests(unittest.TestCase):
    flight=fixture.FocusAdjustmentCalculationTests.flight

    def setUp(self):
        fixture.FocusAdjustmentCalculationTests.setUp(self)
        witness=json.loads((Path(__file__).parent/'fixtures/oa_focus_mr_retired_witness.json').read_text(encoding='utf8'))
        self.witness=witness
        parent=Path(self.base.pa_build_manifest['path']);manifest=app._read(parent)
        result_path=parent.parent/'results/component_focus_pa_result.json';result=app._read(result_path)
        generation=self.root/'asset';generation.mkdir();(generation/'focus_manifest.json').write_text('{}')
        result.update(store_asset_id='asset',store_root=str(self.store.root),generation_directory=str(generation),
            store_response_bank_manifest=file_record(generation/'focus_manifest.json'))
        fixture.write(result_path,result)
        checkpoint_path=Path(result['runtime_checkpoint_path']);checkpoint=app._read(checkpoint_path)
        checkpoint.update(role='orthogonal_accelerator_shared_runtime_checkpoint',status='prepared',
            controller_refine='solutions={0}',response_refine_performed=False,published_native_members_opened=False)
        fixture.write(checkpoint_path,checkpoint)
        manifest['outputs']=[file_record(Path(r['path'])) for r in manifest['outputs']]
        fixture.write(parent,manifest)
        self.base=replace(self.base,pa_build_manifest=file_record(parent))
        self.initial=self.flight('accepted',Path(self.base.campaign['path']),axial=0.01,accepted=True)
        accepted=Path(self.initial['manifest']['path']);accepted_manifest=app._read(accepted)
        analysis_path=accepted.parent/'results/focus_analysis.json'
        analysis=json.loads(json.dumps(witness['analysis']))
        target=app._read(parent.parent/'results/component_focus_pa_plan.json')['theory_seed']['nominal_energy_per_charge_v']
        analysis['exit_energy_assessment']['target_axial_energy_per_charge_v']=target
        fixture.write(analysis_path,analysis)
        accepted_manifest['outputs']=[file_record(analysis_path)];fixture.write(accepted,accepted_manifest)
        self.request=FocusMrHandoffRequest(self.base.pa_build_manifest,self.base.runtime_controller,
            self.base.campaign,self.base.release_spec,file_record(accepted))
        self.store.claim=lambda asset_id:nullcontext(generation)
        self.bank=dict(generation_directory=str(generation),store_asset_id='asset',response_ids=list(range(1,20)),published_native_members_opened=False)
        self.result=result

    def test_coupled_science_matches_original_projection_exactly(self):
        w=self.witness
        self.assertEqual(project_accepted_focus_to_mr(w['campaign'],w['plan'],w['analysis']),w['mrtof_projection'])
        for field in ('slow_energy_passed','axial_energy_passed','transverse_energy_passed','transverse_velocity_bias_passed'):
            value=json.loads(json.dumps(w['analysis']));value['exit_energy_assessment']['cohort'][field]=False
            with self.subTest(field=field),self.assertRaises(FocusHandoffError):
                project_accepted_focus_to_mr(w['campaign'],w['plan'],value)
        invalid=json.loads(json.dumps(w['analysis']));invalid['exit_energy_assessment']['target_axial_energy_per_charge_v']=float('nan')
        with self.assertRaisesRegex(FocusHandoffError,'non-finite'):project_accepted_focus_to_mr(w['campaign'],w['plan'],invalid)

    def test_public_handoff_only_submits_small_scientific_publication(self):
        with patch.object(app,'store_manifest_asset',return_value='inert-claimed-stage'),patch.object(app,'_store_response_bank_record',return_value=(self.bank,Path(self.result['store_response_bank_manifest']['path']))),patch.object(app,'run_managed_stage',return_value={'status':'success'}) as submit:
            result=calculate(self.request,context=self.context,artifact_store=self.store,run_id='explicit-handoff')
        self.assertEqual(result['status'],'success')
        args=submit.call_args.kwargs
        self.assertIs(args['artifact_store'],self.store)
        self.assertEqual(args['descriptor']['mode'],'component_focus_mr_handoff')
        self.assertEqual(args['expected_operation_ids'],[])
        value=args['action'].keywords['value']
        self.assertNotIn('provider_workflow_receipt',value)
        self.assertEqual(value['accepted_flight_manifest']['path'],self.request.accepted_flight_manifest['path'])
        self.assertEqual(value['standalone_response_bank'],self.bank)
        self.assertEqual(value['mrtof_projection']['accepted_release']['mass_th'],app._read(Path(self.base.release_spec['path']))['species']['mass_amu'])

    def test_failed_or_wrong_store_source_refuses_before_publication(self):
        parent=Path(self.request.pa_build_manifest['path']);manifest=app._read(parent)
        result_path=parent.parent/'results/component_focus_pa_result.json';result=app._read(result_path)
        result['store_root']=str(self.root/'other-store');fixture.write(result_path,result)
        manifest['outputs']=[file_record(Path(r['path'])) for r in manifest['outputs']];fixture.write(parent,manifest)
        request=replace(self.request,pa_build_manifest=file_record(parent))
        # Rebind selected source to that exact wrong-store PA identity so refusal is the owner, not stale hash.
        selected=Path(request.accepted_flight_manifest['path']);source=app._read(selected)
        source['inputs']['focus_pa_producer_manifest']=request.pa_build_manifest;fixture.write(selected,source)
        request=replace(request,accepted_flight_manifest=file_record(selected))
        with patch.object(app,'store_manifest_asset',return_value='inert-claimed-stage'),patch.object(app,'run_managed_stage') as submit,self.assertRaisesRegex(FocusHandoffError,'current Store'):
            calculate(request,context=self.context,artifact_store=self.store,run_id='refused')
        submit.assert_not_called()

    def test_flat_historical_sources_are_not_current_native_handoff_authority(self):
        with patch.object(app,'run_managed_stage') as submit,self.assertRaisesRegex(FocusHandoffError,'current Store-owned'):
            calculate(self.request,context=self.context,artifact_store=self.store,run_id='refused-flat-history')
        submit.assert_not_called()

    def test_private_metadata_never_reads_or_hashes_pa_payloads(self):
        original=Path.read_bytes
        def refuse(path):
            if '.pa' in path.name:raise AssertionError('native PA payload opened')
            return original(path)
        with patch.object(Path,'read_bytes',refuse):
            metadata=_private_runtime_record(self.result,self.result['cache_key'],self.result['generation_sha256'],19)
        self.assertEqual(metadata['controller_path'],str(self.base.runtime_controller))


if __name__=='__main__':unittest.main()

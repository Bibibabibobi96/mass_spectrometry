"""Store source identity and lifetime for the RF saved-field entry point."""
import csv
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from msplatform.execution.manifest_publication import build_run_manifest
from msplatform.execution.native_artifact_controls import current_native_artifact_scope
from msplatform.io.manifest_records import file_record
from msplatform.storage.store import ArtifactStore
from msplatform.applications.rf_stationary import saved_comsol, simion_samples


class SavedStoreSourceTests(unittest.TestCase):
    def test_published_rf_stationary_tables_validate_and_compare_without_tools(self):
        from msplatform.applications import rf_stationary, rf_stationary_samples
        from msplatform.cli import main
        from msplatform.components.rf_multipole import stationary_field_sampling as sampling
        from msplatform.contracts.rf_stationary_samples import FIELD_CASES, FIELD_OUTPUT_COLUMNS
        from tests.components.rf_multipole_ion_optics.domain.test_stationary_field_sampling import _resolved_design, _sampling_plan

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            design, plan = _resolved_design(), _sampling_plan()
            points = sampling.generate_stationary_field_sample_rows(design, plan)
            point_file = root/'points.csv'
            sampling.write_stationary_field_sample_csv(points, point_file)
            authority = root/'authority.json'
            authority.write_text(json.dumps(sampling.build_stationary_sampling_authority(design, plan, points,
                points_path=point_file, source_id='inert-table')), encoding='utf-8')
            samples = root/'samples.csv'
            with samples.open('w', newline='', encoding='utf-8') as stream:
                writer = csv.DictWriter(stream, fieldnames=FIELD_OUTPUT_COLUMNS)
                writer.writeheader()
                writer.writerows(dict(point, field_case=case, potential_V=1., Ex_V_per_m=2., Ey_V_per_m=3., Ez_V_per_m=4.)
                    for case in FIELD_CASES for point in points)
            index = root/'stationary_field_sample_validation.json'
            table = rf_stationary_samples.write_validation(authority, samples, index)
            original = {path:path.read_bytes() for path in (index,table)}
            with patch.object(rf_stationary,'_require_comsol_tools',side_effect=AssertionError('cold read must not probe')), \
                    patch('shutil.which',side_effect=AssertionError('cold read must not discover an executable')), \
                    patch('subprocess.Popen',side_effect=AssertionError('cold read must not launch')):
                validate = root/'validated.json'
                compare = root/'compared.json'
                self.assertEqual(main(['rf-stationary','validate','--input',str(index),'--output',str(validate)]),0)
                self.assertEqual(main(['rf-stationary','compare','--reference',str(index),'--candidate',str(index),
                    '--output',str(compare)]),0)
                report = json.loads(validate.read_text(encoding='utf-8'))
                self.assertEqual(report['point_count'],len(points))
                self.assertEqual(report['row_count'],2*len(points))
                self.assertEqual(json.loads(compare.read_text(encoding='utf-8'))['status'],'INCONCLUSIVE_DIAGNOSTIC_ONLY')
            self.assertEqual(original,{path:path.read_bytes() for path in original})

    def test_simion_controller_must_be_exact_source_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store=ArtifactStore(root/'store')
            with store.inplace_asset('native_stage','simion-source') as (identity,asset,_,seal):
                run=asset/'runs'/'20261127_120000__sim__simion__rf-parent'
                (run/'results').mkdir(parents=True)
                controller=run/'results'/'controller.pa';controller.write_bytes(b'inert pa')
                config=run/'run_config.json';config.write_text(json.dumps({'schema_version':1,'run_id':run.name,
                    'project':'rf_multipole_ion_optics','mode':'resolved_design_transport','inputs':{}}),encoding='utf-8')
                manifest=run/'run_manifest.json';manifest.write_text(json.dumps(build_run_manifest(config,'success',output_paths=[controller])),encoding='utf-8')
                seal()
            budget=root/'budget.json';budget.write_text('{}',encoding='utf-8')
            plan=root/'plan.json';plan.write_text('{}',encoding='utf-8')
            design=root/'design.json';design.write_text('{}',encoding='utf-8')
            request=root/'request.json'
            data={'schema_version':1,'role':'multipole_stationary_simion_sampling_request',
                'resolved_design':str(design),'sampling_plan':str(plan),'controller_pa':str(controller),
                'producer_manifest':str(manifest),'origin_mm':[0,0,0],'cell_mm':[1,1,1],
                'electrode_ids_by_group':{'1':[1],'2':[2]}}
            request.write_text(json.dumps(data),encoding='utf-8')
            def produce(**_):
                store.collect(10**6)
                self.assertTrue(controller.is_file())
                work=current_native_artifact_scope()['work_directory']
                (work/'samples.csv').write_text('inert',encoding='utf-8')
                return {'status':'success'}
            with patch('msplatform.applications.rf_stationary._budget',return_value=(
                    {'limits':{'transient_run_directory_bytes':10000}},file_record(budget))), \
                 patch('msplatform.applications.rf_stationary._simion_samples_guarded',side_effect=produce):
                self.assertEqual(simion_samples(request_path=request,budget=budget,run_id='fixture',
                    source_id='fixture',context=SimpleNamespace(),artifact_store=store)['status'],'success')
                store.collect(10**6)
                with store.claim_verified(identity): self.assertEqual(controller.read_bytes(),b'inert pa')
                other=run/'results'/'unlisted.pa';other.write_bytes(b'unlisted')
                data['controller_pa']=str(other);request.write_text(json.dumps(data),encoding='utf-8')
                with self.assertRaises((ValueError,OSError)):
                    simion_samples(request_path=request,budget=budget,run_id='other',source_id='fixture',
                        context=SimpleNamespace(),artifact_store=store)

    def test_saved_source_is_claimed_until_publication_and_required_after_gc(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = ArtifactStore(root / 'store')
            with store.inplace_asset('native_stage', 'rf-source') as (identity, asset, _, seal):
                run = asset / 'runs' / '20261127_120000__sim__comsol__rf-parent'
                (run / 'inputs').mkdir(parents=True)
                (run / 'results').mkdir()
                design = run / 'inputs' / 'resolved.json'; design.write_text('{}', encoding='utf-8')
                model = run / 'results' / 'finite_3d_transport.mph'; model.write_bytes(b'inert model')
                config = run / 'run_config.json'
                config.write_text(json.dumps({'schema_version':1,'run_id':run.name,
                    'project':'rf_multipole_ion_optics','mode':'resolved_design_transport',
                    'inputs':{'multipole_resolved_design':str(design)}}),encoding='utf-8')
                manifest=run/'run_manifest.json'
                manifest.write_text(json.dumps(build_run_manifest(config,'success',output_paths=[model])),encoding='utf-8')
                seal()
            budget=root/'budget.json';budget.write_text(json.dumps(dict(schema_version=1,
                role='multipole_resolved_resource_budget', project_id='rf_multipole_ion_optics', solver='comsol',
                stop_stage='field_solve', limits=dict(transient_run_directory_bytes=10000,
                    process_tree_working_set_bytes=1073741824, minimum_system_available_memory_bytes=1))), encoding='utf-8')
            plan=root/'plan.json';plan.write_text('{}',encoding='utf-8')
            launcher, matlab = root/'inert-launcher.ps1', root/'bin/matlab.exe'
            launcher.write_bytes(b'# inert launcher'); matlab.parent.mkdir()
            before = {path:path.read_bytes() for path in (manifest,config,model,design,budget,plan)}
            def produce(**kwargs):
                self.assertEqual(Path(kwargs['model']['path']),model)
                store.collect(10**6)
                self.assertTrue(model.is_file())
                work=current_native_artifact_scope()['work_directory']
                (work/'samples.csv').write_text('inert result',encoding='utf-8')
                return {'status':'success'}
            options = dict(parent_manifest=manifest,sampling_plan=plan,budget=budget,run_id='saved-fixture',
                           source_id='fixture',artifact_store=store)
            for tools, error in (({}, 'requires explicit tool: comsol_launcher, matlab$'),
                                 ({'comsol_launcher':launcher,'matlab_root':root}, 'requires explicit tool: matlab$')):
                with self.subTest(missing=error), \
                        patch('msplatform.execution.owner.standalone_native_store') as owner, \
                        patch('msplatform.applications.rf_stationary._saved_comsol_guarded') as dispatch:
                    with self.assertRaisesRegex(ValueError,error):
                        saved_comsol(context=SimpleNamespace(tools=tools), **options)
                    owner.assert_not_called(); dispatch.assert_not_called()
                self.assertEqual(before,{path:path.read_bytes() for path in before})
            matlab.write_bytes(b'inert MATLAB presence only')
            unrelated = {name:root/f'unselected-{name}.exe' for name in ('simion','solidworks','comsol')}
            is_file = Path.is_file
            def audit_file(path):
                if path in unrelated.values(): self.fail(f'RF saved export probed unselected tools: {path}')
                return is_file(path)
            with patch.object(Path,'is_file',audit_file), \
                    patch('msplatform.applications.rf_stationary._saved_comsol_guarded',side_effect=produce):
                context=SimpleNamespace(tools=dict(unrelated, comsol_launcher=launcher,matlab_root=root))
                self.assertEqual(saved_comsol(context=context, **options)['status'],'success')
            store.collect(10**6)
            with store.claim_verified(identity):
                self.assertEqual(model.read_bytes(),b'inert model')
            model.write_bytes(b'tampered')
            with patch('msplatform.applications.rf_stationary._require_comsol_tools',
                       side_effect=AssertionError('invalid source must fail before probing tools')):
                with self.assertRaises((ValueError,OSError)):
                    saved_comsol(context=SimpleNamespace(tools={}), **dict(options,run_id='another'))


if __name__ == '__main__':
    unittest.main()

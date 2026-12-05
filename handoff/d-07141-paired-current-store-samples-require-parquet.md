# Current paired sample authorities must be typed, no CSV fallback

Base 07141b516d4d905ff9fa6899c8c4a3d7a65d60b7. Raw diff starts first diff --git; 12133B SHA256 e10d37ad96dd37d98478a730a257d5260b7d89160894f99a4478ff908fc7676f, full Git preimages checked. Only public repo code and tests. Current sealed native_stage requires explicit Parquet + current version/facts; explicit historical cold read unchanged. Portable exact file/Parquet policy 5/5 with test-only claim shape (not actual Store custody). Pinned Ruff passes. Windows should verify original two specific ready Store and historical/tamper cases outside Git; no solver or Repository. Keep historic provenance and do not imply recursive saved→saved qualification.

diff --git a/src/msplatform/adapters/comsol/paired_static_model_source.py b/src/msplatform/adapters/comsol/paired_static_model_source.py
index fc1550e4bf491b4fc4ddd6976242b55f093dcceb..143398f433c6d97289657523e937c58ebd5665c1 100644
--- a/src/msplatform/adapters/comsol/paired_static_model_source.py
+++ b/src/msplatform/adapters/comsol/paired_static_model_source.py
@@ -133,7 +133,8 @@ def guard_paired_saved_samples(store, manifest_path: Path):
     record=file_record(path,'required_evidence')
     with ExitStack() as stack:
         asset_id=None
-        if path.is_relative_to(store.root/'assets'):
+        current_store = path.is_relative_to(store.root / 'assets')
+        if current_store:
             parts=path.relative_to(store.root).parts
             if len(parts)<6 or parts[:2]!=('assets','native_stage'):
                 raise ValueError('paired Store samples source identity differs')
@@ -159,12 +160,14 @@ def guard_paired_saved_samples(store, manifest_path: Path):
                 return value
             plan=held('inputs/bvp/paired_accelerator_static_field_plan.json')
             plan_data=json.loads(Path(plan['path']).read_text(encoding='utf8'))
-            sample_format=plan_data['sample_points'].get('format','csv')
-            if sample_format not in ('csv','parquet'):
-                raise ValueError('paired completed sample representation differs')
-            samples=held('comsol/comsol_field_samples.'+sample_format)
-            if sample_format == 'parquet':
-                points=held('inputs/bvp/paired_accelerator_field_points.parquet')
+            point_authority = plan_data.get('sample_points')
+            if (type(plan_data.get('schema_version')) is not int or plan_data['schema_version'] != 3
+                    or plan_data.get('role') != 'oatof_paired_accelerator_static_field_plan'
+                    or not isinstance(point_authority, dict) or point_authority.get('format') != 'parquet'):
+                raise ValueError('paired Store samples require the current plan and explicit Parquet')
+            sample_format = 'parquet'
+            samples = held('comsol/comsol_field_samples.parquet')
+            points = held('inputs/bvp/paired_accelerator_field_points.parquet')
             facts=held('comsol/comsol_field_native_facts.json')
             completion=held('results/execution_completion.json')
             metadata=json.loads(Path(completion['path']).read_text(encoding='utf8'))
@@ -182,7 +185,7 @@ def guard_paired_saved_samples(store, manifest_path: Path):
             plan=source.input(names[0]);samples=source.output('comsol/comsol_field_samples.csv')
             facts=source.output('comsol/comsol_field_native_facts.json');alias=None;sample_format='csv'
             rows=[*source.manifest['inputs'].values(),*source.manifest['outputs']]
-        data=read_sample_facts(Path(facts['path']), allow_legacy=True)
+        data=read_sample_facts(Path(facts['path']), allow_legacy=not current_store)
         plan_data=json.loads(Path(plan['path']).read_text(encoding='utf8'))
         def persistent(value):
             if not isinstance(value,str) or not value:
diff --git a/tests/contracts/test_paired_saved_model_guard.py b/tests/contracts/test_paired_saved_model_guard.py
index d6a37887426472454ffd5d2807faaa2635fe2e24..351941e72e530c597842192a1e5c89ee611af0cc 100644
--- a/tests/contracts/test_paired_saved_model_guard.py
+++ b/tests/contracts/test_paired_saved_model_guard.py
@@ -76,33 +76,58 @@ class PairedSavedModelGuardTests(unittest.TestCase):
             from msplatform.applications.paired_static_preparation import prepare
             request_path, model_inputs=fixtures.current_static_request(root/'author')
             store=ArtifactStore(root/'store')
-            with store.inplace_asset('native_stage','inert-paired-source') as (asset_id,asset,_claim,seal):
-                run=asset/'runs'/'source';(run/'inputs/bvp').mkdir(parents=True);(run/'comsol').mkdir()
-                from msplatform.io.paired_field_samples import read_planned_field_points, write_paired_field_samples
-                document=prepare(request_path,run/'inputs/bvp',**model_inputs)
-                points=Path(document['sample_points']['path'])
-                field=read_planned_field_points(document,points).assign(Ex_V_per_m=1.,Ey_V_per_m=2.,Ez_V_per_m=3.)
-                plan=run/'inputs/bvp/paired_accelerator_static_field_plan.json'
-                model=run/'comsol/paired_accelerator_static.mph';model.write_bytes(b'INERT NOT COMSOL')
-                solution=run/'comsol/comsol_field_solution.json'
-                solution.write_text(json.dumps(dict(schema_version=1,role='oatof_paired_accelerator_static_field_solution',
-                    status='solved_saved',solution_present=True,solution_tag='sol1',plan_path=str(plan),model_path=str(model))),encoding='utf8')
-                completion=run/'results/execution_completion.json';completion.parent.mkdir()
-                completion.write_text(json.dumps(dict(schema_version=2,role='managed_stage_completion',
-                    run_id='source',runtime={'execution_alias':None})),encoding='utf8')
-                samples=run/'comsol/comsol_field_samples.parquet'
-                write_paired_field_samples(samples,field,sampler='comsol',coordinate_frame=document['coordinate_frame'])
-                facts=run/'comsol/comsol_field_native_facts.json'
-                facts.write_text(json.dumps(dict(schema_version=2,role='paired_accelerator_field_sample_facts',field_sampler='comsol',coordinate_unit='mm',field_unit=['V/m']*3,
-                    point_count=2,sample_format='parquet',plan_path=str(plan),sample_path=str(samples),model_path=str(model))),encoding='utf8')
-                manifest=run/'run_manifest.json'
-                manifest.write_text(json.dumps(dict(role='simulation_run_manifest',status='success',project='instrument_assembly',
-                    mode='paired_accelerator_static_field',run_id='source',inputs={'plan':file_record(plan,'required_evidence'),
-                        'points':file_record(points,'required_evidence')},
-                    outputs=[file_record(solution,'required_evidence'),file_record(model,'required_evidence'),
-                             file_record(completion,'required_evidence'),file_record(samples,'required_evidence'),
-                             file_record(facts,'required_evidence')])),encoding='utf8')
-                seal()
+            def sealed_sample_run(variant):
+                with store.inplace_asset('native_stage','inert-paired-source-' + variant) as (asset_id,asset,_claim,seal):
+                    run=asset/'runs'/'source';(run/'inputs/bvp').mkdir(parents=True);(run/'comsol').mkdir()
+                    from msplatform.io.paired_field_samples import read_planned_field_points, write_paired_field_samples
+                    document=prepare(request_path,run/'inputs/bvp',**model_inputs)
+                    points=Path(document['sample_points']['path'])
+                    field=read_planned_field_points(document,points).assign(Ex_V_per_m=1.,Ey_V_per_m=2.,Ez_V_per_m=3.)
+                    plan=run/'inputs/bvp/paired_accelerator_static_field_plan.json'
+                    if variant == 'missing-format':
+                        document['sample_points'].pop('format')
+                    elif variant == 'csv-format':
+                        document['sample_points']['format'] = 'csv'
+                    elif variant == 'wrong-plan-version':
+                        document['schema_version'] = 2
+                    if variant != 'current':
+                        plan.write_text(json.dumps(document), encoding='utf8')
+                    model=run/'comsol/paired_accelerator_static.mph';model.write_bytes(b'INERT NOT COMSOL')
+                    solution=run/'comsol/comsol_field_solution.json'
+                    solution.write_text(json.dumps(dict(schema_version=1,role='oatof_paired_accelerator_static_field_solution',
+                        status='solved_saved',solution_present=True,solution_tag='sol1',plan_path=str(plan),model_path=str(model))),encoding='utf8')
+                    completion=run/'results/execution_completion.json';completion.parent.mkdir()
+                    completion.write_text(json.dumps(dict(schema_version=2,role='managed_stage_completion',
+                        run_id='source',runtime={'execution_alias':None})),encoding='utf8')
+                    csv_case = variant in {'missing-format', 'csv-format'}
+                    samples = run / 'comsol' / ('comsol_field_samples.csv' if csv_case else 'comsol_field_samples.parquet')
+                    if csv_case:
+                        field.to_csv(samples, index=False)
+                    else:
+                        write_paired_field_samples(samples, field, sampler='comsol',
+                                                   coordinate_frame=document['coordinate_frame'])
+                    facts = run / 'comsol/comsol_field_native_facts.json'
+                    fact_document = dict(coordinate_unit='mm', field_unit=['V/m'] * 3, point_count=2,
+                                         plan_path=str(plan), sample_path=str(samples), model_path=str(model))
+                    if csv_case or variant == 'legacy-facts':
+                        fact_document['backend'] = 'COMSOL'
+                    else:
+                        fact_document.update(schema_version=2, role='paired_accelerator_field_sample_facts',
+                                             field_sampler='comsol')
+                    if not csv_case:
+                        fact_document['sample_format'] = 'parquet'
+                    facts.write_text(json.dumps(fact_document), encoding='utf8')
+                    manifest=run/'run_manifest.json'
+                    manifest.write_text(json.dumps(dict(role='simulation_run_manifest',status='success',project='instrument_assembly',
+                        mode='paired_accelerator_static_field',run_id='source',inputs={'plan':file_record(plan,'required_evidence'),
+                            'points':file_record(points,'required_evidence')},
+                        outputs=[file_record(solution,'required_evidence'),file_record(model,'required_evidence'),
+                                 file_record(completion,'required_evidence'),file_record(samples,'required_evidence'),
+                                 file_record(facts,'required_evidence')])),encoding='utf8')
+                    seal()
+                return asset_id, manifest, model
+
+            asset_id, manifest, model = sealed_sample_run('current')
             with guard_paired_saved_model(store,manifest) as source:
                 self.assertEqual(source['asset_id'],asset_id)
                 self.assertTrue(source['claim_token'])
@@ -110,6 +135,18 @@ class PairedSavedModelGuardTests(unittest.TestCase):
             from msplatform.adapters.comsol.paired_static_model_source import guard_paired_saved_samples
             with guard_paired_saved_samples(store,manifest) as source:
                 self.assertEqual(source['asset_id'],asset_id)
+                self.assertEqual(source['sample_format'], 'parquet')
+            for variant, error in (
+                ('missing-format', 'current plan and explicit Parquet'),
+                ('csv-format', 'current plan and explicit Parquet'),
+                ('wrong-plan-version', 'current plan and explicit Parquet'),
+                ('legacy-facts', 'sample facts require current version'),
+            ):
+                with self.subTest(variant=variant):
+                    _, bad_manifest, _ = sealed_sample_run(variant)
+                    with self.assertRaisesRegex(ValueError, error):
+                        with guard_paired_saved_samples(store, bad_manifest):
+                            self.fail('outdated sample authority was admitted as current Store evidence')
             model.write_bytes(b'tampered')
             with self.assertRaises(ValueError):
                 with guard_paired_saved_model(store,manifest): pass

"""Tiny Store integration; injected scientific leaves are explicit control fixtures."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications import oa_three_zone_search as search
from msplatform.applications import oa_three_zone_robustness as robust
from msplatform.applications.oa_three_zone_oracle import evaluate_three_zone_oracle
from msplatform.applications.oa_two_zone_benchmark import evaluate_two_zone_benchmark
from msplatform.applications.oa_ideal_publication import publish_ideal_run, ideal_source_records
from msplatform.assembly.models.oa_tof import three_zone_numerics as numerics
from msplatform.assembly.models.oa_tof.three_zone_search import evaluate_search
from msplatform.inputs.oa_ideal_design import OaThreeZoneSearchRequest, OaThreeZoneRobustnessRequest, load_design_input, SEARCH_SCHEMA
from msplatform.inputs.oa_three_zone_oracle import OaThreeZoneOracleRequest
from msplatform.inputs.oa_two_zone_benchmark import OaTwoZoneBenchmarkRequest
from msplatform.io.manifest_records import file_record
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.results.oa_ideal_evaluations import write_ideal_evaluation_products, read_ideal_evaluation_products
from msplatform.storage import ArtifactStore

FIXTURE = Path(__file__).parent / 'test_support/oa_search_bounded_input.json'
OLD = Path(__file__).parents[1] / 'components/single_reflection_oa_tof_mass_analyzer/analysis/test_support'


class OaNamedDesignApplicationsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        cls.store = ArtifactStore(cls.root/'store', safety_bytes=0, high_water_bytes=300_000_000, low_water_bytes=250_000_000)
        cls.doc = json.loads(FIXTURE.read_text())
        cls.counter = 0
        oracle = evaluate_three_zone_oracle(OaThreeZoneOracleRequest(OLD/'three_zone_oracle_numerical_fixture_v1.json'), artifact_store=cls.store)
        cls.benchmark = evaluate_two_zone_benchmark(OaTwoZoneBenchmarkRequest(OLD/'two_zone_benchmark_numerical_fixture_v1.json', oracle['run_id']), artifact_store=cls.store)
        _, cls.context = load_design_input(FIXTURE, SEARCH_SCHEMA)
        row = dict(row_id='small_real_point', sequence=1, arm_role='three_zone_discovery', outer={
            name: value['minimum'] for name,value in cls.doc['numerics']['domain'].items()})
        cls.real_three = numerics._evaluate_row(cls.context, row, three_zone=True)
        cls.real_two = numerics._evaluate_row(cls.context, dict(row,row_id='small_real_two'), three_zone=False)
        b_root = cls.store.inspect_run(cls.benchmark['run_id'])
        b_report = json.loads((b_root/'results/benchmark_report.json').read_text())
        b_rows = read_ideal_evaluation_products(b_root/'results',b_report['products'])['rows'].to_pylist()
        best = next(value for value in b_rows if value['row_id']==b_report['best_row_id'])
        baseline = next(value for value in b_rows if value['row_id']==b_report['reference_baseline_row_id'])
        cls.baseline_outer = search._outer(baseline)
        cls.real_baseline = numerics._evaluate_row(cls.context,dict(row,row_id='baseline_two',outer=cls.baseline_outer),three_zone=False)
        cls.best_outer = search._outer(best)
        cls.real_best = numerics._evaluate_row(cls.context,dict(row,row_id='best_two',outer=cls.best_outer),three_zone=False)
        if not cls.real_three.eligible or not cls.real_best.eligible:
            raise AssertionError('The bounded real numerical fixture must have accepted roots')

    def setUp(self):
        blocked = patch('msplatform.execution.run_session.RunSession.run_process', side_effect=AssertionError('software only'))
        blocked.start(); self.addCleanup(blocked.stop)

    def author(self, document):
        type(self).counter += 1
        p = self.root/f'author_{self.counter}.json'
        p.write_text(json.dumps(document))
        return p

    def report(self, result):
        return json.loads(Path(result['report_path']).read_text())

    def decision(self, result, action):
        p = self.author(dict(schema_version=1, role='oa_parameter_search_decision', action=action,
            run_id=result['run_id'], report_sha256=hashlib.sha256(Path(result['report_path']).read_bytes()).hexdigest(),
            approved_by='named_software_fixture_author', reason='bounded control test; no scientific qualification'))
        return p

    def leaf(self, context, row, *, three_zone):
        # Actual root/metric/audit bytes from the identical one-point model; only identity changes.
        value = deepcopy(self.real_three if three_zone else self.real_best if row['outer']==self.best_outer else self.real_baseline if row['outer']==self.baseline_outer else self.real_two)
        self.assertEqual(value.outer, row['outer'])
        value.record.update(row_id=row['row_id'], sequence=row['sequence'], arm_role=row['arm_role'])
        return value

    def control_search(self, *args, **kwargs):
        outcome = evaluate_search(*args, **kwargs, row_evaluator=self.leaf)
        # Explicit qualification seam for expansion control; the real point already meets
        # the target, so this fixture does not claim that its physics authorizes expansion.
        if kwargs['strategy']=='refine':
            outcome = replace(outcome,conclusion='REFINEMENT_BOUNDARY_OR_COVERAGE_LIMITED')
        return outcome

    def response(self, *, foreign_source=False, authorized=True):
        document = dict(schema_version=1, role='oa_three_zone_response_input', numerics=self.doc['numerics'])
        source = self.author(document)
        sources = ideal_source_records((*search._SOURCE_MODULES,'msplatform.assembly.models.oa_tof.three_zone_response'), search._RESOURCES)
        if foreign_source:
            name='msplatform/assembly/models/oa_tof/three_zone_response.py'
            changed=self.root/'different_scientific_implementation.py'
            changed.write_bytes(Path(sources[name]['path']).read_bytes()+b'\n# distinct implementation version\n')
            sources[name]=file_record(changed)
        row = deepcopy(self.real_three)
        row.record['arm_role'] = 'three_zone_response'
        row = numerics._rank_rows(self.context,[row],self.real_best.metrics,
            self.context.scientific_gates['three_zone_performance_relative_to_best_two_zone'])[0]
        with publish_ideal_run(self.store, source_records=sources, author_record=file_record(source),
                author_name='response_input.json', references={}, budget=5_000_000) as (run_id, output):
            # This is deliberately an injected response qualification control fixture.
            # It proves real Store/codec/admission mechanics, not the response physics conclusion.
            products = write_ideal_evaluation_products(output,[row],ranked_rows=[row],
                input_sha256=file_record(source)['sha256'],accelerator_zones_by_row={row.record['row_id']:3})
            write_json_atomic(output/'response_report.json',dict(schema_version=1,role='oa_three_zone_response_report',
                status='COMPLETE',comparison_mode='authorized_benchmark_extension',research_authorization_asserted=authorized,
                scientific_assessment='SPARSE_THIRD_DIRECTION_AND_FINITE_WIDTH_SIGNAL_SUPPORTED',
                input=dict(file_record(source),path='inputs/response_input.json'), products=products,
                source_benchmark={'run_id':self.benchmark['run_id']}, selected_row_ids=[row.record['row_id']]))
        return run_id

    def chain(self):
        d = deepcopy(self.doc);d['mode']='response_guided'
        with patch.object(search,'evaluate_search',side_effect=self.control_search):
            coarse=search.evaluate_three_zone_search(OaThreeZoneSearchRequest(self.author(d),self.benchmark['run_id'],self.response()),artifact_store=self.store)
            d.pop('grid');d['strategy']='refine';d['neighborhood']=dict(offset_multipliers=[-1,0,1],
                full_domain_steps={'d1_mm':.25,'l23_mm':1.,'delta_v1_v':25.,'lambda':.05})
            refined=search.evaluate_three_zone_search(OaThreeZoneSearchRequest(self.author(d),self.benchmark['run_id'],coarse['run_id']),artifact_store=self.store)
        return coarse,refined,d

    def test_real_one_point_independent_search_cold_typed_product(self):
        result=search.evaluate_three_zone_search(OaThreeZoneSearchRequest(FIXTURE,self.benchmark['run_id']),artifact_store=self.store)
        report=self.report(result)
        self.assertEqual(report['coverage']['planned_grid_rows'],1)
        self.assertEqual(report['coverage']['supplemental_rows'],0)
        root=ArtifactStore(self.store.root).inspect_run(result['run_id'])
        tables=read_ideal_evaluation_products(root/'results',report['products'])
        self.assertEqual(tables['rows'].num_rows,2)
        self.assertEqual(set(p.name for p in (root/'results').iterdir()),{'rows.parquet','root_audits.parquet','search_report.json'})
        selected=next(r for r in tables['rows'].to_pylist() if r['row_id']=='coarse_search_00001')
        self.assertEqual(selected['metrics'],self.real_three.record['metrics'])

    def test_public_search_and_robustness_use_explicit_store_evidence_outside_checkout(self):
        def run(command, input_path, *arguments):
            return subprocess.run(
                [sys.executable, '-I', '-B', '-m', 'msplatform', command,
                 '--input', str(input_path), '--benchmark-run-id', self.benchmark['run_id'],
                 '--artifact-root', str(self.store.root), *arguments],
                cwd=self.root, capture_output=True, text=True, encoding='utf-8', timeout=180, check=False,
            )

        search_run = run('oa-three-zone-search', FIXTURE)
        self.assertEqual(search_run.returncode, 0, search_run.stderr)
        search_reference = json.loads(search_run.stdout)
        self.assertEqual(self.report(search_reference)['coverage']['evaluated_grid_rows'], 1)

        _, refined, _ = self.chain()
        author = self.author(dict(schema_version=1, role='oa_three_zone_robustness_input',
                                  numerics=self.doc['numerics'], mode='research',
                                  current_baseline=self.baseline_outer))
        refused = run('oa-three-zone-robustness', author, '--selection-run-id', refined['run_id'])
        self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
        self.assertIn('decision', refused.stderr.lower())
        decision = self.decision(refined, 'freeze_design')
        compared = run('oa-three-zone-robustness', author, '--selection-run-id', refined['run_id'],
                       '--decision', str(decision))
        self.assertIn(compared.returncode, (0, 1), compared.stdout + compared.stderr)
        result = json.loads(compared.stdout)
        report = self.report(result)
        self.assertEqual(compared.returncode, 0 if report['calculation_complete'] else 1)
        self.assertEqual(report['selection']['run_id'], refined['run_id'])
        self.assertEqual(report['selected_row_id'], self.report(refined)['selected_row_ids'][0])
        published = ArtifactStore(self.store.root).inspect_run(result['run_id'])
        rows = read_ideal_evaluation_products(published/'results', report['products'])['rows']
        self.assertEqual(rows['row_id'].to_pylist(), ['frozen_primary', 'best_feasible_two_zone',
                                                    'same_outer_two_zone_control', 'current_exact_baseline'])

    def test_response_supplemental_ranking_refine_expansion_reuse_and_changed_decision_refusal(self):
        coarse,refined,document=self.chain()
        self.assertEqual(self.report(coarse)['coverage'],dict(planned_grid_rows=1,evaluated_grid_rows=1,supplemental_rows=1,supplemental_rows_in_planned_census=False))
        self.assertEqual(self.report(refined)['scientific_assessment'],'REFINEMENT_BOUNDARY_OR_COVERAGE_LIMITED')
        document.pop('neighborhood');document['strategy']='expand'
        decision=self.decision(refined,'expand')
        request=OaThreeZoneSearchRequest(self.author(document),self.benchmark['run_id'],refined['run_id'],decision)
        with patch.object(search,'evaluate_search',side_effect=self.control_search) as compute:
            expanded=search.evaluate_three_zone_search(request,artifact_store=self.store)
            count=compute.call_count
            same=search.evaluate_three_zone_search(request,artifact_store=self.store)
            self.assertEqual(compute.call_count,count)
        self.assertEqual(expanded['run_id'],same['run_id'])
        changed=json.loads(decision.read_text());changed['reason']='changed approval';decision.write_text(json.dumps(changed))
        with patch.object(search,'evaluate_search',side_effect=AssertionError('must not dispatch')):
            with self.assertRaisesRegex(ValueError,'changed'):
                search.evaluate_three_zone_search(request,artifact_store=self.store)

    def test_stop_wrong_predecessor_and_missing_member_do_not_begin_run(self):
        coarse,refined,d=self.chain();d.pop('neighborhood');d['strategy']='expand'
        for predecessor,decision in ((refined,self.decision(refined,'stop')),(coarse,self.decision(coarse,'expand'))):
            with patch.object(self.store,'begin_run',side_effect=AssertionError('must not register')):
                with self.assertRaises(ValueError):
                    search.evaluate_three_zone_search(OaThreeZoneSearchRequest(self.author(d),self.benchmark['run_id'],predecessor['run_id'],decision),artifact_store=self.store)
        row_path=Path(refined['published_run'])/'results/rows.parquet';before=row_path.read_bytes();row_path.write_bytes(b'tampered')
        try:
            with patch.object(self.store,'begin_run',side_effect=AssertionError('must not register')):
                with self.assertRaises(ValueError):
                    search.evaluate_three_zone_search(OaThreeZoneSearchRequest(self.author(d),self.benchmark['run_id'],refined['run_id'],self.decision(refined,'expand')),artifact_store=self.store)
        finally:row_path.write_bytes(before)
        row_path.unlink()
        try:
            with patch.object(self.store,'begin_run',side_effect=AssertionError('must not register')):
                with self.assertRaises((ValueError,FileNotFoundError)):
                    search.evaluate_three_zone_search(OaThreeZoneSearchRequest(self.author(d),self.benchmark['run_id'],refined['run_id'],self.decision(refined,'expand')),artifact_store=self.store)
        finally:row_path.write_bytes(before)

    def test_completed_target_refinement_cannot_authorize_expansion(self):
        coarse,_,d=self.chain()
        with patch.object(search,'evaluate_search',side_effect=lambda *a,**k:evaluate_search(*a,**k,row_evaluator=self.leaf)):
            refined=search.evaluate_three_zone_search(OaThreeZoneSearchRequest(self.author(d),self.benchmark['run_id'],coarse['run_id']),artifact_store=self.store)
        self.assertEqual(self.report(refined)['scientific_assessment'],'FINITE_WIDTH_TARGET_CANDIDATE_FOUND')
        d.pop('neighborhood');d['strategy']='expand'
        with patch.object(self.store,'begin_run',side_effect=AssertionError('must not register')):
            with self.assertRaisesRegex(ValueError,'boundary/coverage'):
                search.evaluate_three_zone_search(OaThreeZoneSearchRequest(self.author(d),self.benchmark['run_id'],refined['run_id'],self.decision(refined,'expand')),artifact_store=self.store)

    def test_active_and_failed_expansion_never_schedule_second_run(self):
        _,refined,d=self.chain();d.pop('neighborhood');d['strategy']='expand'
        request=OaThreeZoneSearchRequest(self.author(d),self.benchmark['run_id'],refined['run_id'],self.decision(refined,'expand'))
        identity=hashlib.sha256(('oa-three-zone-expand:'+refined['run_id']).encode()).hexdigest()[:32]
        run_id,_=self.store.begin_run(run_id=identity)
        with patch.object(search,'evaluate_search',side_effect=AssertionError('must not dispatch')):
            with self.assertRaisesRegex(ValueError,'active or failed'):
                search.evaluate_three_zone_search(request,artifact_store=self.store)
            with self.store.run_writer(run_id):
                self.store.mark_running(run_id)
                self.store.finish_run(run_id,'failed',reason='explicit software failure fixture')
            with self.assertRaisesRegex(ValueError,'active or failed'):
                search.evaluate_three_zone_search(request,artifact_store=self.store)
        self.assertEqual(self.store.run_status(run_id)['execution_status'],'failed')

    def test_current_source_version_and_response_numerics_must_match_before_run(self):
        d=deepcopy(self.doc);d['mode']='response_guided'
        unauthorized=self.response(authorized=False)
        with patch.object(self.store,'begin_run',side_effect=AssertionError('must not register')):
            with self.assertRaisesRegex(ValueError,'qualified complete response'):
                search.evaluate_three_zone_search(OaThreeZoneSearchRequest(self.author(d),self.benchmark['run_id'],unauthorized),artifact_store=self.store)
        foreign=self.response(foreign_source=True)
        with patch.object(self.store,'begin_run',side_effect=AssertionError('must not register')):
            with self.assertRaisesRegex(ValueError,'implementation differs'):
                search.evaluate_three_zone_search(OaThreeZoneSearchRequest(self.author(d),self.benchmark['run_id'],foreign),artifact_store=self.store)
        response=self.response()
        d['numerics']['branch_reference']['reference_id']='different_branch_identity'
        with patch.object(self.store,'begin_run',side_effect=AssertionError('must not register')):
            with self.assertRaisesRegex(ValueError,'identities differ'):
                search.evaluate_three_zone_search(OaThreeZoneSearchRequest(self.author(d),self.benchmark['run_id'],response),artifact_store=self.store)

    def test_expanded_selection_is_consumed_without_second_approval(self):
        _,refined,d=self.chain();d.pop('neighborhood');d['strategy']='expand'
        with patch.object(search,'evaluate_search',side_effect=self.control_search):
            expanded=search.evaluate_three_zone_search(OaThreeZoneSearchRequest(self.author(d),self.benchmark['run_id'],refined['run_id'],self.decision(refined,'expand')),artifact_store=self.store)
        author=dict(schema_version=1,role='oa_three_zone_robustness_input',numerics=self.doc['numerics'],
            mode='independent_locked_design',primary_outer=self.real_three.outer,current_baseline=self.baseline_outer)
        kernel=robust.evaluate_robustness
        def compute(context,**kwargs):
            with patch('msplatform.assembly.models.oa_tof.three_zone_robustness.sampling_convergence',return_value={'passed':True}):
                return kernel(context,**kwargs,row_evaluator=self.leaf)
        with patch.object(robust,'evaluate_robustness',side_effect=compute),patch.object(robust,'_decision',side_effect=AssertionError('no repeat approval')):
            result=robust.evaluate_three_zone_robustness(OaThreeZoneRobustnessRequest(self.author(author),self.benchmark['run_id'],expanded['run_id']),artifact_store=self.store)
        self.assertEqual(self.report(result)['selection']['run_id'],expanded['run_id'])
        author['primary_outer']=dict(self.real_three.outer,d1_mm=self.real_three.outer['d1_mm']+.25)
        with patch.object(self.store,'begin_run',side_effect=AssertionError('must not register')):
            with self.assertRaises(ValueError):
                robust.evaluate_three_zone_robustness(OaThreeZoneRobustnessRequest(self.author(author),self.benchmark['run_id'],expanded['run_id']),artifact_store=self.store)

    def test_freeze_design_uses_original_top1_and_four_arms_without_reselection(self):
        _,refined,_=self.chain()
        d=dict(schema_version=1,role='oa_three_zone_robustness_input',numerics=self.doc['numerics'],mode='research',
               current_baseline=self.baseline_outer)
        decision=self.decision(refined,'freeze_design')
        captured=[]
        original=robust.evaluate_robustness
        def compute(context,**kwargs):
            captured.append(kwargs)
            with patch('msplatform.assembly.models.oa_tof.three_zone_robustness.sampling_convergence',return_value={'passed':True}):
                return original(context,**kwargs,row_evaluator=self.leaf)
        with patch.object(robust,'evaluate_robustness',side_effect=compute):
            result=robust.evaluate_three_zone_robustness(OaThreeZoneRobustnessRequest(self.author(d),self.benchmark['run_id'],refined['run_id'],decision),artifact_store=self.store)
        report=self.report(result);root=Path(result['published_run'])
        rows=read_ideal_evaluation_products(root/'results',report['products'])['rows'].to_pylist()
        self.assertEqual([r['row_id'] for r in rows],['frozen_primary','best_feasible_two_zone','same_outer_two_zone_control','current_exact_baseline'])
        self.assertEqual(captured[0]['primary'],self.real_three.outer)
        self.assertEqual(report['selected_row_id'],self.report(refined)['selected_row_ids'][0])
        d['current_baseline']=dict(self.baseline_outer,d1_mm=self.baseline_outer['d1_mm']+.25)
        with patch.object(self.store,'begin_run',side_effect=AssertionError('must not register')):
            with self.assertRaisesRegex(ValueError,'Current-baseline'):
                robust.evaluate_three_zone_robustness(OaThreeZoneRobustnessRequest(self.author(d),self.benchmark['run_id'],refined['run_id'],decision),artifact_store=self.store)


if __name__=='__main__':unittest.main()

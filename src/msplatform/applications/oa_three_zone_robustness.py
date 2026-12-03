"""Four-arm robust comparison of an explicitly locked ideal three-zone design."""
from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path

from msplatform.assembly.models.oa_tof.three_zone_robustness import evaluate_robustness
from msplatform.inputs.oa_ideal_design import OaThreeZoneRobustnessRequest, ROBUSTNESS_SCHEMA, load_design_input
from msplatform.applications.oa_ideal_publication import hold_ideal_run, ideal_source_records, publish_ideal_run
from msplatform.applications.oa_three_zone_search import (
    ROLE, REPORT, AUTHOR, SCOPE, _SOURCE_MODULES, _RESOURCES,
    _benchmark, _complete, _decision, _outer, _ranked, _require_implementation, _public_reference,
)
from msplatform.results.oa_ideal_evaluations import write_ideal_evaluation_products
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.execution.recorded_file_removal import write_json_atomic


def evaluate_three_zone_robustness(request: OaThreeZoneRobustnessRequest, *, artifact_store) -> dict:
    if not isinstance(request, OaThreeZoneRobustnessRequest):
        raise TypeError('expected OaThreeZoneRobustnessRequest')
    if type(request.budget_bytes) is not int or request.budget_bytes <= 0:
        raise ValueError('budget_bytes must be a positive integer')
    original = file_record(Path(request.input_path).resolve(strict=True), 'required_evidence')
    sources = ideal_source_records((*_SOURCE_MODULES,
        'msplatform.applications.oa_three_zone_robustness',
        'msplatform.assembly.models.oa_tof.three_zone_robustness'),
        (*_RESOURCES, 'contracts/schemas/oa_three_zone_robustness_input.schema.json'))
    with ExitStack() as held:
        verify = held.enter_context(guarded_input_records((original, *sources.values())))
        document, context = load_design_input(Path(original['path']), ROBUSTNESS_SCHEMA)
        best, benchmark, current_baseline = _benchmark(held, artifact_store, request.benchmark_run_id, document['numerics'], sources)
        if document['current_baseline'] != current_baseline:
            raise ValueError('Current-baseline arm differs from the qualified benchmark baseline')
        report, author, tables, selection = held.enter_context(hold_ideal_run(artifact_store, request.selection_run_id,
            role=ROLE, report_name=REPORT, author_name=AUTHOR))
        _complete(report)
        _require_implementation(selection, sources, search=True)
        if (author['numerics'] != document['numerics']
                or report['benchmark']['run_id'] != request.benchmark_run_id):
            raise ValueError('Robustness and selected search have different numerical or benchmark identities')
        ranked = _ranked(report, tables)
        primary = _outer(ranked[0])
        decision = None
        if report['strategy'] == 'expand':
            if report.get('frozen_primary_row_id') != ranked[0]['row_id'] or request.decision_path is not None:
                raise ValueError('Expanded design is already locked; no second approval or reselection is allowed')
        elif report['strategy'] == 'refine' and report['mode'] == 'response_guided':
            decision = _decision(request, selection, 'freeze_design')
            held.enter_context(guarded_input_records((decision,)))
        else:
            raise ValueError('Robustness requires a qualified refined or expanded locked design')
        if document['mode'] == 'independent_locked_design' and document['primary_outer'] != primary:
            raise ValueError('Explicit primary differs from the already locked top-ranked design')
        selection = _public_reference(selection)
        verify()
        with publish_ideal_run(artifact_store, source_records=sources, author_record=original,
                author_name='robustness_input.json', references={'benchmark': benchmark, 'selection': selection},
                budget=request.budget_bytes, decision_record=decision) as (run_id, output):
            outcome = evaluate_robustness(context, primary=primary, best_two_zone=best,
                                          current_baseline=document['current_baseline'])
            products = write_ideal_evaluation_products(output, outcome.rows, ranked_rows=[],
                input_sha256=original['sha256'],
                accelerator_zones_by_row={row.record['row_id']: 3 if index == 0 else 2
                                          for index, row in enumerate(outcome.rows)})
            result = dict(schema_version=1, role='oa_three_zone_robustness_report',
                status='COMPLETE' if outcome.complete else 'INCOMPLETE', calculation_complete=outcome.complete,
                scientific_assessment=outcome.conclusion, scope=SCOPE, mode=document['mode'],
                input=dict(original, path='inputs/robustness_input.json'), products=products,
                benchmark=benchmark, selection=selection, selected_row_id=ranked[0]['row_id'],
                primary_vs_best_two_zone=outcome.primary_vs_best_two_zone,
                sampling_convergence=outcome.sampling_convergence,
                required_sampling_convergence_passed=outcome.required_sampling_convergence_passed,
                same_outer_control_available=outcome.same_outer_control_available,
                current_baseline_available=outcome.current_baseline_available)
            write_json_atomic(output / 'robustness_report.json', result, allow_nan=False)
        root = artifact_store.inspect_run(run_id)
        return dict(run_id=run_id, published_run=str(root), report_path=str(root / 'results/robustness_report.json'),
            execution_status='succeeded', status='success' if outcome.complete else 'failed',
            scientific_assessment=outcome.conclusion, calculation_complete=outcome.complete)

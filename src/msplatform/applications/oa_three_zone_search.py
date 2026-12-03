"""Named three-zone parameter searches over explicit, held Store evidence."""
from __future__ import annotations

from contextlib import ExitStack
import hashlib
import json
from pathlib import Path

from msplatform.assembly.models.oa_tof.three_zone_search import evaluate_search, search_rows
from msplatform.inputs.oa_ideal_design import (
    OaThreeZoneSearchRequest, SEARCH_SCHEMA, load_design_input, load_design_decision,
)
from msplatform.inputs.oa_ideal_numerics import require_matching_benchmark
from msplatform.applications.oa_ideal_publication import hold_ideal_run, ideal_source_records, publish_ideal_run
from msplatform.results.oa_ideal_evaluations import write_ideal_evaluation_products
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.execution.recorded_file_removal import write_json_atomic

ROLE = 'oa_three_zone_search_report'
REPORT = 'search_report.json'
AUTHOR = 'search_input.json'
SCOPE = 'Declared ideal-field domain and root branch only; no real-field, native or engineering qualification.'
_SOURCE_MODULES = (
    'msplatform.applications.oa_three_zone_search', 'msplatform.inputs.oa_ideal_design',
    'msplatform.inputs.oa_ideal_numerics', 'msplatform.applications.oa_ideal_publication',
    'msplatform.results.oa_ideal_evaluations', 'msplatform.assembly.models.oa_tof.three_zone_search',
    'msplatform.assembly.models.oa_tof.three_zone_numerics',
    'msplatform.components.orthogonal_accelerator.three_zone_ideal_theory',
    'msplatform.assembly.models.oa_tof.ideal_time_of_flight',
    'msplatform.assembly.models.oa_tof.ideal_root_solver',
    'msplatform.analysis.peak_metrics', 'msplatform.analysis.spectra.widths',
)
_RESOURCES = ('contracts/schemas/oa_three_zone_search_input.schema.json',
    'contracts/schemas/oa_parameter_search_decision.schema.json',
    'contracts/schemas/oa_ideal_numerics.schema.json', 'physics/data/reference.json', 'physics/data/electron.json')


def _public_reference(reference):
    return {key: reference[key] for key in ('run_id', 'manifest', 'report', 'input')}


def _outer(row):
    return dict(d1_mm=row['zone1_length_mm'], l23_mm=row['downstream_length_mm'],
                delta_v1_v=row['zone1_voltage_drop_v'], **{'lambda': row['split_fraction']})


def _ranked(report, tables):
    rows = sorted((row for row in tables['rows'].to_pylist() if row['rank_index'] is not None),
                  key=lambda row: row['rank_index'])
    if report.get('selected_row_ids') != [row['row_id'] for row in rows[:8]]:
        raise ValueError('Search selection differs from the committed deterministic ranking')
    if not rows:
        raise ValueError('Search evidence has no ranked eligible design')
    return rows


def _complete(report):
    if report.get('status') != 'COMPLETE' or report.get('calculation_complete') is not True:
        raise ValueError('A complete scientific calculation is required')


def _require_implementation(reference, sources, *, search=False, response=False):
    modules = [
        'assembly/models/oa_tof/three_zone_numerics.py',
        'components/orthogonal_accelerator/three_zone_ideal_theory.py',
        'assembly/models/oa_tof/ideal_time_of_flight.py',
        'assembly/models/oa_tof/ideal_root_solver.py',
        'analysis/peak_metrics.py', 'analysis/spectra/widths.py',
        'physics/data/reference.json', 'physics/data/electron.json',
    ]
    if search:
        modules += ['applications/oa_three_zone_search.py', 'inputs/oa_ideal_design.py',
                    'assembly/models/oa_tof/three_zone_search.py']
    if response:
        modules += ['assembly/models/oa_tof/three_zone_response.py']
    for relative in modules:
        name = 'msplatform/' + relative
        if reference['implementation_sha256'].get(name) != sources[name]['sha256'].lower():
            raise ValueError('Consumed OA scientific implementation differs from the frozen source version')


def _benchmark(held, store, run_id, numerics, sources):
    report, author, tables, reference = held.enter_context(hold_ideal_run(store, run_id,
        role='oa_two_zone_benchmark_report', report_name='benchmark_report.json', author_name='benchmark_input.json'))
    if report.get('comparison_complete') is not True or report.get('status') != 'COMPLETE':
        raise ValueError('A qualified complete two-zone benchmark is required')
    require_matching_benchmark(numerics, author)
    _require_implementation(reference, sources)
    rows = tables['rows'].to_pylist()
    best = [row for row in rows if row['row_id'] == report.get('best_row_id')]
    if len(best) != 1 or best[0]['rank_index'] != 1 or best[0]['row_status'] != 'accepted_unique_root':
        raise ValueError('Benchmark best design differs from its actual ranked eligible row')
    baseline = [row for row in rows if row['row_id'] == report.get('reference_baseline_row_id')]
    if len(baseline) != 1 or baseline[0]['accelerator_zones'] != 2:
        raise ValueError('Benchmark has no exact recorded current-baseline row')
    return _outer(best[0]), _public_reference(reference), _outer(baseline[0])


def _decision(request, reference, action):
    if request.decision_path is None:
        raise ValueError('An explicit named design decision is required')
    record = file_record(Path(request.decision_path).resolve(strict=True), 'required_evidence')
    decision = load_design_decision(Path(record['path']))
    if (decision['action'] != action or decision['run_id'] != reference['run_id']
            or decision['report_sha256'] != reference['report']['sha256'].lower()):
        raise ValueError('Design decision does not authorize this exact result and action')
    return record


def _identity(author, references, sources, decision):
    value = {'author_sha256': author['sha256'], 'references': references,
             'implementation': {name: record['sha256'] for name, record in sources.items()},
             'decision_sha256': None if decision is None else decision['sha256']}
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _result(store, run_id, report):
    root = store.inspect_run(run_id)
    return dict(run_id=run_id, published_run=str(root), report_path=str(root / 'results' / REPORT),
        execution_status='succeeded', status='success' if report['calculation_complete'] else 'failed',
        scientific_assessment=report['scientific_assessment'], calculation_complete=report['calculation_complete'])


def evaluate_three_zone_search(request: OaThreeZoneSearchRequest, *, artifact_store) -> dict:
    if not isinstance(request, OaThreeZoneSearchRequest):
        raise TypeError('expected OaThreeZoneSearchRequest')
    if type(request.budget_bytes) is not int or request.budget_bytes <= 0:
        raise ValueError('budget_bytes must be a positive integer')
    original = file_record(Path(request.input_path).resolve(strict=True), 'required_evidence')
    with ExitStack() as held:
        verify_author = held.enter_context(guarded_input_records((original,)))
        document, context = load_design_input(Path(original['path']), SEARCH_SCHEMA)
        strategy = document['strategy']
        modules = _SOURCE_MODULES
        if strategy == 'coarse' and document['mode'] == 'response_guided':
            modules = (*modules, 'msplatform.assembly.models.oa_tof.three_zone_response')
        sources = ideal_source_records(modules, _RESOURCES)
        verify_sources = held.enter_context(guarded_input_records(sources.values()))
        def verify():
            verify_author()
            verify_sources()
        best, benchmark, _ = _benchmark(held, artifact_store, request.benchmark_run_id, document['numerics'], sources)
        references = {'benchmark': benchmark}
        supplemental = []
        options = dict(document.get('grid', {}))
        decision = None
        fixed_id = None
        if strategy == 'coarse' and document['mode'] == 'independent':
            if request.evidence_run_id is not None or request.decision_path is not None:
                raise ValueError('Independent coarse search does not consume response or decision evidence')
        else:
            if not request.evidence_run_id:
                raise ValueError('This search requires explicit qualified predecessor evidence')
            response = strategy == 'coarse'
            report, author, tables, reference = held.enter_context(hold_ideal_run(artifact_store, request.evidence_run_id,
                role='oa_three_zone_response_report' if response else ROLE,
                report_name='response_report.json' if response else REPORT,
                author_name='response_input.json' if response else AUTHOR))
            if author['numerics'] != document['numerics']:
                raise ValueError('Search and predecessor numerical/physical identities differ')
            _require_implementation(reference, sources, search=not response, response=response)
            if response:
                if (report.get('status') != 'COMPLETE'
                        or report.get('comparison_mode') != 'authorized_benchmark_extension'
                        or report.get('research_authorization_asserted') is not True
                        or report.get('scientific_assessment') != 'SPARSE_THIRD_DIRECTION_AND_FINITE_WIDTH_SIGNAL_SUPPORTED'
                        or report.get('source_benchmark', {}).get('run_id') != request.benchmark_run_id):
                    raise ValueError('Research coarse search requires a qualified complete response')
                rows = sorted((row for row in tables['rows'].to_pylist() if row['rank_index'] is not None),
                              key=lambda row: row['rank_index'])[:8]
                if (report.get('selected_row_ids') != [row['row_id'] for row in rows]
                        or not rows or any(row['accelerator_zones'] != 3 for row in rows)):
                    raise ValueError('Response has no selected three-zone points')
                supplemental = [_outer(row) for row in rows]
            else:
                _complete(report)
                if report.get('strategy') != ('coarse' if strategy == 'refine' else 'refine'):
                    raise ValueError('Search predecessor has the wrong named strategy')
                if report.get('mode') != document['mode'] or report['benchmark']['run_id'] != request.benchmark_run_id:
                    raise ValueError('Search lineage has a different mode or two-zone benchmark')
                ranked = _ranked(report, tables)
                if strategy == 'refine':
                    options = dict(document['neighborhood'], selected_points=[_outer(row) for row in ranked[:8]])
                else:
                    if report['scientific_assessment'] != 'REFINEMENT_BOUNDARY_OR_COVERAGE_LIMITED':
                        raise ValueError('Expansion requires a completed boundary/coverage-limited refinement')
                    decision = _decision(request, reference, 'expand')
                    held.enter_context(guarded_input_records((decision,)))
                    fixed_id = hashlib.sha256(('oa-three-zone-expand:' + request.evidence_run_id).encode()).hexdigest()[:32]
            references['evidence'] = _public_reference(reference)
        if strategy != 'expand' and request.decision_path is not None:
            raise ValueError('Only expansion consumes a search decision')
        rows = search_rows(context, strategy=strategy, **options)
        if any(not context.theory_domain[name]['minimum'] <= value <= context.theory_domain[name]['maximum']
               for row in rows for name, value in row['outer'].items()):
            raise ValueError('Search coordinates escape the explicitly frozen domain')
        identity = _identity(original, references, sources, decision)
        if fixed_id is not None:
            try:
                prior = artifact_store.run_status(fixed_id)
            except KeyError:
                prior = None
            if prior is not None:
                if prior['execution_status'] != 'succeeded' or prior['publication_status'] != 'ready':
                    raise ValueError('This refinement expansion is active or failed; no second dispatch is permitted')
                previous, _, _, _ = held.enter_context(hold_ideal_run(artifact_store, fixed_id,
                    role=ROLE, report_name=REPORT, author_name=AUTHOR))
                if previous.get('execution_identity') != identity:
                    raise ValueError('Expansion author, approval, evidence or implementation changed')
                return _result(artifact_store, fixed_id, previous)
        verify()
        with publish_ideal_run(artifact_store, source_records=sources, author_record=original,
                author_name=AUTHOR, references=references, budget=request.budget_bytes,
                decision_record=decision, run_id=fixed_id) as (run_id, output):
            outcome = evaluate_search(context, strategy=strategy, rows=rows, best_two_zone=best,
                                      supplemental_points=supplemental)
            actual = [*outcome.rows, *outcome.supplemental_rows]
            zones = {row.record['row_id']: 3 for row in actual}
            if outcome.benchmark is not None:
                actual.append(outcome.benchmark)
                zones[outcome.benchmark.record['row_id']] = 2
            products = write_ideal_evaluation_products(output, actual, ranked_rows=outcome.ranked,
                input_sha256=original['sha256'], accelerator_zones_by_row=zones)
            report = dict(schema_version=1, role=ROLE, status='COMPLETE' if outcome.complete else 'INCOMPLETE',
                calculation_complete=outcome.complete, strategy=strategy, mode=document['mode'],
                scientific_assessment=outcome.conclusion, scope=SCOPE,
                input=dict(original, path='inputs/' + AUTHOR), products=products,
                benchmark=benchmark, evidence=references.get('evidence'), execution_identity=identity,
                selected_row_ids=[row.record['row_id'] for row in outcome.ranked[:8]],
                frozen_primary_row_id=outcome.ranked[0].record['row_id'] if strategy == 'expand' and outcome.ranked else None,
                coverage=dict(planned_grid_rows=len(rows), evaluated_grid_rows=outcome.completed_rows,
                    supplemental_rows=len(outcome.supplemental_rows), supplemental_rows_in_planned_census=False),
                scientific_details=outcome.scientific_assessment)
            write_json_atomic(output / REPORT, report, allow_nan=False)
        return _result(artifact_store, run_id, report)

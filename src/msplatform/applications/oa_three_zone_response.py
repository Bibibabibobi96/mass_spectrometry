"""Independent response and explicitly authorized benchmark-extension admission."""
from __future__ import annotations
from contextlib import contextmanager,ExitStack
from dataclasses import dataclass
from pathlib import Path
import sys
import numpy as np
import scipy
from msplatform.applications.oa_ideal_publication import hold_ideal_run,publish_ideal_run,ideal_source_records
from msplatform.inputs.oa_three_zone_response import OaThreeZoneResponseRequest,load_response_input,load_extension_decision
from msplatform.inputs.oa_ideal_numerics import require_matching_benchmark
from msplatform.assembly.models.oa_tof import three_zone_numerics as numerics
from msplatform.assembly.models.oa_tof.three_zone_response import evaluate_three_zone_response as _evaluate_response
from msplatform.assembly.models.oa_tof.two_zone_benchmark import benchmark_rows
from msplatform.results.oa_ideal_evaluations import write_ideal_evaluation_products
from msplatform.contracts.machine_contracts import validate_schema
from msplatform.io.manifest_records import file_record,guarded_input_records
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.execution.recorded_file_removal import write_json_atomic


@dataclass(frozen=True)
class PreparedThreeZoneResponse:
    document: dict
    context: numerics.ThreeZoneNumerics
    rows: list[dict]
    reference_outer: dict | None
    author_record: dict
    source_records: dict
    decision_record: dict | None
    references: dict
    cancelled_reason: str | None = None


def _sources():
    modules=('msplatform.inputs.oa_three_zone_response','msplatform.applications.oa_three_zone_response',
        'msplatform.inputs.oa_ideal_numerics','msplatform.applications.oa_ideal_publication',
        'msplatform.assembly.models.oa_tof.three_zone_response','msplatform.assembly.models.oa_tof.three_zone_numerics',
        'msplatform.assembly.models.oa_tof.two_zone_benchmark','msplatform.assembly.models.oa_tof.three_zone_oracle',
        'msplatform.results.oa_ideal_evaluations','msplatform.contracts.machine_contracts',
        'msplatform.contracts.particle_physics','msplatform.io.strict_json',
        'msplatform.analysis.peak_metrics','msplatform.analysis.spectra.widths',
        numerics.AffineSource.__module__,numerics.ReflectronGeometry.__module__,numerics.RootCollection.__module__)
    resources=('contracts/schemas/oa_three_zone_response_input.schema.json',
        'contracts/schemas/oa_three_zone_extension_decision.schema.json','contracts/schemas/oa_ideal_numerics.schema.json',
        'contracts/schemas/oa_two_zone_benchmark_input.schema.json','contracts/schemas/oa_three_zone_oracle_input.schema.json',
        'physics/data/reference.json','physics/data/electron.json')
    return ideal_source_records(tuple(dict.fromkeys(modules)),resources)


def _same_math(reference,sources,*,oracle=False):
    modules=(numerics.AffineSource.__module__,numerics.ReflectronGeometry.__module__,
        'msplatform.contracts.particle_physics','msplatform.assembly.models.oa_tof.three_zone_oracle')
    if not oracle:
        modules+=('msplatform.assembly.models.oa_tof.three_zone_numerics',numerics.RootCollection.__module__,
                  'msplatform.analysis.peak_metrics','msplatform.analysis.spectra.widths')
    paths=[name.replace('.','/')+'.py' for name in modules]
    paths+=['msplatform/physics/data/reference.json','msplatform/physics/data/electron.json']
    for path in paths:
        if reference['implementation_sha256'].get(path)!=sources[path]['sha256'].lower():
            raise ValueError('Response and its scientific basis use different frozen mathematical implementations')


def _selected_benchmark(report,author,tables,reference,document):
    if (report.get('comparison_complete') is not True or report.get('status')!='COMPLETE'
            or report.get('target_met') is not False
            or report.get('scientific_assessment')!='TWO_ZONE_TARGET_NOT_MET_IN_FROZEN_DOMAIN_BRANCH'):
        raise ValueError('Research response requires a complete benchmark with its target not met')
    if document['benchmark_input_sha256'].lower()!=reference['input']['sha256'].lower():
        raise ValueError('Research response is not bound to the approved benchmark input')
    validate_schema(author,'oa_two_zone_benchmark_input.schema.json')
    require_matching_benchmark(document['numerics'],author)
    for source_key,target_key in (('d1_mm','zone1_length_mm'),('l23_mm','downstream_length_mm'),('delta_v1_v','zone1_voltage_drop_v')):
        if document['numerics']['domain'][source_key]!=author['domain'][target_key]:
            raise ValueError('Research response and benchmark have different declared domains')
    if document['reference_baseline']!={key:author['reference_baseline'][value] for key,value in
        (('d1_mm','zone1_length_mm'),('l23_mm','downstream_length_mm'),('delta_v1_v','zone1_voltage_drop_v'))}:
        raise ValueError('Research response and benchmark have different baseline geometry')
    requested=benchmark_rows(author['domain'],author['reference_baseline']);rows=tables['rows'].to_pylist()
    if len(rows)!=len(requested) or report['coverage']['evaluated_rows']!=len(requested):
        raise ValueError('Benchmark does not cover its complete declared row set')
    for expected,actual in zip(requested,rows,strict=True):
        outer=expected['outer']
        if (actual['row_id']!=expected['row_id'] or actual['role']!=expected['arm_role']
                or (actual['zone1_length_mm'],actual['downstream_length_mm'],actual['zone1_voltage_drop_v'],actual['split_fraction'])
                !=(outer['d1_mm'],outer['l23_mm'],outer['delta_v1_v'],outer['lambda'])):
            raise ValueError('Benchmark row geometry or identity differs from its declared domain')
    selected=[row for row in rows if row['row_id']==report.get('best_row_id')]
    if len(selected)!=1 or selected[0]['rank_index']!=1 or selected[0]['accelerator_zones']!=2 or selected[0]['accepted_root_count']!=1:
        raise ValueError('Benchmark best point is not its unique accepted, first-ranked root')
    best=selected[0]
    return dict(d1_mm=best['zone1_length_mm'],l23_mm=best['downstream_length_mm'],
                delta_v1_v=best['zone1_voltage_drop_v'],**{'lambda':best['split_fraction']})


@contextmanager
def prepare_three_zone_response(request: OaThreeZoneResponseRequest,*,artifact_store):
    """Hold the explicit science and optional human choice before any calculation Run."""
    if not isinstance(request,OaThreeZoneResponseRequest):raise TypeError('expected OaThreeZoneResponseRequest')
    if type(request.budget_bytes) is not int or request.budget_bytes<=0:raise ValueError('budget_bytes must be a positive integer')
    author=file_record(Path(request.input_path).resolve(strict=True),'required_evidence');sources=_sources()
    decision_record=None if request.operator_decision_path is None else file_record(Path(request.operator_decision_path).resolve(strict=True),'required_evidence')
    with ExitStack() as held:
        verify=held.enter_context(guarded_input_records((author,*sources.values(),*(() if decision_record is None else (decision_record,)))))
        document,context,rows=load_response_input(Path(author['path']));verify()
        mode=document['comparison_mode']
        if mode=='independent_reference':
            if request.benchmark_run_id is not None or decision_record is not None:
                raise ValueError('Independent response does not consume a research benchmark or approval ticket')
            reference=dict(document['reference_two_zone_outer'],**{'lambda':.5})
            yield PreparedThreeZoneResponse(document,context,rows,reference,author,sources,None,{})
            verify();return
        if request.benchmark_run_id is None or decision_record is None:
            raise ValueError('Research response requires an explicit benchmark and human decision input')
        decision=load_extension_decision(Path(decision_record['path']));verify()
        if (not decision['approved_by'].strip() or not decision['reason'].strip()
                or decision['benchmark_run_id']!=request.benchmark_run_id
                or decision['benchmark_input_sha256'].lower()!=document['benchmark_input_sha256'].lower()):
            raise ValueError('Human decision does not bind this benchmark-bound research request')
        if decision['decision'] in ('stop','require_successor'):
            yield PreparedThreeZoneResponse(document,context,rows,None,author,sources,decision_record,{},decision['decision'])
            verify();return
        report,basis,tables,basis_ref=held.enter_context(hold_ideal_run(artifact_store,request.benchmark_run_id,
            role='oa_two_zone_benchmark_report',report_name='benchmark_report.json',author_name='benchmark_input.json'))
        if decision['benchmark_report_sha256'].lower()!=basis_ref['report']['sha256'].lower():
            raise ValueError('Human approval belongs to a different benchmark result')
        _same_math(basis_ref,sources)
        reference=_selected_benchmark(report,basis,tables,basis_ref,document)
        oracle_ref=report['oracle']
        oracle,oracle_author,_,actual_oracle=held.enter_context(hold_ideal_run(artifact_store,oracle_ref['run_id'],
            role='oa_three_zone_oracle_report',report_name='oracle_report.json',author_name='oracle_input.json',require_evaluations=False))
        for name in ('manifest','report','input'):
            if (oracle_ref[name]['sha256'].lower()!=actual_oracle[name]['sha256'].lower()
                    or oracle_ref[name]['bytes']!=actual_oracle[name]['bytes']):
                raise ValueError('Benchmark oracle binding differs from the actual Store product')
        _same_math(actual_oracle,sources,oracle=True)
        if (oracle.get('status')!='PASS' or oracle.get('scientific_assessment')!='THEORY_ORACLE_SUPPORTED'
                or any(oracle['facts'].get(key) is not True for key in ('fixture_passed','derivative_fixture_passed','eta_zero_passed','focus_translation_policy_passed'))
                or oracle_author['source']!=document['numerics']['source'] or oracle_author['reflectron']!=document['numerics']['reflectron']
                or oracle_author['inner']!=document['numerics']['branch_reference']['inner']
                or oracle_author['outer']['nominal_energy_per_charge_v']!=document['numerics']['nominal_energy_per_charge_v']):
            raise ValueError('Research response requires the same qualified oracle and frozen branch reference')
        references={'benchmark':basis_ref,'oracle':actual_oracle}
        yield PreparedThreeZoneResponse(document,context,rows,reference,author,sources,decision_record,references)
        verify()


def evaluate_three_zone_response(request: OaThreeZoneResponseRequest,*,artifact_store)->dict:
    with prepare_three_zone_response(request,artifact_store=artifact_store) as prepared:
        if prepared.cancelled_reason is not None:
            return {'status':'cancelled','run_id':None,'reason':prepared.cancelled_reason,'comparison_mode':prepared.document['comparison_mode']}
        qualified=prepared.document['comparison_mode']=='authorized_benchmark_extension'
        with publish_ideal_run(artifact_store,source_records=prepared.source_records,author_record=prepared.author_record,
            author_name='response_input.json',references=prepared.references,budget=request.budget_bytes,
            decision_record=prepared.decision_record) as (run_id,output):
            outcome=_evaluate_response(prepared.context,prepared.rows,reference_outer=prepared.reference_outer,
                performance_limits=prepared.context.scientific_gates['three_zone_performance_relative_to_best_two_zone'],
                qualified_benchmark=qualified)
            products=write_ideal_evaluation_products(output,outcome.rows,ranked_rows=outcome.ranked,
                input_sha256=prepared.author_record['sha256'],accelerator_zones_by_row=outcome.accelerator_zones_by_row)
            selected=[row.record['row_id'] for row in outcome.ranked[:8]]
            report={'schema_version':1,'role':'oa_three_zone_response_report',
                'status':'COMPLETE' if outcome.complete else 'INCOMPLETE','scientific_assessment':outcome.conclusion,
                'comparison_mode':prepared.document['comparison_mode'],'research_authorization_asserted':qualified,
                'input':dict(prepared.author_record,path='inputs/response_input.json'),
                'numerics_sha256':canonical_json_sha256(prepared.document['numerics']),
                'products':products,'selected_row_ids':selected,'reference_row_id':outcome.reference_row_id,
                'source_benchmark':prepared.references.get('benchmark'),
                'branch_reference_source':prepared.references.get('oracle'),
                'operator_decision':None if prepared.decision_record is None else dict(prepared.decision_record,path='inputs/operator_decision.json'),
                'coverage':{'requested_panel_rows':len(prepared.rows),'evaluated_panel_rows':outcome.panel_rows,
                    'supplemental_reference_rows':1,'total_evaluated_rows':len(outcome.rows)},
                'scope':'Explicit ideal-model panel/reference response only; no real-field, manufacturing or instrument qualification.',
                'runtime':{'python_version':sys.version.split()[0],'numpy_version':np.__version__,'scipy_version':scipy.__version__}}
            write_json_atomic(output/'response_report.json',report,allow_nan=False)
        published=artifact_store.inspect_run(run_id)
    return {'status':'success' if outcome.complete else 'failed','run_id':run_id,'published_run':str(published),
        'comparison_complete':outcome.complete,'comparison_mode':report['comparison_mode'],
        'scientific_assessment':outcome.conclusion,'report_path':str(published/'results/response_report.json')}

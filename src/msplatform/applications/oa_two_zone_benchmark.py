"""Independent two-zone benchmark admission and common Store publication."""
from __future__ import annotations
from contextlib import contextmanager, ExitStack
from dataclasses import asdict
from importlib.resources import files
import json
from pathlib import Path
import re
import sys
import numpy as np
import scipy
import pyarrow
from msplatform.inputs.oa_two_zone_benchmark import OaTwoZoneBenchmarkRequest, load_benchmark_input
from msplatform.inputs.oa_three_zone_oracle import load_oracle_input
from msplatform.assembly.models.oa_tof.three_zone_oracle import validate_three_zone_oracle
from msplatform.assembly.models.oa_tof.two_zone_benchmark import compare_two_zone
from msplatform.results.oa_ideal_evaluations import write_ideal_evaluation_products
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.io.strict_json import load_json_object
from msplatform.execution.inputs import resolve_python_module_sources
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.recorded_file_removal import write_json_atomic

_PHYSICS_MODULES = ('msplatform.assembly.models.oa_tof.three_zone_oracle',
    'msplatform.components.orthogonal_accelerator.three_zone_ideal_theory',
    'msplatform.assembly.models.oa_tof.ideal_time_of_flight',
    'msplatform.contracts.particle_physics')
_SOURCE_MODULES = (*_PHYSICS_MODULES,'msplatform.inputs.oa_two_zone_benchmark',
    'msplatform.inputs.oa_three_zone_oracle','msplatform.inputs.oa_ideal_numerics','msplatform.applications.oa_two_zone_benchmark',
    'msplatform.assembly.models.oa_tof.three_zone_numerics','msplatform.assembly.models.oa_tof.two_zone_benchmark',
    'msplatform.results.oa_ideal_evaluations','msplatform.assembly.models.oa_tof.ideal_root_solver',
    'msplatform.analysis.peak_metrics','msplatform.analysis.spectra.widths',
    'msplatform.contracts.machine_contracts','msplatform.io.strict_json')


def _source_records():
    package=Path(str(files('msplatform'))).resolve()
    sources = {name.replace('.', '/') + '.py': path
               for name, path in resolve_python_module_sources(_SOURCE_MODULES).items()}
    for relative in ('contracts/schemas/oa_two_zone_benchmark_input.schema.json',
                     'contracts/schemas/oa_three_zone_oracle_input.schema.json',
                     'physics/data/reference.json','physics/data/electron.json'):
        sources['msplatform/'+relative]=package/relative
    return {name:file_record(path,'required_evidence') for name,path in sources.items()}


@contextmanager
def _held_oracle(store, run_id, document, sources):
    """Use a ready ordinary Store Run, not native-stage or unbound receipt authority."""
    try:
        root=store.inspect_run(run_id)
    except KeyError as error:
        raise ValueError('oracle must be a ready Run in the selected ArtifactStore') from error
    manifest_path=root/'run_manifest.json'
    manifest_record=file_record(manifest_path,'required_evidence')
    with guarded_input_records((manifest_record,)) as verify_manifest:
        manifest=load_json_object(manifest_path)
        verify_manifest()
        if manifest.get('execution_status')!='succeeded':
            raise ValueError('benchmark requires a completed successful oracle calculation')
        records={}
        for name,value in manifest['files'].items():
            path=(root/name).resolve(strict=True)
            if not path.is_relative_to(root.resolve()):
                raise ValueError('oracle member escapes its Store owner')
            records[name]=dict(value,path=str(path))
        if not {'results/oracle_report.json','inputs/oracle_input.json','inputs/source_inventory.json'}.issubset(records):
            raise ValueError('selected Store Run is not a complete independent oracle product')
        with guarded_input_records(records.values()) as verify_members:
            if store.inspect_run(run_id)!=root:
                raise ValueError('oracle Store identity changed')
            report=load_json_object(root/'results/oracle_report.json')
            verify_members()
            if (type(report.get('schema_version')) is not int or report['schema_version']!=1
                    or report.get('role')!='oa_three_zone_oracle_report' or report.get('status')!='PASS'
                    or report.get('scientific_assessment')!='THEORY_ORACLE_SUPPORTED'):
                raise ValueError('benchmark requires a genuine PASS oracle; failed oracle cannot authorize comparison')
            original=records['inputs/oracle_input.json']
            if (report['input'].get('path')!='inputs/oracle_input.json'
                    or report['input'].get('bytes')!=original['bytes']
                    or report['input'].get('sha256','').lower()!=original['sha256'].lower()):
                raise ValueError('oracle report input differs from its Store commitment')
            oracle_input,models=load_oracle_input(root/'inputs/oracle_input.json')
            verify_members()
            if (oracle_input['source']!=document['source'] or oracle_input['reflectron']!=document['reflectron']
                    or float(oracle_input['outer']['nominal_energy_per_charge_v'])!=float(document['nominal_energy_per_charge_v'])):
                raise ValueError('benchmark and oracle physical source/reflectron/energy identities differ')
            inventory=load_json_object(root/'inputs/source_inventory.json')
            verify_members()
            physics=[name.replace('.','/')+'.py' for name in _PHYSICS_MODULES]
            physics+=['msplatform/physics/data/reference.json','msplatform/physics/data/electron.json']
            for name in physics:
                recorded=inventory[name]
                member=records.get(recorded['path'])
                if (member is None or member['bytes']!=recorded['bytes']
                        or member['sha256'].lower()!=recorded['sha256'].lower()
                        or recorded['sha256'].lower()!=sources[name]['sha256'].lower()):
                    raise ValueError('oracle physical implementation differs from the frozen benchmark protocol')
            passed,facts=validate_three_zone_oracle(*models,expected=oracle_input['expected'],
                expected_derivatives=oracle_input['expected_derivatives'],relative_tolerance=oracle_input['relative_tolerance'])
            if (not passed or report['facts']!=json.loads(json.dumps(facts,allow_nan=False))
                    or report['normalized_source']!=asdict(models[0])
                    or report['relative_tolerance']!=oracle_input['relative_tolerance']):
                raise ValueError('oracle PASS claim does not match the same verified physical calculation')
            verify_manifest();verify_members()
            yield dict(run_id=run_id,manifest=manifest_record,report=records['results/oracle_report.json'],
                       input=original)
            if store.inspect_run(run_id)!=root:
                raise ValueError('oracle Store product changed during benchmark publication')


def evaluate_two_zone_benchmark(request: OaTwoZoneBenchmarkRequest, *, artifact_store) -> dict:
    if not isinstance(request,OaTwoZoneBenchmarkRequest):
        raise TypeError('expected OaTwoZoneBenchmarkRequest')
    if type(request.budget_bytes) is not int or request.budget_bytes<=0:
        raise ValueError('budget_bytes must be a positive integer')
    if not isinstance(request.oracle_run_id,str) or not re.fullmatch('[0-9a-f]{32}',request.oracle_run_id):
        raise ValueError('oracle_run_id must be an explicit ordinary Store run identity')
    original=file_record(Path(request.input_path).resolve(strict=True),'required_evidence')
    sources=_source_records()
    with ExitStack() as held:
        verify_inputs=held.enter_context(guarded_input_records((original,*sources.values())))
        document,context,rows=load_benchmark_input(Path(original['path']))
        verify_inputs()
        oracle_reference=held.enter_context(_held_oracle(artifact_store,request.oracle_run_id,document,sources))
        run_id,work=artifact_store.begin_run(scope="orthogonal-accelerator", operation="two-zone-benchmark")
        with artifact_store.run_writer(run_id):
            try:
                with artifact_store.reserve(request.budget_bytes):
                    artifact_store.mark_running(run_id)
                    inputs=work/'inputs';inputs.mkdir()
                    frozen=freeze_file(Path(original['path']),inputs/'benchmark_input.json',retention_role='required_evidence')
                    inventory={}
                    for relative,record in sources.items():
                        target=inputs/'source'/relative;target.parent.mkdir(parents=True,exist_ok=True)
                        value=freeze_file(Path(record['path']),target,retention_role='required_evidence')
                        inventory[relative]=dict(value,path=target.relative_to(work).as_posix())
                    write_json_atomic(inputs/'source_inventory.json',inventory,allow_nan=False)
                    write_json_atomic(inputs/'oracle_reference.json',oracle_reference,allow_nan=False)
                    outcome=compare_two_zone(context,rows,sufficiency_limits=document['sufficiency_limits'])
                    verify_inputs()
                    output=work/'results';output.mkdir()
                    products=write_ideal_evaluation_products(output,outcome.rows,ranked_rows=outcome.ranked,
                        input_sha256=original['sha256'],
                        accelerator_zones_by_row={row.record['row_id']:2 for row in outcome.rows})
                    target_met=outcome.complete and outcome.conclusion=='TWO_ZONE_TARGET_MET_IN_FROZEN_DOMAIN_BRANCH'
                    report={'schema_version':1,'role':'oa_two_zone_benchmark_report',
                        'status':'COMPLETE' if outcome.complete else 'INCOMPLETE','scientific_assessment':outcome.conclusion,
                        'comparison_complete':outcome.complete,'target_met':target_met,
                        'mass_to_charge_th':context.mass_to_charge_th,
                        'input':dict(frozen,path='inputs/benchmark_input.json'),'oracle':oracle_reference,
                        'coverage':{'requested_grid_rows':len(rows)-1,'baseline_rows':1,'evaluated_rows':len(outcome.rows),
                            'accepted_unique_root_rows':sum(row.eligible for row in outcome.rows),
                            'ambiguous_root_rows':sum(row.record['row_status']=='ambiguous_multiple_accepted_roots' for row in outcome.rows)},
                        'products':products,'best_row_id':outcome.best_row_id,'reference_baseline_row_id':outcome.baseline_row_id,
                        'scope':'Only the explicitly declared frozen ideal-model domain; no real-field or engineering qualification.',
                        'runtime':{'python_version':sys.version.split()[0],'numpy_version':np.__version__,
                                   'scipy_version':scipy.__version__,'pyarrow_version':pyarrow.__version__}}
                    write_json_atomic(output/'benchmark_report.json',report,allow_nan=False)
                    verify_inputs()
                    artifact_store.publish_run(work,run_id=run_id)
            except Exception as error:
                status=artifact_store.run_status(run_id)['execution_status']
                if status=='queued':artifact_store.set_queued_reason(run_id,str(error))
                elif status=='running':artifact_store.finish_run(run_id,'failed',reason=str(error))
                raise
        published=artifact_store.inspect_run(run_id)
    return {'run_id':run_id,'published_run':str(published),'execution_status':'succeeded',
        'status':'success' if outcome.complete else 'failed','scientific_assessment':outcome.conclusion,
        'comparison_complete':outcome.complete,'target_met':target_met,'report_path':str(published/'results/benchmark_report.json')}

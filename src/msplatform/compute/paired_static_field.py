"""Calculate one explicit common-BVP paired static field diagnostic."""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
from functools import partial
import json
from pathlib import Path
from typing import Literal

from msplatform.adapters.comsol.paired_static_model_source import (
    guard_paired_failed_prepared_model, guard_paired_saved_model, guard_paired_saved_samples,
)
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path, require_completed_terminal_publication, verify_record
from msplatform.workflows.paired_accelerator_static_field.store_workflow import _action


@dataclass(frozen=True)
class PairedStaticFieldRequest:
    """One common BVP author file and an explicit COMSOL input choice.

    SIMION still executes its existing independent leg. A missing, invalid or
    incompatible selected source never falls back to fresh COMSOL computation.
    """

    bvp_request_path: Path
    comsol_source: Literal['fresh', 'saved_samples', 'saved_model', 'failed_prepared'] = 'fresh'
    source_manifest: Path | None = None

    def __post_init__(self):
        if not isinstance(self.bvp_request_path, Path):
            raise TypeError('paired BVP request must be an explicit Path')
        if self.comsol_source not in {'fresh', 'saved_samples', 'saved_model', 'failed_prepared'}:
            raise ValueError('unknown paired COMSOL source choice')
        if (self.comsol_source == 'fresh') != (self.source_manifest is None):
            raise ValueError('fresh forbids a source manifest; selected reuse requires one')
        if self.source_manifest is not None and not isinstance(self.source_manifest, Path):
            raise TypeError('paired source manifest must be an explicit Path')


def calculate_paired_static_field(request: PairedStaticFieldRequest, *, context, artifact_store,
                                 run_id: str, committed_new_bytes: int) -> dict:
    """Use the existing explicit source admissions and single managed stage."""
    if type(committed_new_bytes) is not int or committed_new_bytes <= 0:
        raise ValueError('paired static requires a positive Store budget')
    if not isinstance(request, PairedStaticFieldRequest):
        raise TypeError('expected PairedStaticFieldRequest')
    request_path = request.bvp_request_path.resolve(strict=True)
    selected = request.source_manifest
    saved_model_manifest = selected if request.comsol_source == 'saved_model' else None
    saved_samples_manifest = selected if request.comsol_source == 'saved_samples' else None
    prepared_model_manifest = selected if request.comsol_source == 'failed_prepared' else None
    source_kind = request.comsol_source
    caller_record = file_record(Path(__file__).resolve(), 'required_evidence')
    request_record=file_record(request_path,'required_evidence')
    stage,policy=read_stage_policy(context,'paired_accelerator_static_field')
    with ExitStack() as guards:
        guards.enter_context(guarded_file_identity(Path(caller_record['path']), expected_bytes=caller_record['bytes'], expected_sha256=caller_record['sha256']))
        guards.enter_context(guarded_file_identity(request_path,expected_bytes=request_record['bytes'],expected_sha256=request_record['sha256']))
        request=json.loads(request_path.read_text(encoding='utf-8-sig'))
        verify_record('paired static request',request_record)
        if set(request.get('source_records',{}))!={'parent_manifest','frontend_geometry','oatof_resolved'}:
            raise ValueError('paired static request source records differ')
        sources={}
        for name,value in request['source_records'].items():
            path=record_path(value,base_dir=request_path.parent).resolve(strict=True)
            record=dict(value,path=str(path),exists=True,retention_role='required_evidence')
            verify_record('paired static '+name,record)
            guards.enter_context(guarded_file_identity(path,expected_bytes=record['bytes'],expected_sha256=record['sha256']))
            sources[name]=record
        parent_path=Path(sources['parent_manifest']['path'])
        require_completed_terminal_publication(parent_path)
        parent=json.loads(parent_path.read_text(encoding='utf-8-sig'))
        if parent.get('role')!='simulation_run_manifest' or parent.get('status')!='success':
            raise ValueError('paired static parent must be successfully published')
        saved_model=(guards.enter_context(guard_paired_saved_model(artifact_store,saved_model_manifest))
                     if saved_model_manifest is not None else None)
        if prepared_model_manifest is not None:
            saved_model=guards.enter_context(guard_paired_failed_prepared_model(artifact_store,prepared_model_manifest))
        saved_samples=(guards.enter_context(guard_paired_saved_samples(artifact_store,saved_samples_manifest))
                       if saved_samples_manifest is not None else None)
        return run_managed_stage(context,descriptor=dict(project='instrument_assembly',mode='paired_accelerator_static_field',
                software=['SIMION 2020','COMSOL 6.4','MATLAB R2025b']),run_id=run_id,
            payload=dict(qualification='descriptive_only_no_equivalence_tolerance', comsol_source=source_kind),committed_new_bytes=committed_new_bytes,
            commitment_inputs=[caller_record,request_record,*sources.values(),policy,*([saved_model['manifest'],saved_model['plan'],
                saved_model['solution'],saved_model['model'],*saved_model.get('source_chain',[])] if saved_model is not None else []),
                *([saved_samples['manifest'],saved_samples['plan'],saved_samples['samples'],saved_samples['facts']]
                  if saved_samples is not None else [])],retention=stage['artifact_retention'],
            expected_operation_ids=(['paired_simion','paired_analysis'] if saved_samples else ['paired_simion','paired_comsol','paired_analysis']),
            operation_dependencies={'paired_analysis':(['paired_simion'] if saved_samples else ['paired_simion','paired_comsol'])},
            action=partial(_action,caller_record=caller_record,request_record=request_record,source_records=sources,source_base=request_path.parent,
                limits=stage['limits'],saved_model=saved_model,saved_samples=saved_samples),
            action_record=file_record(Path(_action.__code__.co_filename).resolve(),'required_evidence'),artifact_store=artifact_store,
            completion_api=no_particle_batch_completion_api,
            use_short_execution_path=True)

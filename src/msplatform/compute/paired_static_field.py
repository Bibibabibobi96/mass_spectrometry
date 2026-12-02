"""Calculate one explicit common-BVP paired static field diagnostic."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from msplatform.io.manifest_records import file_record
from msplatform.workflows.paired_accelerator_static_field.store_workflow import execute_paired_static_field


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
    return execute_paired_static_field(request.bvp_request_path, request.comsol_source, request.source_manifest,
        caller_record=file_record(Path(__file__).resolve(), 'required_evidence'), context=context,
        artifact_store=artifact_store, run_id=run_id, committed_new_bytes=committed_new_bytes)

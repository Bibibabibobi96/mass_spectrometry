"""One typed finite-pulse diagnostic using the current admitted paired static source."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Mapping

from msplatform.applications.paired_accelerator_pulse import execute_paired_accelerator_pulse
from msplatform.io.manifest_records import file_record


@dataclass(frozen=True)
class PairedAcceleratorPulseRequest:
    """Complete author-file identity and explicit preparation/execution choice.

    A predecessor is an exact published terminal manifest identity. It authorizes
    only compatible completed evidence; missing or changed units still execute
    through the existing whole-unit scheduler, never through an archival selector.
    """
    author_request: Mapping[str, Any]
    mode: Literal['prepare', 'execute']
    predecessor_manifest: Mapping[str, Any] | None = None

    def __post_init__(self):
        if self.mode not in {'prepare', 'execute'}:
            raise ValueError('pulse mode must explicitly be prepare or execute')
        if self.mode == 'prepare' and self.predecessor_manifest is not None:
            raise ValueError('preparation does not consume predecessor completion evidence')
        for record in (self.author_request, self.predecessor_manifest):
            if record is None:
                continue
            if (not isinstance(record, Mapping) or type(record.get('bytes')) is not int
                    or record['bytes'] < 0 or not isinstance(record.get('sha256'), str)
                    or len(record['sha256']) != 64
                    or any(c not in '0123456789abcdefABCDEF' for c in record['sha256'])
                    or record.get('exists') is not True
                    or not isinstance(record.get('path'), str)
                    or not Path(record['path']).is_absolute()):
                raise ValueError('pulse input requires a complete absolute file identity')


def calculate_paired_accelerator_pulse(request: PairedAcceleratorPulseRequest, *, context,
        artifact_store, run_id: str, committed_new_bytes: int, solver_authorized: bool = False,
        execution_budget_path: Path | None = None) -> dict:
    """Run one common Run/Store owner; preparation never launches native solvers."""
    if not isinstance(request, PairedAcceleratorPulseRequest):
        raise TypeError('expected PairedAcceleratorPulseRequest')
    return execute_paired_accelerator_pulse(request.author_request, request.mode,
        request.predecessor_manifest, context=context, artifact_store=artifact_store,
        caller_record=file_record(Path(__file__).resolve(), 'required_evidence'), run_id=run_id,
        committed_new_bytes=committed_new_bytes, solver_authorized=solver_authorized,
        execution_budget_path=execution_budget_path)

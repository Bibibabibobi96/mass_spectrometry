"""Explicit recorded authorities for independent RF interface assessment."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from msplatform.io.manifest_records import validate_file_record


@dataclass(frozen=True)
class RFInterfaceAssessmentRequest:
    component_regression: dict
    interface_comparison: dict
    field_convergence: dict
    phase_diagnostics: dict
    internal_release: dict
    mode: dict
    integration_contract: dict | None = None
    functional_result: dict | None = None

    def __post_init__(self):
        for name in ('component_regression', 'interface_comparison', 'field_convergence',
                     'phase_diagnostics', 'internal_release', 'mode', 'integration_contract', 'functional_result'):
            value = getattr(self, name)
            if value is None and name in {'integration_contract', 'functional_result'}:
                continue
            record = validate_file_record(value, name)
            if not Path(record['path']).is_absolute():
                raise ValueError('RF integration assessment requires explicit absolute FileRecords')
            object.__setattr__(self, name, record)

"""Read-only comparisons of explicitly recorded OA exports, without native replay."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from msplatform.io.manifest_records import validate_file_record


@dataclass(frozen=True)
class OaCrossSolverReanalysisRequest:
    diagnostic_manifest: Mapping[str, Any]
    flight_manifest: Mapping[str, Any]
    particle_ids: tuple[int, ...]

    def __post_init__(self):
        for name in ('diagnostic_manifest', 'flight_manifest'):
            record = validate_file_record(getattr(self, name), name)
            if not Path(record['path']).is_absolute() or Path(record['path']).name != 'run_manifest.json':
                raise ValueError('recorded comparison requires explicit absolute run manifest identities')
            object.__setattr__(self, name, dict(record))
        if (not isinstance(self.particle_ids, tuple) or not self.particle_ids
                or any(type(value) is not int or not 0 < value <= 2**63-1 for value in self.particle_ids)
                or len(set(self.particle_ids)) != len(self.particle_ids)):
            raise ValueError('particle_ids must be an explicit tuple of unique positive int64 IDs')


def reanalyze_oa_cross_solver(request: OaCrossSolverReanalysisRequest, *, artifact_store, budget_bytes: int):
    if type(request) is not OaCrossSolverReanalysisRequest:
        raise TypeError('expected OaCrossSolverReanalysisRequest')
    from msplatform.applications.oa_cross_solver_reanalysis import reanalyze_exports
    return reanalyze_exports(request, artifact_store=artifact_store, budget_bytes=budget_bytes)

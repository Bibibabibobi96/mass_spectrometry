"""Explicit recorded-file requests for two independent OA comparisons."""
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Mapping
from msplatform.io.manifest_records import validate_file_record


def _records(instance, names):
    for name in names:
        record = validate_file_record(getattr(instance, name), name)
        if not Path(record['path']).is_absolute():
            raise ValueError('OA comparison requires explicit absolute recorded-file identities')
        object.__setattr__(instance, name, record)


@dataclass(frozen=True)
class OaAxisFieldComparisonRequest:
    comsol: Mapping
    simion: Mapping
    contract: Mapping

    def __post_init__(self):
        _records(self, ('comsol', 'simion', 'contract'))


@dataclass(frozen=True)
class OaTrajectoryComparisonRequest:
    comsol: Mapping
    simion: Mapping
    contract: Mapping
    arrivals_report: Mapping
    particle_ids: tuple[int, ...]

    def __post_init__(self):
        _records(self, ('comsol', 'simion', 'contract', 'arrivals_report'))
        if (not isinstance(self.particle_ids, tuple) or not self.particle_ids
                or any(type(value) is not int or not 0 < value <= 2**63-1 for value in self.particle_ids)
                or len(set(self.particle_ids)) != len(self.particle_ids)):
            raise ValueError('particle_ids must be an explicit tuple of unique positive int64 IDs')

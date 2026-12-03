"""Explicit archived sources for read-only native OA axis sampling."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from msplatform.io.manifest_records import validate_file_record


@dataclass(frozen=True)
class OaSavedAxisFieldRequest:
    backend: Literal['comsol', 'simion']
    formal_manifest: Mapping[str, Any]
    flight_manifest: Mapping[str, Any] | None = None
    diagnostic_manifest: Mapping[str, Any] | None = None

    def __post_init__(self):
        if self.backend not in {'comsol', 'simion'}:
            raise ValueError('saved OA axis sampling requires COMSOL or SIMION')
        object.__setattr__(self, 'formal_manifest', _source(self.formal_manifest, 'asset_manifest.json'))
        if self.backend == 'simion':
            if self.flight_manifest is not None or self.diagnostic_manifest is not None:
                raise ValueError('SIMION axis sampling selects its PA sources from the formal asset manifest')
            return
        for field in ('flight_manifest', 'diagnostic_manifest'):
            object.__setattr__(self, field, _source(getattr(self, field), 'run_manifest.json'))


@dataclass(frozen=True)
class OaSavedVectorFieldRequest:
    formal_manifest: Mapping[str, Any]
    flight_manifest: Mapping[str, Any]
    diagnostic_manifest: Mapping[str, Any]
    trajectory_manifest: Mapping[str, Any]

    def __post_init__(self):
        object.__setattr__(self, 'formal_manifest', _source(self.formal_manifest, 'asset_manifest.json'))
        for field in ('flight_manifest', 'diagnostic_manifest', 'trajectory_manifest'):
            object.__setattr__(self, field, _source(getattr(self, field), 'run_manifest.json'))


def _source(record, filename):
    record = validate_file_record(record, 'saved OA axis source')
    path = Path(record['path'])
    if not path.is_absolute() or path.name != filename:
        raise ValueError(f'saved OA axis source requires an explicit absolute {filename}')
    return MappingProxyType(dict(record))

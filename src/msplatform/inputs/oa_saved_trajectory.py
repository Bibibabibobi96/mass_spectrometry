"""Explicit request for one read-only historical COMSOL trajectory extraction."""
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Any
from msplatform.io.manifest_records import validate_file_record

@dataclass(frozen=True)
class OaSavedTrajectoryRequest:
    flight_manifest: Mapping[str, Any]
    particle_ids: tuple[int, ...]
    formal_manifest: Mapping[str, Any]
    dataset: str = 'pdset1'
    def __post_init__(self):
        record = validate_file_record(self.flight_manifest, 'historical flight manifest')
        if not Path(record['path']).is_absolute() or Path(record['path']).name != 'run_manifest.json':
            raise ValueError('explicit absolute historical flight manifest required')
        formal = validate_file_record(self.formal_manifest, 'historical formal asset manifest')
        if not Path(formal['path']).is_absolute() or Path(formal['path']).name != 'asset_manifest.json':
            raise ValueError('explicit absolute historical asset manifest required')
        object.__setattr__(self, 'formal_manifest', dict(formal))
        if self.dataset != 'pdset1':
            raise ValueError('only the explicitly supported particle dataset pdset1 is admitted')
        if not isinstance(self.particle_ids, tuple) or not self.particle_ids or any(type(i) is not int or i <= 0 or i > 2**53 for i in self.particle_ids) or len(set(self.particle_ids)) != len(self.particle_ids):
            raise ValueError('particle IDs must be unique positive exact integers')
        object.__setattr__(self, 'flight_manifest', dict(record))

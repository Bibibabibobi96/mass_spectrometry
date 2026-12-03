"""Explicit recorded authorities for independent RF phase diagnostics."""
from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
import re

from msplatform.io.manifest_records import validate_file_record


@dataclass(frozen=True)
class RFPhaseDiagnosticsRequest:
    comsol_trajectory: dict
    simion_trajectory: dict
    resolved_design: dict
    interface: dict
    output_label: str = 'diagnostic'

    def __post_init__(self):
        if (not isinstance(self.output_label, str) or not re.fullmatch(r"[\w.-]+", self.output_label)
                or self.output_label in {'.', '..'}):
            raise ValueError('RF diagnostic output_label must be a safe single filename label')
        for name in ('comsol_trajectory', 'simion_trajectory', 'resolved_design', 'interface'):
            record = validate_file_record(getattr(self, name), name)
            if not Path(record['path']).is_absolute():
                raise ValueError('RF diagnostic inputs require explicit absolute FileRecords')
            object.__setattr__(self, name, copy.deepcopy(record))

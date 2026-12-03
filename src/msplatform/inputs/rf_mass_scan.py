"""Current RF mass-filter author selection for paired source construction."""
from __future__ import annotations

from typing import Any, Mapping
from msplatform.particle_release.paired_mass_scan import validate_masses


def paired_source_masses(mode: Mapping[str, Any]) -> list[float]:
    """Select Th masses from the current mass-filter mode, without new physics defaults."""
    if (type(mode.get('schema_version')) is not int or mode['schema_version'] != 3
            or mode.get('mode') != 'mass_filter_reference'):
        raise ValueError('Paired RF source requires current schema3 mass_filter_reference mode')
    return validate_masses(mode['mass_scan_spec']['paired_source_masses_Th'])

"""Read explicit mass-scan exports without native model replay."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from msplatform.analysis.mass_response import aggregate_response, load_ion_masses, load_terminal_statuses


def read_comsol_scan(scan_config: Path, mode_path: Path) -> dict[str, Any]:
    """Decode the original run-local summaries, preserving their case-mode check."""
    scan = json.loads(scan_config.read_text(encoding='utf-8'))
    mode = json.loads(mode_path.read_text(encoding='utf-8'))
    response = []
    inputs = [scan_config, mode_path]
    for case in scan['cases']:
        path = Path(case['solver_summary'])
        summary = json.loads(path.read_text(encoding='utf-8'))
        if summary['mode'] != 'mass_filter_reference':
            raise ValueError('COMSOL case mode differs from the mass-filter contract')
        response.append(dict(mass_Th=float(summary['mass_Th']), particles=int(summary['particles']),
            transmitted=int(summary['hits']), transmission_fraction=float(summary['transmission'])))
        inputs.append(path)
    return dict(response=response, mode=mode, inputs=inputs)


def read_simion_scan(state_path: Path, particle_path: Path, baseline_path: Path, mode_path: Path) -> dict[str, Any]:
    """Use the original ION11/terminal readers with no time filtering or ID remapping."""
    masses = load_ion_masses(particle_path)
    statuses = load_terminal_statuses(state_path)
    response = aggregate_response(masses, statuses)
    baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
    mode = json.loads(mode_path.read_text(encoding='utf-8'))
    return dict(response=response, baseline=baseline, mode=mode,
                inputs=[state_path, particle_path, baseline_path, mode_path])

"""Evaluate captured radial geometry cases against their declared acceptance."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def _radial_case_passes(result: Mapping[str, Any], acceptance: Mapping[str, Any], reference: float) -> bool:
    diagnostics = result['diagnostics']
    metrics = result['canonical_peak_metrics']
    return (diagnostics['Hit'] / diagnostics['Emitted'] >= acceptance['minimum_hit_fraction']
            and metrics['mass_resolution'] / reference >= acceptance['minimum_resolution_ratio_to_reference']
            and metrics['significant_kde_modes'] <= acceptance['maximum_significant_kde_modes'])

def _radial_needs_compensation(config: Mapping[str, Any], target_id: str, actual: Mapping[str, Any],
                               ideal: Mapping[str, Any], reference: float) -> bool:
    acceptance = config['acceptance']
    target = actual[target_id]
    return (config['ring_count_compensation']['execute_when_target_fails']
            and not _radial_case_passes(target, acceptance, reference)
            and target['diagnostics']['Hit'] / target['diagnostics']['Emitted'] >= acceptance['minimum_hit_fraction']
            and ideal.get('ideal_reflectron', {}).get(target_id, {}).get('canonical_peak_metrics', {})
                .get('mass_resolution', 0.0) >= 0.95 * reference)

"""Compose explicit recorded mass-scan evaluations and their existing scientific reports."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from msplatform.analysis.mass_response import export_response_figure
from msplatform.components.rf_multipole.mass_filter_functional import (
    evaluate_comsol_response, evaluate_simion_response, validate_simion_response_grid,
)
from msplatform.results.rf_mass_filter_scan import read_comsol_scan, read_simion_scan
from msplatform.results.rf_mass_filter_response import write_response_samples, compact_metrics


def _check_outputs(outputs: tuple[Path, ...], inputs: list[Path], *, solver: str) -> None:
    for index, target in enumerate(outputs):
        for source in (*inputs, *outputs[:index]):
            if target.resolve() == source.resolve() or (
                    target.exists() and source.exists() and target.samefile(source)):
                raise ValueError(solver+' evaluation output aliases an input or another output: ' + str(target))


def analyze_comsol_scan(scan_config: Path, mode_path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Read explicit case exports and return the original response and functional metrics."""
    observed = read_comsol_scan(scan_config, mode_path)
    return evaluate_comsol_response(observed['response'], observed['mode'])


def write_comsol_evaluation(scan_config: Path, mode_path: Path, response_path: Path, metrics_path: Path) -> dict[str, Any]:
    """Publish one typed response and scalar JSON; inputs remain read-only."""
    observed = read_comsol_scan(scan_config, mode_path)
    response, metrics = evaluate_comsol_response(observed['response'], observed['mode'])
    _check_outputs((response_path, metrics_path), observed['inputs'], solver='COMSOL')
    reference = write_response_samples(response_path, response, solver='COMSOL')
    report = compact_metrics(metrics, reference, response)
    metrics_path.write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
    return report


def write_simion_evaluation(state_path: Path, particle_path: Path, baseline_path: Path, mode_path: Path,
                            response_path: Path, metrics_path: Path, figure_path: Path,
                            *, state_format: str = 'native_csv') -> dict[str, Any]:
    """Aggregate the same events and publish one typed response, scalar report and PNG."""
    observed = read_simion_scan(state_path, particle_path, baseline_path, mode_path, state_format=state_format)
    response = observed['response']
    validate_simion_response_grid(response, observed['mode'])
    metrics = evaluate_simion_response(response, observed['baseline'], observed['mode'])
    _check_outputs((response_path, metrics_path, figure_path), observed['inputs'], solver='SIMION')
    reference = write_response_samples(response_path, response, solver='SIMION')
    report = compact_metrics(metrics, reference, response)
    metrics_path.write_text(json.dumps(report, indent=2, ensure_ascii=False)+'\n', encoding='utf-8')
    export_response_figure(figure_path, response,
        (float(metrics['theory']['low_mass_Th']), float(metrics['theory']['high_mass_Th'])),
        'SIMION finite geometry', metrics['sampled_response_analysis'])
    return report

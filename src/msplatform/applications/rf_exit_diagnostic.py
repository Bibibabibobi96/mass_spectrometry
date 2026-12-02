"""Publish the RF exit figure and the receipt for its selected recorded population."""

from __future__ import annotations

import argparse
import json
import os
import uuid
from pathlib import Path
from typing import Sequence

from msplatform.analysis import particle_styles
from msplatform.analysis.particles.rf_exit_figures import (
    _jsonable_scales,
    prepare_scales,
    render_exit_state_figure,
    render_four_domain_comparison,
    validate_comparison_states,
    validate_shared_scale_contract,
)
from msplatform.analysis.particles.rf_exit_state import ExitState, NoExitState
from msplatform.execution.source_identity import git_identity
from msplatform.io.file_identity import file_sha256
from msplatform.results.rf_exit_state import load_exit_state

from matplotlib import pyplot as plt


def _series_manifest(
    states: Sequence[ExitState],
    run_ids: Sequence[str | None] | None,
) -> list[dict]:
    resolved_run_ids = run_ids or [None] * len(states)
    return [
        {
            "label": state.label,
            "run_id": run_id,
            "canonical_state": {
                "path": str(state.source_path),
                "sha256": state.source_sha256,
            },
            "selection": {
                "event": state.event,
                "statuses": list(state.statuses),
                "source_particle_count": state.source_particle_count,
                "selected_particle_count": state.selected_count,
                "excluded_particle_count": (
                    state.source_particle_count - state.selected_count
                ),
                "invalid_selected_count": 0,
            },
        }
        for state, run_id in zip(states, resolved_run_ids, strict=True)
    ]


def _replace_path(source: Path, destination: Path) -> None:
    """Narrow atomic-replace seam used by transactional publication tests."""

    os.replace(source, destination)


def _output_paths(output: Path, manifest: Path, sources: Sequence[Path]) -> tuple[Path, Path]:
    output, manifest = output.resolve(), manifest.resolve()
    if output == manifest or (output.exists() and manifest.exists() and output.samefile(manifest)):
        raise ValueError("Figure output and manifest paths must differ.")
    for source in sources:
        for target in (output, manifest):
            if target == source.resolve() or (target.exists() and source.exists() and target.samefile(source)):
                raise ValueError(f"Exit-state output cannot replace a source table: {source}")
    return output, manifest


def _publish_figure(
    figure: plt.Figure, output: Path, manifest: Path, dpi: int, document: dict
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    temporary_output = output.with_name(f".{output.stem}.{token}.tmp{output.suffix}")
    temporary_manifest = manifest.with_name(f".{manifest.name}.{token}.tmp")
    backups: dict[Path, Path] = {}
    installed: list[Path] = []
    committed = False
    try:
        figure.savefig(temporary_output, format=output.suffix.lstrip("."), dpi=dpi, facecolor="white")
        plt.imread(temporary_output)
        document["figure"]["sha256"] = file_sha256(temporary_output)
        temporary_manifest.write_text(
            json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        for target in (output, manifest):
            if target.exists():
                backup = target.with_name(f".{target.name}.{token}.backup")
                _replace_path(target, backup)
                backups[target] = backup
        for temporary, target in ((temporary_output, output), (temporary_manifest, manifest)):
            _replace_path(temporary, target)
            installed.append(target)
        committed = True
    except Exception:
        for target in reversed(installed):
            target.unlink(missing_ok=True)
        for target, backup in backups.items():
            if backup.exists():
                _replace_path(backup, target)
        raise
    finally:
        plt.close(figure)
        temporary_output.unlink(missing_ok=True)
        temporary_manifest.unlink(missing_ok=True)
        if committed:
            for backup in backups.values():
                backup.unlink(missing_ok=True)


def export_figure(
    states: Sequence[ExitState],
    output: Path,
    manifest: Path,
    title: str,
    purpose: str,
    *,
    bin_count: int = 24,
    dpi: int = 200,
    repo_root: Path | None = None,
    run_ids: Sequence[str | None] | None = None,
    scale_contract: dict | None = None,
) -> dict:
    if dpi < 180:
        raise ValueError("Diagnostic PNG DPI must be at least 180.")
    output, manifest = _output_paths(output, manifest, [state.source_path for state in states])
    series = _series_manifest(states, run_ids)
    if scale_contract is None:
        comparison = validate_comparison_states(states)
        scales = prepare_scales(states, bin_count=bin_count)
        styles = particle_styles.prepare_visual_style_map([state.label for state in states])
        figure, _ = render_exit_state_figure(
            states, scales, title, style_map=styles
        )
        shared_scales = _jsonable_scales(scales)
        figure_size = [14.5, 7.2]
    else:
        validate_shared_scale_contract(scale_contract, states)
        figure, _ = render_four_domain_comparison(states, scale_contract, title)
        shared_scales = scale_contract["shared_scales"]
        bin_count = scale_contract["bin_count"]
        figure_size = [8.0, 6.4]
    document = {
        "schema_version": 1,
        "role": "multipole_exit_state_figure_manifest",
        "status": "created",
        "reason": None,
        "purpose": purpose,
        "figure": {
            "path": str(output),
            "sha256": None,
            "format": output.suffix.lstrip(".").upper(),
            "size_inches": figure_size,
            "dpi": dpi,
        },
        "git": git_identity(repo_root),
        "units": {"position": "mm", "divergence_angle": "deg", "kinetic_energy": "eV", "elapsed_time": "us"},
        "filtering": "No outlier clipping or display subsampling; solver-neutral exit-event preference is frozen.",
        "normalization": "Each histogram is conditional on its selected cohort and sums to one per series.",
        "claim_limit": (
            "This figure validates CSV-level event, status, particle-ID cohort, and axial-plane consistency only; "
            "source, design, coordinate-frame, time-origin, and physical equivalence remain batch-contract duties."
        ),
        "bin_count": bin_count,
        "shared_scales": shared_scales,
        "comparison": (
            comparison if scale_contract is None else scale_contract["comparison"]
        ),
        "series": series,
        "random_selection": None,
        "fitting": None,
        "uncertainty": None,
    }
    if scale_contract is not None:
        document["layout"] = "four_domain_fixed_bin_comparison"
        document["style_map"] = scale_contract["style_map"]
    else:
        document["style_map"] = styles
    _publish_figure(figure, output, manifest, dpi, document)
    return document


def export_four_domain_figure(
    states: Sequence[ExitState],
    output: Path,
    manifest: Path,
    title: str,
    purpose: str,
    *,
    scale_contract: dict,
    dpi: int = 200,
    repo_root: Path | None = None,
    run_ids: Sequence[str | None] | None = None,
) -> dict:
    return export_figure(
        states, output, manifest, title, purpose,
        dpi=dpi,
        repo_root=repo_root,
        run_ids=run_ids,
        scale_contract=scale_contract,
    )


def _publish_no_exit_manifest(state: NoExitState, output: Path, manifest: Path,
                              purpose: str, run_id: str | None) -> None:
    output, manifest = _output_paths(output, manifest, [state.source_path])
    if output.exists():
        raise ValueError("A not-applicable exit diagnostic cannot retain an existing figure output.")
    document = dict(schema_version=1, role="multipole_exit_state_figure_manifest",
                    status=state.status, reason=state.reason, purpose=purpose, figure=None,
                    scientific_status="not_evaluated", series=[dict(label=state.label,
                    run_id=run_id, canonical_state=dict(path=str(state.source_path)),
                    source_particle_count=state.source_particle_count,
                    source_particle_ids=list(state.source_particle_ids))],
                    claim_limit="No supported exit cohort for this single-run diagnostic; "
                                "no figure created and no physical-loss or transmission conclusion.")
    manifest.parent.mkdir(parents=True, exist_ok=True)
    temporary = manifest.with_name(f".{manifest.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8", newline="\n")
        _replace_path(temporary, manifest)
    finally:
        temporary.unlink(missing_ok=True)


def _series_argument(value: str) -> tuple[str, Path, str | None]:
    parts = value.split("=", 2)
    if len(parts) < 2 or not parts[0] or not parts[1]:
        raise argparse.ArgumentTypeError("series must be LABEL=PATH or LABEL=PATH=RUN_ID")
    return parts[0], Path(parts[1]), parts[2] if len(parts) == 3 else None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--series", action="append", type=_series_argument, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--purpose", required=True)
    parser.add_argument("--bin-count", type=int, default=24)
    parser.add_argument("--dpi", type=int, default=200)
    parser.add_argument("--repo-root", type=Path)
    parser.add_argument("--allow-no-exit", action="store_true",
                        help="Single-run diagnostic only: record not_applicable for valid source data with no supported exit.")
    arguments = parser.parse_args()
    if arguments.allow_no_exit and arguments.dpi < 180:
        raise ValueError("Diagnostic PNG DPI must be at least 180.")
    if arguments.allow_no_exit and arguments.bin_count < 2:
        raise ValueError("bin_count must be at least 2.")
    if arguments.allow_no_exit and len(arguments.series) != 1:
        parser.error("--allow-no-exit requires exactly one series; comparisons remain strict")
    states = [load_exit_state(path, label, allow_no_exit=arguments.allow_no_exit)
              for label, path, _ in arguments.series]
    if isinstance(states[0], NoExitState):
        _publish_no_exit_manifest(states[0], arguments.output, arguments.manifest,
                                  arguments.purpose, arguments.series[0][2])
        return 0
    export_figure(
        states,
        arguments.output,
        arguments.manifest,
        arguments.title,
        arguments.purpose,
        bin_count=arguments.bin_count,
        dpi=arguments.dpi,
        repo_root=arguments.repo_root,
        run_ids=[run_id for _, _, run_id in arguments.series],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

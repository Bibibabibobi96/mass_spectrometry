"""Compare explicitly recorded RF runs without new simulation or qualification."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from msplatform.analysis.numerical_observables import run_data
from msplatform.analysis.particles.rf_transport_comparison import (
    summarize_run, compare_to_baseline, compare_modes,
)


MODES = {
    "no_acceleration",
    "no_acceleration_5ev",
    "segmented_acceleration",
}


PAIR_DEFINITIONS = (
    ("initial_5ev_vs_initial_2ev", "no_acceleration", "no_acceleration_5ev"),
    ("segmented_vs_no_acceleration", "no_acceleration", "segmented_acceleration"),
    ("segmented_vs_initial_5ev", "no_acceleration_5ev", "segmented_acceleration"),
)


def analyze_series(
    entries: list[tuple[str, Path]], baseline_label: str
) -> dict[str, Any]:
    """Summarize explicitly selected recorded arms without qualifying them."""

    if not entries:
        raise ValueError("recorded series must not be empty")
    labels = [label for label, _ in entries]
    if any(not label for label in labels) or len(labels) != len(set(labels)):
        raise ValueError("recorded series labels must be non-empty and unique")
    if baseline_label not in labels:
        raise ValueError("declared baseline label is absent from recorded series")

    loaded = [(label, run_data(manifest)) for label, manifest in entries]
    reference = loaded[0][1]
    reference_provenance = reference["config"].get("provenance", {})
    reference_authority = reference_provenance.get(
        "particle_source_authority_sha256", reference["particle_source_sha256"]
    )
    reference_basis = reference_provenance.get("simion_pa_basis", {}).get(
        "fingerprint_sha256"
    )
    for label, data in loaded[1:]:
        provenance = data["config"].get("provenance", {})
        authority = provenance.get(
            "particle_source_authority_sha256", data["particle_source_sha256"]
        )
        if data["project"] != reference["project"] or data["solver"] != reference["solver"]:
            raise ValueError(f"recorded series {label} differs in project or solver")
        basis = provenance.get("simion_pa_basis", {}).get("fingerprint_sha256")
        if not reference_basis or basis != reference_basis:
            raise ValueError(f"recorded series {label} differs in SIMION PA basis")
        if data["source_particle_ids"] != reference["source_particle_ids"]:
            raise ValueError(f"recorded series {label} differs in source particle-ID cohort")
        if authority != reference_authority:
            raise ValueError(f"recorded series {label} differs in source authority")

    series = []
    by_label: dict[str, dict[str, Any]] = {}
    for label, data in loaded:
        summary = summarize_run(data)
        summary["label"] = label
        series.append(summary)
        by_label[label] = summary
    baseline = by_label[baseline_label]
    return {
        "schema_version": 1,
        "role": "rf_exit_state_comparison_summary",
        "analysis_class": "POSTHOC_DESCRIPTIVE",
        "baseline_label": baseline_label,
        "identity": {
            "project_id": reference["project"],
            "solver": reference["solver"],
            "particle_source_authority_sha256": reference_authority,
            "simion_pa_basis_fingerprint_sha256": reference_basis,
            "source_particle_ids": reference["source_particle_ids"],
        },
        "series": series,
        "comparisons": {
            label: compare_to_baseline(baseline, by_label[label])
            for label in labels
            if label != baseline_label
        },
        "claim_limit": (
            "Descriptive recorded handoff diagnostics only; not a convergence, "
            "optimization, solver-equivalence, Candidate, or Formal claim."
        ),
    }


def analyze(arms: list[tuple[str, str, str, Path]]) -> dict[str, Any]:
    grouped: dict[str, dict[str, dict[str, Any]]] = {}
    series: list[dict[str, Any]] = []
    for family, mode, label, manifest in arms:
        if mode not in MODES:
            raise ValueError(f"unsupported recorded comparison mode: {mode}")
        if mode in grouped.setdefault(family, {}):
            raise ValueError(f"duplicate family/mode arm: {family}/{mode}")
        summary = summarize_run(run_data(manifest))
        summary.update({"family": family, "mode": mode, "label": label})
        grouped[family][mode] = summary
        series.append(summary)
    comparisons: dict[str, dict[str, dict[str, Any]]] = {}
    for family, modes in grouped.items():
        required_modes = {"no_acceleration", "segmented_acceleration"}
        if not required_modes.issubset(modes):
            raise ValueError(
                "family must contain no-acceleration and segmented modes: "
                f"{family}"
            )
        family_pairs = {}
        for pair_id, left_mode, right_mode in PAIR_DEFINITIONS:
            if left_mode in modes and right_mode in modes:
                family_pairs[pair_id] = compare_modes(
                    modes[left_mode],
                    modes[right_mode],
                    left_mode=left_mode,
                    right_mode=right_mode,
                )
        comparisons[family] = family_pairs
    return {
        "schema_version": 2,
        "role": "rf_mode_comparison_summary",
        "analysis_class": "POSTHOC_DESCRIPTIVE",
        "series": series,
        "comparisons": comparisons,
        "claim_limit": (
            "N=100 SIMION handoff diagnostics for the declared arms; "
            "not a convergence, optimization, solver-equivalence, Candidate, or Formal claim."
        ),
    }



if __name__ == '__main__':
    raise SystemExit('Use msplatform rf-recorded-comparison with explicit Store inputs')

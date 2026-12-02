"""Publish one event report from a recorded MR SIMION flight."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from msplatform.adapters.simion.mr_observations import read_scientific_events
from msplatform.analysis.mr_event_analysis import summarize_events
from msplatform.results.mr_event_source import load_particle_source


def write_recorded_event_report(log_path: Path, output_path: Path, *, input_manifest: Path, source_key: str,
                                scientific_event_output: dict[str, Any] | None = None) -> dict[str, Any]:
    """Analyze declared scientific data using the native event reader."""
    source = load_particle_source(input_manifest, source_key)
    events, completions, log_sha256 = read_scientific_events(log_path, scientific_event_output=scientific_event_output)
    reported_splat_count = completions[0].splats if len(completions) == 1 else None
    summary = summarize_events(events, source["target_k"], reported_splat_count,
                               expected_particle_ids=source["expected_particle_ids"], completion_count=len(completions),
                               kinetic_energy_ev=source["axial_kinetic_energy_ev"],
                               mass_th=(float(source["species"]["mass_th"]) if source["species"] else None),
                               charge_e=(float(source["species"]["charge_e"]) if source["species"] else None))
    summary["source"] = source["provenance"]
    summary["log_sha256"] = log_sha256
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary

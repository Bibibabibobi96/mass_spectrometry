"""Independent native IP evaluation and sealed whole-unit replay requests."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from msplatform.inputs.ion_processor_records import IonProcessorRecordedAnalysisRequest


@dataclass(frozen=True)
class IonProcessorNativeRequest:
    source_profile: str = "functional"
    configuration_directory: Path | None = None
    native_field_run: Path | None = None


@dataclass(frozen=True)
class IonProcessorWholeUnitReplayRequest:
    source_manifest: Mapping[str, Any]
    configuration_directory: Path | None = None


def calculate_ion_processor_native(request: IonProcessorNativeRequest, *, context, artifact_store, run_id):
    from msplatform.applications.ion_processor import evaluate_ion_processor

    return evaluate_ion_processor(request, context=context, artifact_store=artifact_store, run_id=run_id)


def replay_ion_processor_units(request: IonProcessorWholeUnitReplayRequest, *, context, artifact_store, run_id):
    from msplatform.applications.ion_processor import replay_whole_units

    return replay_whole_units(request, context=context, artifact_store=artifact_store, run_id=run_id)


def analyze_recorded_ion_processor(request: IonProcessorRecordedAnalysisRequest, *, artifact_store, budget_bytes):
    from msplatform.applications.ip_population_analysis import analyze_recorded_population

    return analyze_recorded_population(request, artifact_store=artifact_store, budget_bytes=budget_bytes)

"""Analyze or compare sealed SIMION trajectory products through existing kernels.

The supported data adapter is explicitly the published SIMION collection; this
request does not claim COMSOL collection compatibility or scientific qualification.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
import math
from pathlib import Path
from collections.abc import Mapping
from typing import Any

from msplatform.analysis.trajectory import analyze_trajectory, _observation_rows
from msplatform.analysis.propagation_comparison import compare_observed_events, _observed_event_rows, _require_lineage_identity
from msplatform.analysis.particle_census import subset_efficiency
from msplatform.contracts.clock import ClockIdentity, require_same_clock
from msplatform.contracts.machine_contracts import ContractError
from msplatform.results.artifacts import OpenedArtifact
from msplatform.results.trajectory_product import read_trajectory_product, trajectory_particle_tracer
from msplatform.results.simion_trajectory import (
    load_simion_trajectory, classify_trajectory_cohort, select_trajectory_observations,
    read_original_field_reference, trajectory_source_frame,
)


@dataclass(frozen=True)
class TrajectoryAnalysisRequest:
    """One actual published result and explicit versioned selection/method."""
    trajectory: OpenedArtifact | Mapping[str, Any]
    selection: Mapping[str, Any]
    method: Mapping[str, Any]


@dataclass(frozen=True)
class TrajectoryComparisonRequest:
    """Two actual published results under a common field, original mother and clock."""
    left: OpenedArtifact | Mapping[str, Any]
    right: OpenedArtifact | Mapping[str, Any]
    selection: Mapping[str, Any]
    method: Mapping[str, Any]


def _analyze_opened_trajectory(source: OpenedArtifact, *, selection, method) -> dict:
    """Analyze verified data only; never resolve PA, launch tools or infer losses."""
    if not isinstance(source, OpenedArtifact) or source.kind != "trajectory_result":
        raise ValueError("analysis requires an opened trajectory_result")
    if (not isinstance(selection, dict) or type(selection.get("schema_version")) is not int
            or selection["schema_version"] != 1 or set(selection) !=
            {"schema_version", "particle_ids", "observation", "unexecuted_fate_label_field"}):
        raise ValueError("unknown trajectory selection version or fields")
    field = selection["unexecuted_fate_label_field"]
    if field is not None and (not isinstance(field, str) or not field):
        raise ValueError("unexecuted fate label field must be explicit nonempty string or null")
    if not isinstance(method, dict) or type(method.get("schema_version")) is not int or method["schema_version"] != 1:
        raise ValueError("unknown trajectory method version")
    kind = method.get("kind")
    keys = {"schema_version", "kind"} if kind == "census" else {"schema_version", "kind", "time_reference", "settings"}
    if kind not in {"census", "time_peak"} or set(method) != keys:
        raise ValueError("unknown trajectory method or fields")
    loaded = load_simion_trajectory(source)
    collection = loaded["collection"]
    executed, original = loaded["executed"], loaded["original"]
    mother, weights, clock = loaded["mother"], loaded["weights"], loaded["clock"]
    selected = subset_efficiency(mother, selection["particle_ids"], mother, relative_weights=weights)
    labels, origins, unresolved = classify_trajectory_cohort(mother, original["mother_fates"], executed, collection, field)
    observations, observation_selection, observation_evidence = select_trajectory_observations(collection, selection["observation"])
    _observation_rows(observations, set(mother), observation_selection)
    reference, settings = None, None
    if kind == "time_peak":
        if selection["observation"] is None:
            raise ValueError("time peak requires an explicit observed event")
        ref = method["time_reference"]
        if not isinstance(ref, dict) or set(ref) != {"clock_epoch_id", "authority_sha256", "instrument_time_us"}:
            raise ValueError("time peak requires a common original instrument reference")
        require_same_clock(clock, ClockIdentity(ref["clock_epoch_id"], ref["authority_sha256"]))
        reference = ref["instrument_time_us"]
        if type(reference) not in (int, float) or not math.isfinite(reference):
            raise ValueError("common instrument reference must be finite")
        if method["settings"] is not None:
            from msplatform.analysis.peak_metrics import AnalysisSettings
            settings = AnalysisSettings(**method["settings"])
    evidence = dict(original_mother=copy.deepcopy(original), classification_origins=origins,
                    selection_evidence=observation_evidence, selection=copy.deepcopy(selection),
                    method=copy.deepcopy(method), producer=source.producer, trajectory_reference=source.reference,
                    scientific_qualification="not_granted")
    if unresolved:
        return dict(status="insufficient_classification", unresolved_classification_particle_ids=unresolved,
                    selected_population=selected,
                    peak_metrics=None, **evidence)
    result = analyze_trajectory(mother_particle_ids=mother,
        relative_weights=weights,
        classifications=[(pid, labels[pid]) for pid in mother], categories=list(dict.fromkeys(labels[pid] for pid in mother)),
        observations=observations, selected_particle_ids=selection["particle_ids"], clock=clock, method=kind,
        time_reference_instrument_us=reference, observation_selection=observation_selection, settings=settings)
    result.update(evidence)
    return result

def calculate_trajectory_analysis(request: TrajectoryAnalysisRequest) -> dict:
    """Authenticate once through the existing product reader and analyze read-only."""
    if not isinstance(request, TrajectoryAnalysisRequest):
        raise TypeError('expected TrajectoryAnalysisRequest')
    if not isinstance(request.selection, Mapping) or not isinstance(request.method, Mapping):
        raise ContractError('analysis requires explicit selection and method contracts')
    source = read_trajectory_product(request.trajectory)
    if source.kind != 'trajectory_result' or trajectory_particle_tracer(source) != 'simion':
        raise ContractError('analysis requires a trajectory result from the supported SIMION data adapter')
    return _analyze_opened_trajectory(source, selection=copy.deepcopy(dict(request.selection)),
                                     method=copy.deepcopy(dict(request.method)))


def calculate_trajectory_comparison(request: TrajectoryComparisonRequest) -> dict:
    """Compare sealed actual t/xyz under the same field, model, mother and clock."""
    if not isinstance(request, TrajectoryComparisonRequest):
        raise TypeError('expected TrajectoryComparisonRequest')
    if not isinstance(request.selection, Mapping) or not isinstance(request.method, Mapping):
        raise ContractError('comparison requires explicit selection and method contracts')
    left, right = request.left, request.right
    selection, method = copy.deepcopy(dict(request.selection)), copy.deepcopy(dict(request.method))
    if (not isinstance(selection, dict) or type(selection.get("schema_version")) is not int
            or selection["schema_version"] != 1 or set(selection) !=
            {"schema_version", "particle_ids", "observation", "unexecuted_fate_label_field"}):
        raise ValueError("current exact trajectory selection required")
    selector = selection["observation"]
    if (not isinstance(selector, dict) or set(selector) != {"kind", "event"}
            or selector["kind"] != "canonical_event" or not isinstance(selector["event"], str) or not selector["event"]):
        raise ValueError("comparison requires one explicit actual canonical event")
    field = selection["unexecuted_fate_label_field"]
    if field is not None and (not isinstance(field, str) or not field):
        raise ValueError("explicit unexecuted fate label field or null required")
    if (not isinstance(method, dict) or set(method) != {"schema_version", "kind"}
            or type(method["schema_version"]) is not int or method["schema_version"] != 1
            or method["kind"] != "event_time_position"):
        raise ValueError("unsupported published comparison method")
    left, right = read_trajectory_product(left), read_trajectory_product(right)
    loaded = [load_simion_trajectory(source) for source in (left, right)]
    if any(trajectory_particle_tracer(source) != "simion" for source in (left, right)):
        raise ValueError("published comparison requires actual SIMION trajectory products")
    require_same_clock(loaded[0]["clock"], loaded[1]["clock"])
    if (any(loaded[0]["original"][key] != loaded[1]["original"][key]
            for key in ("mother_particle_ids", "mother_records", "mother_fates"))
            or loaded[0]["collection"]["model_identity_sha256"] != loaded[1]["collection"]["model_identity_sha256"]):
        raise ValueError("comparison requires the same complete original mother/lineage and model")
    fields = [read_original_field_reference(source, facts) for source, facts in zip((left, right), loaded)]
    if fields[0][1] != fields[1][1]:
        raise ValueError("comparison requires the same original field manifest content and product")
    population = subset_efficiency(loaded[0]["mother"], selection["particle_ids"], loaded[0]["mother"],
                                   relative_weights=loaded[0]["weights"])
    mother = loaded[0]["mother_contract"]
    _require_lineage_identity(mother)
    labels, origins, unresolved = [], [], []
    frames = [trajectory_source_frame(facts) for facts in loaded]
    for facts in loaded:
        _observed_event_rows(facts["collection"]["canonical_events"], set(facts["mother"]), selector["event"])
        category, origin, missing = classify_trajectory_cohort(facts["mother"], facts["original"]["mother_fates"],
                                                    facts["executed"], facts["collection"], field)
        labels.append(category); origins.append(origin); unresolved.append(missing)
        if any(type(row["particle_id"]) is not int or row["particle_id"] not in facts["executed"]
               for row in facts["collection"]["canonical_events"]):
            raise ValueError("canonical event escaped its actual execution cohort")
    evidence = dict(producers=dict(left=left.producer, right=right.producer),
                    trajectory_references=dict(left=left.reference, right=right.reference),
                    field_references=dict(left=fields[0][0], right=fields[1][0]),
                    model_identity_sha256=loaded[0]["collection"]["model_identity_sha256"],
                    selection=copy.deepcopy(selection), method=copy.deepcopy(method),
                    original_mother=copy.deepcopy(loaded[0]["original"]),
                    original_clock_records=dict(left=copy.deepcopy(loaded[0]["original"]["clock_records"]),
                                                right=copy.deepcopy(loaded[1]["original"]["clock_records"])),
                    classification_origins=dict(left=origins[0], right=origins[1]),
                    scientific_qualification="not_granted")
    if any(unresolved):
        return dict(status="insufficient_classification", selected_population=population,
                    unresolved_classification_particle_ids=dict(left=unresolved[0], right=unresolved[1]), **evidence)
    result = compare_observed_events(loaded[0]["collection"]["canonical_events"],
        loaded[1]["collection"]["canonical_events"], mother=mother,
        left_clock=loaded[0]["clock"], right_clock=loaded[1]["clock"],
        left_fates=labels[0], right_fates=labels[1], selected_particle_ids=selection["particle_ids"],
        event=selector["event"], left_frame_id=frames[0], right_frame_id=frames[1])
    result.update(evidence)
    return result



def project_dual_cone_trajectory(
    *, output: Path, manifest_path: Path | None = None, artifact_root: Path | None = None,
    trajectory: Path | None = None, final_state: Path | None = None, placement: Path | None = None,
    geometry: Path | None = None, numerics: Path | None = None, historical_translation_only: bool = False,
) -> Path:
    """Select one current typed Store trajectory or explicit historical raw evidence."""
    from msplatform.applications import dual_cone_trajectory_projection as projection

    if manifest_path is not None:
        if artifact_root is None or any(value is not None for value in (trajectory, final_state, placement, geometry, numerics)) or historical_translation_only:
            raise ValueError("current projection requires --source-manifest and --artifact-root without historical inputs")
        return projection.project_published_trajectory(manifest_path=manifest_path, artifact_root=artifact_root, output=output)
    if (artifact_root is not None or trajectory is None or final_state is None
            or (placement is None) == (not historical_translation_only)):
        raise ValueError("historical projection requires --trajectory and --final-state with an explicit historical pose")
    return projection.run_projection(trajectory=trajectory, final_state=final_state, output=output,
        placement=placement, geometry=geometry, numerics=numerics)

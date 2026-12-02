"""Read version 1 evidence for the independent OA two-zone calculations.

Each named product has its own member and outcome contract. The original
100-particle cohort, Q8 and saved solution tags identify those OA operations.
SolidWorks revision 30 identifies the supported exporter. Such constraints
apply to these products; the enclosing run manifest does not impose them.
"""
from __future__ import annotations

from msplatform.io.manifest_records import validate_file_record


def validate_two_zone_saved_model(product: dict, execution_status: str) -> None:
    metadata = product["metadata"]
    fixed = {"field_solver": "comsol", "particle_tracer": "comsol", "accelerator_variant": "two_zone",
             "particle_count": 100, "solution_tag": "sol2", "dataset_tag": "pdset1",
             "native_particle_solve_count": 1, "scientific_qualification": "not_granted"}
    phases = {"export_status": {"raw_events", "analysis_request"},
              "analysis_status": {"analysis_receipt"}, "sync_status": {"sync_report"}}
    if (set(metadata) != {*fixed, *phases, "model_save_state"}
            or any(type(metadata[key]) is not type(value) or metadata[key] != value for key, value in fixed.items())
            or metadata["model_save_state"] not in ("raw_complete", "gui_update_complete")):
        raise ValueError("two-zone saved model metadata differs")
    outcomes = tuple(metadata[phase] for phase in phases)
    allowed = {"success": (("complete", "complete", "complete"),),
               "failed": (("failed", "not_run", "not_run"), ("complete", "failed", "not_run"),
                          ("complete", "complete", "failed"))}
    if (outcomes not in allowed.get(execution_status, ())
            or execution_status == "success" and metadata["model_save_state"] != "gui_update_complete"):
        raise ValueError("two-zone saved model stage outcomes differ from terminal execution")
    expected_data = {"model", "saved_context", "resolved_contract", "source", "source_validation",
                     "analysis_contract", "build_report", "build_completion"}
    for phase, members in phases.items():
        if metadata[phase] == "complete":
            expected_data.update(members)
    if set(product["data"]) != expected_data:
        raise ValueError("two-zone saved model evidence differs from its stage outcomes")


def validate_two_zone_simion_evaluation(product: dict, execution_status: str) -> None:
    metadata = product["metadata"]
    expected = {"particle_tracer": "simion", "accelerator_variant": "two_zone", "particle_count": 100,
                "trajectory_quality": 8, "scientific_qualification": "not_granted",
                "execution_scope": "functional_transport"}
    if (execution_status != "success" or set(metadata) != set(expected)
            or any(type(metadata[key]) is not type(value) or metadata[key] != value for key, value in expected.items())
            or set(product["data"]) != {"source", "source_validation", "resolved_contract", "baseline",
                                        "template_iob", "template_con", "template_registration", "component_pa_plan",
                                        "implementation", "native_iob", "native_runtime_receipt", "runtime_structure_report",
                                        "build_summary", "build_completion", "flight_completion", "particles", "diagnostics",
                                        "transport_summary"}):
        raise ValueError("two-zone SIMION evaluation requires its completed functional evidence")


def validate_saved_model_cad(product: dict, execution_status: str) -> None:
    metadata = product["metadata"]
    expected = {"cad_system": "SolidWorks", "cad_major_revision": 30, "native_field_solve_count": 0,
                "native_particle_solve_count": 0, "native_reopen_status": "not_verified",
                "scientific_qualification": "not_granted"}
    if (execution_status != "success" or set(metadata) != {*expected, "component_count", "source_model_reference"}
            or any(type(metadata[key]) is not type(value) or metadata[key] != value for key, value in expected.items())):
        raise ValueError("saved-model CAD export metadata differs")
    count = metadata["component_count"]
    base = {"source_model", "source_context", "report", "cad_report", "assembly", "step", "component_manifest"}
    if type(count) is not int or count <= 0 or len(product["data"]) != len(base) + 2 * count:
        raise ValueError("saved-model CAD component count differs from the published members")
    members = {f"{stem}_{index:04d}" for index in range(1, count + 1) for stem in ("part", "part_step")}
    if set(product["data"]) != base | members:
        raise ValueError("saved-model CAD native and STEP members differ")
    source = metadata["source_model_reference"]
    if (not isinstance(source, dict) or set(source) != {"manifest", "product_id"}
            or source["product_id"] != "saved_model"):
        raise ValueError("saved-model CAD requires its exact source product reference")
    validate_file_record(source["manifest"], "saved-model CAD source manifest")

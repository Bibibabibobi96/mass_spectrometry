"""Validate managed mirror L0/L1 receipts and publish a compact run summary."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import canonical_json_sha256, file_sha256
from msplatform.io.manifest_records import verify_record
from msplatform.io.strict_json import load_json_object
from msplatform.contracts.machine_contracts import ModelContractError


L0_STATUS = "l0_voltage_family_member_not_l1_validated"
L1_STATUS = "l1_family_continued_to_gamma_target__peak_field_and_3d_validation_pending"
GAMMA_SELECTION_STATUS = (
    "gamma_target_selected_with_probe_convergence__peak_field_and_3d_validation_pending"
)


def _load_json(path: Path, label: str) -> dict[str, Any]:
    return load_json_object(path, error_type=ModelContractError)


def _finite_float(value: object, label: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as error:
        raise ModelContractError(f"{label} must be numeric") from error
    if not math.isfinite(result):
        raise ModelContractError(f"{label} must be finite")
    return result


def validate_and_summarize(l0_path: Path, l1_path: Path, *, physical_model_record,
                           search_profile, screen_profile, energy_nodes_v, voltage_bounds_v) -> dict[str, Any]:
    """Fail closed on an incomplete L0/L1 chain and return its mirror metrics."""

    verify_record("mirror physical model", physical_model_record)
    l0 = _load_json(l0_path, "L0 receipt")
    l1 = _load_json(l1_path, "L1 receipt")
    contract_sha256 = physical_model_record["sha256"].upper()
    l0_sha256 = file_sha256(l0_path)
    if l0.get("status") != L0_STATUS:
        raise ModelContractError(f"L0 receipt status is not accepted: {l0.get('status')}")
    if l1.get("status") != L1_STATUS:
        raise ModelContractError(f"L1 receipt status is not accepted: {l1.get('status')}")
    if l0.get("input", {}).get("contract_sha256") != contract_sha256:
        raise ModelContractError("L0 receipt does not bind the frozen contract")
    if l1.get("input", {}).get("contract", {}).get("sha256") != contract_sha256:
        raise ModelContractError("L1 receipt does not bind the frozen contract")
    if l1.get("input", {}).get("l0_receipt", {}).get("sha256") != l0_sha256:
        raise ModelContractError("L1 receipt does not bind the supplied L0 receipt")

    search = l0.get("parallel_restart_search")
    if not isinstance(search, dict):
        raise ModelContractError("L0 receipt omits parallel_restart_search")
    profile, l1_profile = search_profile, screen_profile
    restart_count = int(search.get("restart_count", -1))
    if restart_count != int(profile["restart_count"]):
        raise ModelContractError("L0 restart count differs from the frozen search profile")
    accepted_indices = search.get("accepted_l0_restart_indices")
    if not isinstance(accepted_indices, list) or not accepted_indices:
        raise ModelContractError("L0 search accepted no family member")
    if any(not isinstance(index, int) or index < 0 or index >= restart_count for index in accepted_indices):
        raise ModelContractError("L0 accepted restart indices are invalid")

    continuation = l1.get("gamma_target_continuation")
    convergence = l1.get("gamma_target_probe_convergence")
    if not isinstance(continuation, dict) or continuation.get("status") != GAMMA_SELECTION_STATUS:
        raise ModelContractError("L1 gamma-target continuation did not pass")
    if not isinstance(convergence, dict) or convergence.get("status") != "pass":
        raise ModelContractError("L1 finite-difference probe convergence did not pass")
    residual_degrees = abs(_finite_float(continuation.get("gamma_residual_degrees"), "gamma residual"))
    residual_limit_degrees = _finite_float(
        l1_profile["maximum_gamma_target_residual_degrees"], "contract gamma residual limit"
    )
    declared_residual_limit = continuation.get("maximum_gamma_residual_degrees")
    if declared_residual_limit is not None and not math.isclose(
        _finite_float(declared_residual_limit, "declared gamma residual limit"),
        residual_limit_degrees,
        rel_tol=0.0,
        abs_tol=0.0,
    ):
        raise ModelContractError("L1 gamma residual limit differs from the frozen contract")
    if residual_degrees > residual_limit_degrees:
        raise ModelContractError("L1 gamma residual exceeds its declared tolerance")

    selected = continuation.get("l0_receipt")
    if not isinstance(selected, dict):
        raise ModelContractError("L1 continuation omits its selected L0-family member")
    voltages = selected.get("electrode_voltages_v")
    slopes = selected.get("normalized_period_slopes_per_v")
    if not isinstance(voltages, list) or len(voltages) != 5:
        raise ModelContractError("selected mirror voltage vector must contain A--E")
    if not isinstance(slopes, list) or len(slopes) != 3:
        raise ModelContractError("selected mirror receipt must report three local period slopes")
    voltages_v = [_finite_float(value, "mirror voltage") for value in voltages]
    slopes_per_v = [_finite_float(value, "normalized period slope") for value in slopes]
    if voltages_v[0] != 0.0:
        raise ModelContractError("mirror electrode A must remain grounded")
    energies_v = list(energy_nodes_v)
    if voltages_v[-1] <= max(energies_v):
        raise ModelContractError("mirror electrode E must remain above the maximum energy node")
    lower_bounds, upper_bounds = voltage_bounds_v
    if any(not low <= value <= high for value, low, high in zip(voltages_v[1:], lower_bounds, upper_bounds, strict=True)):
        raise ModelContractError("selected mirror member violates the derived voltage envelope")
    slope_limit = _finite_float(selected.get("maximum_abs_normalized_period_slope_per_v"), "slope limit")
    maximum_abs_slope = max(abs(value) for value in slopes_per_v)
    if maximum_abs_slope > slope_limit:
        raise ModelContractError("selected mirror member exceeds the L0 slope tolerance")

    stable_count = int(l1.get("l1_stable_count", -1))
    if int(l1.get("l0_accepted_count", -1)) != len(accepted_indices) or stable_count <= 0:
        raise ModelContractError("L1 family counts are inconsistent or contain no stable member")
    root_family = l1.get("gamma_target_root_family")
    if root_family is None:
        gamma_root_count = 1
    else:
        if not isinstance(root_family, dict):
            raise ModelContractError("L1 gamma-target root family must be an object")
        roots = root_family.get("roots")
        if (
            root_family.get("status") != "complete_stable_seed_intersection_family__downstream_selection_pending"
            or not isinstance(roots, list)
            or len(roots) != int(root_family.get("distinct_root_count", -1))
            or len(roots) != int(root_family.get("probe_converged_root_count", -1))
            or not roots
        ):
            raise ModelContractError("L1 gamma-target root family is incomplete or internally inconsistent")
        gamma_root_count = len(roots)
    return {
        "schema_version": 1,
        "role": "mrtof_mirror_family_summary",
        "status": "success",
        "qualification": "analytic_2d_mirror__peak_field_and_3d_validation_pending",
        "input_identity": {
            "contract_sha256": contract_sha256,
            "l0_receipt_sha256": l0_sha256,
            "l1_receipt_sha256": file_sha256(l1_path),
        },
        "search": {
            "restart_count": restart_count,
            "accepted_l0_count": len(accepted_indices),
            "l1_stable_count": stable_count,
            "gamma_target_root_count": gamma_root_count,
            "actual_parallel_workers": int(l0["input"]["actual_parallel_workers"]),
        },
        "selected_mirror_voltages_v": dict(zip(("A", "B", "C", "D", "E"), voltages_v)),
        "maximum_abs_normalized_period_slope_per_v": maximum_abs_slope,
        "gamma_degrees": _finite_float(continuation["l1_screen"]["nominal_mapping"]["gamma_degrees"], "gamma"),
        "gamma_residual_degrees": residual_degrees,
        "gamma_probe_convergence": {
            "last_adjacent_gamma_change_degrees": _finite_float(
                convergence.get("last_adjacent_gamma_change_degrees"), "adjacent gamma change"
            ),
            "last_adjacent_relative_Tbar_change": _finite_float(
                convergence.get("last_adjacent_relative_Tbar_change"), "relative Tbar change"
            ),
        },
        "limitations": [
            "This is an infinite-y analytic 2-D mirror result, not a three-dimensional field or flight result.",
            "Peak-field ranking, real slots and covers, SIMION trajectory clearance, and grid convergence remain pending.",
        ],
    }


def _sampled_voltage_family_schema():
    import pyarrow as pa

    numbers = pa.list_(pa.field("element", pa.float64()))
    turning_points = pa.list_(pa.field("element", numbers))
    return pa.schema([
        pa.field("e_slice_index", pa.int32(), nullable=False),
        pa.field("e_voltage_v", pa.float64(), nullable=False),
        pa.field("mirror_voltages_v", numbers, nullable=False),
        pa.field("normalized_period_slopes_per_v", numbers, nullable=False),
        pa.field("reduced_periods_mm_per_sqrt_v", numbers, nullable=False),
        pa.field("turning_points_mm", turning_points, nullable=False),
        pa.field("optimizer_success", pa.bool_(), nullable=False),
        pa.field("optimizer_message", pa.string(), nullable=False),
        pa.field("function_evaluations", pa.int32(), nullable=False),
        pa.field("l0_feasible", pa.bool_(), nullable=False),
        pa.field("continuation_branch", pa.string(), nullable=False),
        pa.field("continuation_order", pa.int32(), nullable=False),
        pa.field("seed_e_voltage_v", pa.float64(), nullable=False),
        pa.field("predictor_condition_number", pa.float64(), nullable=True),
        pa.field("predictor_status", pa.string(), nullable=False),
    ], metadata={b"msplatform.product": b"mr_sampled_mirror_voltage_family", b"msplatform.schema": b"1"})


def _check_sampled_family_members(summary, members):
    energies = []
    for slice_index, member in enumerate(members):
        voltages = member.get("mirror_voltages_v")
        e_voltage = _finite_float(member.get("e_voltage_v"), "mirror E voltage")
        if (member.get("e_slice_index") != slice_index or not isinstance(voltages, list)
                or len(voltages) != 5 or voltages[0] != 0.0 or voltages[-1] != e_voltage
                or any(not math.isfinite(value) for value in voltages)
                or (energies and energies[-1] >= e_voltage)
                or type(member.get("l0_feasible")) is not bool):
            raise ModelContractError("Sampled mirror voltage rows must match their ordered E slices")
        energies.append(e_voltage)
    if (not members or summary.get("actual_e_slice_count") != len(members)
            or summary.get("member_count") != len(members)
            or summary.get("feasible_member_count") != sum(member["l0_feasible"] for member in members)):
        raise ModelContractError("Sampled mirror voltage family counts differ from its typed rows")
    return energies


def publish_sampled_voltage_family(family: dict, path: Path) -> dict:
    """Store the ordered member rows once; return the compact publication receipt."""
    from msplatform.io.manifest_records import file_record
    from msplatform.io.scientific_parquet import publish_rows

    schema = _sampled_voltage_family_schema()
    members = family["members"]
    if (Path(path).suffix != ".parquet"
            or any(set(member) != set(schema.names) for member in members)
            or family["e_voltage_slices_v"] != _check_sampled_family_members(family, members)):
        raise ModelContractError("Sampled mirror voltage family differs from its canonical Parquet schema")
    publish_rows(path, schema, members)
    compact = {key: value for key, value in family.items() if key not in {"members", "e_voltage_slices_v"}}
    return dict(compact, voltage_family_members=file_record(path, "required_evidence"))


def read_sampled_voltage_family(summary: dict, path: Path) -> dict:
    """Restore the original numerical family from its exact recorded table."""
    from msplatform.io.manifest_records import record_path
    from msplatform.io.scientific_parquet import iter_rows

    record = summary["voltage_family_members"]
    if Path(path).suffix != ".parquet" or record_path(record).resolve(strict=True) != Path(path).resolve(strict=True):
        raise ModelContractError("Sampled mirror voltage family requires its recorded Parquet")
    verify_record("sampled mirror voltage family", record)
    members = list(iter_rows(path, _sampled_voltage_family_schema()))
    energies = _check_sampled_family_members(summary, members)
    compact = {key: value for key, value in summary.items() if key != "voltage_family_members"}
    return dict(compact, members=members, e_voltage_slices_v=energies)


def _sampled_gamma_endpoint_schema():
    import pyarrow as pa

    numbers = pa.list_(pa.field("element", pa.float64()))
    return pa.schema([
        pa.field("source_index", pa.int32(), nullable=False),
        pa.field("field_consistent_endpoint_status", pa.string(), nullable=False),
        pa.field("gamma_preflight_error", pa.string()),
        pa.field("gamma_objective", pa.float64()),
        pa.field("directional_trace_half", numbers),
        pa.field("directional_gamma_degrees", numbers),
        pa.field("directional_stability_margin", numbers),
    ], metadata={b"msplatform.product": b"mr_sampled_gamma_endpoints", b"msplatform.schema": b"1"})


def publish_sampled_gamma_endpoints(screen: dict, voltage_family: dict, path: Path) -> dict:
    """Store each endpoint's new evidence once, using the existing family row as its key."""
    from msplatform.io.manifest_records import file_record
    from msplatform.io.scientific_parquet import publish_rows

    members = voltage_family["members"]
    rows = []
    for endpoint, index in zip(
        screen["field_consistent_endpoints"],
        (index for index, member in enumerate(members) if member["l0_feasible"]),
        strict=True,
    ):
        if (endpoint.get("source_index") != index
                or any(endpoint.get(key) != value for key, value in members[index].items())):
            raise ModelContractError("Sampled gamma endpoint does not bind its exact voltage-family member")
        status = endpoint["field_consistent_endpoint_status"]
        row = dict(source_index=index, field_consistent_endpoint_status=status)
        if status == "stable_gamma_preflight_complete":
            preflight = endpoint["gamma_preflight"]
            row["gamma_objective"] = _finite_float(endpoint["gamma_objective"], "gamma objective")
            if preflight["objective_mean_trace_half"] != row["gamma_objective"]:
                raise ModelContractError("Sampled gamma endpoint objective disagrees with its measurement")
            for quantity in ("directional_trace_half", "directional_gamma_degrees", "directional_stability_margin"):
                values = preflight[quantity]
                if len(values) != 2:
                    raise ModelContractError("Sampled gamma endpoint requires two launch directions")
                row[quantity] = [_finite_float(value, quantity) for value in values]
        elif status == "gamma_preflight_failed" and endpoint.get("gamma_preflight_error"):
            row["gamma_preflight_error"] = endpoint["gamma_preflight_error"]
        else:
            raise ModelContractError("Sampled gamma endpoint has no definite observation status")
        rows.append(row)
    if Path(path).suffix != ".parquet" or not rows:
        raise ModelContractError("Sampled gamma endpoints require a nonempty canonical Parquet")
    publish_rows(path, _sampled_gamma_endpoint_schema(), rows)
    compact = {key: value for key, value in screen.items() if key != "field_consistent_endpoints"}
    return dict(compact, gamma_endpoints=file_record(path, "required_evidence"),
                gamma_endpoint_voltage_family_sha256=canonical_json_sha256(members))


def read_sampled_gamma_endpoints(summary: dict, voltage_family: dict, path: Path) -> list[dict]:
    """Reattach the recorded endpoint observations to the exact voltage-family rows."""
    from msplatform.io.manifest_records import record_path
    from msplatform.io.scientific_parquet import iter_rows

    record = summary["gamma_endpoints"]
    if summary.get("gamma_endpoint_voltage_family_sha256") != canonical_json_sha256(voltage_family["members"]):
        raise ModelContractError("Recorded gamma endpoints refer to a different voltage family")
    if Path(path).suffix != ".parquet" or record_path(record).resolve(strict=True) != Path(path).resolve(strict=True):
        raise ModelContractError("Sampled gamma endpoints require their recorded Parquet")
    verify_record("sampled gamma endpoints", record)
    endpoints = []
    members = (member for member in voltage_family["members"] if member["l0_feasible"])
    for row, member in zip(iter_rows(path, _sampled_gamma_endpoint_schema()), members, strict=True):
        if row["source_index"] != member["e_slice_index"]:
            raise ModelContractError("Recorded gamma endpoints do not match the accepted E slices")
        endpoint = dict(member, source_index=row["source_index"],
                        field_consistent_endpoint_status=row["field_consistent_endpoint_status"])
        if row["field_consistent_endpoint_status"] == "stable_gamma_preflight_complete":
            endpoint["gamma_objective"] = row["gamma_objective"]
            endpoint["gamma_preflight"] = dict(
                objective_mean_trace_half=row["gamma_objective"], directional_trace_half=row["directional_trace_half"],
                directional_gamma_degrees=row["directional_gamma_degrees"],
                directional_stability_margin=row["directional_stability_margin"],
            )
        elif row["field_consistent_endpoint_status"] == "gamma_preflight_failed":
            endpoint["gamma_preflight_error"] = row["gamma_preflight_error"]
        else:
            raise ModelContractError("Recorded gamma endpoint status is unsupported")
        endpoints.append(endpoint)
    return endpoints

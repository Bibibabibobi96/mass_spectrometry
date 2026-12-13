"""Analyze a guarded historical centroid projection without opening native payloads."""
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
import copy
import json
import math
from pathlib import Path
from typing import Any

from msplatform.components.multi_reflection_tof.workpoint_decisions import assert_bounded_controller_resume
from msplatform.components.multi_reflection_tof.workpoint_math import _finite, first_slow_turn_signature
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.results.historical_joint_source import hold_historical_centroid_projection, read_joint_json


# Exact historical centroid schema decoding; not a current workpoint input.


def _load(path: Path, label: str) -> dict[str, Any]:
    try:
        value = read_joint_json(path)
    except (OSError, json.JSONDecodeError) as exc:
        raise ModelContractError(f"{label} is unreadable: {path}") from exc
    if not isinstance(value, dict):
        raise ModelContractError(f"{label} must be a JSON object")
    return value


def load_measured_centroid_closure_target(path: Path, source_receipt_path: Path,
                                         contract_path: Path) -> dict[str, Any]:
    """Import the explicit audited target; never synthesize an old OA target."""
    from msplatform.contracts.particle_state import DERIVED_RELATIVE_TOLERANCE, DERIVED_ABSOLUTE_TOLERANCE
    from msplatform.components.multi_reflection_tof.dual_stripe_l0 import resolve_converging_prism_target
    target = _load(path, "measured centroid closure target")
    required = {"schema_version", "role", "inputs", "source_energy_ledger", "prism_handoff_target",
                "target_positive_mirror_turn_y_mm", "target_low_field_tangent_ratio_vy_over_vz",
                "target_slow_turn_y_mm", "target_k", "qualification"}
    if (set(target) != required or target["schema_version"] != 1
            or target["role"] != "mrtof_measured_centroid_closure_target_authority"
            or set(target["inputs"]) != {"interface_energy_field_audit", "trajectory_contract", "mother_source_receipt"}):
        raise ModelContractError("Measured centroid target schema differs")
    for key, record in target["inputs"].items():
        verify_record(key, record)
    if file_sha256(contract_path).lower() != target["inputs"]["trajectory_contract"]["sha256"].lower():
        # The author's original bytes remain authoritative. Execution budget is
        # independent of the target; every other JSON field must remain exact.
        assert_bounded_controller_resume(
            _load(Path(target["inputs"]["trajectory_contract"]["path"]), "target author trajectory contract"),
            _load(contract_path, "current execution contract"), None, budget_only=True)
    source = _load(source_receipt_path, "constructed probe source")
    if source.get("role") != "mrtof_measured_exit_centroid_probe_source" or source.get("counts") != dict(source=1,transferred=1,not_transferred=0):
        raise ModelContractError("Measured closure requires the independent constructed probe")
    mother_record = source["inputs"]["mother_source_receipt"]
    verify_record("probe mother receipt",mother_record)
    mother = _load(Path(mother_record["path"]),"probe mother receipt")
    original = mother.get("inputs",{}).get("prepared_source_receipt",mother_record)
    verify_record("original mother receipt",original)
    expected = target["inputs"]["mother_source_receipt"]
    if original["sha256"].lower() != expected["sha256"].lower():
        raise ModelContractError("Measured closure target names a different mother source")
    original_mother = _load(Path(original["path"]),"original measured population")
    for name in ("component_particle_state", "source_census"):
        if mother["outputs"][name]["sha256"].lower() != original_mother["outputs"][name]["sha256"].lower():
            raise ModelContractError("Probe mother canonical population differs from target")
    ledger = target["source_energy_ledger"]
    ledger_keys = {"mean_particle_kinetic_energy_ev_per_q", "kinetic_energy_of_mean_velocity_ev_per_q",
                   "centroid_joint_phi_v", "centroid_joint_hamiltonian_ev_per_q"}
    if not isinstance(ledger,Mapping) or set(ledger) != ledger_keys:
        raise ModelContractError("Measured centroid source energy ledger differs")
    ledger = {key:_finite(value,key) for key,value in ledger.items()}
    close = lambda a,b: math.isclose(a,b,rel_tol=DERIVED_RELATIVE_TOLERANCE,abs_tol=DERIVED_ABSOLUTE_TOLERANCE)
    charge = abs(_finite(source["charge_state"],"probe charge"))
    if (not close(ledger["mean_particle_kinetic_energy_ev_per_q"],source["mean_particle_kinetic_energy_eV"]/charge)
            or not close(ledger["kinetic_energy_of_mean_velocity_ev_per_q"],source["centroid_kinetic_energy_eV"]/charge)
            or not close(ledger["centroid_joint_hamiltonian_ev_per_q"],
                         ledger["kinetic_energy_of_mean_velocity_ev_per_q"]+ledger["centroid_joint_phi_v"])):
        raise ModelContractError("Measured target K, mean(K), or Hamiltonian ledger differs")
    resolved = target["prism_handoff_target"]
    authored_keys = ("mode", "axial_energy_per_charge_v", "mirror_axial_width_w_mm",
                     "slow_energy_reference_per_charge_v", "total_energy_reference_per_charge_v",
                     "clean_reference_slow_energy_per_charge_v")
    contract = copy.deepcopy(_load(contract_path,"measured trajectory contract"))
    contract["prism_transport"]["handoff_target"] = {key:resolved[key] for key in authored_keys}
    # This target resolver consumes only the already-frozen MR tilt and slot
    # bridges. Resolving an unrelated OA assembly would require launch geometry
    # and is not part of measured-source action target validation.
    bridges=contract["dual_stripe"]["beam_slot_y_bridges_mm"]
    model_geometry=dict(mirror_convergence_transform=contract["mirror"]["convergence_transform"],
        metadata=dict(ion_foil_slot_bridge_from_min_y_mm=bridges["from_min_y_mm"],
                      ion_foil_slot_bridge_from_max_y_mm=bridges["from_max_y_mm"]))
    recomputed=resolve_converging_prism_target(contract,model_geometry)
    if recomputed != resolved:
        raise ModelContractError("Measured target differs from the existing resolved L0 target/tolerance authority")
    # The source Hamiltonian alone does not specify clean-plane K, Ex or Ey.
    # Reference energy/angle must be authored from the acquired clean state and
    # its actual potential; no Phi=0 or Ez=H substitution is permitted here.
    if _finite(target["target_low_field_tangent_ratio_vy_over_vz"],"target tangent") <= 0:
        raise ModelContractError("Measured target reference tangent must be positive")
    for key in ("target_positive_mirror_turn_y_mm", "target_slow_turn_y_mm", "target_k"):
        _finite(target[key],key)
    return target


def _recorded_centroid_stage_diagnostics(events: list[dict[str, Any]], materialization: dict[str, Any]):
    """Reanalyze already admitted recorded events using only the pure MR observer."""
    from msplatform.assembly.models.oa_mr_observations import (
        _bunch_center_prism_handoff_validation,
        _bunch_center_stripe_stage_validation,
        _bunch_center_workpoint_validation,
    )
    from msplatform.components.multi_reflection_tof.dual_stripe_l0 import clean_phase_effective_slow_action
    from msplatform.components.multi_reflection_tof.prism_handoff import evaluate_prism_handoff
    from msplatform.contracts.source_phase_space import ProjectPhaseSpaceState

    primary = materialization["source_center_state"]
    source = ProjectPhaseSpaceState(tuple(primary["position_mm"]), tuple(primary["velocity_mm_per_us"]))
    evidence = dict(source_state=source, evaluate_prism=evaluate_prism_handoff,
                    clean_action=clean_phase_effective_slow_action)
    return (
        _bunch_center_prism_handoff_validation(events, materialization, **evidence),
        _bunch_center_stripe_stage_validation(
            events, materialization, slow_turn_signature=first_slow_turn_signature, **evidence,
        ),
        _bunch_center_workpoint_validation(events, materialization, **evidence),
    )


@contextmanager
def analyze_historical_centroid_trial(
    manifest_record: Mapping[str, Any], target_record: Mapping[str, Any],
    contract_record: Mapping[str, Any], *,
    ancestor_manifest_records: tuple[Mapping[str, Any], ...] = (),
    writer_validator: Callable[..., None],
) -> Iterator[dict[str, Any]]:
    """Read-only historical N1 metrics; no current controller or native entry.

    The returned context must stay open for every consumer. This decoder only
    admits frozen historical evidence; current workpoint actions do not call it.
    """
    with hold_historical_centroid_projection(manifest_record,target_record,contract_record,
            ancestor_manifest_records=ancestor_manifest_records,
            writer_validator=writer_validator) as selected:
        manifest_path,target_path,contract_path=(selected[key] for key in ('manifest_path','target_path','contract_path'))
        manifest = _load(manifest_path,"measured joint child manifest")
        if (manifest.get("status") != "success" or manifest.get("mode") != "prepared_joint"
                or manifest.get("project") != "instrument_assembly"):
            raise ModelContractError("Prepared controller requires a published successful measured joint N1")
        records = [record for record in manifest["outputs"] if Path(record["path"]).name == "controller_projection.json"]
        if len(records) != 1:
            raise ModelContractError("Prepared child must bind exactly one controller projection")
        verify_record("measured child projection",records[0])
        projection = _load(Path(records[0]["path"]),"measured child projection")
        if projection.get("role") != "mrtof_measured_exit_centroid_controller_projection":
            raise ModelContractError("Prepared child projection role differs")
        for key,record in projection["inputs"].items():
            verify_record(key,record)
        preparation = _load(Path(projection["inputs"]["preparation"]["path"]),"measured child preparation")
        if (preparation.get("source_mode") != "centroid_probe" or preparation.get("launched_particle_count") != 1
                or preparation.get("mother_particle_count") != 1 or preparation.get("expected_particle_ids") != [1]):
            raise ModelContractError("Prepared controller cannot consume the full mother population as an N1 probe")
        for key in ("source_receipt", "field_binding", "trajectory_contract"):
            verify_record(key,preparation[key])
        source_path = Path(preparation["source_receipt"]["path"])
        target = load_measured_centroid_closure_target(target_path,source_path,contract_path)
        scientific_contract = target["inputs"]["trajectory_contract"]
        scientific_document = _load(Path(scientific_contract["path"]), "target author trajectory contract")
        actual_contract = file_record(contract_path)
        budget_change = None
        if actual_contract["sha256"].lower() != scientific_contract["sha256"].lower():
            budget_change = assert_bounded_controller_resume(scientific_document,
                _load(contract_path, "current execution contract"), None, budget_only=True)
        recorded_contract = preparation["trajectory_contract"]
        if recorded_contract["sha256"].lower() != scientific_contract["sha256"].lower():
            assert_bounded_controller_resume(scientific_document,
                _load(Path(recorded_contract["path"]), "recorded trial execution contract"), None, budget_only=True)
        provenance = dict(target_author_trajectory_contract=copy.deepcopy(scientific_contract),
            consumed_execution_contract=actual_contract, recorded_trial_execution_contract=copy.deepcopy(recorded_contract),
            execution_budget_change=budget_change)
        source = _load(source_path,"constructed probe receipt")
        if projection["inputs"]["source_receipt"] != preparation["source_receipt"]:
            raise ModelContractError("Published probe source differs from prepared source authority")
        for key,record in source["outputs"].items():
            verify_record(key,record)
        observation,materialization = copy.deepcopy(projection["observation"]),copy.deepcopy(projection["materialization"])
        from msplatform.contracts.particle_state import load_component_particle_state_csv
        canonical=Path(source["outputs"]["component_particle_state"]["path"])
        rows=load_component_particle_state_csv(canonical).rows
        if len(rows)!=1 or rows[0]["particle_id"]!=1 or rows[0]["state_event"]!="constructed_measured_exit_centroid":
            raise ModelContractError("Prepared source is not the independent constructed centroid")
        row=rows[0]
        primary=materialization["source_center_state"]
        if (list(primary["position_mm"]) != [row[f"position_{a}_mm"] for a in "xyz"]
                or list(primary["velocity_mm_per_us"]) != [row[f"velocity_{a}_m_s"]/1000 for a in "xyz"]
                or primary["instrument_time_us"] != row["instrument_time_us"]
                or row["clock_epoch_id"] != source["clock_epoch_id"]):
            raise ModelContractError("Measured stage source 6D or canonical clock differs")
        field=projection.get("field_authority_projection",{})
        if (field.get("role") != "mrtof_measured_centroid_live_field_projection" or field.get("schema_version") != 1
                or field.get("binding_record") != preparation["field_binding"]):
            raise ModelContractError("Prepared child lacks its manifest-bound live-field lightweight projection")
        binding=field["normalized_binding"]
        values = binding["authority"]["analyzer_electrode_voltages_v"]
        ip_values=sorted([item for item in binding["authority"]["component_voltages_v"] if item["component_namespace"]=="ion_processor"],
                         key=lambda item:item["component_electrode_id"])
        if (values != field["analyzer_electrode_voltages_v"] or ip_values != field["ion_processor_component_voltages_v15"]
                or field["native_operator"] != projection["frozen_problem"]["static_field_problem"]):
            raise ModelContractError("Prepared lightweight actual voltage/operator projections differ")
        if (materialization["prism_voltages_v"] != [values[15],values[16]]
                or materialization["stripe_biases_v"] != [values[10],values[12]]
                or observation["prism_voltages_v"] != materialization["prism_voltages_v"]):
            raise ModelContractError("Prepared observation P/S voltages differ from actual bound field")
        materialization.update({key:copy.deepcopy(target[key]) for key in (
            "prism_handoff_target","target_positive_mirror_turn_y_mm","target_low_field_tangent_ratio_vy_over_vz","target_slow_turn_y_mm")})
        from msplatform.assembly.models.oa_mr_observations import _termination_diagnostic, _static_return_diagnostic
        from msplatform.analysis.mr_event_analysis import summarize_events
        materialization.update(particle_mass_th=source["mass_amu"],charge_state=source["charge_state"],
                               target_drift_period_ratio=target["target_k"])
        events=observation["events"]
        p_stage, s_stage, whole = _recorded_centroid_stage_diagnostics(events, materialization)
        integrity=summarize_events(events,target["target_k"],reported_splat_count=1,expected_particle_ids=(1,),completion_count=1)
        termination=_termination_diagnostic(events)
        returned=_static_return_diagnostic(events,target["target_k"])
        observation.update(center_particle_prism_handoff_validation=p_stage,center_particle_stripe_stage_validation=s_stage,
            center_particle_workpoint_validation=whole,cohort_analysis=integrity,termination_diagnostic=termination,
            static_return_diagnostic=returned,extraction_diagnostic=returned,
            residuals=s_stage.get("residuals",p_stage.get("residuals",{})),
            qualification="measured_centroid_candidate_original_staged_workflow__not_N100_qualification")
        if whole.get("status")=="observed" and integrity["event_integrity_passed"] and returned["event_contract_ok"]:
            observation.update(status="full_drift_observed",return_topology="exact_target_k_phase_return",
                               fractional_k=returned.get("fractional_k"))
        else:
            observation["status"]="measured_centroid_observation_incomplete"
        center=copy.deepcopy(projection["frozen_problem"]["source_center_projection"])
        center["mother_source_receipt"]={key:target["inputs"]["mother_source_receipt"][key] for key in ("bytes","sha256")}
        center["probe_source_receipt"]={"role":source["role"],"canonical_sha256":source["outputs"]["component_particle_state"]["sha256"]}
        frozen=dict(source_center_projection=center,targets={key:target[key] for key in (
            "target_positive_mirror_turn_y_mm","target_low_field_tangent_ratio_vy_over_vz","target_slow_turn_y_mm","target_k")},
            prism_handoff_target=target["prism_handoff_target"],static_field_problem=field["native_operator"],
            selected_axial_energy_per_charge_v=target["prism_handoff_target"]["axial_energy_per_charge_v"],
            inputs=dict(closure_target_sha256=file_sha256(target_path),trajectory_contract_sha256=scientific_contract["sha256"]))
        materialization["controller_contract_provenance"] = provenance
        yield dict(manifest=str(manifest_path),observation=observation,materialization=materialization,
                    voltages_v=[*materialization["stripe_biases_v"],*materialization["prism_voltages_v"]],
                    frozen_problem=frozen,consumer_projection=dict(records={"measured_projection":records[0]}))

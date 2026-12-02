"""Compare explicit archived aperture sources through ordinary read-only analysis."""
from __future__ import annotations
from contextlib import ExitStack
from pathlib import Path
from msplatform.execution.native_source_guard import guard_historical_run
from msplatform.results.oa_recorded_aperture import (read_aperture_campaign,read_pre_pulse_members,read_integration_parent,
    read_full_flight_members,read_pre_pulse_arrays,read_full_pre_pulse_arrays,expected_aperture_row)
from msplatform.components.single_reflection_oa_tof.aperture_analysis import (pre_pulse_affine_metrics,full_flight_affine_metrics,
    phase_space_width_metrics,full_cohort_losses,terminal_taxonomy,detector_peak_metrics)

PROJECT='rf_multipole_ion_optics_to_single_reflection_oa_tof_mass_analyzer'
NATIVE_MODE='rf_to_oatof_simion_single_flight'
RESOLUTION_TIME_BASIS='detector_time_minus_pulse_effective_time'

def _pre_arm(source,row,campaign_id,candidate_sha256,threshold_mm):
    run_id=source.root.name;experiment_id=row["experiment_id"]
    summary,receipt,states_record=read_pre_pulse_members(source)
    state_path=Path(states_record["path"])
    campaign={"campaign_id":campaign_id}
    if summary.get("pulse_disabled") is not True or receipt.get("pulse_disabled") is not True:
        raise ValueError(f"{run_id}: screen is not pulse disabled")
    outputs = receipt.get("outputs", {}).get("states", {})
    if outputs.get("sha256") != states_record["sha256"]:
        raise ValueError(f"{run_id}: receipt state SHA differs")
    identities = receipt.get("identities", {})
    realization, height_mm, connection = expected_aperture_row(row)[1:]
    if identities.get("campaign_id") != campaign.get("campaign_id") or identities.get("experiment_id") != experiment_id:
        raise ValueError(f"{run_id}: campaign or experiment identity differs")
    if identities.get("connection_profile_id") != connection:
        raise ValueError(f"{run_id}: connection identity differs")
    if identities.get("layout_profile_id") != row["overrides"]["single_flight_layout_profile_id"]:
        raise ValueError(f"{run_id}: layout identity differs")
    if identities.get("candidate_sha256") != candidate_sha256:
        raise ValueError(f"{run_id}: frozen Candidate identity differs")
    mother_count = receipt.get("particle_count")
    state_count = receipt.get("state_row_count")
    census = receipt.get("terminal_census")
    samples = receipt.get("sample_census")
    if not isinstance(mother_count, int) or mother_count < 1 or not isinstance(state_count, int):
        raise ValueError(f"{run_id}: receipt has invalid population counts")
    if not isinstance(census, dict) or sum(item.get("count", -1) for item in census.values() if isinstance(item, dict)) != mother_count:
        raise ValueError(f"{run_id}: terminal census does not close the mother cohort")
    if not isinstance(samples, list) or len(samples) != 1:
        raise ValueError(f"{run_id}: receipt does not have exactly one anchor census")
    anchor = samples[0]
    if anchor.get("alive_count") != state_count or anchor.get("missing_count") != mother_count - state_count:
        raise ValueError(f"{run_id}: anchor census does not close the observed state")
    z_mm, vz_mm_per_us = read_pre_pulse_arrays(state_path, state_count)
    return {
        "run_id": run_id,
        "experiment_id": experiment_id,
        "realization": realization,
        "aperture_height_mm": height_mm,
        "layout_profile_id": identities["layout_profile_id"],
        "connection_profile_id": connection,
        "state_table": {"path": str(state_path.resolve()), "sha256": states_record["sha256"]},
        "mother_cohort": {
            "launched_count": mother_count,
            "observed_pre_pulse_count": state_count,
            "transmission_fraction": state_count / mother_count,
            "loss_count": mother_count - state_count,
            "loss_fraction": (mother_count - state_count) / mother_count,
            "terminal_loss_census": {key: item["count"] for key, item in census.items()},
        },
        "axial_z_width": phase_space_width_metrics(z_mm, threshold_mm),
        "z_vz_affine": pre_pulse_affine_metrics(z_mm, vz_mm_per_us),
    }

def _full_arm(parent,child,row,campaign_id,candidate_sha256,threshold_mm):
    facts=read_full_flight_members(child)
    run_id=child.root.name;summary=facts['summary'];mother_ids=facts['mother_ids']
    checkpoints_path=Path(facts['checkpoints']['path'])
    parent_evidence=dict(parent_run_id=parent.root.name,parent_summary_path=str(parent.root/'summary.json'),single_flight_run_id=run_id)
    if summary.get("resolution_time_basis") != RESOLUTION_TIME_BASIS:
        raise ValueError(f"{run_id}: resolution clock is not pulse-relative")
    if facts['design_sha256']!=candidate_sha256:raise ValueError(f'{run_id}: frozen Candidate identity differs')
    layout_profile_id, realization, height_mm, connection = expected_aperture_row(row)
    if facts['layout_profile_id']!=layout_profile_id:raise ValueError(f'{run_id}: geometry layout profile differs from campaign row')
    if facts['realization_id']!=f'{realization}_3d':raise ValueError(f'{run_id}: geometry realization differs from campaign row')
    z_mm, vz_mm_per_us, observed_ids = read_full_pre_pulse_arrays(checkpoints_path)
    census = summary.get("census")
    if not isinstance(census, dict):
        raise ValueError(f"{run_id}: summary lacks census")
    interval_losses = full_cohort_losses(census, 5000)
    taxonomy = terminal_taxonomy(summary, census, mother_ids)
    return {
        **parent_evidence,
        "experiment_id": row.get("experiment_id"),
        "realization": realization,
        "aperture_height_mm": height_mm,
        "layout_profile_id": layout_profile_id,
        "connection_profile_id": connection,
        "checkpoint_table": {"path": str(checkpoints_path.resolve()), "sha256": facts["checkpoints"]["sha256"]},
        "pre_pulse_observed_count": len(observed_ids),
        "axial_z_width": phase_space_width_metrics(z_mm, threshold_mm),
        "z_vz_affine": full_flight_affine_metrics(z_mm, vz_mm_per_us),
        "mother_cohort": {
            "count": 5000,
            "detector_hit_count": int(census["detector_crossing"]),
            "detector_fraction": float(int(census["detector_crossing"]) / 5000),
            "checkpoint_census": {key: int(value) for key, value in census.items()},
            "checkpoint_interval_loss_counts": interval_losses,
            "terminal_taxonomy": taxonomy,
        },
        "detector_peak": detector_peak_metrics(summary),
    }

def _compare(campaign,manifests,threshold_mm,full_flight):
    with ExitStack() as held:
        capture=read_aperture_campaign(campaign,held,full_flight=full_flight)
        rows=capture['rows']
        if set(manifests)!={row['run_id'] for row in rows}:raise ValueError('comparison requires the exact eight declared source manifests')
        arms=[];children={}
        for row in rows:
            mode='multipole_family_source_closure' if full_flight else NATIVE_MODE
            source=held.enter_context(guard_historical_run(manifests[row['run_id']],expected_project=PROJECT,expected_mode=mode))
            if source.root.name!=row['run_id']:raise ValueError('source run identity differs from campaign row')
            if full_flight:
                child_record=read_integration_parent(source,row,capture['campaign_id'])
                child=held.enter_context(guard_historical_run(child_record,expected_project=PROJECT,expected_mode=NATIVE_MODE))
                children[row['run_id']]=child_record
                arm=_full_arm(source,child,row,capture['campaign_id'],capture['design_sha256'],threshold_mm)
            else:arm=_pre_arm(source,row,capture['campaign_id'],capture['design_sha256'],threshold_mm)
            arms.append(arm)
        if not full_flight and {arm['mother_cohort']['launched_count'] for arm in arms}!={5000}:
            raise ValueError('campaign arms do not preserve the declared N=5000 mother cohort')
        result=dict(schema_version=2,role='oa_tof_recorded_full_flight_aperture_comparison' if full_flight else 'oa_tof_recorded_pre_pulse_aperture_comparison',
            analysis_scope='REAL_FIELD_EXPLORATORY_ONLY' if full_flight else 'DETECTOR_BLIND_SOURCE_ONLY',
            campaign=dict(id=capture['campaign_id'],**capture['record']),design_source_sha256=capture['design_sha256'],
            axial_width_threshold_mm=threshold_mm,arms=arms,source_manifests={key:dict(value) for key,value in manifests.items()},
            claims_prohibited=['field equivalence','optimization','experimental performance','Formal acceptance'] if full_flight else
                ['detector performance','resolution','field equivalence','Formal acceptance','postselected transmission'])
        if full_flight:
            result.update(resolution_time_basis=RESOLUTION_TIME_BASIS,
                full_hit_metric_policy='each arm uses all of its own detector hits; no common-hit peak-width filter',child_manifests=children)
        return result


def compare_recorded_pre_pulse_apertures(*,campaign,screen_manifests,threshold_mm=4.0):
    return _compare(campaign,screen_manifests,threshold_mm,False)


def compare_recorded_full_flight_apertures(*,campaign,parent_manifests,threshold_mm=4.0):
    return _compare(campaign,parent_manifests,threshold_mm,True)

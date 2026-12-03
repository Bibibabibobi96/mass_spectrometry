"""Pure IP recorded phase-space energies, angles and factorial statistics."""
from __future__ import annotations
import math
import numpy as np
from msplatform.analysis.population_moments import population_pair_moments
from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.contracts.particle_events import PROJECT_PHASE_SPACE_COLUMNS as VALUES


def prepare_recorded_states(label, config, sources, exits, terminals, snapshots, stages):
    states = []
    exit_census = [*exits.values(), *[dict(row, status="lost") for pid,row in terminals.items() if pid not in exits]]
    for stage, rows in [("birth", sources.values()), *[(s, [r for r in snapshots if r["snapshot"] == s]) for s in stages], ("exit_z0", exit_census)]:
        seen = set()
        for raw in rows:
            particle = int(raw["particle_id"])
            if particle in seen or particle not in sources:
                raise ValueError("stage identity differs")
            seen.add(particle)
            status = raw.get("status", "extracted" if stage == "exit_z0" else "alive")
            finite = {k: float(raw[k]) if raw[k] not in ("", None) else None for k in ("t_us", *VALUES)}
            if any(v is not None and not math.isfinite(v) for v in finite.values()):
                raise ValueError("nonfinite recorded state")
            if status in {"alive", "extracted"} and any(v is None for v in finite.values()):
                raise ValueError("live state lacks coordinates")
            row = dict(case=label, stage=stage, particle_id=particle, status=status,
                       reason=raw.get("reason", "none"), **finite)
            row["Ex_eV"] = kinetic_energy_ev(config["source"]["species"]["mass_amu"], finite["vx_mm_us"] * 1000, 0, 0) if finite["vx_mm_us"] is not None else None
            row["Ez_eV"] = kinetic_energy_ev(config["source"]["species"]["mass_amu"], 0, 0, finite["vz_mm_us"] * 1000) if finite["vz_mm_us"] is not None else None
            row["total_energy_eV"] = kinetic_energy_ev(config["source"]["species"]["mass_amu"], *(finite[f"v{axis}_mm_us"]*1000 for axis in "xyz")) if all(finite[f"v{axis}_mm_us"] is not None for axis in "xyz") else None
            for axis in "xy":
                # A directed beam angle is reported only after the actual pulse,
                # before termination, with velocity along the extraction direction.
                directed = status == ("extracted" if stage == "exit_z0" else "alive") and finite["t_us"] >= config["native_timing"]["pulse_start_us"] and finite["vz_mm_us"] is not None and finite["vz_mm_us"] < 0
                row[f"theta_{axis}_deg"] = math.degrees(math.atan2(finite[f"v{axis}_mm_us"], abs(finite["vz_mm_us"]))) if directed else None
            states.append(row)
        if seen != set(sources):
            raise ValueError(f"stage census lacks full source identity: {stage}")
    return states


def prepare_statistics(cases: list[dict], *, allow_empty_common: bool = False) -> tuple[list[dict], list[dict], list[int]]:
    """Return full-census and conditional widths, plus same-ID interval budgets."""
    common = set.intersection(*(set(case["exits"]) for case in cases))
    if not common and not allow_empty_common:
        raise ValueError("no common extracted IDs")
    statistics, intervals = [], []
    for case in cases:
        for cohort, ids in (("all_available_alive", set(case["sources"])), ("own_extracted_ids", set(case["exits"])), ("common_extracted_ids", common)):
            previous = None
            for stage in case["stages"]:
                all_rows = [r for r in case["states"] if r["stage"] == stage and r["particle_id"] in ids]
                alive = [r for r in all_rows if r["status"] == ("extracted" if stage == "exit_z0" else "alive")]
                base = dict(case=case["label"], cohort=cohort, stage=stage, source_count=len(case["sources"]), cohort_count=len(ids), observed_count=len(alive),
                            lp_length_mm=case["lp_length_mm"], lift_v=case["lift_v"])
                for status in ("alive", "extracted", "lost", "notborn", "unknown"):
                    base[status + "_count"] = sum(r["status"] == status for r in all_rows)
                x = np.array([r["x_mm"] for r in alive]); vx = np.array([r["vx_mm_us"] * 1000 for r in alive])
                moments = population_pair_moments(x, vx)
                covariance = moments["covariance"]
                base.update(sigma_x_mm=float(x.std()) if len(x) else None, sigma_vx_m_s=float(vx.std()) if len(x) else None,
                            mean_Ex_eV=float(np.mean([r["Ex_eV"] for r in alive])) if len(x) else None,
                            cov_x_vx_mm_m_s=covariance,
                            mean_total_energy_eV=float(np.mean([r["total_energy_eV"] for r in alive])) if len(x) else None,
                            sigma_Ez_eV=float(np.std([r["Ez_eV"] for r in alive])) if len(x) else None,
                            rms_emittance_x_vx_mm_m_s=math.sqrt(max(0, moments["variance_first"]*moments["variance_second"]-covariance**2)) if len(x) else None)
                base["r_x_vx"] = moments["correlation"]
                for axis in "xy":
                    angles = [r[f"theta_{axis}_deg"] for r in alive if r[f"theta_{axis}_deg"] is not None]
                    base[f"angle_{axis}_count"] = len(angles)
                    base[f"sigma_theta_{axis}_deg"] = float(np.std(angles)) if angles else None
                directed = [r for r in alive if r["theta_x_deg"] is not None]
                angle_x = np.array([r["x_mm"] for r in directed])
                angle = np.array([math.radians(r["theta_x_deg"])*1000 for r in directed])
                angle_moments = population_pair_moments(angle_x, angle)
                angle_cov = angle_moments["covariance"]
                base.update(cov_x_theta_x_mm_mrad=angle_cov,
                            r_x_theta_x=angle_moments["correlation"],
                            rms_emittance_x_theta_mm_mrad=math.sqrt(max(0,angle_moments["variance_first"]*angle_moments["variance_second"]-angle_cov**2)) if directed else None)
                statistics.append(base)
                current = {r["particle_id"]: r for r in alive}
                if previous is not None:
                    before_stage, before = previous
                    shared = sorted(set(before) & set(current))
                    a = np.array([before[p]["vx_mm_us"] * 1000 for p in shared]); b = np.array([current[p]["vx_mm_us"] * 1000 for p in shared]); delta = b-a
                    if shared:
                        cross = 2 * population_pair_moments(a, delta)["covariance"]
                        intervals.append(dict(case=case["label"], cohort=cohort, from_stage=before_stage, to_stage=stage, count=len(shared),
                                              sigma_vx_before_m_s=float(a.std()), sigma_vx_after_m_s=float(b.std()),
                                              variance_change_m2_s2=float(b.var()-a.var()), twice_cov_before_delta_m2_s2=cross,
                                              variance_delta_m2_s2=float(delta.var()), mean_delta_vx_m_s=float(delta.mean()),
                                              variance_identity_residual_m2_s2=float(b.var()-a.var()-cross-delta.var())))
                previous = (stage, current)
    return statistics, intervals, sorted(common)

def factorial_effects(statistics: list[dict], cases: list[dict]) -> list[dict]:
    """Equal-weight short-minus-long/high-minus-low effects and difference-in-differences."""
    lengths = sorted({c["lp_length_mm"] for c in cases}, reverse=True)
    lifts = sorted({c["lift_v"] for c in cases})
    cells = {(c["lp_length_mm"], c["lift_v"]): c["label"] for c in cases}
    if len(cases) != 4 or len(cells) != 4 or len(lengths) != 2 or len(lifts) != 2:
        raise ValueError("comparison requires a complete two-by-two factorial")
    result = []
    metrics = ("sigma_x_mm", "sigma_vx_m_s", "mean_Ex_eV", "cov_x_vx_mm_m_s", "rms_emittance_x_vx_mm_m_s", "sigma_theta_x_deg", "sigma_theta_y_deg", "mean_total_energy_eV", "sigma_Ez_eV", "cov_x_theta_x_mm_mrad", "r_x_theta_x", "rms_emittance_x_theta_mm_mrad")
    for cohort in ("all_available_alive", "own_extracted_ids", "common_extracted_ids"):
        for stage in cases[0]["stages"]:
            rows = {r["case"]: r for r in statistics if r["stage"] == stage and r["cohort"] == cohort}
            for metric in metrics:
                values = [rows[cells[(a,b)]][metric] for a in lengths for b in lifts]
                if any(v is None for v in values):
                    continue
                ll, lh, sl, sh = values
                result.append(dict(cohort=cohort, stage=stage, metric=metric, long_low=ll, long_high=lh, short_low=sl, short_high=sh,
                                   length_main_effect=((sl-ll)+(sh-lh))/2, lift_main_effect=((lh-ll)+(sh-sl))/2,
                                   length_at_low=sl-ll, length_at_high=sh-lh, lift_at_long=lh-ll, lift_at_short=sh-sl,
                                   interaction=(sh-lh)-(sl-ll)))
    return result

def prepare_velocity_changes(cases: list[dict], common: list[int]) -> tuple[list[dict], list[dict], list[dict]]:
    """Retain same-ion stage kicks, pre-to-exit variance identity and correlations."""
    changes, decompositions, correlations = [], [], []
    for case in cases:
        by_stage = {stage:{r["particle_id"]:r for r in case["states"] if r["stage"] == stage and r["status"] == ("extracted" if stage == "exit_z0" else "alive")} for stage in case["stages"]}
        for before_stage, after_stage in zip(case["stages"], case["stages"][1:]):
            before, after = by_stage[before_stage], by_stage[after_stage]
            for pid in sorted(set(before) & set(after)):
                changes.append(dict(case=case["label"], particle_id=pid, from_stage=before_stage, to_stage=after_stage,
                                    own_extracted_id=pid in case["exits"], common_extracted_id=pid in common,
                                    vx_before_m_s=before[pid]["vx_mm_us"]*1000, vx_after_m_s=after[pid]["vx_mm_us"]*1000,
                                    delta_vx_m_s=(after[pid]["vx_mm_us"]-before[pid]["vx_mm_us"])*1000))
        before, after = by_stage["pre_extraction"], by_stage["exit_z0"]
        for cohort, ids in (("own_extracted_ids", sorted(set(case["exits"]) & set(before))), ("common_extracted_ids", sorted(set(common) & set(before)))):
            if not ids:
                continue
            pre = np.array([before[p]["vx_mm_us"]*1000 for p in ids]); final = np.array([after[p]["vx_mm_us"]*1000 for p in ids]); delta = final-pre
            cross = float(2*np.mean((pre-pre.mean())*(delta-delta.mean())))
            decompositions.append(dict(case=case["label"], cohort=cohort, count=len(ids), variance_pre_m2_s2=float(pre.var()), variance_exit_m2_s2=float(final.var()),
                                       variance_delta_m2_s2=float(delta.var()), twice_cov_pre_delta_m2_s2=cross,
                                       residual_m2_s2=float(final.var()-pre.var()-delta.var()-cross)))
            theta = np.array([after[p]["theta_x_deg"] for p in ids])
            for field in ("x_mm", "vx_mm_us", "z_mm", "vz_mm_us"):
                values = np.array([before[p][field] for p in ids])
                correlation = float(np.corrcoef(values, theta)[0,1]) if len(ids)>1 and values.std()>0 and theta.std()>0 else None
                correlations.append(dict(case=case["label"], cohort=cohort, count=len(ids), upstream_stage="pre_extraction", upstream_field=field,
                                         downstream_stage="exit_z0", downstream_field="theta_x_deg", pearson_r=correlation))
    return changes, decompositions, correlations

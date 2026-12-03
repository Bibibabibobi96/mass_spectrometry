"""Pure recorded focus/cohort and counterfactual analysis, with no source or output mutation."""
from __future__ import annotations
import numpy as np
from msplatform.analysis import ip_prism_phase_space as phase_space
from msplatform.analysis import ip_prism_recorded_transport as transport
from msplatform.contracts.particle_events import PROJECT_TIMED_STATE_FIELDS

def _aperture_frame(contract: dict) -> str:
    """Read frozen schema1 normals and explicitly framed schema2/3 selectors."""
    version = contract["schema_version"]
    aperture = contract["aperture_comparison"]
    if version == 1:
        return "reference_normal"
    if version not in {2, 3, 4, 5, 6} or aperture.get("frame") not in {"global_z", "reference_normal"}:
        raise ValueError("Contour aperture comparison requires explicit global_z/reference_normal frame")
    return aperture["frame"]


def _selector_plane(reference: dict, aperture: dict, frame: str) -> tuple[dict, np.ndarray]:
    """Return one shared plane/basis and the declared world-center projection."""
    plane = reference if frame == "reference_normal" else dict(reference, origin_mm=[0., 0., reference["global_z_mm"]],
                                                               normal=[0., 0., -1.], e_x=[1., 0., 0.], e_y=[0., 1., 0.])
    center = np.array([aperture["center_x_mm"], aperture["center_y_mm"], reference["global_z_mm"]], dtype=float)
    normal = np.array(plane["normal"])
    center -= np.dot(center-np.array(plane["origin_mm"]), normal)*normal
    return plane, center


def _sampled_minima(rows: list[dict], planes: list[dict], case_id: str, frame: str, cohort: str,
                    *, metric: str = "time_sigma_ns") -> list[dict]:
    """Separate survivor observations from minima on contiguous complete support."""
    if metric not in {"time_sigma_ns", "sigma_x_mm", "sigma_y_mm", "sigma_local_x_mm", "sigma_local_y_mm"}:
        raise ValueError("Unsupported sampled focus metric")
    by_name = {r["plane"]: r for r in rows}
    ordered = [by_name[p["name"]] for p in planes]
    complete = [r["count"] >= 2 and not r["missing_ids"] and r[metric] is not None for r in ordered]
    segments: list[list[int]] = []
    for index, eligible in enumerate(complete):
        if eligible:
            if index == 0 or not complete[index-1]:
                segments.append([])
            segments[-1].append(index)
    intervals = [dict(first_plane=planes[s[0]]["name"], last_plane=planes[s[-1]]["name"],
                      first_z_mm=planes[s[0]]["z_mm"], last_z_mm=planes[s[-1]]["z_mm"],
                      plane_count=len(s)) for s in segments]
    uncovered = [planes[i]["name"] for i, eligible in enumerate(complete) if not eligible]
    spacings = [abs(a["z_mm"]-b["z_mm"]) for a, b in zip(planes, planes[1:])]
    base = dict(case_id=case_id, frame=frame, cohort=cohort, metric=metric,
                metric_unit="ns" if metric == "time_sigma_ns" else "mm",
                declared_count=ordered[0]["declared_count"] if ordered else 0,
                complete_intervals=intervals, incomplete_or_insufficient_planes=uncovered,
                complete_cohort_covers_full_scan=bool(complete) and all(complete),
                scan_plane_spacings_mm=spacings,
                position_limit="Sampled-plane minimum only; spacing is not focal-position accuracy or numerical convergence; no extrapolation")

    def record(index: int | None, kind: str, interval: list[int] | None = None) -> dict:
        row = ordered[index] if index is not None else None
        eligible = kind == "fixed_complete_cohort_segment_minimum" and row is not None
        local_spacings = ([spacings[index-1]] if index is not None and index > 0 else []) + ([spacings[index]] if index is not None and index < len(spacings) else [])
        return dict(base, minimum_kind=kind, available=row is not None,
                    plane=row["plane"] if row else None, z_mm=planes[index]["z_mm"] if row else None,
                    minimum_value=row[metric] if row else None,
                    sigma_t_ns=row["time_sigma_ns"] if row else None,
                    central68_ns=row["central68_ns"] if row else None,
                    central90_ns=row["central90_ns"] if row else None,
                    count=row["count"] if row else 0, missing_ids=row["missing_ids"] if row else None,
                    at_scan_boundary=index in (0, len(planes)-1) if index is not None else None,
                    at_complete_interval_boundary=index in (interval[0], interval[-1]) if interval else None,
                    at_boundary=index in (interval[0], interval[-1]) if interval else None,
                    neighboring_plane_spacings_mm=local_spacings,
                    eligible_complete_cohort=eligible,
                    interpretation=("Observed available-arrival minimum; changing membership/singletons do not establish a focus"
                                    if kind == "available_arrivals_observed_minimum" else
                                    "Fixed complete-cohort sampled minimum within stated contiguous interval; boundary minimum does not locate an internal focus"))

    observed = [i for i, r in enumerate(ordered) if r[metric] is not None and r["count"] > 0]
    result = [record(min(observed, key=lambda i: ordered[i][metric]) if observed else None,
                     "available_arrivals_observed_minimum")]
    if not segments:
        result.append(record(None, "fixed_complete_cohort_segment_minimum"))
    else:
        best_indices = [min(s, key=lambda i: ordered[i][metric]) for s in segments]
        primary = min(best_indices, key=lambda i: ordered[i][metric])
        for segment, best in zip(segments, best_indices):
            result.append(dict(record(best, "fixed_complete_cohort_segment_minimum", segment),
                               primary_complete_minimum=best == primary,
                               interval_first_plane=planes[segment[0]]["name"],
                               interval_last_plane=planes[segment[-1]]["name"]))
    return result


def _reference_planes(reference: dict, planes: list[dict]) -> list[dict]:
    result = []
    for p in planes:
        rows = list(reference["planes"][p["name"]].values())
        if not rows:
            raise ValueError("Reference case has no arrivals at a declared plane")
        origin = np.mean([phase_space.state_vector(r) for r in rows], axis=0)
        n = np.mean([phase_space.state_vector(r, True) for r in rows], axis=0)
        n /= np.linalg.norm(n)
        ex = np.array([1., 0., 0.]) - n[0]*n
        if np.linalg.norm(ex) == 0:
            raise ValueError("Reference velocity parallel to transverse-x axis")
        ex /= np.linalg.norm(ex)
        ey = np.cross(ex, n)  # +y for n=-z, ex=+x.
        result.append(dict(plane=p["name"], global_z_mm=p["z_mm"], origin_mm=origin.tolist(),
                           normal=n.tolist(), e_x=ex.tolist(), e_y=ey.tolist(),
                           reference_case_id=reference["case"]["case_id"], reference_count=len(rows)))
    return result


def numerical_comparison_rows(pairs: list[tuple[dict, dict]], planes: list[dict]) -> list[dict]:
    """Return existing same-ID event differences for physics-qualified case pairs.

    Preserve pair/plane order and sorted common IDs; missing arrivals remain in
    each input case for the caller's census/loss tables, never synthesized here.
    """
    comparisons = []
    for first, second in pairs:
        for p in planes:
            a, b = first["planes"][p["name"]], second["planes"][p["name"]]
            for pid in sorted(a.keys() & b.keys()):
                comparisons.append(dict(case_a=first["case"]["case_id"], case_b=second["case"]["case_id"], plane=p["name"], particle_id=pid,
                                        pitch_a_mm=first["case"]["pitch_mm"], pitch_b_mm=second["case"]["pitch_mm"],
                                        maximum_step_a_us=first["case"]["maximum_step_us"], maximum_step_b_us=second["case"]["maximum_step_us"],
                                        delta_t_ns=(b[pid]["t_us"]-a[pid]["t_us"])*1000,
                                        **{f"delta_{k}": b[pid][k]-a[pid][k] for k in PROJECT_TIMED_STATE_FIELDS[1:]}))
    return comparisons


def _zero_field_tables(cases: list[dict], planes: list[dict], common: set[int]) -> dict:
    """Keep counterfactual free propagation and actual survivor pairing separate."""
    statistics, particles, decisions, minima, paired, deltas = [], [], [], [], [], []
    for case in cases:
        spec = case["case"]
        own = set(case["births"])
        for plane in planes:
            result = phase_space.project_field_free_births([case["births"][pid] for pid in sorted(own)], plane["z_mm"])
            reference = {r["particle_id"]: r for r in result["crossings"]}
            actual = case["planes"][plane["name"]]
            base = dict(case_id=spec["case_id"], label=spec["label"], frame="global_z",
                        plane=plane["name"], z_mm=plane["z_mm"], mother_count=len(case["census"]))
            by_id = {r["particle_id"]: r for r in result["particle_decisions"]}
            for pid in sorted(case["census"]):
                decision = by_id.get(pid, dict(particle_id=pid, status="upstream_not_handed_off",
                                              reason="no_actual_birth_reference_unavailable"))
                decisions.append(dict(base, **decision, propagation_model="zero_field_reference",
                                      own_extracted_id=pid in own, common_extracted_id=pid in common))
            for pid, row in reference.items():
                particles.append(dict(row, **base, propagation_model="zero_field_reference",
                                      own_extracted_id=pid in own, common_extracted_id=pid in common))
            for cohort, ids in (("own_extracted_ids", own), ("common_extracted_ids", common)):
                available = ids & reference.keys()
                statistics.append(dict(base, cohort=cohort, propagation_model="zero_field_reference",
                    declared_count=len(ids), available_ids=sorted(available), missing_ids=sorted(ids-available),
                    **phase_space.compute_crossing_statistics([reference[i] for i in sorted(available)], spec["mass_u"])))
                matched = ids & actual.keys() & reference.keys()
                counts = dict(base, cohort=cohort, declared_count=len(ids),
                    available_ids=sorted(matched), missing_ids=sorted(ids-matched),
                    actual_available_count=len(ids & actual.keys()), reference_available_count=len(available),
                    actual_missing_ids=sorted(ids-actual.keys()), reference_missing_ids=sorted(ids-reference.keys()),
                    paired_count=len(matched))
                for model, rows in (("actual_local_field", actual), ("zero_field_reference", reference)):
                    paired.append(dict(counts, propagation_model=model,
                        **phase_space.compute_crossing_statistics([rows[i] for i in sorted(matched)], spec["mass_u"])))
            for pid in sorted(own & actual.keys() & reference.keys()):
                a, b = actual[pid], reference[pid]
                values = {f"{name}_{key}": row[key] for name, row in (("actual", a), ("zero_field", b))
                          for key in PROJECT_TIMED_STATE_FIELDS if key != "potential_v"}
                deltas.append(dict(base, particle_id=pid, own_extracted_id=True, common_extracted_id=pid in common,
                    delta_t_ns=(a["t_us"]-b["t_us"])*1000,
                    **{f"delta_{axis}_mm": a[f"{axis}_mm"]-b[f"{axis}_mm"] for axis in "xyz"}, **values))
        for cohort in ("own_extracted_ids", "common_extracted_ids"):
            subset = [r for r in statistics if r["case_id"] == spec["case_id"] and r["cohort"] == cohort]
            minima.extend(dict(row, propagation_model="zero_field_reference",
                scope="Analytic counterfactual from fixed actual births; no conductors, collisions or electrode survival; not an actual local-field focus")
                for row in _sampled_minima(subset, planes, spec["case_id"], "global_z", cohort))
    return dict(zero_field_plane_statistics=statistics, zero_field_plane_particles=particles,
                zero_field_plane_decisions=decisions, zero_field_minima=minima,
                actual_zero_field_paired_statistics=paired, actual_zero_field_paired_particles=deltas)


def prepare_focus(resolved: dict, cases: list[dict], numerical_pairs: list[tuple[dict, dict]]) -> dict:
    """Preserve every source ID, observed crossing, complete interval and declared selector."""
    contract = resolved["contract"]
    planes, aperture = contract["observation_planes"], contract["aperture_comparison"]
    aperture_frame = _aperture_frame(contract)
    if not cases or len({c["case"]["case_id"] for c in cases}) != len(cases):
        raise ValueError("Nonempty distinct cases required")
    common = set.intersection(*(set(c["births"]) for c in cases))
    reference = next((c for c in cases if c["case"]["case_id"] == aperture["reference_case_id"]), None)
    if reference is None:
        raise ValueError("Explicit reference case not found")
    normal_planes = _reference_planes(reference, planes)
    stats, particles, budgets, census_rows, cuts, cut_particles, minima, paired_stats = [], [], [], [], [], [], [], []
    spatial_minima = []
    for case in cases:
        spec, pid_exit = case["case"], set(case["births"])
        case_id, mass = spec["case_id"], spec["mass_u"]
        # Cadence is tested after a real solver step, so its overshoot is bounded
        # by one maximum step, not by max(cadence, step).
        normal = {p["plane"]: {pid: row for pid, track in case["tracks"].items() if (row := phase_space.normal_crossing(track, p, spec["sample_interval_us"]+spec["maximum_step_us"])) is not None} for p in normal_planes}
        for index, p in enumerate(planes):
            for cohort, ids in (("own_extracted_ids", pid_exit), ("common_extracted_ids", common)):
                paired_ids = ids & normal[p["name"]].keys() & case["planes"][p["name"]].keys()
                for frame, crossings in (("global_z", case["planes"]), ("reference_normal", normal)):
                    paired_stats.append(dict(case_id=case_id, plane=p["name"], z_mm=p["z_mm"], frame=frame, cohort=cohort,
                                             available_ids=sorted(paired_ids), missing_ids=sorted(ids-paired_ids),
                                             **phase_space.compute_crossing_statistics([crossings[p["name"]][i] for i in sorted(paired_ids)], mass,
                                                           normal_planes[index] if frame == "reference_normal" else None)))
        for pid, original in case["census"].items():
            terminal = case["terminals"].get(pid)
            census_rows.append(dict(original, case_id=case_id, outcome=terminal["reason"] if terminal else "upstream_not_handed_off", **{f"terminal_{k}": v for k, v in (terminal or {}).items()}))
        for frame, crossings in (("global_z", case["planes"]), ("reference_normal", normal)):
            for cohort, ids in (("own_extracted_ids", pid_exit), ("common_extracted_ids", common)):
                for index, p in enumerate(planes):
                    available = ids & crossings[p["name"]].keys()
                    rows = [crossings[p["name"]][i] for i in sorted(available)]
                    record = dict(case_id=case_id, label=spec["label"], frame=frame, cohort=cohort,
                                  plane=p["name"], z_mm=p["z_mm"], declared_count=len(ids),
                                  available_ids=sorted(available), missing_ids=sorted(ids-available),
                                  **phase_space.compute_crossing_statistics(rows, mass, normal_planes[index] if frame == "reference_normal" else None))
                    stats.append(record)
                    if index:
                        budgets.append(dict(case_id=case_id, frame=frame, cohort=cohort,
                                            plane_a=planes[index-1]["name"], plane_b=p["name"],
                                            **phase_space.time_variance_budget(crossings[planes[index-1]["name"]], crossings[p["name"]], ids)))
                subset = [r for r in stats if r["case_id"] == case_id and r["frame"] == frame and r["cohort"] == cohort]
                minima.extend(_sampled_minima(subset, planes, case_id, frame, cohort))
                spatial_metrics = ("sigma_x_mm", "sigma_y_mm") if frame == "global_z" else ("sigma_local_x_mm", "sigma_local_y_mm")
                for metric in spatial_metrics:
                    spatial_minima.extend(_sampled_minima(subset, planes, case_id, frame, cohort, metric=metric))
            for p in planes:
                for pid, row in crossings[p["name"]].items():
                    particles.append(dict(row, case_id=case_id, frame=frame, plane=p["name"], common_extracted_id=pid in common, own_extracted_id=pid in pid_exit))
        for p in normal_planes:
            if p["plane"] not in aperture["plane_names"]:
                continue
            available = (normal if aperture_frame == "reference_normal" else case["planes"])[p["plane"]]
            selector_plane, center = _selector_plane(p, aperture, aperture_frame)
            for shape, width in [("unfiltered", None), *[(s, w) for s in ("circle", "y_slit") for w in aperture["half_widths_mm"]]]:
                accepted = []
                for pid in sorted(case["census"]):
                    row = available.get(pid)
                    xi = float((phase_space.state_vector(row)-center) @ np.array(selector_plane["e_x"])) if row else None
                    eta = float((phase_space.state_vector(row)-center) @ np.array(selector_plane["e_y"])) if row else None
                    keep = row is not None and (shape == "unfiltered" or phase_space.aperture_accepts(xi, eta, width, shape, aperture["slit_x_half_width_mm"]))
                    if keep:
                        accepted.append(row)
                    cut_particles.append(dict(case_id=case_id, plane=p["plane"], frame=aperture_frame, shape=shape, half_width_mm=width,
                                              particle_id=pid, xi_mm=xi, eta_mm=eta,
                                              status="accepted" if keep else "aperture_rejected" if row else "local_plane_not_reached" if pid in case["births"] else "upstream_not_handed_off"))
                widths = phase_space.compute_crossing_statistics(accepted, mass, selector_plane)
                # A single ion does not define a measured packet width.
                if len(accepted) < 2:
                    widths = {k: None if k != "count" else v for k, v in widths.items()}
                cuts.append(dict(case_id=case_id, plane=p["plane"], z_mm=p["global_z_mm"],
                                 center_x_mm=aperture["center_x_mm"], center_y_mm=aperture["center_y_mm"],
                                 **{f"selector_center_{a}_mm": float(center[i]) for i, a in enumerate("xyz")},
                                 frame=aperture_frame, shape=shape, half_width_mm=width,
                                 mother_count=len(case["census"]), exit_count=len(pid_exit), arrival_count=len(available),
                                 local_p1_exit_count=len(case["planes"]["p1_exit"]),
                                 accepted_count=len(accepted), transmission_mother=len(accepted)/len(case["census"]),
                                 transmission_exit=len(accepted)/len(pid_exit) if pid_exit else None,
                                 slit_x_half_width_mm=aperture["slit_x_half_width_mm"], **widths))
    comparisons = numerical_comparison_rows(numerical_pairs, planes)
    snapshots = transport.prepare_common_time_snapshots(cases)
    energy = [r for c in cases for r in transport._energy_drift_rows([c], c["case"]["mass_u"], c["case"]["charge_state"])]
    tables = dict(plane_statistics=stats, plane_particles=particles, time_interval_variance=budgets,
                  mother_census=census_rows, all_losses=[r for r in census_rows if r["outcome"] != "reached_exit"],
                  virtual_aperture_summary=cuts, virtual_aperture_particles=cut_particles,
                  numerical_comparisons=comparisons, reference_planes=normal_planes, sampled_minima=minima,
                  sampled_spatial_minima=spatial_minima,
                  simultaneous_positions=snapshots, hamiltonian_drift=energy, normal_global_paired_statistics=paired_stats,
                  observation_overshoot=[row for c in cases for row in c["overshoots"]])
    reference_tables = _zero_field_tables(cases, planes, common)
    tables.update(reference_tables)
    return dict(tables=tables, cases=cases, common=common, aperture=aperture, aperture_frame=aperture_frame)

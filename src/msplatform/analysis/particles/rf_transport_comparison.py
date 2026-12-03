"""Describe RF handoff populations and paired differences without source selection."""
from __future__ import annotations

import math
from typing import Any


def _mean(values: list[float]) -> float:
    return math.fsum(values) / len(values)


def _rms_about(values: list[float], center: float) -> float:
    return math.sqrt(math.fsum((value - center) ** 2 for value in values) / len(values))


def _percentile(values: list[float], probability: float) -> float:
    ordered = sorted(values)
    index = (len(ordered) - 1) * probability
    low, high = math.floor(index), math.ceil(index)
    if low == high:
        return ordered[low]
    fraction = index - low
    return ordered[low] + fraction * (ordered[high] - ordered[low])


def _correlation(left: list[float], right: list[float]) -> float | None:
    left_mean, right_mean = _mean(left), _mean(right)
    numerator = math.fsum(
        (x - left_mean) * (y - right_mean)
        for x, y in zip(left, right, strict=True)
    )
    left_norm = math.sqrt(math.fsum((x - left_mean) ** 2 for x in left))
    right_norm = math.sqrt(math.fsum((y - right_mean) ** 2 for y in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return None
    return numerator / (left_norm * right_norm)


def summarize_run(data: dict[str, Any]) -> dict[str, Any]:
    """Return centroid/deviation/tail metrics for the canonical handoff population."""

    rows = list(data["_handoff"].values())
    if not rows:
        raise ValueError("run has no handoff rows")
    values = {
        name: [float(row[name]) for row in rows]
        for name in (
            "transverse_x_mm",
            "transverse_y_mm",
            "radial_position_mm",
            "divergence_angle_deg",
            "kinetic_energy_eV",
            "elapsed_time_us",
            "velocity_axial_m_s",
            "velocity_x_m_s",
            "velocity_y_m_s",
        )
    }
    theta_x = [
        math.degrees(math.atan2(vx, axial))
        for vx, axial in zip(
            values["velocity_x_m_s"], values["velocity_axial_m_s"], strict=True
        )
    ]
    theta_y = [
        math.degrees(math.atan2(vy, axial))
        for vy, axial in zip(
            values["velocity_y_m_s"], values["velocity_axial_m_s"], strict=True
        )
    ]
    observables = data["observables"]
    direction_tilt = math.degrees(
        math.acos(
            max(-1.0, min(1.0, float(observables["mean_beam_direction_unit_z"])))
        )
    )
    energy_mean = _mean(values["kinetic_energy_eV"])
    time_mean = _mean(values["elapsed_time_us"])
    provenance = data["config"].get("provenance", {})
    return {
        "run_id": data["run_id"],
        "project_id": data["project"],
        "solver": data["solver"],
        "particle_source_sha256": data["particle_source_sha256"],
        "particle_source_authority_sha256": provenance.get(
            "particle_source_authority_sha256", data["particle_source_sha256"]
        ),
        "physical_resolved_design_sha256": data[
            "physical_resolved_design_sha256"
        ],
        "campaign_id": provenance.get("campaign_id"),
        "experiment_id": provenance.get("experiment_id"),
        "transmitted_particles": len(rows),
        "transmission": float(observables["transmission"]),
        "centroid_x_mm": float(observables["transverse_centroid_x_mm"]),
        "centroid_y_mm": float(observables["transverse_centroid_y_mm"]),
        "centered_spatial_rms_spread_mm": float(
            observables["centered_spatial_rms_spread_mm"]
        ),
        "mean_direction_tilt_deg": direction_tilt,
        "mean_direction_x_deg": _mean(theta_x),
        "mean_direction_y_deg": _mean(theta_y),
        "centered_angular_rms_spread_deg": float(
            observables["centered_angular_rms_spread_deg"]
        ),
        "mean_energy_eV": energy_mean,
        "centered_rms_energy_spread_eV": _rms_about(
            values["kinetic_energy_eV"], energy_mean
        ),
        "mean_elapsed_time_us": time_mean,
        "centered_rms_elapsed_time_spread_us": _rms_about(
            values["elapsed_time_us"], time_mean
        ),
        "p95_radius_mm": _percentile(values["radial_position_mm"], 0.95),
        "p99_radius_mm": _percentile(values["radial_position_mm"], 0.99),
        "p95_divergence_deg": _percentile(
            values["divergence_angle_deg"], 0.95
        ),
        "p99_divergence_deg": _percentile(
            values["divergence_angle_deg"], 0.99
        ),
        "position_angle_correlation_x": _correlation(
            values["transverse_x_mm"], theta_x
        ),
        "position_angle_correlation_y": _correlation(
            values["transverse_y_mm"], theta_y
        ),
    }


SERIES_DELTA_FIELDS = (
    "transmission",
    "centered_spatial_rms_spread_mm",
    "mean_direction_tilt_deg",
    "centered_angular_rms_spread_deg",
    "mean_energy_eV",
    "centered_rms_energy_spread_eV",
    "mean_elapsed_time_us",
    "centered_rms_elapsed_time_spread_us",
    "p95_radius_mm",
    "p99_radius_mm",
    "p95_divergence_deg",
    "p99_divergence_deg",
)


def compare_to_baseline(
    baseline: dict[str, Any], candidate: dict[str, Any]
) -> dict[str, Any]:
    """Compare a governed campaign series to its declared baseline."""

    return {
        "baseline_run_id": baseline["run_id"],
        "candidate_run_id": candidate["run_id"],
        "centroid_shift_mm": math.hypot(
            _delta(baseline, candidate, "centroid_x_mm"),
            _delta(baseline, candidate, "centroid_y_mm"),
        ),
        "candidate_minus_baseline": {
            field: _delta(baseline, candidate, field)
            for field in SERIES_DELTA_FIELDS
        },
    }


def series_markdown_report(document: dict[str, Any]) -> str:
    lines = [
        "# 多极杆 campaign 变量矩阵出口状态对照",
        "",
        "本报告使用规范 handoff 事件，并以声明的 baseline 给出差值。",
        "",
        "|系列|透射|质心 x / y (mm)|空间 RMS (mm)|平均方向 (°)|角 RMS (°)|平均能量 / 展宽 (eV)|p95 / p99 半径 (mm)|p95 / p99 角度 (°)|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for item in document["series"]:
        lines.append(
            "|{label}|{transmission:.3f}|{centroid_x_mm:.4f} / {centroid_y_mm:.4f}|"
            "{centered_spatial_rms_spread_mm:.4f}|{mean_direction_tilt_deg:.4f}|"
            "{centered_angular_rms_spread_deg:.4f}|{mean_energy_eV:.4f} / "
            "{centered_rms_energy_spread_eV:.4f}|{p95_radius_mm:.4f} / "
            "{p99_radius_mm:.4f}|{p95_divergence_deg:.4f} / "
            "{p99_divergence_deg:.4f}|".format(**item)
        )
    lines.extend(
        [
            "",
            f"Baseline：`{document['baseline_label']}`。正差值表示候选更大。",
            "",
            "|系列|透射 Δ|质心位移 (mm)|空间 RMS Δ (mm)|角 RMS Δ (°)|平均能量 Δ (eV)|能量展宽 Δ (eV)|p95 半径 Δ (mm)|p95 角度 Δ (°)|",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for label, comparison in document["comparisons"].items():
        delta = comparison["candidate_minus_baseline"]
        lines.append(
            f"|{label}|{delta['transmission']:.3f}|"
            f"{comparison['centroid_shift_mm']:.4f}|"
            f"{delta['centered_spatial_rms_spread_mm']:.4f}|"
            f"{delta['centered_angular_rms_spread_deg']:.4f}|"
            f"{delta['mean_energy_eV']:.4f}|"
            f"{delta['centered_rms_energy_spread_eV']:.4f}|"
            f"{delta['p95_radius_mm']:.4f}|"
            f"{delta['p95_divergence_deg']:.4f}|"
        )
    lines.extend(["", f"声明边界：{document['claim_limit']}", ""])
    return "\n".join(lines)


def _delta(left: dict[str, Any], right: dict[str, Any], field: str) -> float:
    return float(right[field]) - float(left[field])


def compare_pair(
    no_acceleration: dict[str, Any],
    segmented: dict[str, Any],
) -> dict[str, Any]:
    if (
        no_acceleration["project_id"] != segmented["project_id"]
        or no_acceleration.get(
            "particle_source_authority_sha256",
            no_acceleration["particle_source_sha256"],
        )
        != segmented.get(
            "particle_source_authority_sha256",
            segmented["particle_source_sha256"],
        )
    ):
        raise ValueError("paired campaign arms differ in project or particle source")
    centroid_shift = math.hypot(
        _delta(no_acceleration, segmented, "centroid_x_mm"),
        _delta(no_acceleration, segmented, "centroid_y_mm"),
    )
    fields = (
        "transmission",
        "centered_spatial_rms_spread_mm",
        "mean_direction_tilt_deg",
        "centered_angular_rms_spread_deg",
        "mean_energy_eV",
        "centered_rms_energy_spread_eV",
        "mean_elapsed_time_us",
        "centered_rms_elapsed_time_spread_us",
        "p95_radius_mm",
        "p99_radius_mm",
        "p95_divergence_deg",
        "p99_divergence_deg",
    )
    return {
        "no_acceleration_run_id": no_acceleration["run_id"],
        "segmented_acceleration_run_id": segmented["run_id"],
        "centroid_shift_mm": centroid_shift,
        "segmented_minus_no_acceleration": {
            field: _delta(no_acceleration, segmented, field) for field in fields
        },
    }


def compare_modes(
    left: dict[str, Any],
    right: dict[str, Any],
    *,
    left_mode: str,
    right_mode: str,
) -> dict[str, Any]:
    """Compare two declared modes with an explicit right-minus-left direction."""

    if (
        left["project_id"] != right["project_id"]
        or left.get(
            "particle_source_authority_sha256", left["particle_source_sha256"]
        )
        != right.get(
            "particle_source_authority_sha256", right["particle_source_sha256"]
        )
    ):
        raise ValueError("paired campaign arms differ in project or particle source")
    fields = (
        "transmission",
        "centered_spatial_rms_spread_mm",
        "mean_direction_tilt_deg",
        "centered_angular_rms_spread_deg",
        "mean_energy_eV",
        "centered_rms_energy_spread_eV",
        "mean_elapsed_time_us",
        "centered_rms_elapsed_time_spread_us",
        "p95_radius_mm",
        "p99_radius_mm",
        "p95_divergence_deg",
        "p99_divergence_deg",
    )
    return {
        "left_mode": left_mode,
        "right_mode": right_mode,
        "left_run_id": left["run_id"],
        "right_run_id": right["run_id"],
        "centroid_shift_mm": math.hypot(
            _delta(left, right, "centroid_x_mm"),
            _delta(left, right, "centroid_y_mm"),
        ),
        "right_minus_left": {
            field: _delta(left, right, field) for field in fields
        },
    }


def markdown_report(document: dict[str, Any]) -> str:
    lines = [
        "# 多极杆 H15 多模式与初始能量对照",
        "",
        "本报告为 N=100 SIMION 事后工程描述。全部指标取规范 handoff 事件；"
        "它不证明数值收敛、最优设计、求解器等价、Candidate 或 Formal 资格。",
        "",
        "## 各臂出口状态",
        "",
        "|系列|透射|质心 x / y (mm)|中心化空间 RMS (mm)|平均方向倾角 (°)|中心化角 RMS (°)|平均能量 / 展宽 (eV)|平均时间 / 展宽 (µs)|p95 半径 / 角度|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for item in document["series"]:
        lines.append(
            "|{label}|{transmission:.3f}|{centroid_x_mm:.4f} / "
            "{centroid_y_mm:.4f}|{centered_spatial_rms_spread_mm:.4f}|"
            "{mean_direction_tilt_deg:.4f}|{centered_angular_rms_spread_deg:.4f}|"
            "{mean_energy_eV:.4f} / {centered_rms_energy_spread_eV:.4f}|"
            "{mean_elapsed_time_us:.4f} / "
            "{centered_rms_elapsed_time_spread_us:.4f}|"
            "{p95_radius_mm:.4f} / {p95_divergence_deg:.4f}|".format(**item)
        )
    lines.extend(
        [
            "",
            "## 模式间变化",
            "",
            "正值表示右侧模式更大，负值表示更小。",
            "",
            "|家族|比较（右−左）|质心位移 (mm)|空间 RMS Δ (mm)|平均方向倾角 Δ (°)|角 RMS Δ (°)|平均能量 Δ (eV)|能量展宽 Δ (eV)|平均时间 Δ (µs)|p95 角度 Δ (°)|",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for family, family_pairs in document["comparisons"].items():
        for comparison in family_pairs.values():
            delta = comparison["right_minus_left"]
            pair_label = (
                f"{comparison['right_mode']} − {comparison['left_mode']}"
            )
            lines.append(
                f"|{family}|{pair_label}|"
                f"{comparison['centroid_shift_mm']:.4f}|"
                f"{delta['centered_spatial_rms_spread_mm']:.4f}|"
                f"{delta['mean_direction_tilt_deg']:.4f}|"
                f"{delta['centered_angular_rms_spread_deg']:.4f}|"
                f"{delta['mean_energy_eV']:.4f}|"
                f"{delta['centered_rms_energy_spread_eV']:.4f}|"
                f"{delta['mean_elapsed_time_us']:.4f}|"
                f"{delta['p95_divergence_deg']:.4f}|"
            )
    lines.extend(["", f"声明边界：{document['claim_limit']}", ""])
    return "\n".join(lines)

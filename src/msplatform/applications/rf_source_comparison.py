"""Compare verified planar and independent-volume multipole source runs."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from msplatform.results.rf_source_comparison import (
    _verify_success_manifest, _terminal_fingerprint, _source_authority, _resource_metrics,
)
from msplatform.analysis.numerical_observables import run_data
from msplatform.io.rf_transport_observations import read_state_rows, uses_canonical_transport_tables
from msplatform.io.rf_transport_source import read_manifest_rf_transport_source
from msplatform.analysis.particles.rf_transport_comparison import summarize_run
from msplatform.analysis.particles.rf_source_comparison import compare_source_models, loss_census, source_distribution


def _source_distribution(manifest: dict[str, Any], run_dir: Path, *, historical: bool = False) -> dict[str, Any]:
    return source_distribution(read_manifest_rf_transport_source(manifest, base_dir=run_dir, historical=historical))


def _loss_census(data: dict[str, Any]) -> dict[str, Any]:
    return loss_census(read_state_rows(data["state_path"]), data["lost_particle_ids"])


def _arm(manifest_path: Path, label: str) -> dict[str, Any]:
    manifest = _verify_success_manifest(manifest_path)
    data = run_data(manifest_path)
    run_dir = manifest_path.resolve().parent
    summary = summarize_run(data)
    return {
        "label": label,
        "manifest_path": str(manifest_path.resolve()),
        "summary": summary,
        "identity": {
            "project_id": data["project"],
            "solver": data["solver"],
            "design_profile_id": data["config"].get("parameters", {}).get("design_profile_id"),
            "physical_resolved_design_sha256": data["physical_resolved_design_sha256"],
            "numerics": data["numerics"],
            "terminal_fingerprint_sha256": _terminal_fingerprint(manifest, run_dir),
            "source_particle_ids": data["source_particle_ids"],
            "source_particle_count": len(data["source_particle_ids"]),
            "particle_source_authority_sha256": _source_authority(data),
        },
        "loss_census": _loss_census(data),
        "resource_metrics": _resource_metrics(manifest, run_dir),
        "source_distribution": _source_distribution(
            manifest, run_dir, historical=not uses_canonical_transport_tables(data["config"]),
        ),
    }



def analyze_source_models(baseline_manifest: Path, candidate_manifest: Path, *,
                          baseline_label: str = "planar_baseline",
                          candidate_label: str = "independent_axial_volume_candidate") -> dict[str, Any]:
    """Compare the two authenticated source-model arms."""
    return compare_source_models(_arm(baseline_manifest, baseline_label),
                                 _arm(candidate_manifest, candidate_label))


def markdown_report(document: dict[str, Any]) -> str:
    """Render a concise human-readable counterpart to the JSON result."""

    baseline, candidate = document["baseline"], document["candidate"]
    delta = document["candidate_minus_baseline"]["transport_exit_metrics"]
    lines = [
        "# 平面源与独立轴向体积源：八极杆传输对比", "",
        "仅来源模型不同；设计、数值、终端和 N=1000 粒子 ID 母队列已逐项核对。", "",
        "|臂|z 范围 (mm)|z RMS (mm)|径向 RMS (mm)|动能均值 ± RMS (eV)|vz RMS (m/s)|z–vz Pearson r|同刻释放|",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for arm in (baseline, candidate):
        source = arm["source_distribution"]
        correlation = source["z_vz_pearson_correlation"]
        correlation_text = "无定义" if correlation is None else f"{correlation:+.5f}"
        snapshot = "是" if source["birth_time_min_s"] == source["birth_time_max_s"] else "否"
        lines.append(
            f"|{arm['label']}|{source['z_min_mm']:.4f} 至 {source['z_max_mm']:.4f}|"
            f"{source['z_rms_spread_mm']:.4f}|{source['radial_rms_mm']:.4f}|"
            f"{source['kinetic_energy_mean_eV']:.4f} ± {source['kinetic_energy_rms_spread_eV']:.4f}|"
            f"{source['vz_rms_spread_m_s']:.4f}|{correlation_text}|{snapshot}|")
    lines.extend([
        "",
        "|臂|传输率|空间 RMS (mm)|角 RMS (°)|平均能量 (eV)|平均飞行时间 (µs)|损失分类|",
        "|---|---:|---:|---:|---:|---:|---:|",
    ])
    for arm in (baseline, candidate):
        summary, census = arm["summary"], arm["loss_census"]
        loss = "不可用" if not census["available"] else str(census["lost_particle_count"])
        lines.append(
            f"|{arm['label']}|{summary['transmission']:.4f}|{summary['centered_spatial_rms_spread_mm']:.4f}|"
            f"{summary['centered_angular_rms_spread_deg']:.4f}|{summary['mean_energy_eV']:.4f}|"
            f"{summary['mean_elapsed_time_us']:.4f}|{loss}|")
    lines.extend([
        "", "候选 − 基线："
        f"传输率 {delta['transmission']:+.4f}，空间 RMS {delta['centered_spatial_rms_spread_mm']:+.4f} mm，"
        f"角 RMS {delta['centered_angular_rms_spread_deg']:+.4f}°，"
        f"平均飞行时间 {delta['mean_elapsed_time_us']:+.4f} µs。",
    ])
    resource = document["candidate_minus_baseline"]["resource_metrics"]
    if resource is not None:
        lines.append(f"资源：墙钟时间 {resource['wall_clock_seconds']:+.3f} s。")
    lines.extend(["", f"声明边界：{document['claim_limit']}", ""])
    return "\n".join(lines)



if __name__ == '__main__':
    raise SystemExit('Use msplatform rf-recorded-comparison with explicit Store inputs')

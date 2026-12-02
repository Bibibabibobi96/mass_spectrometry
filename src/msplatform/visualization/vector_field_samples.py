"""Vector sample figures using the already computed comparison table and report."""
from __future__ import annotations

import json
from pathlib import Path
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def plot_vector_field_comparison(merged: pd.DataFrame, metrics: dict, output: Path) -> None:
    """Preserve existing display units, axes and PNG source/claim metadata."""
    sample_contract = metrics["sample_contract"]
    identifiers = (
        [None]
        if sample_contract == "static_point_id"
        else sorted(merged["particle_id"].unique())
    )
    figure, axes = plt.subplots(
        3,
        len(identifiers),
        figsize=(8 if sample_contract == "static_point_id" else 5 * len(identifiers), 11),
        squeeze=False,
        constrained_layout=True,
    )
    for column, identifier in enumerate(identifiers):
        if sample_contract == "static_point_id":
            group = merged.sort_values("point_id")
            x_values = group["point_id"].to_numpy()
            title_prefix, xlabel = f"Static samples (N={len(group)})", "point ID"
        else:
            group = merged[merged["particle_id"] == identifier].sort_values("z_mm")
            x_values = group["z_mm"].to_numpy()
            title_prefix, xlabel = f"Particle {identifier}", "z [mm]"
        for row, component in enumerate(("Ex", "Ey", "Ez")):
            cv = group[f"{component}_V_per_m_COMSOL"].to_numpy()
            sv = group[f"{component}_V_per_m_SIMION"].to_numpy()
            if sample_contract == "static_point_id":
                axes[row, column].plot(x_values, cv / 1e3, marker="o", linestyle="none", label="COMSOL")
                axes[row, column].plot(x_values, sv / 1e3, marker="x", linestyle="none", label="SIMION")
            else:
                axes[row, column].plot(x_values, cv / 1e3, marker="o", label="COMSOL")
                axes[row, column].plot(x_values, sv / 1e3, marker="x", label="SIMION")
            axes[row, column].set(
                title=f"{title_prefix}: {component}",
                xlabel=xlabel,
                ylabel=f"{component} [V/mm]",
            )
            axes[row, column].grid(True, alpha=0.3)
            axes[row, column].legend()
    metadata = (
        {"Description": json.dumps({"source_files": metrics["source_files"], "claim_limit": metrics["claim_limit"]})}
        if sample_contract == "static_point_id" else None
    )
    figure.savefig(output, dpi=220, facecolor="white", metadata=metadata)
    plt.close(figure)

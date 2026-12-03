"""Render the L1/L2 RF functional control and terminal transverse states."""
from __future__ import annotations
from pathlib import Path
from typing import Any

def write_figure(metrics: dict[str, Any], rows: list[dict[str, Any]], path: Path) -> None:
    import matplotlib.pyplot as plt

    figure, axes = plt.subplots(1, 2, figsize=(10, 4.2), constrained_layout=True)
    rf_case = "round_rod_rf_on" if "round_rod_rf_on" in metrics["cases"] else "rf_on"
    case_ids = ["zero_rf_control", rf_case]
    transmissions = [metrics["cases"][case]["transmission_fraction"] for case in case_ids]
    axes[0].bar(["0 V control", "RF on"], transmissions, color=["#bdbdbd", "#238b45"])
    axes[0].set(ylim=(0, 1.05), ylabel="Transmission fraction", title="Functional transport control")
    colors = {"zero_rf_control": "#969696", rf_case: "#2171b5"}
    for case_id in case_ids:
        selected = [row for row in rows if row["case_id"] == case_id]
        axes[1].scatter(
            [row["terminal_x_m"] * 1e3 for row in selected],
            [row["terminal_y_m"] * 1e3 for row in selected],
            s=18, alpha=0.75, label=case_id, color=colors[case_id],
        )
    axes[1].set(aspect="equal", xlabel="Terminal x (mm)", ylabel="Terminal y (mm)", title="Terminal transverse states")
    axes[1].legend(fontsize=8)
    figure.suptitle(metrics["project_id"] + f" — {metrics['model_level']} transport reference")
    figure.savefig(path, dpi=180)
    plt.close(figure)

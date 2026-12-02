"""Compare explicitly recorded RF transport results."""
from pathlib import Path


def compare_rf_cross_solver(mode, comsol_manifest: Path, simion_manifest: Path, *, context, artifact_store,
                            run_id, particle_table: Path | None = None, frequency_hz=None, phase_rad=0.0):
    from msplatform.applications.rf_cross_solver import execute_cross_solver

    return execute_cross_solver(mode, comsol_manifest, simion_manifest, context=context,
        artifact_store=artifact_store, run_id=run_id, particle_table=particle_table,
        frequency_hz=frequency_hz, phase_rad=phase_rad)

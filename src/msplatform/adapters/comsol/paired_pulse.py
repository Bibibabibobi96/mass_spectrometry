"""Prepare the existing canonical finite-pulse COMSOL task; saved solutions only export."""
from __future__ import annotations
from pathlib import Path
def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def materialize_comsol_task(plan_path: Path,output_dir: Path,code_root: Path,saved_particle_model: Path | None=None) -> dict:
    """Generate the canonical backend call; an explicit saved model only exports."""
    plan_path,output_dir,code_root=plan_path.resolve(strict=True),output_dir.resolve(),code_root.resolve(strict=True)
    output_dir.mkdir(parents=True,exist_ok=True)
    quote=lambda p: "'"+Path(p).as_posix().replace("'","''")+"'"
    folder=code_root/"src/msplatform/adapters/comsol/matlab"
    args=[quote(plan_path),quote(output_dir)]
    if saved_particle_model is not None:
        args.append(quote(saved_particle_model.resolve()))
    task=output_dir/"run_paired_pulse.m"
    _write(task,"addpath("+quote(folder)+");\nrun_paired_accelerator_pulse("+",".join(args)+");\n")
    return dict(matlab=str(task),plan=str(plan_path),output_dir=str(output_dir),
                saved_particle_model=str(saved_particle_model.resolve()) if saved_particle_model is not None else None)

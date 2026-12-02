"""Prepare SIMION wire inputs from an explicit OA resolved design and seed."""
from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from msplatform.backends.simion.oatof_inputs import render_static_input_package


@dataclass(frozen=True)
class SimionInputsRequest:
    """Explicit resolved design and source seed; no candidate/research container."""

    resolved_contract: dict
    output_dir: Path
    particle_source_seed: int


def prepare_simion_inputs(request: SimionInputsRequest, *, program_template: str | None = None) -> dict[str, Path]:
    """Emit the same three native text inputs; do not build PA/IOB or fly particles."""
    if type(request.particle_source_seed) is not int:
        raise ValueError("SIMION input preparation requires an explicit particle source seed")
    template = (files("msplatform.backends.simion") / "resources/oatof_ideal_grounded.lua").read_text(
        encoding="utf-8") if program_template is None else program_template
    contents = render_static_input_package(request.resolved_contract,
        particle_source_seed=request.particle_source_seed, program_template=template)
    directory = Path(request.output_dir) / "simion"
    directory.mkdir(parents=True, exist_ok=True)
    generated = {"resolved_lua": directory / "oatof_resolved.lua",
                 "program": directory / "oatof_ideal_grounded.lua",
                 "fly2": directory / "oatof_ideal_grounded.fly2"}
    for key, path in generated.items():
        path.write_text(contents[key], encoding="utf-8", newline="\n")
    return generated

"""Project a resolved private replay into the existing native assemble operation."""
from pathlib import Path
from msplatform.adapters.simion.lua_serialization import lua_literal

def render_assembly_wrapper(cases: list[dict]) -> str:
    lines = []
    for case in cases:
        script = Path(case["script"]).resolve(strict=True)
        lines.append(f'assert(loadfile({lua_literal(str(script))}))("assemble",{lua_literal(case["wire_slot"])})')
    return "\n".join(lines) + "\n"

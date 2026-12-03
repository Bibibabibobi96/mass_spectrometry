"""Native IP replay wire formatting, exact receipt CSV decoding and private-family flush."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import stat


def render_repeat_fly_orchestration(solver: Path) -> str:
    repeat_directory = json.dumps(str(solver.resolve()).replace("\\", "/").rstrip("/") + "/")
    orchestrator = "\n".join([
        "", "-- BEGIN_REPEAT_FLY_ORCHESTRATION: control flow only, no physics changes.",
        "local repeat_directory=" + repeat_directory,
        "local function snapshot_repeat(source_name,target_name)",
        " local input=assert(io.open(repeat_directory..source_name,'rb'))",
        " local output=assert(io.open(repeat_directory..target_name,'wb'))",
        " while true do local block=input:read(65536);if not block then break end;assert(output:write(block)) end",
        " assert(input:close());assert(output:close())", "end",
        "function segment.flym()",
        " for repeat_index=1,2 do",
        "  run() -- Official Fly'm sequencing; initialize_run resets each complete Fly.",
        "  snapshot_repeat('events.csv','repeat_'..repeat_index..'_events.csv')",
        "  snapshot_repeat('samples.csv','repeat_'..repeat_index..'_samples.csv')",
        "  print('ION_PROCESSOR_REPEAT_COMPLETE '..repeat_index)",
        " end", "end", "",
    ])
    return orchestrator


def flush_private_native_family(solver: Path, family: list[Path]) -> None:
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if solver.resolve() != solver or solver.is_symlink() or getattr(solver.lstat(), "st_file_attributes", 0) & reparse:
        raise ValueError("private GUI solver directory must not be an alias")
    for path in family:
        info = path.lstat()
        if (path.resolve().parent != solver or path.is_symlink()
                or getattr(info, "st_file_attributes", 0) & reparse
                or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise ValueError("private GUI family member must not alias an external source")
    # Vendor processes have exited. Commit this new writable producer family
    # before file_record's unbuffered large-file reads; never flush baseline PA.
    for path in family:
        with path.open("r+b", buffering=0) as handle:
            handle.flush()
            os.fsync(handle.fileno())


def read_gui_receipt_rows(run: Path, name: str) -> list[dict[str, str]]:
    """Decode one explicitly selected native receipt without inferring completion."""
    with (run / "simion" / name).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def native_preparation_arguments(launcher: Path, simion: Path) -> list[str]:
    """Lower the selected native worker and solver to the unchanged PS protocol."""
    return ["-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(launcher),
            "-SimionExe", str(simion)]

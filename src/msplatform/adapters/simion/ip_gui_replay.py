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


MANUAL_FLY_OPERATION = "ip_gui_manual_fly"


def run_private_manual_fly(session, *, executable: Path, workbench: Path, limits, immutable_records):
    """Open the owned mutable workbench and wait for the real leased process to exit.

    No Fly is requested by this launcher. Numerical observation and manual
    visual confirmation are separate facts, assessed by the application after
    the owner has proved stopped writers.
    """
    work = session.native_work_directory().resolve(strict=True)
    expected = work / "simion" / "processor.iob"
    if workbench != expected or workbench.resolve(strict=True) != expected or not workbench.is_file():
        raise ValueError("IP GUI Fly must use exactly its same-Store private workbench")
    records = tuple(immutable_records)
    guarded_paths = {Path(record["path"]).resolve(strict=True) for record in records}
    if not records or expected in guarded_paths or (expected.parent / "processor.pa0") in guarded_paths:
        raise ValueError("IP GUI Fly must protect frozen controls, not its mutable IOB/PA0")
    receipt = session.run_process(
        MANUAL_FLY_OPERATION, executable=executable, arguments=[str(workbench)], role="SIMION",
        stage=MANUAL_FLY_OPERATION, limits=limits, immutable_input_records=records,
        window_style="Normal", run_in_native_work=True,
    )
    observed = receipt.get("observation")
    rows = [row for row in session.operations if row["operation_id"] == MANUAL_FLY_OPERATION]
    pid = observed.get("root_process_id") if isinstance(observed, dict) else None
    birth = observed.get("root_process_started_at_utc_ticks") if isinstance(observed, dict) else None
    if (len(rows) != 1 or not session.writers_stopped
            or type(pid) is not int or pid <= 0 or type(birth) is not int or birth <= 0
            or type(observed.get("exit_code")) is not int or observed["exit_code"] != 0
            or rows[0]["observation"] != dict(exit_confirmed=True, returncode=0,
                                             process_id=pid, process_started_at_utc_ticks=birth)):
        raise ValueError("IP GUI Fly lacks its original successful stopped writer identity")
    return rows[0]

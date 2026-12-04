"""Read recorded MR SIMION native logs and declared scientific CSV outputs."""
from __future__ import annotations

import hashlib
import csv
from decimal import Decimal, InvalidOperation
import re
from pathlib import Path
from typing import Any

from msplatform.analysis.mr_observations import LOG_REQUIRED_FIELDS, _event_error, parse_event_lines, parse_events
from msplatform.adapters.simion.native_completion import parse_fly_completed_line
from msplatform.io.scientific_csv import iter_csv_rows
from msplatform.contracts.machine_contracts import ContractError


def read_scientific_events(log_path: Path, *, scientific_event_output: dict[str, Any] | None = None,
                           native_log_observer=None) -> tuple[list[dict[str, Any]], list[Any], str]:
    """Read declared CSV or event lines with one native-log byte scan.

    CSV paths must come from the caller's frozen run/receipt. A declared missing
    or malformed CSV never falls back to stdout. Native completion is separate.
    """
    digest = hashlib.sha256()
    completions = []

    def lines():
        with log_path.open("rb") as stream:
            for number, raw in enumerate(stream):
                digest.update(raw)
                line = raw.decode("utf-8-sig" if number == 0 else "utf-8")
                if native_log_observer is not None:
                    native_log_observer(line)
                completion = parse_fly_completed_line(line)
                if completion is not None:
                    completions.append(completion)
                yield line

    if scientific_event_output is None:
        events = parse_event_lines(lines())
    else:
        if "events_path" not in scientific_event_output:
            raise ValueError("declared scientific event output lacks events_path")
        for _ in lines():
            pass
        events = []
        for number, row in enumerate(iter_csv_rows(Path(scientific_event_output["events_path"]), ("kind", "ion"),
                expected_record=scientific_event_output.get("events_record")), 2):
            event = {}
            for key, value in row.items():
                if value == "":
                    continue
                if key == "ion":
                    # Decode the wire identity before any binary64 conversion.
                    try:
                        particle_id = Decimal(value)
                        if (not particle_id.is_finite() or not 1 <= particle_id <= 2**63 - 1
                                or particle_id != particle_id.to_integral_value()):
                            raise ValueError
                    except (InvalidOperation, ValueError) as error:
                        raise ValueError(f"invalid_particle_id_or_time at CSV row {number}") from error
                    event[key] = int(particle_id)
                    continue
                try:
                    event[key] = float(value) if key != "kind" else value
                except ValueError:
                    event[key] = value
            error = _event_error(event)
            if not error and not LOG_REQUIRED_FIELDS[event["kind"]] <= event.keys():
                error = "incomplete_log_event"
            if error:
                raise ValueError(f"{error} at CSV row {number}")
            events.append(event)
    return events, completions, digest.hexdigest()


_BATCH_ION_FIELD = re.compile(r"(?<![A-Za-z_])(ion=)(\d+)(?=\s|$)")


def copy_rebased_legacy_batch_log(path: Path, merged, *, offset: int, count: int) -> tuple[list[Any], str]:
    """Decode an explicit historical native log and rebase its local wire IDs."""
    digest = hashlib.sha256()
    completions = []
    with path.open("rb") as source:
        for number, raw in enumerate(source):
            digest.update(raw)
            line = raw.decode("utf-8-sig" if number == 0 else "utf-8")
            completion = parse_fly_completed_line(line)
            if completion is not None:
                completions.append(completion)
                continue
            for event in parse_events(line):
                local_id = int(event["ion"])
                if not 1 <= local_id <= count:
                    raise ValueError(f"batch event particle ID is outside its local interval: {path}")
            merged.write(_BATCH_ION_FIELD.sub(
                lambda match: f"{match.group(1)}{int(match.group(2)) + offset}",
                line.rstrip("\r\n")) + "\n")
    return completions, digest.hexdigest()


def append_rebased_batch_trajectory(*, declaration: dict[str, Any], trajectory_path: Path,
                                    id_map: dict[int, int], append: bool) -> None:
    """Copy a declared native trajectory CSV using the caller's frozen ID map."""
    columns = ("ion", "phase", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")
    trajectory_path.parent.mkdir(parents=True, exist_ok=True)
    with trajectory_path.open("a" if append else "w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        if not append:
            writer.writeheader()
        for sample in iter_csv_rows(Path(declaration["trajectory_path"]), columns,
                exact_header=columns, expected_record=declaration.get("trajectory_record")):
            local = int(sample["ion"])
            if local not in id_map:
                raise ValueError("trajectory ID is outside frozen batch")
            writer.writerow(dict(sample, ion=id_map[local]))


def batch_completion_line(particle_count: int) -> str:
    """Encode the existing native completion wire record for a merged cohort."""
    return f"status,Fly completed. {particle_count} splats\n"


def write_merged_batch_observations(*, event_path: Path, output_path: Path,
                                    events: list[dict[str, Any]], particle_count: int) -> None:
    """Write the native event-column dialect and its separate completion log."""
    columns = ["kind", "ion"] + sorted(set().union(*(row.keys() for row in events)) - {"kind", "ion"})
    with event_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(events)
    output_path.write_text(batch_completion_line(particle_count), encoding="utf-8")


_BATCH_TERMINAL_PATTERN = re.compile(r"^MRTOF_EVENT terminal ion=(?P<ion>\d+) .+$")

def complete_native_batch(log: Path, count: int, scientific_event_output=None) -> bool:
    """Recognize the existing OA native terminal grammar, without hashing PA."""
    if not log.is_file():
        return False
    terminals, completions, sentinels, last_line = [], [], 0, ""
    if scientific_event_output is None:
        with log.open(encoding="utf-8-sig") as stream:
            for raw in stream:
                line = raw.rstrip("\r\n")
                if line:
                    last_line = line
                if line.startswith("MRTOF_EVENT terminal "):
                    match = _BATCH_TERMINAL_PATTERN.fullmatch(line)
                    if match is None:
                        raise ContractError("MR-TOF native terminal record is malformed")
                    terminals.append(int(match["ion"]))
                completion = parse_fly_completed_line(line)
                if completion is not None:
                    completions.append(completion.splats)
                if line.startswith("IOB_FLIGHT: PASS iob="):
                    sentinels += 1
    else:
        def observe(raw):
            nonlocal sentinels, last_line
            line = raw.rstrip("\r\n")
            if line:
                last_line = line
            if line.startswith("IOB_FLIGHT: PASS iob="):
                sentinels += 1
        try:
            events, finished, _ = read_scientific_events(
                log, scientific_event_output=scientific_event_output,
                native_log_observer=observe)
        except (OSError, ValueError, KeyError, TypeError):
            return False
        completions = [item.splats for item in finished]
        terminals = [int(row["ion"]) for row in events if row["kind"] == "terminal"]
    if not last_line.startswith("IOB_FLIGHT: PASS iob="):
        return False
    if sorted(terminals) != list(range(1, count+1)) or completions != [count] or sentinels != 1:
        raise ContractError("MR-TOF native batch terminal identity differs")
    return True

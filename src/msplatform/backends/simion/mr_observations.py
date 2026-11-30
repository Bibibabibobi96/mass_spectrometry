"""Read recorded MR SIMION native logs and declared scientific CSV outputs."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from msplatform.analysis.mr_observations import LOG_REQUIRED_FIELDS, _event_error, parse_event_lines
from msplatform.backends.simion.native_completion import parse_fly_completed_line
from msplatform.io.scientific_csv import iter_csv_rows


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

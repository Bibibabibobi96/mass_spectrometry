"""Pure declared-design, mother-census and y/time/energy comparison criteria."""
from __future__ import annotations
import copy
import json
import math
import numpy as np
from msplatform.analysis.population_moments import population_pair_moments
from msplatform.contracts.particle_events import PROJECT_PHASE_SPACE_COLUMNS as VALUES
CONFIG_KEYS = ("baseline", "numerics", "source", "coordinate_transform", "native_operating_point",
               "native_timing", "diagnostics", "field_diagnostics", "acceptance")

def _declared_configuration(reference: dict, changes: list[dict]) -> dict:
    """Apply exact, nonoverlapping design changes, including explicit absence.

    Paths are RFC6901 object pointers. Arrays are atomic values; source, clocks,
    frame, observation policy and numerics remain comparison invariants.
    """
    if not isinstance(changes, list):
        raise ValueError("configuration_changes must be an explicit list")
    result, paths = copy.deepcopy(reference), []
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"path", "before", "after"}:
            raise ValueError("configuration change requires path/before/after")
        pointer = change["path"]
        if not isinstance(pointer, str) or not pointer.startswith("/"):
            raise ValueError("configuration change requires an object JSON pointer")
        tokens = pointer[1:].split("/")
        if any(not t or "~" in t.replace("~1", "").replace("~0", "") for t in tokens):
            raise ValueError("invalid configuration JSON pointer")
        tokens = tuple(t.replace("~1", "/").replace("~0", "~") for t in tokens)
        if not (tokens[0] == "native_operating_point" and len(tokens) > 1 or
                tokens[:2] == ("baseline", "electrode_contours")):
            raise ValueError("configuration changes must name native voltages or electrode contour design fields")
        if any(tokens[:len(p)] == p or p[:len(tokens)] == tokens for p in paths):
            raise ValueError("duplicate or ancestor-conflicting configuration change path")
        paths.append(tokens)
        for state in (change["before"], change["after"]):
            if (not isinstance(state, dict) or type(state.get("exists")) is not bool or
                    set(state) != ({"exists", "value"} if state["exists"] else {"exists"})):
                raise ValueError("change endpoints require explicit exists and value iff present")
            json.dumps(state, allow_nan=False)
        parent = result
        for token in tokens[:-1]:
            if not isinstance(parent, dict) or token not in parent or not isinstance(parent[token], dict):
                raise ValueError("configuration change parent must exist as an object")
            parent = parent[token]
        key = tokens[-1]
        actual = dict(exists=True, value=parent[key]) if key in parent else dict(exists=False)
        if actual != change["before"] or change["before"] == change["after"]:
            raise ValueError("configuration change has wrong before value or is a no-op")
        if change["after"]["exists"]:
            parent[key] = copy.deepcopy(change["after"]["value"])
        else:
            del parent[key]
    return result

def validate_geometry_case_facts(cases: list[dict], study: dict, *, contour_only=False, expected_legacy_modes=()) -> None:
    """Validate current declared design comparisons or explicit historical authors."""
    version = 1 if contour_only else 2
    cells = study["cells"]
    expected_modes = set(expected_legacy_modes)
    if version == 1 and (len(cases) != len(cells) or len(cases) not in (3, 4) or {c["contour_mode"] for c in cells} != expected_modes):
        raise ValueError("geometry study requires the three original contour modes and optionally one unique parabolic-inner mode")
    if not cases or len(cases) != len(cells) or len(cases) > 4:
        raise ValueError("design comparison requires one to four declared cases")
    if version == 2:
        fields = {"case_id", "label", "run", "run_id", "contour_mode", "configuration_changes"}
        if any(not isinstance(cell, dict) or set(cell) != fields or
               any(not isinstance(cell[key], str) or not cell[key].strip() for key in fields - {"configuration_changes"})
               for cell in cells) or len({c["case_id"] for c in cells}) != len(cells):
            raise ValueError("complete unique design comparison cells required")
        references = [i for i, c in enumerate(cells) if c["case_id"] == study.get("reference_case_id")]
        if len(references) != 1 or cells[references[0]]["configuration_changes"] != []:
            raise ValueError("reference_case_id must name one unchanged reference")
        reference = {key: cases[references[0]]["config"][key] for key in CONFIG_KEYS}
        reference_physical = cases[references[0]]["config"].get("physical_design_selection")
        reference_selection = None if reference_physical is None else copy.deepcopy(reference_physical["selection"])
    else:
        reference = None
        reference_selection = None
    if len({c["label"] for c in cells}) != len(cells) or len({c["run_id"] for c in cells}) != len(cells):
        raise ValueError("duplicate geometry study label or run identity")
    count = study["particle_count"]
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        raise ValueError("particle_count must be a positive integer")
    births = None
    source_weights = None
    stages = None
    for case, cell in zip(cases, cells, strict=True):
        config = case["config"]
        contour = config["baseline"].get("electrode_contours")
        if (contour["mode"] if contour else "flat") != cell["contour_mode"]:
            raise ValueError("actual contour mode differs from declaration")
        physical = config.get("physical_design_selection")
        selection = None if physical is None else physical["selection"]
        if version == 1 and reference is None:
            reference_selection = copy.deepcopy(selection)
        if selection != reference_selection:
            raise ValueError("undeclared physical design selection change")
        normalized = copy.deepcopy({key: config[key] for key in CONFIG_KEYS})
        expected = _declared_configuration(reference, cell["configuration_changes"]) if version == 2 else reference
        if version == 1:
            normalized["baseline"].pop("electrode_contours", None)
        if expected is not None and normalized != expected:
            raise ValueError("undeclared scientific or numerical configuration change")
        if version == 1:
            reference = normalized
        ids = set(range(1, count + 1))
        if set(case["sources"]) != ids or set(case["terminals"]) != ids or not set(case["exits"]) <= ids:
            raise ValueError("geometry case lacks complete mother census")
        weights = case.get("particle_weights")
        if not isinstance(weights, dict) or set(weights) != ids:
            raise ValueError("geometry case lacks complete mother particle weights")
        if source_weights is not None and weights != source_weights:
            raise ValueError("actual source particle weights differ")
        source_weights = weights
        actual = {r["particle_id"]: tuple(r[k] for k in ("t_us", *VALUES))
                  for r in case["states"] if r["stage"] == "birth"}
        if set(actual) != ids or any(not all(math.isfinite(v) for v in values) for values in actual.values()):
            raise ValueError("birth state lacks complete finite 6D/time")
        if births is not None and actual != births:
            raise ValueError("actual birth states differ")
        births = actual
        if stages is not None and case["stages"] != stages:
            raise ValueError("observation stages differ")
        stages = case["stages"]

def extend_statistics(cases: list[dict], statistics: list[dict], common: list[int]) -> list[dict]:
    """Extend existing x/census statistics with population y/time/energy moments.

    RMS y-angle emittance is sqrt(var(y)*var(theta_y)-cov(y,theta_y)^2),
    with theta in mrad and centered population covariance. Plane ensembles use
    each particle's own recorded crossing time, not a simultaneous cloud.
    """
    by_label = {c["label"]: c for c in cases}
    for stat in statistics:
        case = by_label[stat["case"]]
        ids = {"all_available_alive": set(case["sources"]), "own_extracted_ids": set(case["exits"]),
               "common_extracted_ids": set(common)}[stat["cohort"]]
        status = "extracted" if stat["stage"] == "exit_z0" else "alive"
        rows = [r for r in case["states"] if r["stage"] == stat["stage"]
                and r["particle_id"] in ids and r["status"] == status]
        stat["sigma_y_mm"] = float(np.std([r["y_mm"] for r in rows])) if rows else None
        stat["sigma_t_ns"] = float(np.std([r["t_us"] for r in rows])*1000) if rows else None
        stat["sigma_total_energy_eV"] = float(np.std([r["total_energy_eV"] for r in rows])) if rows else None
        directed = [r for r in rows if r["theta_y_deg"] is not None]
        if directed:
            y = np.array([r["y_mm"] for r in directed])
            angle = np.radians([r["theta_y_deg"] for r in directed])*1000
            moments = population_pair_moments(y, angle)
            cov = moments["covariance"]
            stat["cov_y_theta_y_mm_mrad"] = cov
            stat["rms_emittance_y_theta_mm_mrad"] = math.sqrt(max(0., moments["variance_first"]*moments["variance_second"]-cov**2))
        else:
            stat["cov_y_theta_y_mm_mrad"] = None
            stat["rms_emittance_y_theta_mm_mrad"] = None
    return statistics

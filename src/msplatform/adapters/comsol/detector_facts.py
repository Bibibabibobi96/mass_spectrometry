"""Validate the COMSOL particle stage's native detector evidence."""
from __future__ import annotations

import re
from typing import Any, Mapping


def validate_comsol_particle_facts(facts: Mapping[str, Any], plan: Mapping[str, Any], *, particle_count: int) -> str:
    """Apply the producer's exact native study, cohort, time and detector checks."""
    if not isinstance(facts, Mapping) or not isinstance(plan, Mapping) or type(particle_count) is not int or particle_count < 1:
        raise ValueError("COMSOL facts require an explicit nonempty particle cohort")
    version = facts.get("comsol_version")
    if (not isinstance(version, str) or not re.fullmatch(r"(?:COMSOL Multiphysics )?6\.4(?: \(Build: [0-9]+\))?", version)
            or facts.get("study_completed") is not True or type(facts.get("particle_count")) not in (int, float)
            or facts["particle_count"] != particle_count or "observation_times_us" not in plan
            or facts.get("stored_times_us") != plan["observation_times_us"]
            or facts.get("boundary_policy") != "metal_and_outer_freeze_ideal_pass"):
        raise ValueError("COMSOL native facts differ from the frozen plan or supported version")
    detector = plan.get("detector_active_face")
    detector_faces = facts.get("detector_faces")
    if detector is not None:
        if (facts.get("detector_observation_native") is not True
                or not isinstance(detector_faces, (int, list)) or isinstance(detector_faces, bool)):
            raise ValueError("native detector boundary evidence is missing")
        if isinstance(detector_faces, int):
            detector_faces = [detector_faces]
        if (not detector_faces or any(type(face) is not int or face <= 0 for face in detector_faces)
                or len(set(detector_faces)) != len(detector_faces)):
            raise ValueError("native detector boundary evidence is invalid")
    elif facts.get("detector_observation_native") not in (None, False):
        raise ValueError("native detector evidence has no frozen authored surface")
    if {"wall_contact_members", "detector_contact_code", "outer_contact_code"}.intersection(facts):
        rows = contact_members_by_code(facts.get("wall_contact_members"), facts.get("detector_contact_code"))
        authored = plan["native"]["members"]
        if facts["detector_contact_code"] != (len(authored) + 1 if detector is not None else 0):
            raise ValueError("native detector contact code differs from the frozen plan")
        def selections(name):
            raw = facts.get(name)
            selected = [raw] if type(raw) is int else raw
            if (not isinstance(selected, list) or any(type(face) is not int or face <= 0 for face in selected)
                    or len(set(selected)) != len(selected)):
                raise ValueError("invalid COMSOL native contact face selection")
            return set(selected)
        metal, outer, sheets = (selections(name) for name in ("metal_faces", "outer_faces", "ideal_sheet_faces"))
        detector_selection = selections("detector_faces") if detector is not None else set()
        if "outer_contact_code" in facts and (type(facts["outer_contact_code"]) is not int
                or facts["outer_contact_code"] != len(authored) + 2 or not outer
                or outer & (metal | sheets | detector_selection)):
            raise ValueError("COMSOL exterior contact code or native face selection differs")
        allowed = metal - outer - sheets - detector_selection
        for code, row in rows.items():
            if code > len(authored):
                raise ValueError("COMSOL wall contact code has no frozen member")
            member = authored[code - 1]
            if (member["representation_role"] != "physical_solid"
                    or any(row[name] != member[name] for name in ("instance_id", "member_id"))
                    or not set(row["faces"]) <= allowed):
                raise ValueError("COMSOL wall contact member differs from the frozen member or native selection")
    return version


def contact_members_by_code(members: list[dict], detector_code: int) -> dict[int, dict]:
    if not isinstance(members, list) or type(detector_code) is not int or not 0 <= detector_code <= 2**53-1:
        raise ValueError('invalid COMSOL wall contact authority')
    by_code, identities, faces = {}, set(), set()
    for row in members:
        if not isinstance(row, dict) or set(row) != {'code', 'instance_id', 'member_id', 'faces'}:
            raise ValueError('invalid COMSOL wall contact member')
        code, selection = row['code'], row['faces']
        identity = row['instance_id'], row['member_id']
        if (type(code) is not int or not 0 < code <= 2**53-1 or code == detector_code or code in by_code
                or not all(isinstance(value, str) and value for value in identity) or identity in identities
                or not isinstance(selection, list) or not selection
                or any(type(face) is not int or face <= 0 for face in selection)
                or len(set(selection)) != len(selection) or faces.intersection(selection)):
            raise ValueError('ambiguous or invalid COMSOL wall contact member')
        by_code[code] = row
        identities.add(identity)
        faces.update(selection)
    return by_code

"""Pure IP worker population, RNG and HS1 observation checks."""
from __future__ import annotations


def validate_worker_event_rows(rows, expected) -> None:
    for event in ("source", "terminal"):
        if sorted(int(row["particle_id"]) for row in rows if row["event"] == event) != expected:
            raise ValueError("batch source/terminal IDs do not close")
    if any(int(row["particle_id"]) not in expected for row in rows):
        raise ValueError("foreign batch ID")


def validate_worker_sample_rows(rows, expected) -> None:
    if any(int(row["particle_id"]) not in expected for row in rows):
        raise ValueError("foreign batch sample ID")


def validate_force_rows(fields, rows, expected_fields, expected_ids) -> None:
    if tuple(fields) != expected_fields:
        raise ValueError("batch force-audit header differs from declared protocol")
    if any(int(row["particle_id"]) not in expected_ids for row in rows):
        raise ValueError("foreign batch force-audit ID")


def validate_hs1_audit_phases(audit) -> None:
    if len(audit) != 2 or {row["phase"] for row in audit} != {"before_init", "after_init"}:
        raise ValueError("batch lacks HS1 audit phases")


def validate_rebased_rng_rows(seed_rows, c, original_ids):
    ids = []
    for row in seed_rows:
        particle=int(row["particle_id"]);ids.append(particle)
        if int(row["global_particle_id"])!=particle or int(row["seed"])!=c["numerics"]["seed"]+particle-1:
            raise ValueError("collision RNG does not match canonical per-particle policy")
    if ids!=(original_ids if original_ids is not None else list(range(1,c["source"]["particle_count"]+1))):
        raise ValueError("seed receipt does not cover full admitted cohort")
    return ids


def validate_worker_hs1_audits(audits, c):
    expected_audit = dict(gas_mass_amu=c["baseline"]["gas"]["mass_amu"],temperature_k=c["baseline"]["gas"]["temperature_k"],pressure_pa=0,
                          sigma_m2=c["baseline"]["gas"]["cross_section_m2"],mean_free_path_mm=c["baseline"]["gas"]["mean_free_path_mm"],
                          steps_per_mfp=c["numerics"]["hs1_steps_per_mfp"],random_seed=c["numerics"]["seed"]+1,mark_collisions=0,trace_level=0)
    for fields,audit in audits:
        for row in audit:
            if any(float(row[key])!=value for key,value in expected_audit.items()):raise ValueError("worker HS1 bindings differ from frozen authority")
    canonical=[next(row for row in audits[0][1] if row["phase"]==phase) for phase in ("before_init","after_init")]
    return canonical

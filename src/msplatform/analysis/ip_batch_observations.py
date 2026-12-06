"""Pure IP worker population, RNG and HS1 observation checks."""
from __future__ import annotations


def closed_worker_event_rows(rows, expected):
    """Preserve callback order while admitting exactly one start and stop per particle."""
    cohort = tuple(expected)
    admitted = set(cohort)
    if not cohort or len(admitted) != len(cohort) or any(type(value) is not int or value <= 0 for value in cohort):
        raise ValueError("IP worker event cohort is invalid")
    outstanding = {event: admitted.copy() for event in ("source", "terminal")}
    for row in rows:
        identity, event = row["particle_id"], row["event"]
        if type(identity) is not int or identity not in admitted:
            raise ValueError("foreign batch ID")
        if event in outstanding:
            if identity not in outstanding[event]:
                raise ValueError("batch source/terminal IDs do not close")
            outstanding[event].remove(identity)
        yield row
    if any(outstanding.values()):
        raise ValueError("batch source/terminal IDs do not close")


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
    for audit in audits:
        for row in audit:
            if any(float(row[key])!=value for key,value in expected_audit.items()):raise ValueError("worker HS1 bindings differ from frozen authority")

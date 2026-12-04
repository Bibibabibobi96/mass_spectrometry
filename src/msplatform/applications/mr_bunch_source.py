"""Admit frozen MR bunch sources and prepare their exact native interval views."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from msplatform.contracts.machine_contracts import CandidateContractError
from msplatform.contracts.source_phase_space import finite_source_value
from msplatform.io.file_identity import file_sha256
from msplatform.results.mr_bunch_source import (
    read_bunch_source_receipt, read_bunch_source_payload_rows, read_source_object,
    read_frozen_source_interval, frozen_source_interval_identity, source_cohort_identity,
)
from msplatform.components.multi_reflection_tof.bunch_source import (
    validate_bunch_receipt_identity, validate_bunch_source_rows,
)
from msplatform.components.multi_reflection_tof.bunch_timing import (
    derive_bunch_pulse_schedule, solver_problem_identity_from_trial_receipt,
)
from msplatform.adapters.simion.particle_source_wire import render_bunch_fly2, validate_bunch_fly2
from msplatform.adapters.simion.mr_observations import read_scientific_events

def load_verified_bunch_source_receipt(receipt_path: Path) -> dict[str, Any]:
    """Admit original source records, physical rows and their native encoding."""
    receipt = read_bunch_source_receipt(receipt_path)
    validate_bunch_receipt_identity(receipt)
    rows = read_bunch_source_payload_rows(receipt)
    validate_bunch_source_rows(receipt, rows)
    fly2_text = Path(receipt["fly2"]["path"]).read_text(encoding="utf-8")
    validate_bunch_fly2(fly2_text, int(receipt["particle_count"]))
    return receipt

def resolve_bunch_source_interval(*, receipt_path: Path, particle_id_min: int, particle_id_max: int) -> dict[str, Any]:
    """Prepare one exact frozen interval without changing original birth states."""
    receipt = load_verified_bunch_source_receipt(receipt_path)
    particle_ids, states = read_frozen_source_interval(
        receipt=receipt, particle_id_min=particle_id_min, particle_id_max=particle_id_max,
    )
    fly2 = render_bunch_fly2(states)
    selected_fly2_sha256 = hashlib.sha256(fly2.encode("utf-8")).hexdigest()
    cohort_identity = frozen_source_interval_identity(
        receipt=receipt, receipt_path=receipt_path, particle_ids=particle_ids,
        states=states, selected_fly2_sha256=selected_fly2_sha256,
    )
    return {
        "particle_ids": particle_ids, "states": states, "fly2": fly2,
        "fly2_sha256": selected_fly2_sha256, "source_cohort": cohort_identity,
    }

def freeze_bunch_pulse_schedule_from_files(
    *,
    source_receipt_path: Path,
    pilot_log_path: Path,
    pilot_trial_receipt_path: Path,
    guard_us: float,
    output_path: Path,
    pulse_off_time_us: float | None = None,
) -> dict[str, Any]:
    """Freeze a detector-blind schedule from one complete frozen pilot cohort."""
    source = load_verified_bunch_source_receipt(source_receipt_path)
    trial = read_source_object(pilot_trial_receipt_path, "pilot trial receipt")
    selection = trial.get("source_selection")
    if isinstance(selection, dict):
        # The runner records every explicit interval, including the complete
        # 1..N interval.  Reconstruct that exact view instead of inferring the
        # parent cohort merely because its particle count happens to match.
        # This preserves strict source identity while allowing a complete
        # interval to use its independently rendered Fly2 representation.
        try:
            interval = resolve_bunch_source_interval(
                receipt_path=source_receipt_path,
                particle_id_min=int(selection["particle_id_min"]),
                particle_id_max=int(selection["particle_id_max"]),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise CandidateContractError("pilot source interval identity is invalid") from error
        expected_cohort = interval["source_cohort"]
        expected_fly2_sha256 = interval["fly2_sha256"]
        expected_particle_ids = interval["particle_ids"]
    else:
        if trial.get("source_particle_count") != source["particle_count"]:
            raise CandidateContractError("pilot trial particle count differs from source cohort")
        expected_cohort = source_cohort_identity(source)
        expected_fly2_sha256 = source["fly2"]["sha256"]
        expected_particle_ids = list(source["expected_particle_ids"])
    if trial.get("source_cohort") != expected_cohort:
        raise CandidateContractError("pilot trial consumed a different source cohort")
    if str(trial.get("fly2_sha256", "")).lower() != str(expected_fly2_sha256).lower():
        raise CandidateContractError("pilot trial Fly2 differs from source cohort")
    pulse = trial.get("accelerator_pulse")
    if (
        not isinstance(pulse, dict)
        or pulse.get("mode") != "static"
        or pulse.get("qualification") != "static_accelerator"
        or pulse.get("fixed_global_time_applied") is not False
    ):
        raise CandidateContractError(
            "bunch safe-exit pilot must use the static accelerator state"
        )
    trajectory = trial.get("trajectory_profile")
    if not isinstance(trajectory, dict):
        raise CandidateContractError("pilot trial has no trajectory profile")
    maximum_step_us = finite_source_value(
        trajectory.get("maximum_step_us"), "pilot maximum trajectory step"
    )
    events, _, pilot_log_identity = read_scientific_events(
        pilot_log_path, scientific_event_output=trial.get("scientific_event_output"))
    schedule = derive_bunch_pulse_schedule(
        events=events,
        expected_particle_ids=expected_particle_ids,
        guard_us=guard_us,
        pilot_maximum_step_us=maximum_step_us,
        source_cohort_identity=expected_cohort,
        solver_problem_identity=solver_problem_identity_from_trial_receipt(trial),
        pulse_off_time_us=pulse_off_time_us,
        accelerator_instance=int(trial.get("accelerator_instance", 3)),
    )
    schedule["inputs"] = {
        "source_receipt_sha256": file_sha256(source_receipt_path).lower(),
        "pilot_log_sha256": pilot_log_identity.lower(),
        "pilot_trial_receipt_sha256": file_sha256(pilot_trial_receipt_path).lower(),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(schedule, indent=2, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n",
    )
    return schedule



def run_worker_package(package_path: Path) -> dict[str, Any]:
    """Use only the current private managed package and its already frozen sources."""
    from contextlib import ExitStack
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.strict_json import load_json_object
    from msplatform.io.manifest_records import file_record, guarded_input_records
    from msplatform.components.multi_reflection_tof import bunch_source, bunch_timing
    from msplatform.results import mr_bunch_source
    from msplatform.adapters.simion import particle_source_wire
    from msplatform.contracts import source_phase_space

    package = load_json_object(package_path)
    if package.get('schema_version') != 1 or package.get('role') != 'mr_action_inputs':
        raise ValueError('Bunch schedule requires the current managed action package')
    run = Path(package['artifact_run_dir']).resolve(strict=True)
    inputs = Path(package['input_dir']).resolve(strict=True)
    results = Path(package['result_dir']).resolve(strict=True)
    config_path = Path(package['run_config']).resolve(strict=True)
    if (config_path != run/'run_config.json' or not inputs.is_relative_to(run)
            or not results.is_relative_to(run)):
        raise ValueError('Bunch schedule output must belong to its managed run')
    config = load_json_object(config_path)
    if config.get('run_id') != package.get('run_id') or config.get('project') != 'multi_reflection_tof':
        raise ValueError('Bunch package and run identity differ')
    output = results/'bunch_global_pulse_schedule.json'
    if output.exists():
        raise FileExistsError('Refuse to replace an existing bunch schedule')
    modules = [Path(__file__), Path(bunch_source.__file__), Path(bunch_timing.__file__),
               Path(mr_bunch_source.__file__), Path(particle_source_wire.__file__), Path(source_phase_space.__file__)]
    records = [file_record(path) for path in modules]
    with ExitStack() as held:
        held.enter_context(guarded_input_records(records))
        for index, record in enumerate(records, 1):
            target = inputs/'source'/Path(record['path']).relative_to(Path(__file__).resolve().parents[1])
            target.parent.mkdir(parents=True, exist_ok=True)
            frozen = freeze_file(Path(record['path']), target, retention_role='required_evidence')
            config.setdefault('inputs', {})['bunch_schedule_source_' + str(index)] = frozen
        write_json_atomic(config_path, config)
        params = package['parameters']
        return freeze_bunch_pulse_schedule_from_files(
            source_receipt_path=inputs/'bunch_source_receipt.json',
            pilot_log_path=inputs/'static_pilot.log',
            pilot_trial_receipt_path=inputs/'static_pilot_trial_receipt.json',
            guard_us=params['GuardUs'], pulse_off_time_us=params.get('PulseOffTimeUs'),
            output_path=output,
        )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    args = parser.parse_args(argv)
    result = run_worker_package(args.package)
    print('MRTOF_BUNCH_PULSE_SCHEDULE=PASS '
          f"N={result['safe_exit_definition']['event_count']} TIME_US={result['pulse_off_time_us']:.12g}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Prepare the existing canonical finite-pulse COMSOL task; saved solutions only export."""
from __future__ import annotations
from pathlib import Path

PRIVATE_WORK_ENV = "MSPLATFORM_COMSOL_PULSE_NATIVE_WORK"
_SOURCE_WIRE = "pulse-source-wire.csv"
_OBSERVATION_WIRE = "pulse-cpt-wire.csv"
def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def materialize_comsol_task(plan_path: Path,output_dir: Path,code_root: Path,saved_particle_model: Path | None=None, *, private_work: Path) -> dict:
    """Generate the canonical backend call; an explicit saved model only exports."""
    plan_path,output_dir,code_root=plan_path.resolve(strict=True),output_dir.resolve(),code_root.resolve(strict=True)
    output_dir.mkdir(parents=True,exist_ok=True)
    quote=lambda p: "'"+Path(p).as_posix().replace("'","''")+"'"
    folder=code_root/"src/msplatform/adapters/comsol/matlab"
    from msplatform.io.paired_pulse_source_table import read_source_table
    from msplatform.io.strict_json import load_json_object
    import csv
    plan = load_json_object(plan_path)
    if plan.get('schema_version') != 3 or 'source_csv' in plan or plan.get('role') != 'paired_accelerator_pulse_plan':
        raise ValueError('current paired pulse plan required')
    rows = read_source_table(plan['source_table'], frame_id=plan['frame_id'], clock_epoch_id=plan['clock_epoch_id'],
        source_time_us=plan['source_time_us'], expected_particle_ids=plan['selected_particle_ids'], base_dir=plan_path.parent)
    private_work = _private_work(private_work, output_dir)
    source_wire = private_work / _SOURCE_WIRE
    wire = private_work / _OBSERVATION_WIRE
    if wire.exists() or wire.is_symlink():
        raise FileExistsError(wire)
    with source_wire.open('x', encoding='utf-8', newline='') as stream:
        writer=csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({key: str(value) if type(value) is int else format(value, '.17g') for key,value in row.items()})
    args=[quote(plan_path),quote(output_dir),
          quote(saved_particle_model.resolve()) if saved_particle_model is not None else "''",
          f"fullfile(pulse_private_work,'{_OBSERVATION_WIRE}')",
          f"fullfile(pulse_private_work,'{_SOURCE_WIRE}')"]
    task=output_dir/"run_paired_pulse.m"
    _write(task, "addpath("+quote(folder)+");\n"
        f"pulse_private_work=getenv('{PRIVATE_WORK_ENV}');\n"
        "assert(~isempty(pulse_private_work) && isfolder(pulse_private_work));\n"
        "run_paired_accelerator_pulse("+",".join(args)+");\n")
    return dict(matlab=str(task),plan=str(plan_path),output_dir=str(output_dir),
                saved_particle_model=str(saved_particle_model.resolve()) if saved_particle_model is not None else None)


def _private_work(path: Path, output_dir: Path) -> Path:
    scratch = path.resolve(strict=True)
    public = output_dir.resolve().parent
    if (path != scratch or not scratch.is_dir() or scratch.is_relative_to(public)
            or public.is_relative_to(scratch)):
        raise ValueError("COMSOL pulse requires canonical private work disjoint from its public run")
    return scratch


def validate_stopped_pulse_writer(completion: Path, run_id: str) -> None:
    from msplatform.contracts.native_process_receipt import validate_writer_completion
    from msplatform.io.strict_json import load_json_object

    receipt = load_json_object(completion)
    operations = receipt.get("operations")
    if (receipt.get("schema_version") != 1 or receipt.get("role") != "comsol_launcher_completion"
            or receipt.get("run_id") != run_id or not isinstance(operations, list)
            or not operations or len(operations) > 2
            or any(not isinstance(row, dict) for row in operations)
            or [row.get("operation_id") for row in operations] !=
               [f"launcher-attempt-{index}" for index in range(1, len(operations) + 1)]):
        raise ValueError("COMSOL pulse launcher completion identity differs")
    validate_writer_completion(writers_stopped=True,
        expected_operation_ids=("launcher-attempt-1", "launcher-attempt-2"),
        operations=[dict(operation_id=row["operation_id"], observation=row.get("observation") or {},
                         resource_release_id="comsol-launcher") for row in operations],
        resource_releases=[dict(release_id="comsol-launcher", completion_receipt=receipt)], powershell_owner=True)


def publish_comsol_observations(plan_path: Path, private_work: Path, output_dir: Path,
                                completion: Path, run_id: str) -> dict:
    """Close out an observed stopped native writer without retaining its raw transport."""
    from msplatform.contracts.particle_state import binary64_serialization_close
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.manifest_records import file_record, verify_record
    from msplatform.io.paired_pulse_comsol_table import FILENAME, write_from_wire
    from msplatform.io.strict_json import load_json_object

    plan = load_json_object(plan_path)
    output_dir = output_dir.resolve(strict=True)
    validate_stopped_pulse_writer(completion, run_id)
    wire = _private_work(private_work, output_dir) / _OBSERVATION_WIRE
    if wire.resolve(strict=True) != wire or not wire.is_file():
        raise ValueError('COMSOL pulse wire must belong to its current private work')
    facts_path = output_dir/'paired_pulse_native_facts.json'
    facts = load_json_object(facts_path)
    times = facts.get('actual_observation_times_us')
    expected_times = plan['observation_times_us']
    if (facts.get('schema_version') != 1 or facts.get('role') != 'paired_accelerator_pulse_native_facts'
            or Path(facts['plan_path']).resolve(strict=True) != plan_path.resolve(strict=True)
            or facts.get('initial_complete') is not True
            or facts.get('particle_count') != plan['particle_count']
            or facts.get('observation_count') != len(expected_times)
            or not isinstance(times, list) or len(times) != len(expected_times)
            or any(not binary64_serialization_close(actual, expected)
                   for actual, expected in zip(times, expected_times, strict=True))):
        raise ValueError('COMSOL pulse native facts do not bind this operation')
    verify_record('finite-pulse birth authority', plan['source_table'], base_dir=plan_path.parent)
    target = output_dir/FILENAME
    write_from_wire(wire, target, plan, base_dir=plan_path.parent)
    record = file_record(target, 'required_evidence')
    facts.update(schema_version=2, observation_table={key: record[key] for key in ('bytes', 'sha256')})
    write_json_atomic(facts_path,facts)
    return record

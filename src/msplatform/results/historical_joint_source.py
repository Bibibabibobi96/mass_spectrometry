"""Validate recorded joint-flight provenance without opening its original owner."""
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
import csv
import copy
import json
import math
import re
from pathlib import Path
from typing import Any

from msplatform.analysis.particle_census import partition_cohort
from msplatform.contracts.particle_state import load_component_particle_state_csv
from msplatform.io.clock_authority import validate_clock_authority
from msplatform.io.scientific_csv import iter_csv_rows
from msplatform.io.manifest_records import file_record, record_path, verify_record
from msplatform.results.historical_run import HistoricalRun, guard_historical_writer
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.io.file_identity import file_sha256
from msplatform.components.multi_reflection_tof.workpoint_decisions import assert_bounded_controller_resume
from msplatform.components.multi_reflection_tof.workpoint_math import _finite


@contextmanager
def guard_historical_measured_flight(manifest_record: Mapping[str, Any], *,
        writer_validator: Callable[..., None]) -> Iterator[HistoricalRun]:
    """Protect an instrument/prepared_joint source with its stopped writer."""
    with guard_historical_writer(manifest_record, project="instrument_assembly", mode="prepared_joint",
                                 writer_validator=writer_validator) as source:
        yield source


@contextmanager
def guard_historical_joint_component(manifest_record: Mapping[str, Any], *,
        writer_validator: Callable[..., None]) -> Iterator[HistoricalRun]:
    """Protect the fixed IP native-electrode historical component identity."""
    with guard_historical_writer(manifest_record, project="dual_pressure_rectilinear_ion_processor",
                                 mode="native_electrode_functional", writer_validator=writer_validator) as source:
        yield source


def read_joint_json(path: Path) -> Any:
    """Decode retained diagnostic JSON without reinterpreting its recorded schema."""
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _read(path: Path) -> dict[str, Any]:
    value = read_joint_json(path)
    if not isinstance(value, dict):
        raise ValueError(f"Expected JSON object: {path}")
    return value


def read_joint_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def validate_joint_run_identity(manifest: Mapping, config: Mapping, *, run_id: str) -> None:
    """Validate the recorded owner and its unchanged execution status."""
    if (manifest.get('project'), manifest.get('mode')) != ('instrument_assembly', 'prepared_joint'):
        raise ValueError('Analysis source requires instrument_assembly/prepared_joint')
    if manifest.get('status') not in {'success', 'failed'}:
        raise ValueError('Analysis source requires a terminal native flight')
    if (config.get('project'), config.get('mode'), config.get('run_id')) != (
            'instrument_assembly', 'prepared_joint', run_id) or manifest.get('run_id') != run_id:
        raise ValueError('Analysis source run identity differs from its manifest')


def validate_joint_recorded_evidence(manifest: Mapping, config: Mapping, summary: Mapping,
                                     prepared: Mapping, merge: Mapping, *, run_id: str) -> None:
    """Check one historical measured cohort and its complete original-ID merge."""
    validate_joint_run_identity(manifest, config, run_id=run_id)
    if summary.get('status') != manifest['status'] or (
            manifest['status'] == 'failed' and summary.get('failure_stage') != 'automatic_joint_diagnostics'):
        raise ValueError('Analysis source failed before automatic joint diagnostics')
    if prepared.get('role') != 'mrtof_prepared_joint_trial' or prepared.get('source_mode') != 'measured_population':
        raise ValueError('Analysis requires the original measured-population preparation')
    expected = prepared['expected_particle_ids']
    if (merge.get('schema_version') != 1 or merge.get('role') != 'mrtof_measured_batch_log_merge'
            or merge.get('status') != 'success' or merge.get('all_batch_losses_retained') is not True
            or merge.get('id_rebasing_applied') is not False or merge.get('original_particle_ids') != expected
            or merge.get('particle_count') != prepared['launched_particle_count']
            or merge.get('mother_particle_count') != prepared['mother_particle_count']
            or merge.get('solver_epoch_instrument_time_us') != prepared['solver_epoch_instrument_time_us']
            or not merge.get('batches')):
        raise ValueError('Analysis source lacks a complete original-ID native merge')


def read_measured_source(path: Path) -> tuple[dict[str, Any], dict[int, dict[str, Any]], list[dict[str, str]], Path]:
    receipt = _read(path)
    if (receipt.get("schema_version") != 1 or receipt.get("role") != "mrtof_measured_component_source"
            or receipt.get("status") != "prepared_only" or receipt.get("source_materialization_ready") is not True):
        raise ValueError("Unsupported prepared measured-source receipt")
    for name, record in {**receipt["inputs"], **receipt["outputs"]}.items():
        verify_record(name, dict(record, retention_role=record.get('retention_role') or 'required_evidence'), base_dir=path.parent)
    state_path = record_path(receipt["outputs"]["component_particle_state"], base_dir=path.parent)
    census_path = record_path(receipt["outputs"]["source_census"], base_dir=path.parent)
    table = load_component_particle_state_csv(state_path)
    validation = table.report
    clock_path = record_path(receipt["outputs"]["clock_authority"], base_dir=path.parent)
    clock = validate_clock_authority(clock_path, path.parent)
    epoch_path = record_path(receipt["outputs"]["instrument_epoch"], base_dir=path.parent)
    if (validation["frame_ids"] != [receipt["frame_id"]]
            or validation["clock_epoch_ids"] != [receipt["clock_epoch_id"]]
            or clock["clock_epoch_id"] != receipt["clock_epoch_id"]
            or _read(epoch_path)["instrument_time_us"] != receipt["solver_epoch_instrument_time_us"]):
        raise ValueError("Prepared source clock/frame authority differs")
    states = {row["particle_id"]: row for row in table.rows}
    census = read_joint_rows(census_path)
    try:
        partition = partition_cohort([int(row["particle_id"]) for row in census],
            [(int(row["particle_id"]), row["transfer_status"]) for row in census],
            categories=("transferred", "not_transferred"), relative_weights=None)
    except ValueError as exc:
        raise ValueError("Prepared source complete mother census does not close") from exc
    transferred = set(partition["particle_ids_by_category"]["transferred"])
    counts = {"source": partition["mother_count"], "transferred": len(states),
              "not_transferred": partition["counts"]["not_transferred"]}
    if transferred != set(states) or counts != receipt["counts"]:
        raise ValueError("Prepared source complete mother census does not close")
    for row in census:
        pid = int(row["particle_id"])
        if row.get("particle_weight"):
            weight = float(row["particle_weight"])
            if not math.isfinite(weight) or weight <= 0:
                raise ValueError("Prepared source census has an invalid weight")
            if pid in states and weight != states[pid]["particle_weight"]:
                raise ValueError("Prepared source census and transferred state weights differ")
    return receipt, states, census, census_path



def iter_trajectory_rows(path: Path):
    """Stream the original recorded trajectory rows without loading the log."""
    with path.open(encoding="utf-8-sig", newline="") as handle:
        yield from csv.DictReader(handle)


def _bound(record: dict, base: Path) -> Path:
    verify_record("prepared diagnostic input", dict(record, retention_role=record.get("retention_role") or "required_evidence"), base_dir=base)
    return record_path(record, base_dir=base)


def validate_birth_clock_projection(source: dict, states: dict, base: Path) -> dict:
    """Verify explicit FLY2 TOBs and ordinal map against canonical handoff time."""
    map_path = _bound(source["outputs"]["ordinal_source_map"], base)
    fly_path = _bound(source["outputs"]["source"], base)
    mapping = read_joint_rows(map_path)
    tobs = [float(value) for value in re.findall(r"\btob\s*=\s*([^,]+),", fly_path.read_text(encoding="utf-8-sig"))]
    if len(mapping) != len(states) or len(tobs) != len(states):
        raise ValueError("FLY2 TOBs/ordinal map do not cover the measured source")
    epoch = source["solver_epoch_instrument_time_us"]
    identifiers = []
    for ordinal, (row, tob) in enumerate(zip(mapping, tobs), 1):
        particle = int(row["particle_id"])
        if particle not in states:
            raise ValueError("FLY2 map contains an unknown measured particle")
        absolute = float(states[particle]["instrument_time_us"])
        offset = absolute-epoch
        if (int(row["simion_ordinal"]) != ordinal or float(row["instrument_time_us"]) != absolute
                or float(row["solver_birth_time_us"]) != offset or tob != offset or offset < 0):
            raise ValueError("FLY2/ordinal birth offset differs from canonical instrument clock")
        identifiers.append(particle)
    if set(identifiers) != set(states):
        raise ValueError("FLY2 ordinal IDs do not close")
    return dict(epoch_us=epoch, fly2=file_record(fly_path), ordinal_map=file_record(map_path),
                verified_particle_count=len(states), policy="canonical_time_equals_epoch_plus_verified_per_particle_FLY2_TOB")


def validate_completed_source_batches(prepared: dict, states: dict, base: Path) -> dict:
    """Bind actual launched FLY2 bytes, per-batch original IDs and their TOBs."""
    batches = prepared.get("completed_source_batches", [])
    if not batches:
        return dict(status="not_supplied", verified_particle_count=0)
    identifiers, evidence = [], []
    epoch = prepared["solver_epoch_instrument_time_us"]
    for batch in batches:
        receipt_path = _bound(batch["batch_receipt"], base)
        fly_path = _bound(batch["fly2"], base)
        _bound(batch["log"], base)
        receipt = _read(receipt_path)
        ids = receipt["original_particle_ids"]
        expected_fly = receipt["outputs"]["source"]
        if (receipt.get("schema_version") != 1 or receipt.get("role") != "mrtof_measured_source_batch"
                or receipt["count"] != len(ids) or receipt["solver_epoch_instrument_time_us"] != epoch
                or batch["fly2"]["sha256"].lower() != expected_fly["sha256"].lower()
                or batch["fly2"]["bytes"] != expected_fly["bytes"]):
            raise ValueError("Completed source batch or actual FLY2 identity differs")
        tobs = [float(value) for value in re.findall(r"\btob\s*=\s*([^,]+),", fly_path.read_text(encoding="utf-8-sig"))]
        if len(tobs) != len(ids) or any(particle not in states for particle in ids):
            raise ValueError("Actual launched FLY2 particle IDs do not close")
        for particle, tob in zip(ids, tobs):
            if tob != float(states[particle]["instrument_time_us"])-epoch:
                raise ValueError("Actual launched FLY2 TOB differs from canonical per-particle birth")
        identifiers.extend(ids)
        evidence.append(dict(batch_receipt=batch["batch_receipt"], fly2=batch["fly2"], log=batch["log"],
                             verified_particle_ids=ids, verified_birth_offsets_us=tobs))
    if len(identifiers) != len(states) or set(identifiers) != set(states):
        raise ValueError("Completed launched source batches duplicate or omit original IDs")
    return dict(status="verified_actual_launched_sources", verified_particle_count=len(states), batches=evidence)




def validate_measured_peak_analysis_contract(contract: dict[str, Any], base: Path) -> float:
    """Verify explicit common-pulse peak settings and frozen timing bytes; return pulse time in us."""
    from msplatform.analysis.peak_metrics import AnalysisSettings
    if (set(contract) != {"method_id", "resolution_definition", "time_basis", "settings", "common_time_reference"}
            or contract["method_id"] != "common_gaussian_kde_time_v2"
            or contract["resolution_definition"] != "mean_tof_us/(2*direct_fwhm_tof_us)"
            or contract["time_basis"] != "instrument_arrival_minus_common_extraction_pulse_us"
            or set(contract["settings"]) != set(AnalysisSettings.__dataclass_fields__)):
        raise ValueError("Unsupported measured detector peak analysis contract")
    reference = contract["common_time_reference"]
    if (set(reference) != {"clock_epoch_id", "timing", "field"}
            or not isinstance(reference["clock_epoch_id"], str) or not reference["clock_epoch_id"]
            or reference["field"] != "pulse_start_us"):
        raise ValueError("Detector peak extraction clock authority differs")
    verify_record("detector peak timing", dict(reference["timing"], retention_role=reference["timing"].get("retention_role") or "required_evidence"), base_dir=base)
    timing_path = record_path(reference["timing"], base_dir=base)
    timing = _read(timing_path)
    pulse = timing[reference["field"]]
    if (timing.get("schema_version") != 1 or timing.get("role") != "native_electrode_timing"
            or isinstance(pulse, bool) or not isinstance(pulse, (int, float)) or not math.isfinite(pulse)):
        raise ValueError("Invalid common extraction pulse time")
    settings = AnalysisSettings(**contract["settings"])
    if (type(settings.grid_points) is not int or type(settings.standardized_grid_points) is not int
            or settings.grid_points < 3 or settings.standardized_grid_points < 3
            or not math.isfinite(settings.bandwidth_multiplier) or settings.bandwidth_multiplier <= 0
            or not 0 < settings.mode_threshold_fraction <= 1
            or not math.isfinite(settings.standardized_grid_min) or not math.isfinite(settings.standardized_grid_max)
            or settings.standardized_grid_min >= settings.standardized_grid_max):
        raise ValueError("Invalid detector peak numerical settings")
    return float(pulse)


def validate_measured_peak_source_reference(contract: dict[str, Any], base: Path, source: dict[str, Any],
                                            states: dict[int, dict[str, Any]]) -> float:
    """Check a common pulse against actual handoff clock/states before flight or analysis."""
    pulse = validate_measured_peak_analysis_contract(contract, base)
    if contract["common_time_reference"]["clock_epoch_id"] != source["clock_epoch_id"]:
        raise ValueError("Detector peak extraction clock authority differs")
    if not states or any(pulse > row["instrument_time_us"] for row in states.values()):
        raise ValueError("Invalid common extraction pulse time after measured handoff")
    return pulse



def project_recorded_events(merged_log: Path, destination: Path) -> None:
    # Full trajectories can be GB-scale; the established event analyzer should
    # receive only its own compact event/completion protocol, not dense states.
    with merged_log.open(encoding="utf-8-sig") as source, destination.open("w", encoding="utf-8", newline="\n") as target:
        for line in source:
            if line.startswith("MRTOF_EVENT ") or line.startswith("status,Fly completed."):
                target.write(line)





def read_prepared_joint_inputs(preparation: Path, *, verify) -> tuple[dict, Path, dict, dict, list[dict], dict]:
    def bound(record):
        verify("prepared diagnostic input", record, base_dir=preparation.parent)
        return record_path(record, base_dir=preparation.parent)

    prepared = _read(preparation)
    if prepared.get("schema_version") != 1 or prepared.get("role") != "mrtof_prepared_joint_trial":
        raise ValueError("Unsupported prepared joint-trial receipt")
    source_path = bound(prepared["source_receipt"])
    source, states, census, _ = read_measured_source(source_path)
    if (set(prepared["expected_particle_ids"]) != set(states)
            or len(prepared["expected_particle_ids"]) != len(states)
            or prepared["mother_particle_count"] != len(census)
            or prepared["solver_epoch_instrument_time_us"] != source["solver_epoch_instrument_time_us"]):
        raise ValueError("Prepared source ID/clock/mother census differs")
    contract_path = bound(prepared["trajectory_contract"])
    bound(prepared["operating_point"])
    contract = _read(contract_path)
    if contract["coordinate_system"]["frame_id"] != source["frame_id"]:
        raise ValueError("Diagnostic geometry and measured source frame differ")
    return prepared, source_path, source, states, census, contract




def write_loss_evidence(merged_log: Path, destination: Path, census: list[dict], source_receipt: dict, *, scientific_event_output=None, verify, record_file) -> dict:
    def bound(record, base):
        verify("prepared diagnostic input", record, base_dir=base)
        return record_path(record, base_dir=base)

    def write(path, value):
        path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")

    destination.mkdir()
    downstream = {int(row["particle_id"]) for row in census if row["downstream_status"] in {"loss", "timeout"}}
    upstream = {int(row["particle_id"]) for row in census if row["downstream_status"] == "not_transferred"}
    counts = {particle: 0 for particle in downstream | upstream}
    handles = {particle: (destination/f"particle_{particle:05d}.jsonl").open("w", encoding="utf-8") for particle in counts}
    sources = []
    try:
        if scientific_event_output is not None:
            for key in ("events_path","trajectory_path"):
                if not scientific_event_output.get(key): continue
                path=Path(scientific_event_output[key])
                for row_number,row in enumerate(iter_csv_rows(path,("ion",)),2):
                    particle=int(float(row["ion"]))
                    if particle in downstream:
                        handles[particle].write(json.dumps(dict(source=str(path),row_number=row_number,fields=row))+"\n")
                        counts[particle]+=1
        else:
            with merged_log.open(encoding="utf-8-sig") as source:
                for line_number, line in enumerate(source, 1):
                    match = re.search(r"\bion=(\d+)\b", line)
                    if match and int(match[1]) in downstream:
                        particle = int(match[1])
                        handles[particle].write(json.dumps(dict(source=str(merged_log), line_number=line_number, raw_line=line))+"\n")
                        counts[particle] += 1
        handoff_path = bound(source_receipt["inputs"]["handoff_receipt"], merged_log.parent)
        handoff = _read(handoff_path)
        component_path = bound(handoff["inputs"]["component_receipt"], handoff_path.parent)
        component = _read(component_path)
        upstream_run = Path(component["source_run"])
        manifest_path = bound(component["inputs"]["run_manifest.json"], component_path.parent)
        manifest = _read(manifest_path)
        records = [*manifest.get("inputs", {}).values(), *manifest.get("outputs", [])]
        for name in ("events.csv", "samples.csv"):
            path = upstream_run / "simion" / name
            matches = [r for r in records if record_path(r, base_dir=upstream_run) == path.resolve()]
            if not matches:
                raise ValueError("Upstream loss evidence is not manifest-bound: "+name)
            for record in matches:
                verify("upstream complete loss evidence", record, base_dir=upstream_run)
            sources.append({**matches[0], "path": str(path.resolve())})
            with path.open(encoding="utf-8-sig", newline="") as stream:
                header = next(csv.reader([stream.readline()]))
                particle_column = header.index("particle_id")
                for line_number, line in enumerate(stream, 2):
                    values = next(csv.reader([line]))
                    particle = int(values[particle_column])
                    if particle in upstream:
                        handles[particle].write(json.dumps(dict(source=str(path), line_number=line_number, raw_line=line, fields=dict(zip(header, values))))+"\n")
                        counts[particle] += 1
    finally:
        for handle in handles.values():
            handle.close()
    if any(counts[particle] == 0 for particle in counts):
        raise ValueError("A lost particle lacks complete raw evidence")
    result = dict(schema_version=1, role="mrtof_full_loss_evidence", downstream_lost_ids=sorted(downstream),
                  upstream_not_transferred_ids=sorted(upstream), raw_record_counts=counts,
                  upstream_sources=sources, merged_log=str(merged_log),
                  selection="all raw per-ion lines; no row sampling or terminal-only substitution",
                  files=[record_file(path) for path in sorted(destination.glob("*.jsonl"))])
    write(destination / "loss_evidence.json", result)
    return result




def read_design_reference(prepared: dict, base: Path, *, verify) -> dict:
    record = prepared.get("reference_materialization")
    if record is None:
        return dict(status="unavailable_no_bound_compatible_Mirror_Stripe_reference")
    verify("prepared diagnostic input", record, base_dir=base)
    value = _read(record_path(record, base_dir=base))
    pointers = {"p2_target_tangent_ratio": "target_low_field_tangent_ratio_vy_over_vz",
                "p2_target_signed_angle_deg": "target_nominal_injection_angle_degrees",
                "positive_turn_target_y_mm": "target_positive_mirror_turn_y_mm"}
    result = {key: float(value[source]) for key, source in pointers.items()}
    if not all(math.isfinite(number) for number in result.values()):
        raise ValueError("Nonfinite frozen Prism design target")
    section = value["p2_low_field_reference_section"]
    result["p2_aperture"] = section["transit_aperture_project_mm"]
    result["p2_plane_z_mm"] = section["reference_plane_project_z_mm"]
    return dict(result, status="frozen_reference_differences_only", source=record,
                acceptance="not_applied_to_N100__old_centre_thresholds_not_reused")


@contextmanager
def hold_historical_centroid_projection(manifest_record, target_record, contract_record, *,
        ancestor_manifest_records=(), writer_validator):
    """Hold an exact stopped centroid record graph for historical analysis only.

    This neither selects a current flight product nor admits retired PA assets.
    Every consumed native/source record must belong to one explicitly supplied
    stopped producer. Target and execution-contract authors remain explicit
    immutable small files, rather than fabricated historical Runs.
    """
    from contextlib import ExitStack
    from msplatform.io.manifest_records import guarded_input_records, validate_file_record
    with ExitStack() as held:
        owners=[];paths=set()
        for index,record in enumerate((manifest_record,*ancestor_manifest_records)):
            record=validate_file_record(record,'historical centroid producer')
            path=record_path(record).resolve(strict=True)
            if path in paths:raise ValueError('Historical centroid repeats a producer manifest')
            paths.add(path)
            identity=_read(path)
            owner=(identity.get('project'),identity.get('mode'))
            if owner==('instrument_assembly','prepared_joint'):
                guard=guard_historical_measured_flight
            elif index and owner==('dual_pressure_rectilinear_ion_processor','native_electrode_functional'):
                guard=guard_historical_joint_component
            else:raise ValueError('Historical centroid requires its exact stopped recorded producer')
            source=held.enter_context(guard(record,writer_validator=writer_validator))
            if index==0 and source.manifest.get('status')!='success':
                raise ValueError('Historical centroid projection requires its original successful N1 flight')
            owners.append(source)
        root=owners[0]
        def hold_record(record,label):
            value=validate_file_record(record,label)
            path=record_path(value,base_dir=root.root).resolve(strict=True)
            if path.suffix.lower() in {'.pa','.pa0','.mph'}:
                raise ValueError('Historical centroid metadata analysis does not open native field payloads')
            candidates=[]
            for source in owners:
                for name,item in source.manifest.get('inputs',{}).items():
                    if record_path(item,base_dir=source.root).resolve()==path:candidates.append((source,'input',name,item))
                for item in source.manifest.get('outputs',[]):
                    if record_path(item,base_dir=source.root).resolve()==path:candidates.append((source,'output',path.relative_to(source.root).as_posix(),item))
            if len(candidates)!=1:
                raise ValueError('Historical centroid reference lacks one explicitly stopped manifest binding: '+label)
            source,kind,name,bound=candidates[0]
            if (value['bytes']!=bound['bytes'] or value['sha256'].lower()!=bound['sha256'].lower()):
                raise ValueError('Historical centroid reference changed its recorded source: '+label)
            return Path((source.input(name) if kind=='input' else source.output(name))['path'])
        matches=[item for item in root.manifest.get('outputs',[]) if Path(item['path']).name=='controller_projection.json']
        if len(matches)!=1:raise ValueError('Historical N1 must bind exactly one controller projection')
        projection_path=hold_record(matches[0],'controller projection');projection=_read(projection_path)
        if projection.get('role')!='mrtof_measured_exit_centroid_controller_projection':
            raise ValueError('Historical centroid projection role differs')
        for name,record in projection['inputs'].items():hold_record(record,'projection '+name)
        preparation=_read(record_path(projection['inputs']['preparation'],base_dir=root.root))
        if (preparation.get('source_mode')!='centroid_probe' or preparation.get('launched_particle_count')!=1
                or preparation.get('mother_particle_count')!=1 or preparation.get('expected_particle_ids')!=[1]):
            raise ValueError('Historical controller projection is not its independent constructed N1')
        for name in ('source_receipt','field_binding','trajectory_contract'):
            hold_record(preparation[name],'preparation '+name)
        source=_read(record_path(preparation['source_receipt'],base_dir=root.root))
        for name,record in source['outputs'].items():hold_record(record,'probe output '+name)
        mother_path=hold_record(source['inputs']['mother_source_receipt'],'probe mother')
        mother=_read(mother_path)
        if 'prepared_source_receipt' in mother.get('inputs',{}):
            hold_record(mother['inputs']['prepared_source_receipt'],'original mother')
        authors=[validate_file_record(item,'explicit historical centroid author') for item in (target_record,contract_record)]
        if any(record_path(item).suffix.lower()!='.json' for item in authors):
            raise ValueError('Historical centroid authors must be explicit small JSON records')
        held.enter_context(guarded_input_records(authors))
        target_path=record_path(authors[0]).resolve(strict=True);contract_path=record_path(authors[1]).resolve(strict=True)
        target=_read(target_path)
        for name,record in target['inputs'].items():
            if name=='trajectory_contract':
                # This is the original explicit engineering author, never a
                # claim that an independently supplied document was simulated.
                author=validate_file_record(record,'target trajectory author')
                if record_path(author).suffix.lower()!='.json':
                    raise ValueError('Historical target trajectory author must be JSON metadata')
                held.enter_context(guarded_input_records((author,)))
            else:hold_record(record,'target '+name)
        yield dict(manifest_path=root.root/'run_manifest.json',target_path=target_path,
            contract_path=contract_path,projection=projection,projection_record=matches[0])


# Exact historical centroid schema decoding; not a current workpoint input.


def _load(path: Path, label: str) -> dict[str, Any]:
    try:
        value = read_joint_json(path)
    except (OSError, json.JSONDecodeError) as exc:
        raise ModelContractError(f"{label} is unreadable: {path}") from exc
    if not isinstance(value, dict):
        raise ModelContractError(f"{label} must be a JSON object")
    return value


def load_measured_centroid_closure_target(path: Path, source_receipt_path: Path,
                                         contract_path: Path) -> dict[str, Any]:
    """Import the explicit audited target; never synthesize an old OA target."""
    from msplatform.contracts.particle_state import DERIVED_RELATIVE_TOLERANCE, DERIVED_ABSOLUTE_TOLERANCE
    from msplatform.components.multi_reflection_tof.dual_stripe_l0 import resolve_converging_prism_target
    target = _load(path, "measured centroid closure target")
    required = {"schema_version", "role", "inputs", "source_energy_ledger", "prism_handoff_target",
                "target_positive_mirror_turn_y_mm", "target_low_field_tangent_ratio_vy_over_vz",
                "target_slow_turn_y_mm", "target_k", "qualification"}
    if (set(target) != required or target["schema_version"] != 1
            or target["role"] != "mrtof_measured_centroid_closure_target_authority"
            or set(target["inputs"]) != {"interface_energy_field_audit", "trajectory_contract", "mother_source_receipt"}):
        raise ModelContractError("Measured centroid target schema differs")
    for key, record in target["inputs"].items():
        verify_record(key, record)
    if file_sha256(contract_path).lower() != target["inputs"]["trajectory_contract"]["sha256"].lower():
        # The author's original bytes remain authoritative. Execution budget is
        # independent of the target; every other JSON field must remain exact.
        assert_bounded_controller_resume(
            _load(Path(target["inputs"]["trajectory_contract"]["path"]), "target author trajectory contract"),
            _load(contract_path, "current execution contract"), None, budget_only=True)
    source = _load(source_receipt_path, "constructed probe source")
    if source.get("role") != "mrtof_measured_exit_centroid_probe_source" or source.get("counts") != dict(source=1,transferred=1,not_transferred=0):
        raise ModelContractError("Measured closure requires the independent constructed probe")
    mother_record = source["inputs"]["mother_source_receipt"]
    verify_record("probe mother receipt",mother_record)
    mother = _load(Path(mother_record["path"]),"probe mother receipt")
    original = mother.get("inputs",{}).get("prepared_source_receipt",mother_record)
    verify_record("original mother receipt",original)
    expected = target["inputs"]["mother_source_receipt"]
    if original["sha256"].lower() != expected["sha256"].lower():
        raise ModelContractError("Measured closure target names a different mother source")
    original_mother = _load(Path(original["path"]),"original measured population")
    for name in ("component_particle_state", "source_census"):
        if mother["outputs"][name]["sha256"].lower() != original_mother["outputs"][name]["sha256"].lower():
            raise ModelContractError("Probe mother canonical population differs from target")
    ledger = target["source_energy_ledger"]
    ledger_keys = {"mean_particle_kinetic_energy_ev_per_q", "kinetic_energy_of_mean_velocity_ev_per_q",
                   "centroid_joint_phi_v", "centroid_joint_hamiltonian_ev_per_q"}
    if not isinstance(ledger,Mapping) or set(ledger) != ledger_keys:
        raise ModelContractError("Measured centroid source energy ledger differs")
    ledger = {key:_finite(value,key) for key,value in ledger.items()}
    close = lambda a,b: math.isclose(a,b,rel_tol=DERIVED_RELATIVE_TOLERANCE,abs_tol=DERIVED_ABSOLUTE_TOLERANCE)
    charge = abs(_finite(source["charge_state"],"probe charge"))
    if (not close(ledger["mean_particle_kinetic_energy_ev_per_q"],source["mean_particle_kinetic_energy_eV"]/charge)
            or not close(ledger["kinetic_energy_of_mean_velocity_ev_per_q"],source["centroid_kinetic_energy_eV"]/charge)
            or not close(ledger["centroid_joint_hamiltonian_ev_per_q"],
                         ledger["kinetic_energy_of_mean_velocity_ev_per_q"]+ledger["centroid_joint_phi_v"])):
        raise ModelContractError("Measured target K, mean(K), or Hamiltonian ledger differs")
    resolved = target["prism_handoff_target"]
    authored_keys = ("mode", "axial_energy_per_charge_v", "mirror_axial_width_w_mm",
                     "slow_energy_reference_per_charge_v", "total_energy_reference_per_charge_v",
                     "clean_reference_slow_energy_per_charge_v")
    contract = copy.deepcopy(_load(contract_path,"measured trajectory contract"))
    contract["prism_transport"]["handoff_target"] = {key:resolved[key] for key in authored_keys}
    # This target resolver consumes only the already-frozen MR tilt and slot
    # bridges. Resolving an unrelated OA assembly would require launch geometry
    # and is not part of measured-source action target validation.
    bridges=contract["dual_stripe"]["beam_slot_y_bridges_mm"]
    model_geometry=dict(mirror_convergence_transform=contract["mirror"]["convergence_transform"],
        metadata=dict(ion_foil_slot_bridge_from_min_y_mm=bridges["from_min_y_mm"],
                      ion_foil_slot_bridge_from_max_y_mm=bridges["from_max_y_mm"]))
    recomputed=resolve_converging_prism_target(contract,model_geometry)
    if recomputed != resolved:
        raise ModelContractError("Measured target differs from the existing resolved L0 target/tolerance authority")
    # The source Hamiltonian alone does not specify clean-plane K, Ex or Ey.
    # Reference energy/angle must be authored from the acquired clean state and
    # its actual potential; no Phi=0 or Ez=H substitution is permitted here.
    if _finite(target["target_low_field_tangent_ratio_vy_over_vz"],"target tangent") <= 0:
        raise ModelContractError("Measured target reference tangent must be positive")
    for key in ("target_positive_mirror_turn_y_mm", "target_slow_turn_y_mm", "target_k"):
        _finite(target[key],key)
    return target


@contextmanager
def analyze_historical_centroid_trial(
    manifest_record: Mapping[str, Any], target_record: Mapping[str, Any],
    contract_record: Mapping[str, Any], *,
    ancestor_manifest_records: tuple[Mapping[str, Any], ...] = (),
    writer_validator: Callable[..., None],
) -> Iterator[dict[str, Any]]:
    """Read-only historical N1 metrics; no current controller or native entry.

    The returned context must stay open for every consumer. This decoder only
    admits frozen historical evidence; current workpoint actions do not call it.
    """
    with hold_historical_centroid_projection(manifest_record,target_record,contract_record,
            ancestor_manifest_records=ancestor_manifest_records,
            writer_validator=writer_validator) as selected:
        manifest_path,target_path,contract_path=(selected[key] for key in ('manifest_path','target_path','contract_path'))
        manifest = _load(manifest_path,"measured joint child manifest")
        if (manifest.get("status") != "success" or manifest.get("mode") != "prepared_joint"
                or manifest.get("project") != "instrument_assembly"):
            raise ModelContractError("Prepared controller requires a published successful measured joint N1")
        records = [record for record in manifest["outputs"] if Path(record["path"]).name == "controller_projection.json"]
        if len(records) != 1:
            raise ModelContractError("Prepared child must bind exactly one controller projection")
        verify_record("measured child projection",records[0])
        projection = _load(Path(records[0]["path"]),"measured child projection")
        if projection.get("role") != "mrtof_measured_exit_centroid_controller_projection":
            raise ModelContractError("Prepared child projection role differs")
        for key,record in projection["inputs"].items():
            verify_record(key,record)
        preparation = _load(Path(projection["inputs"]["preparation"]["path"]),"measured child preparation")
        if (preparation.get("source_mode") != "centroid_probe" or preparation.get("launched_particle_count") != 1
                or preparation.get("mother_particle_count") != 1 or preparation.get("expected_particle_ids") != [1]):
            raise ModelContractError("Prepared controller cannot consume the full mother population as an N1 probe")
        for key in ("source_receipt", "field_binding", "trajectory_contract"):
            verify_record(key,preparation[key])
        source_path = Path(preparation["source_receipt"]["path"])
        target = load_measured_centroid_closure_target(target_path,source_path,contract_path)
        scientific_contract = target["inputs"]["trajectory_contract"]
        scientific_document = _load(Path(scientific_contract["path"]), "target author trajectory contract")
        actual_contract = file_record(contract_path)
        budget_change = None
        if actual_contract["sha256"].lower() != scientific_contract["sha256"].lower():
            budget_change = assert_bounded_controller_resume(scientific_document,
                _load(contract_path, "current execution contract"), None, budget_only=True)
        recorded_contract = preparation["trajectory_contract"]
        if recorded_contract["sha256"].lower() != scientific_contract["sha256"].lower():
            assert_bounded_controller_resume(scientific_document,
                _load(Path(recorded_contract["path"]), "recorded trial execution contract"), None, budget_only=True)
        provenance = dict(target_author_trajectory_contract=copy.deepcopy(scientific_contract),
            consumed_execution_contract=actual_contract, recorded_trial_execution_contract=copy.deepcopy(recorded_contract),
            execution_budget_change=budget_change)
        source = _load(source_path,"constructed probe receipt")
        if projection["inputs"]["source_receipt"] != preparation["source_receipt"]:
            raise ModelContractError("Published probe source differs from prepared source authority")
        for key,record in source["outputs"].items():
            verify_record(key,record)
        observation,materialization = copy.deepcopy(projection["observation"]),copy.deepcopy(projection["materialization"])
        from msplatform.contracts.particle_state import load_component_particle_state_csv
        canonical=Path(source["outputs"]["component_particle_state"]["path"])
        rows=load_component_particle_state_csv(canonical).rows
        if len(rows)!=1 or rows[0]["particle_id"]!=1 or rows[0]["state_event"]!="constructed_measured_exit_centroid":
            raise ModelContractError("Prepared source is not the independent constructed centroid")
        row=rows[0]
        primary=materialization["source_center_state"]
        if (list(primary["position_mm"]) != [row[f"position_{a}_mm"] for a in "xyz"]
                or list(primary["velocity_mm_per_us"]) != [row[f"velocity_{a}_m_s"]/1000 for a in "xyz"]
                or primary["instrument_time_us"] != row["instrument_time_us"]
                or row["clock_epoch_id"] != source["clock_epoch_id"]):
            raise ModelContractError("Measured stage source 6D or canonical clock differs")
        field=projection.get("field_authority_projection",{})
        if (field.get("role") != "mrtof_measured_centroid_live_field_projection" or field.get("schema_version") != 1
                or field.get("binding_record") != preparation["field_binding"]):
            raise ModelContractError("Prepared child lacks its manifest-bound live-field lightweight projection")
        binding=field["normalized_binding"]
        values = binding["authority"]["analyzer_electrode_voltages_v"]
        ip_values=sorted([item for item in binding["authority"]["component_voltages_v"] if item["component_namespace"]=="ion_processor"],
                         key=lambda item:item["component_electrode_id"])
        if (values != field["analyzer_electrode_voltages_v"] or ip_values != field["ion_processor_component_voltages_v15"]
                or field["native_operator"] != projection["frozen_problem"]["static_field_problem"]):
            raise ModelContractError("Prepared lightweight actual voltage/operator projections differ")
        if (materialization["prism_voltages_v"] != [values[15],values[16]]
                or materialization["stripe_biases_v"] != [values[10],values[12]]
                or observation["prism_voltages_v"] != materialization["prism_voltages_v"]):
            raise ModelContractError("Prepared observation P/S voltages differ from actual bound field")
        materialization.update({key:copy.deepcopy(target[key]) for key in (
            "prism_handoff_target","target_positive_mirror_turn_y_mm","target_low_field_tangent_ratio_vy_over_vz","target_slow_turn_y_mm")})
        from msplatform.components.multi_reflection_tof.prism_handoff import ProjectPhaseSpaceState
        from msplatform.assembly.models.oa_mr_observations import _bunch_center_prism_handoff_validation, _bunch_center_stripe_stage_validation, _bunch_center_workpoint_validation, _termination_diagnostic, _static_return_diagnostic
        from msplatform.analysis.mr_event_analysis import summarize_events
        materialization.update(particle_mass_th=source["mass_amu"],charge_state=source["charge_state"],
                               target_drift_period_ratio=target["target_k"])
        primary=materialization["source_center_state"]
        source_state=ProjectPhaseSpaceState(tuple(primary["position_mm"]),tuple(primary["velocity_mm_per_us"]))
        events=observation["events"]
        p_stage=_bunch_center_prism_handoff_validation(events,materialization,source_state=source_state)
        s_stage=_bunch_center_stripe_stage_validation(events,materialization,source_state=source_state)
        whole=_bunch_center_workpoint_validation(events,materialization,source_state=source_state)
        integrity=summarize_events(events,target["target_k"],reported_splat_count=1,expected_particle_ids=(1,),completion_count=1)
        termination=_termination_diagnostic(events)
        returned=_static_return_diagnostic(events,target["target_k"])
        observation.update(center_particle_prism_handoff_validation=p_stage,center_particle_stripe_stage_validation=s_stage,
            center_particle_workpoint_validation=whole,cohort_analysis=integrity,termination_diagnostic=termination,
            static_return_diagnostic=returned,extraction_diagnostic=returned,
            residuals=s_stage.get("residuals",p_stage.get("residuals",{})),
            qualification="measured_centroid_candidate_original_staged_workflow__not_N100_qualification")
        if whole.get("status")=="observed" and integrity["event_integrity_passed"] and returned["event_contract_ok"]:
            observation.update(status="full_drift_observed",return_topology="exact_target_k_phase_return",
                               fractional_k=returned.get("fractional_k"))
        else:
            observation["status"]="measured_centroid_observation_incomplete"
        center=copy.deepcopy(projection["frozen_problem"]["source_center_projection"])
        center["mother_source_receipt"]={key:target["inputs"]["mother_source_receipt"][key] for key in ("bytes","sha256")}
        center["probe_source_receipt"]={"role":source["role"],"canonical_sha256":source["outputs"]["component_particle_state"]["sha256"]}
        frozen=dict(source_center_projection=center,targets={key:target[key] for key in (
            "target_positive_mirror_turn_y_mm","target_low_field_tangent_ratio_vy_over_vz","target_slow_turn_y_mm","target_k")},
            prism_handoff_target=target["prism_handoff_target"],static_field_problem=field["native_operator"],
            selected_axial_energy_per_charge_v=target["prism_handoff_target"]["axial_energy_per_charge_v"],
            inputs=dict(closure_target_sha256=file_sha256(target_path),trajectory_contract_sha256=scientific_contract["sha256"]))
        materialization["controller_contract_provenance"] = provenance
        yield dict(manifest=str(manifest_path),observation=observation,materialization=materialization,
                    voltages_v=[*materialization["stripe_biases_v"],*materialization["prism_voltages_v"]],
                    frozen_problem=frozen,consumer_projection=dict(records={"measured_projection":records[0]}))

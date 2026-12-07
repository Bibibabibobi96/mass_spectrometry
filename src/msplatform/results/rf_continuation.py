"""Read RF continuation lineage from terminal owner records."""
from __future__ import annotations

from pathlib import Path
import json
from dataclasses import dataclass
from msplatform.io.file_identity import file_sha256

from msplatform.io.manifest_records import record_path, require_completed_terminal_publication, verify_record
from msplatform.io.strict_json import load_json_object
from msplatform.io.rf_transport_observations import TRANSPORT_TABLE_FORMAT, uses_canonical_transport_tables


def read_rf_ancestry(predecessor: Path, project: str, mode: str = "resolved_design_transport", *,
                     record_verifier) -> list[Path]:
    """Follow only manifest-bound predecessors with the caller's actual verifier.

    The verifier preserves the current owner's exact size/hash/retention read policy.
    This reader admits no execution, searches no alternate run, and rewrites nothing.
    """
    current, chain = predecessor.resolve(strict=True), []
    while True:
        if current in chain:
            raise ValueError("RF continuation ancestry contains a cycle")
        chain.append(current)
        manifest_path = current / "run_manifest.json"
        require_completed_terminal_publication(manifest_path)
        manifest = load_json_object(manifest_path)
        if (manifest.get("project") != project or manifest.get("mode") != mode
                or manifest.get("run_id") != current.name or manifest.get("status") not in {"success", "failed", "interrupted"}):
            raise ValueError("RF continuation ancestor is not a terminal owner run")
        inputs = manifest.get("inputs", {})
        plan_record = inputs.get("continuation_plan")
        parent_record = inputs.get("continuation_predecessor_manifest")
        if not plan_record and not parent_record:
            return chain
        if not plan_record or not parent_record:
            raise ValueError("RF continuation provenance is incomplete")
        record_verifier("RF continuation plan", plan_record, base_dir=current)
        record_verifier("RF continuation parent", parent_record, base_dir=current)
        plan = load_json_object(record_path(plan_record, base_dir=current))
        parent = record_path(parent_record, base_dir=current)
        if (parent.name != "run_manifest.json" or plan.get("role") != "simion_whole_unit_replay_plan"
                or plan.get("status") != "ready" or str(parent.parent) != plan["predecessor"]["run_dir"]
                or str(parent_record["sha256"]).upper() != str(plan["predecessor"]["manifest_sha256"]).upper()):
            raise ValueError("RF continuation parent binding differs")
        current = parent.parent.resolve(strict=True)


RF_SOURCE_CODE=frozenset({
    'src/msplatform/applications/rf_simion_source.py',
    'src/msplatform/adapters/simion/rf_source_projection.py',
    'src/msplatform/adapters/simion/rf_ion11_source.py',
    'src/msplatform/components/rf_multipole/source_validation.py',
    'src/msplatform/components/rf_multipole/interface_geometry.py',
    'src/msplatform/adapters/simion/particle_source_wire.py',
    'src/msplatform/contracts/particle_physics.py',
})
_RF_ARCHIVED_SOURCE='src/msplatform/backends/simion/rf_particle_source.py'
_RF_ARCHIVED_CODE_ALIASES={
    'src/msplatform/backends/simion/resources/simion_transport.lua':'src/msplatform/adapters/simion/resources/simion_transport.lua',
    'projects/rf_multipole_ion_optics/runtime/simion_particle_source.py':_RF_ARCHIVED_SOURCE,
    'projects/rf_multipole_ion_optics/core/interface_geometry.py':'src/msplatform/components/rf_multipole/interface_geometry.py',
    'projects/rf_multipole_ion_optics/simion/simion_transport.lua':'src/msplatform/adapters/simion/resources/simion_transport.lua',
}


@dataclass(frozen=True)
class RFContinuationUnit:
    """One original partition member and its declared original terminal evidence."""
    key: str
    terminal_outputs: tuple[Path,...]
    is_complete: bool
    required_names: tuple[str,...]


@dataclass(frozen=True)
class RFContinuationSource:
    """Read-only RF projection; the execution replay planner owns the new plan."""
    ancestry: tuple[Path,...]
    batch_plan: dict
    inherited_units: dict
    units: tuple[RFContinuationUnit,...]


def read(path: Path) -> dict:
    return load_json_object(path)


def read_rf_predecessor_configuration(path: Path) -> dict:
    """Decode only explicit original schema1 archive or current sealed schema2.

    This is metadata inspection, not an old execution selector. The enclosing
    caller verifies the exact published configuration record before decoding.
    No archive bytes, schema versions or source identities are rewritten.
    """
    value=read(path)
    if type(value.get('schema_version')) is not int or value['schema_version'] not in {1,2}:
        raise ValueError('RF predecessor configuration version differs')
    return value


def rf_source_inventory_projection(inventory: dict, *, archived: bool) -> dict[str,str]:
    """Read exact historical source identities without mapping to new implementation bytes."""
    result={}
    for row in inventory['files']:
        original=row['path']
        if not archived and (original in _RF_ARCHIVED_CODE_ALIASES or original==_RF_ARCHIVED_SOURCE):
            raise ValueError('RF current SIMION batch source code differs: archived source alias')
        path=_RF_ARCHIVED_CODE_ALIASES.get(original,original) if archived else original
        if path not in RF_SOURCE_CODE and path not in {
                _RF_ARCHIVED_SOURCE,'src/msplatform/adapters/simion/resources/simion_transport.lua'}:
            continue
        if path in result and result[path]!=row['sha256']:
            raise ValueError('RF SIMION batch source code differs: conflicting original identities')
        result[path]=row['sha256']
    return result


def rf_terminal_names(case: str,index: int,batch_count: int,retention: str,
        mechanical: bool,output_layout: str) -> tuple[str,...]:
    """Resolve the writer's exact finite/prepared terminal products for one unit."""
    suffix='' if batch_count==1 else f'__batch_{index:02d}'
    required=(["simion_stdout.txt",f"particle_state{suffix}.parquet",f"solver_summary{suffix}.json"]
        if output_layout=='prepared' else
        [f"simion_stdout__fly__{case}__batch_{index}.txt",f"particle_states__{case}{suffix}.parquet",f"simion_summary__{case}{suffix}.json"])
    if mechanical:required.append(f'mechanical_exit_states__{case}{suffix}.parquet')
    if retention!='compact':
        required.append(f'trajectory_samples{suffix}.parquet' if output_layout=='prepared' else f'trajectory_samples__{case}{suffix}.parquet')
    return tuple(required)


def read_rf_continuation_source(run: Path, predecessor: Path, cases: list[str], retention: str,
        mechanical: bool, input_names: list[str]|None=None, output_layout: str='finite', *,
        current_configuration: dict | None = None) -> RFContinuationSource:
    """Project original RF source/cases/layout and whole-batch completion facts.

    Both prepared and finite readers preserve the original partition. Missing
    evidence stays incomplete; only the common replay owner may authenticate and
    reuse terminal bytes. Neither a field nor a native process is reconstructed.
    """
    run, predecessor = run.resolve(), predecessor.resolve(strict=True)
    if run == predecessor:
        raise ValueError("RF continuation requires a new run")
    current = read(run / "run_config.json") if current_configuration is None else current_configuration
    if type(current.get('schema_version')) is not int or current['schema_version']!=2:
        raise ValueError('current RF continuation writes require the managed schema2 run configuration')
    if current.get('run_id')!=run.name:
        raise ValueError('RF continuation current run identity differs')
    if (not isinstance(cases,list) or not cases or len(cases)!=len(set(cases))
            or any(not isinstance(case,str) or not case for case in cases)
            or type(mechanical) is not bool or not isinstance(retention,str) or not retention
            or output_layout not in {'finite','prepared'}
            or input_names is not None and (not isinstance(input_names,list) or not input_names
                or any(not isinstance(name,str) or not name for name in input_names))):
        raise ValueError('RF continuation case, retention or output projection differs')
    chain = read_rf_ancestry(predecessor, current["project"], current["mode"], record_verifier=verify_record)
    manifest = read(predecessor / "run_manifest.json")
    verify_record("RF predecessor configuration", manifest["run_config"], base_dir=predecessor)
    previous = read_rf_predecessor_configuration(predecessor / "run_config.json")
    if any(previous.get(key)!=manifest.get(key) for key in ('run_id','project','mode')):
        raise ValueError('RF predecessor original configuration identity differs')
    if previous['schema_version'] != 2:
        raise ValueError('RF historical configuration is read-only and cannot supply new replay units')
    if not uses_canonical_transport_tables(current) or not uses_canonical_transport_tables(previous):
        raise ValueError("RF predecessor transport table format differs; retired tables cannot continue a current run")
    if previous.get("parameters", {}).get("case_set") != current.get("parameters", {}).get("case_set"):
        raise ValueError("RF predecessor case set differs")
    records, inputs = manifest.get("inputs", {}), current.get("inputs", {})
    names = list(input_names) if input_names is not None else ["multipole_resolved_design", "particle_source", "solver_numerics", "simion_grid_audit",
             "simion_gem", "simion_fly2", "simion_source_states", "simion_rf_drive_kernel",
             "clock_authority", "instrument_epoch", "simion_layout_template_iob", "simion_layout_template_con"]
    if mechanical:
        names.extend(["mechanical_exit_interface", "mechanical_exit_observation"])
    elif any(name in records for name in ("mechanical_exit_interface", "mechanical_exit_observation")):
        raise ValueError("RF predecessor mechanical exit mode differs")
    for name in names:
        old, new = records.get(name), inputs.get(name)
        if not isinstance(old, dict) or not old.get("exists") or not isinstance(new, str):
            raise ValueError(f"RF predecessor lacks Fly identity: {name}")
        provenance = current.get("provenance", {})
        layout = provenance.get("simion_layout_template", {})
        existing = {"particle_source": provenance.get("particle_source_sha256"),
                    "simion_layout_template_iob": layout.get("iob_sha256"),
                    "simion_layout_template_con": layout.get("con_sha256")}
        digest = existing.get(name) or file_sha256(Path(new))
        if str(digest).upper() != str(old.get("sha256", "")).upper():
            raise ValueError(f"RF predecessor Fly identity differs: {name}")
    def frozen(name: str) -> dict:
        record = records.get(name)
        if not isinstance(record, dict):
            raise ValueError(f"RF predecessor lacks {name}")
        verify_record(name, record, base_dir=predecessor)
        return read(record_path(record, base_dir=predecessor))
    old_basis = frozen("simion_pa_basis_identity") if input_names is None else {}
    new_basis = read(Path(inputs["simion_pa_basis_identity"])) if input_names is None else {}
    # The existing cache key includes the entire runner source. Fly is instead
    # bound to the frozen physical case projection and the native program.
    old_basis.pop("builder_identity", None)
    new_basis.pop("builder_identity", None)
    if old_basis != new_basis:
        raise ValueError("RF predecessor PA basis differs")
    old_fly = frozen("simion_fly_physics")
    new_fly = read(Path(inputs["simion_fly_physics"]))
    for document in (old_fly, new_fly):
        declared_cases = document.get("cases")
        if not isinstance(declared_cases, dict) or any(case not in declared_cases for case in cases):
            raise ValueError("RF predecessor simion_fly_physics case projection differs")
        document["cases"] = {case: declared_cases[case] for case in cases}
    if (old_fly.get("role") != "multipole_simion_fly_physics"
            or json.dumps(old_fly, sort_keys=True, allow_nan=False) != json.dumps(new_fly, sort_keys=True, allow_nan=False)):
        raise ValueError("RF predecessor simion_fly_physics differs")
    old_inventory = frozen("code_inventory") if input_names is None else {"files": []}
    new_inventory = read(Path(inputs["code_inventory"])) if input_names is None else {"files": []}
    old_code = rf_source_inventory_projection(old_inventory, archived=False)
    new_code = rf_source_inventory_projection(new_inventory, archived=False)
    if input_names is None and (not RF_SOURCE_CODE <= old_code.keys() or not RF_SOURCE_CODE <= new_code.keys() or old_code != new_code):
        raise ValueError("RF predecessor SIMION physics or batch source code differs")
    partition = frozen("simion_execution_batch_plan")
    batches = partition.get("batches")
    if (not isinstance(batches, list) or not batches
            or type(partition.get("batch_count")) is not int
            or type(partition.get("particle_count")) is not int
            or partition["batch_count"] != len(batches)):
        raise ValueError("RF predecessor partition differs")
    next_id = 1
    for index, batch in enumerate(batches, 1):
        if (any(type(batch.get(key)) is not int for key in ("index","particle_id_min","particle_id_max","simion_particle_id_offset"))
                or batch.get("index") != index or batch.get("particle_id_min") != next_id
                or batch.get("particle_id_max", 0) < next_id or batch.get("simion_particle_id_offset") != next_id - 1):
            raise ValueError("RF predecessor population partition differs")
        next_id = batch["particle_id_max"] + 1
    if next_id - 1 != partition.get("particle_count"):
        raise ValueError("RF predecessor population does not close")
    inherited = {}
    if records.get("continuation_plan"):
        inherited = {item["key"]: item for item in frozen("continuation_plan")["units"] if item["action"] == "reuse"}
    units = []
    for case in cases:
        for batch in batches:
            index = batch["index"]
            receipt = Path("results") / f"simion_batch_completion__{case}__batch_{index:02d}.json"
            paths = [receipt]
            required=rf_terminal_names(case,index,len(batches),retention,mechanical,output_layout)
            complete = (predecessor / receipt).is_file()
            if complete:
                fact = read(predecessor / receipt)
                if (type(fact.get("schema_version")) is not int or fact.get("schema_version") != 2
                              or fact.get("state_format") != TRANSPORT_TABLE_FORMAT):
                    raise ValueError("RF typed batch receipt format differs")
                if (any(type(fact.get(key)) is not int for key in ("batch_index","particle_id_min","particle_id_max","particle_count"))
                        or fact.get("role") != "multipole_simion_completed_batch" or fact.get("case") != case
                        or fact.get("batch_index") != index or fact.get("particle_id_min") != batch["particle_id_min"]
                        or fact.get("particle_id_max") != batch["particle_id_max"]
                        or fact.get("particle_count") != batch["particle_id_max"] - batch["particle_id_min"] + 1):
                    raise ValueError("RF batch receipt identity differs")
                declared = fact.get("outputs")
                if not isinstance(declared, list):
                    raise ValueError("RF batch receipt outputs differ")
                by_name = {Path(item).name: item for item in declared}
                if len(by_name) != len(declared):
                    raise ValueError("RF batch receipt has duplicate names")
                if not set(required) <= set(by_name):
                    complete = False
                else:
                    for name in required:
                        path = Path(by_name[name])
                        if path.is_absolute() or ".." in path.parts:
                            raise ValueError("RF receipt output escapes its owner")
                        paths.append(path)
                    complete = all((predecessor / path).is_file() for path in paths)
            units.append(RFContinuationUnit(f"{case}.batch_{index:02d}", tuple(paths), complete,(receipt.name,*required)))
    return RFContinuationSource(tuple(chain),partition,inherited,tuple(units))

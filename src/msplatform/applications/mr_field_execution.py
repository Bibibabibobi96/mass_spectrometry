"""Execute one explicitly selected MR field provider in the active Store scope."""
from __future__ import annotations

from functools import partial
from contextlib import ExitStack, contextmanager
from datetime import datetime
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal, Mapping, TYPE_CHECKING
import csv
import json
import math
from decimal import Decimal
import os
import re
import time

from msplatform.applications.mr_condition_sources import MIRROR_GEOMETRY_INPUTS, physical_sample_axis
from msplatform.execution import powershell_action as _powershell
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import current_managed_native_store, run_managed_stage
from msplatform.io.file_identity import guarded_file_identity, publish_new_file
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore
from msplatform.io.strict_json import load_json_object


if TYPE_CHECKING:
    from msplatform.applications.mr_operating_point import Workpoint
    from msplatform.inputs.mr_operations import MrOperatingPointRequest


_MIRROR_RESPONSE_EXPORTER = 'adapters/simion/resources/export_mirror_response_basis.lua'

# Continuous Fly retains repeated crossings after the first in/out pair.
# Leave room for those records; a cap marker still fails collection.
_DEFAULT_PRISM_PLANE_RECORDS = 32

_CROP_COLUMNS = (
    "stage", "kind", "index", "x_grid", "y_grid", "z_grid", "node_potential_v",
    "electrode", "potential_vc_v", "ex_v_per_mm", "ey_v_per_mm", "ez_v_per_mm",
    "surface_x", "surface_y", "surface_z",
)


def _validate_mirror_sampling_scope(sampling_plan, model, grid):
    """Require the frozen axis and full requested physical sample extent."""
    expected = {'schema_version', 'role', 'source_request', 'axis_y_mm', 'x_grid', 'z_grid', 'regional_ownership'}
    if (not isinstance(sampling_plan, Mapping) or set(sampling_plan) != expected
            or type(sampling_plan['schema_version']) is not int or sampling_plan['schema_version'] != 2
            or sampling_plan['role'] != 'mr_mirror_response_sampling_plan'):
        raise ValueError('Mirror sampling requires its closed explicit regional plan')
    spans = sampling_plan['regional_ownership']
    if (not isinstance(spans, list) or not spans
            or any(not isinstance(row, dict) or set(row) != {'level_label', 'count'}
                   or not isinstance(row['level_label'], str) or not row['level_label']
                   or type(row['count']) is not int or row['count'] < 3 for row in spans)):
        raise ValueError('Mirror sampling requires explicit ordered regional ownership')
    axis = model['mirror']['theory_requirements']['real_3d_l0_voltage_family_profile']['axis_probe_y_mm']
    width = model['mirror']['beam_slot_width_mm']
    if (type(sampling_plan['axis_y_mm']) not in (int, float)
            or not math.isfinite(sampling_plan['axis_y_mm']) or sampling_plan['axis_y_mm'] != axis
            or type(width) not in (int, float) or not math.isfinite(width) or width <= 0):
        raise ValueError('Mirror sampling axis or frozen beam slot differs')
    x0, dx, nx = physical_sample_axis(sampling_plan["x_grid"])
    z0, dz, nz = physical_sample_axis(sampling_plan["z_grid"])
    x1, z1 = x0 + dx * (nx - 1), z0 + dz * (nz - 1)
    bx0, by0, bz0, bx1, by1, bz1 = map(lambda value: Decimal(str(value)), grid["box_mm"])
    half_width = Decimal(str(width)) / 2
    if (bx0 != 0 or not by0 <= Decimal(str(axis)) <= by1
            or x0 != -half_width or x1 != half_width or x1 > bx1
            or not bz0 <= z0 < z1 <= bz1):
        raise ValueError("Mirror samples must cover the exact slot and declared parent z extent")
    if (-x0) % dx != 0:
        raise ValueError("Mirror sample x grid must include the x=0 axis")
    if sum(row["count"] for row in spans) != nz:
        raise ValueError("Mirror sampling regional ownership must cover its exact authored z lattice")


def _mirror_regional_segments(members, sampling_plan, expected):
    """Project a declared physical sampling lattice onto the current PA owners."""
    from itertools import groupby

    reference = members['B']
    parent = reference['parent']['grid']
    windows = reference['refinement_windows']
    levels = {'parent': parent, **{window['level_label']: window['grid'] for window in windows}}
    # All four responses must sample the same geometry/priority, not merely
    # have equally-sized arrays whose rows happen to line up.
    signature = [(row['level_label'], row['parent_label'], row['active_box_mm'], row['grid']) for row in windows]
    if not windows or len(levels) != len(windows) + 1:
        raise ValueError('Regional mirror sample requires distinct ordered window levels')
    for member in members.values():
        if (member['parent']['grid'] != parent or signature != [
                (row['level_label'], row['parent_label'], row['active_box_mm'], row['grid'])
                for row in member['refinement_windows']]):
            raise ValueError('Mirror response regional grids or priority differ')
    dec = lambda value: Decimal(str(value))
    def sequence(name):
        start, step, count = physical_sample_axis(sampling_plan[name])
        return [start + step * i for i in range(count)]
    xs, zs, y = sequence("x_grid"), sequence("z_grid"), dec(sampling_plan["axis_y_mm"])
    boxes = [(row['level_label'],tuple(tuple(map(dec,edge)) for edge in row['active_box_mm'])) for row in windows]
    def owner(x,z):
        for label,box in boxes:
            if all(lo <= point <= hi for point,(lo,hi) in zip((x,y,z),box,strict=True)):
                return label  # The same inclusive first-match rule as field evaluation.
        return 'parent'
    owners = []
    for z in zs:
        labels = {owner(x,z) for x in xs}
        if len(labels) != 1:
            raise ValueError('Mirror sampling row crosses multiple regional PA owners')
        owners.append(labels.pop())
    spans = [(label,len(tuple(rows))) for label,rows in groupby(owners)]
    if expected is not None and expected != [dict(level_label=label, count=count) for label,count in spans]:
        raise ValueError('Mirror sampling ownership differs from the explicitly declared seam nodes')
    def local_indices(coords, grid, axis):
        lo, delta = dec(grid['origin_mm'][axis]),dec(grid['pitch_mm'][axis])
        values = [(x-lo)/delta for x in coords]
        if any(i != i.to_integral_value() for i in values):
            raise ValueError('Mirror regional sample is not a native grid node')
        return [int(i) for i in values]
    def index_range(coords, grid, axis):
        values=local_indices(coords,grid,axis)
        step=values[1]-values[0]
        if step <= 0 or any(b-a != step for a,b in zip(values,values[1:])):
            raise ValueError('Mirror regional sample does not have a fixed native stride')
        return dict(start=values[0],step=step,count=len(values))
    result, offset = [], 0
    for label,count in spans:
        grid=levels[label]
        if count < 3 or grid['origin_mm'][0] != 0 or grid['symmetry'] != 'x':
            raise ValueError('Mirror regional sample requires three native z nodes and mirrored x')
        yg=local_indices([y],grid,1)[0]
        x=index_range(xs,grid,0)
        z=index_range(zs[offset:offset+count],grid,2)
        nx,ny,nz=grid['dimensions']
        if (not 0 <= yg < ny or max(abs(x['start']),abs(x['start']+(x['count']-1)*x['step'])) >= nx
                or z['start'] < 0 or z['start']+(count-1)*z['step'] >= nz):
            raise ValueError('Mirror regional sample escapes its selected PA grid')
        result.append((label, x, z))
        offset += count
    return result


def _read_crop_samples(wire, receipt):
    """Decode the ordered native witness without changing missing observations to zero."""
    import pyarrow as pa

    probes, surfaces = (receipt.get(name) for name in ("retained_sample_count", "fractional_witness_count"))
    if probes != 56 or type(probes) is not int or type(surfaces) is not int or surfaces < 0:
        raise ValueError("Invalid MR crop witness census")
    with wire.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        if tuple(next(reader, ())) != _CROP_COLUMNS:
            raise ValueError("Invalid MR crop witness header")
        rows = []
        for raw in reader:
            if len(raw) != len(_CROP_COLUMNS) or len(rows) >= 218 + 2 * surfaces:
                raise ValueError("Invalid MR crop witness row")
            stage, kind = raw[:2]
            indices = [int(value) for value in raw[2:6]]
            if raw[7] not in ("true", "false"):
                raise ValueError("Invalid MR crop electrode flag")
            values = [None if value == "" else float(value) for value in (raw[6], *raw[8:])]
            if values[0] is None or any(value is not None and not math.isfinite(value) for value in values):
                raise ValueError("Invalid MR crop sample value")
            fields = values[1:5]
            if any(value is None for value in fields) and any(value is not None for value in fields):
                raise ValueError("Incomplete MR crop field vector")
            rows.append((stage, kind, *indices, values[0], raw[7] == "true", *values[1:]))
    expected = [("full_solved", "original_face", i) for i in range(1, 51)]
    expected += [("before_crop", "retained_node" if i <= 50 else "mirror_interior", i) for i in range(1, 57)]
    for stage in ("after_crop", "after_reload"):
        expected.extend((stage, "retained_sample", i) for i in range(1, 57))
        expected.extend((stage, "fractional_witness", i) for i in range(1, surfaces + 1))
    if [row[:3] for row in rows] != expected:
        raise ValueError("Invalid MR crop witness phase/index order")
    for start in (106, 162 + surfaces):
        if [row[3:] for row in rows[start:start + 56]] != [row[3:] for row in rows[50:106]]:
            raise ValueError("MR crop before/after/reload probe differs")
    # Native fractional witnesses assert retained grid coordinates and surface
    # fractions; their separately recorded node potential/flag aren't that check.
    cropped_surface = [row[3:6] + row[12:15] for row in rows[162:162 + surfaces]]
    reloaded_surface = [row[3:6] + row[12:15] for row in rows[218 + surfaces:]]
    if cropped_surface != reloaded_surface:
        raise ValueError("MR crop after/reload fractional witness differs")
    types = (pa.string(), pa.string(), *(pa.int64() for _ in range(4)), pa.float64(), pa.bool_(),
             *(pa.float64() for _ in range(7)))
    schema = pa.schema([pa.field(name, dtype, nullable=i >= 8)
                        for i, (name, dtype) in enumerate(zip(_CROP_COLUMNS, types, strict=True))],
                       metadata={b"msplatform.kind": b"mr_native_crop_samples_v1"})
    return pa.Table.from_pylist([dict(zip(_CROP_COLUMNS, row, strict=True)) for row in rows], schema=schema)


def _crop_action(session, *, crop_labels, **action):
    """Bind MR crop witnesses only after the actual native host owner released."""
    from pyarrow.parquet import write_table
    from msplatform.execution.recorded_file_removal import write_json_atomic

    if any(not isinstance(label, str) or re.fullmatch(r"[a-z][a-z0-9_]*", label) is None for label in crop_labels):
        raise ValueError("Invalid MR crop level labels")
    work = session.native_work_directory()
    stop_path = work / "crop_writer_stopped.json"

    def accept_stop():
        if not stop_path.is_file() or stop_path.is_symlink() or load_json_object(stop_path) != {
            "schema_version": 1, "role": "mr_crop_writer_stopped", "run_id": session.run_id
        }:
            raise ValueError("MR crop writer stop receipt is missing or invalid")
        session.mark_native_work_writer_uncertain(False)

    session.mark_native_work_writer_uncertain(True)
    try:
        summary = _powershell.invoke(session, **dict(action, arguments={
            **action["arguments"], "PrivateCropWork": str(work)
        }))
    except BaseException as failure:
        try:
            accept_stop()
            session.discard_native_work()
        except BaseException as cleanup:
            failure.add_note("MR crop scratch retained: " + str(cleanup))
        raise
    accept_stop()
    try:
        status = summary.get("status")
        if status not in {"success", "failed"}:
            raise ValueError("Invalid MR crop action status")
        if status == "success":
            completed = {label for label, item in summary["levels"].items() if item.get("crop_completed") is True}
            if completed != set(crop_labels):
                raise ValueError("MR completed crop levels differ from the selected plan")
            tables = {}
            for label in crop_labels:
                wire = work / f"{label}_crop_samples.csv"
                receipt = load_json_object(session.result_dir / f"{label}_crop_receipt.json")
                if wire.is_symlink() or receipt.get("status") != "PASS" or receipt.get("refine_after_crop") is not False:
                    raise ValueError("MR crop witness lacks the current successful native receipt")
                tables[label] = _read_crop_samples(wire, receipt)
            pending = {}
            for label, table in tables.items():
                temporary = work / f"{label}_crop_samples.parquet"
                write_table(table, temporary)
                pending[label] = temporary
            records = {}
            for label, temporary in pending.items():
                target = session.declare_file(session.result_dir / temporary.name, "required_evidence")
                publish_new_file(temporary, target)
                records[label] = file_record(target, "required_evidence",
                                             recorded_path=Path("results") / target.name)
            summary["crop_witnesses"] = records
            write_json_atomic(session.artifact_run_dir / "summary.json", summary)
        return _powershell.result(session, summary, "failed" if status == "failed" else "success", include_all=True)
    finally:
        session.discard_native_work()


def _corridor_action(session, *, request_path, compiled_plan, **action):
    """Own the whole stopped-writer scalar transfer, including every local window."""
    from msplatform.adapters.comsol.native_execution import observe_private_comsol_writer, validate_stopped_cold_launcher
    from msplatform.applications import mr_corridor_field

    mr_corridor_field.prepare(request_path, session.artifact_run_dir,
        repository_root=session.context.workspace, runner_path=action["script"],
        managed_session=session, compiled_plan=compiled_plan)
    prepared = [file_record(session.input_dir / name, "required_evidence")
                for name in ("request.json", "plan.json", "run_corridor_field_provider.ps1")]
    work = session.native_work_directory()
    completion = session.input_dir / "corridor.launcher.json"
    closeout_error = None

    def finish():
        nonlocal closeout_error
        if not completion.is_file():
            return  # The process error must survive pre-launch failure.
        try:
            validate_stopped_cold_launcher(completion, session.run_id)
            mr_corridor_field.finalize(session.artifact_run_dir, private_work=work, managed_session=session)
        except (OSError, KeyError, ValueError) as error:
            closeout_error = error

    try:
        with observe_private_comsol_writer(session, completion):
            try:
                summary = _powershell.invoke(session, **dict(action, arguments={
                    **action["arguments"], "PrivateScalarWork": str(work), "ManagedPrepared": True,
                }, source_records=[*action["source_records"], *prepared], after_process=finish))
            except BaseException as error:
                if closeout_error is not None:
                    error.add_note(f"Corridor closeout also failed: {closeout_error}")
                raise
            if closeout_error is not None:
                raise closeout_error
        status = summary["status"]
        value = _powershell.result(session, summary, status, include_all=True)
        if status == "success":
            target = session.input_dir / "field_samples.h5"
            value["required_output_paths"].append(target)
            value["manifest_extra_fields"] = dict(products=dict(samples=mr_corridor_field.samples_product(
                summary["result"], target)))
        return value
    finally:
        if session.writers_stopped:
            session.discard_native_work()


def run_provider(context: ExecutionContext, *, artifact_store: ArtifactStore,
                 kind: Literal['field_comsol', 'field_simion'], arguments: Mapping[str, Any],
                 policy: Mapping[str, Any], limits: Mapping[str, Any]) -> dict:
    """Admit the current request and launch its fixed native action, once."""
    scope = current_managed_native_store()
    if scope is None or scope['store'] is not artifact_store:
        raise ValueError('MR scientific children require the active condition Store scope')
    if kind == 'field_comsol':
        from msplatform.applications import mr_corridor_field as provider
        resource = 'applications/resources/run_corridor_field_provider.ps1'
        mode, software = 'same_mesh_ps_field_provider', ['COMSOL=6.4', 'MATLAB=R2025b', 'Python 3.11']
        required = {'WorkspaceRoot', 'ArtifactRoot'}
    elif kind == 'field_simion':
        from msplatform.applications import mr_native_field as provider
        resource = 'applications/resources/run_native_static_field_provider.ps1'
        mode, software = 'native_static_field_provider', ['SIMION 2020', 'Python 3.11']
        required = {'HostContextJson'}
    else:
        raise ValueError('Unknown MR field provider kind')
    required |= {'RequestPath', 'RunId', 'Approved', 'PythonExe'}
    if set(arguments) != required or arguments['Approved'] is not True:
        raise ValueError('MR field child requires its exact approved action arguments')
    script = Path(str(files('msplatform').joinpath(resource))).resolve(strict=True)
    request_path = Path(arguments['RequestPath']).resolve(strict=True)
    request_record = file_record(request_path, 'required_evidence')
    with guarded_file_identity(request_path, expected_bytes=request_record['bytes'],
                               expected_sha256=request_record['sha256']):
        plan = provider.compile_request(json.loads(request_path.read_text(encoding='utf-8-sig')))
        if kind == 'field_simion' and plan.get('role') == 'mrtof_mirror_response_basis_plan':
            mode = 'mirror_response_field_provider'
        budget = int(plan['committed_new_bytes' if kind == 'field_simion' else 'artifact_budget_bytes'])
        retention = (dict(plan['artifact_retention']) if kind == 'field_comsol' else
            dict(policy_version=1, **{'class': 'solver_review'},
                 reason='Native static PA payloads retained for downstream consumers.'))
        # RunId belongs to the Store descriptor; neither native action accepts it.
        native_arguments = {name: value for name, value in arguments.items() if name != 'RunId'}
        bridge_record = file_record(Path(_powershell.__file__), 'required_evidence')
        provider_action_record = file_record(Path(__file__), 'required_evidence')
        records = [request_record, file_record(Path(provider.__file__), 'required_evidence'),
                   provider_action_record, bridge_record]
        crop_labels = [
            label for label in plan.get("execution_order", ())
            if kind == "field_simion"
            and ("crop" in plan["levels"][label] or plan["operation"] == "crop_view")
            and "reuse_source" not in plan["levels"][label]
        ]
        if kind == "field_comsol":
            native_arguments.pop("RequestPath")
            invoke = partial(_corridor_action, request_path=request_path, compiled_plan=plan)
            action_record = provider_action_record
        elif crop_labels:
            invoke = partial(_crop_action, crop_labels=crop_labels, child_owns_host_grants=True)
            action_record = provider_action_record
        else:
            invoke = partial(_powershell.action, include_all=True, child_owns_host_grants=True)
            action_record = bridge_record
        return run_managed_stage(context,
            descriptor=dict(project='multi_reflection_tof', mode=mode, software=software),
            run_id=arguments['RunId'], payload=dict(store_managed=True, scientific_child=mode),
            committed_new_bytes=budget,
            commitment_inputs=[policy, file_record(script, 'required_evidence'), *records],
            retention=retention, expected_operation_ids=['field_action'], operation_dependencies={},
            action=partial(invoke, operation_id='field_action', script=script,
                arguments=native_arguments, limits=limits, source_records=records,
                stage='mr_native_condition'),
            action_record=action_record,
            protected_paths=[request_path], use_short_execution_path=True,
            completion_api=no_particle_batch_completion_api, artifact_store=artifact_store)


def _sample_mirror_responses(session, *, members, sampling_plan, sources, exporter, limits,
                             reused_groups=(), new_groups=()):
    """Use one observed SIMION operation, then publish only verified Parquet."""
    from msplatform.adapters.simion.mr_static_field import plan_mirror_response_sampling
    from msplatform.execution.stage_sources import declare_stage_payload
    from msplatform.io.manifest_records import freeze_file
    from msplatform.io.mirror_axis_response_samples import read_mirror_axis_response_samples, write_mirror_axis_response_samples
    from msplatform.io.mirror_field_response_samples import read_mirror_field_response_samples, write_mirror_field_response_samples

    from numpy import concatenate

    # A sealed upstream output is required evidence when this sampler consumes it.
    session.add_inputs((name, dict(record, retention_role="required_evidence")) for name, record in sources.items())
    work = session.native_work_directory()
    expected = sampling_plan['regional_ownership']
    pieces = _mirror_regional_segments(members, sampling_plan, expected)
    axis_parts, field_parts, count_rows = [], [], []
    groups = ['mirror_B', 'mirror_C', 'mirror_D', 'mirror_E']
    try:
        for ordinal,(label,x,z) in enumerate(pieces,1):
            work_slice = work/f'slice_{ordinal:02d}'
            work_slice.mkdir()
            projection = {}
            for group, member in members.items():
                level = (member['parent'] if label == 'parent' else next(
                    row for row in member['refinement_windows'] if row['level_label'] == label))
                projection[group] = dict(member,schema_version=1,parent=level,pa_record=member['regional_pa_records'][label])
            adapted = {**sampling_plan, 'schema_version':1, 'x_grid':x, 'z_grid':z}
            del adapted['regional_ownership']
            sample = plan_mirror_response_sampling(projection,adapted,work_directory=work_slice,exporter_path=exporter)
            spec_path = Path(sample['spec_path'])
            name = f'mirror_sampling_spec_{ordinal:02d}'
            frozen = session.declare_file(session.input_dir/(name+'.lua'),'required_evidence')
            frozen.parent.mkdir(parents=True, exist_ok=True)
            freeze_file(spec_path,frozen)
            session.add_input(name,file_record(frozen,'required_evidence'))
            records = [*sources.values(), file_record(spec_path,'required_evidence'), file_record(exporter,'required_evidence')]
            records += [row['pa_record'] for row in projection.values()]
            op = f'sample_mirror_responses_{ordinal:02d}'
            session.run_process(op,executable=session.context.tools['simion'],arguments=sample['arguments'],
                role='SIMION',stage='mirror_response_sampling',limits=limits,
                immutable_input_records=_powershell.unique_records(records),run_in_native_work=True)
            if not session.writers_stopped:
                raise ValueError('Mirror sampling writer has not stopped')
            log=session.canonical_path(session.log_dir/f'operation_{ordinal:04d}.stdout.log')
            if 'MIRROR_RESPONSE_SAMPLE=PASS' not in log.read_text(encoding='utf-8-sig'):
                raise ValueError('Native mirror sampler did not report completed sampling')
            axis_values=read_mirror_axis_response_samples(Path(sample['axis_wire']),groups=groups)
            field_values=read_mirror_field_response_samples(Path(sample['field_wire']),groups=groups)
            spec=sample['spec']
            def coordinates(name, dimension):
                sequence=spec[name]
                return [spec['origin_mm'][dimension]+spec['pitch_mm'][dimension]*
                        (sequence['start']+i*sequence['step']) for i in range(sequence['count'])]
            xs,zs=coordinates('x_grid',0),coordinates('z_grid',2)
            if (axis_values['z_mm'].tolist()!=zs or field_values['z_mm'].tolist()!=zs
                    or field_values['x_mm'].tolist()!=xs):
                raise ValueError('Mirror response sampling output differs from the frozen grid')
            center=xs.index(0.)
            if (not (axis_values['response_v']==field_values['potential_v'][center]).all()
                    or not (axis_values['ez_response_v_per_mm']==field_values['field_v_per_mm'][center,:,:,2]).all()):
                raise ValueError('Mirror axis response differs from the x=0 slice')
            if field_parts and (field_parts[-1]['x_mm'].tolist()!=xs or field_parts[-1]['z_mm'][-1]>=zs[0]):
                raise ValueError('Mirror regional samples have changed x or a repeated seam')
            axis_parts.append(axis_values)
            field_parts.append(field_values)
            count_rows.append(sample['sample_counts'])
        axis_values,field_values=axis_parts[0],field_parts[0]
        if len(pieces)>1:
            axis_values={key:concatenate([part[key] for part in axis_parts]) for key in axis_values}
            field_values={key:(field_values[key] if key=='x_mm' else
                          concatenate([part[key] for part in field_parts],axis=0 if key=='z_mm' else 1))
                          for key in field_values}
        axis=session.declare_file(session.result_dir/'mirror_axis_response_basis.parquet','required_evidence')
        field=session.declare_file(session.result_dir/'mirror_l1_response_basis.parquet','required_evidence')
        write_mirror_axis_response_samples(axis_values,axis,groups=groups)
        write_mirror_field_response_samples(field_values,field,groups=groups)
        summary=dict(schema_version=2,role='mrtof_paired_mirror_sampled_response_basis',status='success',
            qualification='sampled_response_basis__not_an_operating_point_or_native_qualification',
            fly_authorized=False,qualification_passed=False,basis_normalization_v=10000.,
            reused_groups=list(reused_groups),new_groups=list(new_groups),
            units=dict(position='mm',potential='V',electric_field='V/mm'),
            sample_counts={key:sum(row[key] for row in count_rows) for key in count_rows[0]},sources=sources,
            regional_ownership=expected,
            outputs=dict(axis=file_record(axis,'required_evidence'),field=file_record(field,'required_evidence')))
        return dict(status='success',summary=summary,output_paths=declare_stage_payload(session),
                    required_output_paths=[axis,field],retention_preserve_paths=[],manifest_extra_fields={})
    except BaseException as failure:
        failure.failure_output_paths = declare_stage_payload(session)
        raise
    finally:
        if session.writers_stopped:
            session.discard_native_work()


@contextmanager
def hold_prism_transport_sources(store, drift):
    """Hold the focused field request and exact original OA birth for a saved drift point."""
    from msplatform.applications.mr_condition_sources import (
        absolute_stage_record, enter_native_stage, hold_reused_focused_mirror_sources,
        registered_native_manifest_record, same_stage_record,
    )
    from msplatform.applications.mr_initial_field import GEOMETRY_MIRROR_RESPONSE_ROLE
    from msplatform.applications.mr_operating_point import Step, hold_focused_mirror_sources, hold_published_workpoint
    from msplatform.execution.stage_sources import guard_source_file
    from msplatform.io.manifest_records import guarded_input_records

    with ExitStack() as held:
        saved = held.enter_context(hold_published_workpoint(store, drift.run_id))
        if saved != drift or saved.step is not Step.DRIFT_PERIOD:
            raise ValueError('MR transport sources require the sealed drift workpoint')
        data = load_json_object(store.inspect_run(saved.run_id) / 'drift_period.json')
        mirror = held.enter_context(hold_published_workpoint(store, saved.previous_run_id))
        baseline = load_json_object(store.inspect_run(mirror.run_id) / 'mirror.json')
        if (mirror.step is not Step.MIRROR or mirror.design != saved.design
                or mirror.previous_run_id != data['oa_focus_run'] or baseline['response_run'] != data['response_run']):
            raise ValueError('MR drift does not retain the same sealed sampled mirror and OA focus')
        response = store.native_run_status(data['response_run'])
        if response is None or response['state'] != 'ready':
            raise ValueError('MR transport requires the stopped sampled mirror response')
        manifest_path = response['path'] / 'runs' / data['response_run'] / 'run_manifest.json'
        record = registered_native_manifest_record(store, str(manifest_path))
        _, manifest, _, summary, _ = enter_native_stage(
            held, store, record, mode='mirror_paired_response_samples', ready=True,
        )
        names = ('source_request', 'sampling_plan', 'composition_plan', 'oa_focus_manifest', *MIRROR_GEOMETRY_INPUTS)
        sources = summary.get('sources', {})
        if (manifest.get('project') != 'multi_reflection_tof'
                or summary.get('role') != 'mrtof_paired_mirror_sampled_response_basis'
                or not isinstance(sources, Mapping) or any(
                    name not in sources or name not in manifest['inputs']
                    or not same_stage_record(sources[name], manifest['inputs'][name], manifest_path.parent)
                    for name in names)):
            raise ValueError('MR transport cannot bind the exact sampled mirror source records')
        records = {name: absolute_stage_record(manifest['inputs'][name], manifest_path.parent) for name in names}
        held.enter_context(guarded_input_records(records.values()))
        request = records['source_request']
        request_path = Path(request['path']).resolve(strict=True)
        asset = store.asset_id_at_path(request_path.parent.relative_to(store.root))
        if asset is None:
            raise ValueError('MR transport focused request has no managed Store asset')
        archive = held.enter_context(store.claim_verified(asset))
        if ((request_path, Path(records['sampling_plan']['path']), Path(records['composition_plan']['path']))
                != (archive / 'request.json', archive / 'sampling_plan.json', archive / 'composition_plan.json')):
            raise ValueError('MR transport files differ from the focused Store asset')
        declared = load_json_object(request_path)
        sampling = load_json_object(archive / 'sampling_plan.json')
        if (declared.get('role') != GEOMETRY_MIRROR_RESPONSE_ROLE
                or not same_stage_record(sampling['source_request'], request)
                or any(not same_stage_record(declared[name], records[name])
                       for name in ('composition_plan', *MIRROR_GEOMETRY_INPUTS))):
            raise ValueError('MR transport request does not bind the sampled focused geometry')
        reuse = baseline.get('response_reuse')
        if reuse is None:
            design, producer_focus = hold_focused_mirror_sources(held, store, records, run=data['oa_focus_run'])
            focus_manifest = producer_focus
        else:
            from msplatform.applications.field_admission import same_guarded_field_inputs
            design, producer_focus, focus_manifest, consumer, _ = hold_reused_focused_mirror_sources(
                held, store, record, manifest, summary, records, run=data['oa_focus_run'], proof=reuse)
            if not same_guarded_field_inputs(declared, load_json_object(Path(consumer['path'])),
                                             relocated_records=('composition_plan',)):
                request = consumer
                asset = reuse['focused_input_asset']
        if design != saved.design or not same_stage_record(producer_focus, records['oa_focus_manifest']):
            raise ValueError('MR transport focus differs from its sampled mirror')
        focus = load_json_object(Path(focus_manifest['path']).parent / 'oa_focus.json')
        birth_root = store.inspect_run(focus['source_run_id'])
        if store.run_status(focus['source_run_id'])['execution_status'] != 'succeeded':
            raise ValueError('MR transport requires the successful original OA flight')
        birth_manifest = guard_source_file(held, birth_root / 'run_manifest.json')
        birth_name = 'oa_focus_source_packet.json'
        birth_record = load_json_object(Path(birth_manifest['path']))['files'][birth_name]
        birth_sha = birth_record['sha256'].upper()
        if (birth_manifest['sha256'].upper() != focus['source_manifest_sha256'].upper()
                or birth_sha != focus['births_sha256'].upper() or birth_sha != data['births_sha256'].upper()
                or focus['reference_particle_id'] != data['reference_particle_id']):
            raise ValueError('MR transport birth differs from the original sealed OA focus')
        birth = dict(birth_record, path=str(birth_root / birth_name), sha256=birth_sha, exists=True)
        held.enter_context(guarded_input_records((birth,)))
        yield dict(focused_input_asset=asset, source_request=request, source_record=birth)


def hold_transport_field(held: ExitStack, store: ArtifactStore, manifest_path: Path, *, request: Mapping) -> dict:
    """Hold one exact transport field from its successful registered producer."""
    from msplatform.applications.mr_condition_sources import (
        enter_native_stage, registered_native_manifest_record,
    )
    from msplatform.applications.static_field_binding import read_native_scalar_binding

    record = registered_native_manifest_record(store, str(manifest_path))
    _, manifest, _, _, hold = enter_native_stage(
        held, store, record, mode='native_static_field_provider', ready=True,
    )
    if (manifest.get('project') != 'multi_reflection_tof'
            or request.get('role') != 'mr_geometry_transport_field_request'):
        raise ValueError('Transport field requires its current MR producer and request')
    root = Path(record['path']).parent

    def output(relative):
        path = root / relative
        matches = [r for r in manifest['outputs'] if Path(r['path']) == path]
        if len(matches) != 1:
            raise ValueError('Transport field lacks its canonical ' + relative)
        hold(matches, outputs_only=True)
        return path

    frozen_request = manifest.get('inputs', {}).get('request')
    if not frozen_request or Path(frozen_request['path']) != root / 'inputs/request.json':
        raise ValueError('Transport field lacks its canonical inputs/request.json')
    hold([frozen_request])
    if load_json_object(Path(frozen_request['path'])) != request:
        raise ValueError('Transport field differs from the exact requested source or drive')
    return read_native_scalar_binding(output('results/field_binding.json'), hold=hold)


def transport_field_requests(field_request, *, drive, oa_instance, oa_electrodes):
    """The field producer and continuous trace use the same two physical inputs."""
    from msplatform.assembly.models.oa_tof.split_fields import split_scalar_workpoints

    if set(field_request) != {'source_request', 'analyzer_voltages_v', 'detector_voltage_v'}:
        raise ValueError('Transport needs one common physical condition')
    groups = drive['groups'][oa_instance]
    if (set(oa_electrodes) != set(groups)
            or any(type(i) is not int or i <= 0 for i in oa_electrodes.values())
            or len(set(oa_electrodes.values())) != len(oa_electrodes)):
        raise ValueError('Transport drive must cover the authoritative OA groups once')
    phases = split_scalar_workpoints(dict(groups={oa_instance: groups}))
    if 'pulse' not in drive:
        if any(group['kind'] != 'static' for group in groups.values()):
            raise ValueError('steady MR transport requires a static OA drive')
        phases = {'steady': phases['off']}
    return {phase: dict(field_request, schema_version=1, role='mr_geometry_transport_field_request',
                       oa_voltages_v={str(number): values[(oa_instance, group)]
                                      for group, number in oa_electrodes.items()})
            for phase, values in phases.items()}


def hold_transport_fields(held, store, *, field_manifests, field_request, drive, oa_instance, oa_electrodes):
    """Admit both exact voltage phases before the trace allocates a run."""
    requests = transport_field_requests(field_request, drive=drive, oa_instance=oa_instance,
                                        oa_electrodes=oa_electrodes)
    if set(field_manifests) != set(requests):
        raise ValueError('Transport needs the exact field manifests for the drive')
    return tuple(hold_transport_field(held, store, field_manifests[phase], request=request)
                 for phase, request in requests.items())


def solve_transport_fields(context, *, artifact_store, focused_input_asset, field_request,
                           drive, oa_instance, oa_electrodes, field_manifests=None, approved_native=False):
    """Reuse exact stopped Assembly fields; produce only missing workpoints."""
    from uuid import uuid4
    from msplatform.applications.mr_native_field import compile_request
    from msplatform.execution.native_artifact_controls import current_native_artifact_scope
    from msplatform.execution.owner import standalone_native_store
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.io.manifest_records import guarded_input_records

    requests = transport_field_requests(field_request, drive=drive, oa_instance=oa_instance,
                                        oa_electrodes=oa_electrodes)
    manifests = {phase: Path(path) for phase, path in (field_manifests or {}).items()}
    if set(manifests) - set(requests):
        raise ValueError('MR transport manifests differ from the requested drive')
    missing = {phase: request for phase, request in requests.items() if phase not in manifests}
    if missing and (approved_native is not True or not context.tools.get('simion')
                    or not context.tools['simion'].is_file()):
        raise ValueError('MR transport fields require explicit native approval and installed SIMION')
    source = field_request['source_request']
    host = {name: str(getattr(context, name)) for name in
            ('workspace', 'python_executable', 'powershell_executable', 'host_state_path', 'policy_path', 'execution_root')}
    host['tools'] = {name: str(path) for name, path in context.tools.items()}
    run_id = datetime.now().strftime('%Y%m%d_%H%M%S') + '__sim__simion__mr-transport-' + uuid4().hex[:12]
    with ExitStack() as held:
        root = held.enter_context(artifact_store.claim_verified(focused_input_asset))
        if Path(source['path']).resolve(strict=True) != (root / 'request.json').resolve(strict=True):
            raise ValueError('MR transport fields must use the sealed focused assembly request')
        held.enter_context(guarded_input_records([source]))
        for phase, manifest in manifests.items():
            hold_transport_field(held, artifact_store, manifest, request=requests[phase])
        if not missing:
            return manifests
        stage, policy = read_stage_policy(context, 'mr_native_condition')
        plans = {phase: compile_request(request) for phase, request in missing.items()}
        budget = sum(plan['committed_new_bytes'] for plan in plans.values())
        limits = _simion_field_process_limits(next(iter(plans.values()))['levels']['parent']['resource_limits'])
        if any(plan['committed_new_bytes'] > stage['limits']['transient_run_directory_bytes'] for plan in plans.values()):
            raise ValueError('MR transport field exceeds the native stage commitment')
        with standalone_native_store(artifact_store, task_key='mr-transport-fields', budget=budget,
                                     required_assets=(focused_input_asset,)):
            work = current_native_artifact_scope()['work_directory']
            for phase, request in missing.items():
                path = work / f'{phase}.json'
                write_json_atomic(path, request)
                child = run_provider(context, artifact_store=artifact_store, kind='field_simion',
                    arguments=dict(RequestPath=str(path), RunId=run_id + '__' + phase, Approved=True,
                                   PythonExe=str(context.python_executable), HostContextJson=json.dumps(host)),
                    policy=policy, limits=limits)
                if child.get('status') != 'success' or child.get('writers_confirmed') is not True:
                    raise ValueError('MR transport field did not finish and stop: ' + phase)
                manifests[phase] = Path(child['manifest']['path'])
                hold_transport_field(held, artifact_store, manifests[phase], request=request)
    return manifests


def _hold_registered_transport_field(held, store, *, request):
    """Find an exact current MR request in the READY catalog, then admit its field normally."""
    from msplatform.applications.mr_condition_sources import registered_native_manifest_record
    from msplatform.io.manifest_records import guarded_input_records

    for asset in store.list_assets(scope='multi-reflection-tof', kind='native_stage'):
        if asset['state'] != 'ready':
            continue
        with store.claim_with_records(asset['asset_id']) as (root, records):
            for name, seal in records.items():
                parts = Path(name).parts
                if len(parts) != 4 or parts[0] != 'runs' or parts[2:] != ('inputs', 'request.json'):
                    continue
                run = Path(*parts[:2])
                manifest = run / 'run_manifest.json'
                if (manifest.as_posix() not in records
                        or (run / 'results/field_binding.json').as_posix() not in records):
                    continue
                frozen = dict(seal, path=str(root / name), exists=True)
                with guarded_input_records([frozen]):
                    if load_json_object(root / name) != request:
                        continue
                path = root / manifest
                return registered_native_manifest_record(store, str(path)), hold_transport_field(
                    held, store, path, request=request)
    return None


def _hold_steady_prism_voltage_family(held, context, *, store, first, field_request, drive,
                                      oa_instance, oa_electrodes, focused_input_asset, seed, bounds,
                                      profile, required_generation, stopped_source=None, reuse_family=None):
    """Reuse the actual steady P1 field as the fixed conductor baseline."""
    from msplatform.adapters.simion.native_system_geometry import build_static_c0_gem
    from msplatform.applications.mr_condition_sources import enter_native_stage, registered_native_manifest_record
    from msplatform.applications.mr_native_field import compile_request
    from msplatform.applications.mr_operating_point import Step, _hold_workpoint_result
    from msplatform.applications.native_pa_stages import hold_regional_fast_adjust_family
    from msplatform.components.multi_reflection_tof.voltage_authority import PS_GROUPS
    from msplatform.components.multi_reflection_tof.workpoint_controller_state import relative_voltage_step
    from msplatform.execution.stage_policy import read_stage_policy

    saved, trajectory = held.enter_context(_hold_workpoint_result(store, first.run_id, expected_step=Step.FIRST_PRISM))
    if saved != first or 'pulse' in drive:
        raise ValueError('MR voltage family requires this steady first-prism workpoint')
    _, native, _, _, _ = enter_native_stage(held, store, trajectory.reference['manifest'],
                                           mode='mr_prism_transport', ready=True)
    prior = load_json_object(Path(native['inputs']['execution_request']['path']))
    refs = [row['manifest_record'] for row in prior['capacity']['source_references']]
    if len(refs) != 2 or refs[-1] != prior['payload'].get('collision_carrier') or prior['payload']['drive'] != drive:
        raise ValueError('MR voltage family requires the original steady first-prism field and drive')
    base_record = registered_native_manifest_record(store, refs[0]['path'])
    if any(base_record[name] != refs[0][name] for name in ('bytes', 'sha256')):
        raise ValueError('MR voltage family baseline differs from the original field bytes')
    indices = tuple(PS_GROUPS[axis][0] - 1 for axis in ('p1','p2'))
    values = list(field_request['analyzer_voltages_v'])
    for index, value in zip(indices, trajectory.metadata['prism_biases_v'], strict=True):
        values[index] = value

    baseline = dict(field_request, analyzer_voltages_v=values)
    canonical = transport_field_requests(baseline, drive=drive, oa_instance=oa_instance,
                                         oa_electrodes=oa_electrodes)['steady']
    field = hold_transport_field(held, store, base_record['path'], request=canonical)
    plan = compile_request(canonical)
    labels = ('parent', *plan['window_labels'])
    if any(plan['levels'][label].get('crop') is not None for label in labels):
        raise ValueError('MR voltage family requires the full current regional arrays')
    delta = relative_voltage_step(profile, None)
    vectors = [dict(zip(map(str, range(len(values))), values, strict=True))]
    for index, (lower, upper), seed_value in zip(indices, bounds, seed, strict=True):
        value = values[index]
        step = delta * max(abs(value), 1.0)
        candidates = [value + step, value - step] if lower <= value <= upper else [seed_value]
        endpoint = next((v for v in candidates if lower <= v <= upper and v != value), None)
        if endpoint is None:
            raise ValueError('MR voltage family has no authored one-axis endpoint')
        vectors.append(dict(vectors[0], **{str(index): endpoint}))

    zero = dict(plan['candidate_authority'], analyzer_electrode_voltages_v=[0.] * len(values),
        component_voltages_v=[dict(row, voltage_v=0.) for row in plan['candidate_authority']['component_voltages_v']])
    def rows(binding):
        return tuple(dict(label=label, grid=level['grid'], active_box_mm=level.get('active_box_mm'),
            scalar_pa=level['records']['scalar_pa'], surface=level['records']['surface'],
            geometry_authority=level['records']['geometry_authority'])
            for label, level in zip(labels, (binding, *binding['refinement_windows']), strict=True))
    baseline_rows = tuple(dict(row, seed_gem=build_static_c0_gem(plan['resolved_geometry'], zero,
        plan['levels'][row['label']], boundary_mode='grounded_enclosure' if row['label'] == 'parent'
        else 'x_mirror_five_faces')[0]) for row in rows(field))

    def load_endpoints():
        for vector in vectors[1:]:
            request = dict(baseline, analyzer_voltages_v=list(vector.values()))
            endpoint = transport_field_requests(request, drive=drive, oa_instance=oa_instance,
                                                oa_electrodes=oa_electrodes)['steady']
            existing = _hold_registered_transport_field(held, store, request=endpoint)
            if existing is not None:
                record, binding = existing
                yield record, rows(binding)
                continue
            if stopped_source is not None:
                raise ValueError('Regional PA verification needs the originally registered endpoint field')
            path = solve_transport_fields(context, artifact_store=store, focused_input_asset=focused_input_asset,
                field_request=request, drive=drive, oa_instance=oa_instance, oa_electrodes=oa_electrodes,
                approved_native=True)['steady']
            binding, = hold_transport_fields(held, store, field_manifests={'steady':path}, field_request=request,
                drive=drive, oa_instance=oa_instance, oa_electrodes=oa_electrodes)
            yield registered_native_manifest_record(store, str(path)), rows(binding)

    stage, policy = read_stage_policy(context, 'mr_native_condition')
    bank = hold_regional_fast_adjust_family(held, context, artifact_store=store,
        geometry_identity={key:value for key,value in canonical.items() if key != 'analyzer_voltages_v'},
        boundary_policy=dict(parent='grounded_enclosure', local='x_mirror_five_faces', refine=plan['refine_options']),
        phase='steady', axis_ids=tuple(map(str, indices)), voltages=vectors, baseline=(base_record, baseline_rows),
        load_endpoints=load_endpoints, stage=stage, policy=policy, required_generation=required_generation,
        reuse_family=reuse_family,
        **({'stopped_source': dict(stopped_source, endpoints=tuple(load_endpoints()))}
           if stopped_source is not None else {}))
    return bank, base_record, field, canonical, vectors


def _steady_prism_candidate(bank, field, canonical, vectors, request):
    """Translate only authorized voltages into the common native runtime fields."""
    from msplatform.adapters.simion.standalone_pa_response_set import affine_native_voltages

    if {key:value for key,value in request.items() if key != 'analyzer_voltages_v'} != {
            key:value for key,value in canonical.items() if key != 'analyzer_voltages_v'}:
        raise ValueError('MR voltage trial changes the physical source or steady drive')
    candidate = dict(zip(vectors[0], request['analyzer_voltages_v'], strict=True))
    settings = affine_native_voltages(vectors[0], vectors[1:], candidate)
    levels = []
    for level, region in zip((field, *field['refinement_windows']), bank['regions'], strict=True):
        scalar, surface = region['scalar_pa'], region['surface']
        levels.append(dict(level, records=dict(level['records'], scalar_pa=scalar, surface=surface),
            sources=dict(level['sources'], scalar_pa=scalar['path'], surface=surface['path'] if surface else None),
            fast_adjust_voltages_v=settings, fast_adjust_boundary_record=region['boundary'],
            fast_adjust_members=region['members']))
    return dict(levels[0], refinement_windows=levels[1:]), dict(cache_key=bank['cache_key'],
        generation_sha256=bank['generation_sha256'], settings_v=settings)



def _transport_collision_inputs(field):
    from msplatform.adapters.simion.native_system_geometry import build_static_c0_gem
    from msplatform.components.multi_reflection_tof.assembly_interface import project_electrode_groups

    grid = field['grid']
    gem, mesh = build_static_c0_gem(field['geometry'], field['authority'],
        dict(box_mm=field['authority']['boundary_contract']['box_mm'],
             pitch_mm=grid['pitch_mm'], dimensions=grid['dimensions'],
             mirror_axes=['x'], surface='fractional'), boundary_mode='grounded_enclosure',
        collision_electrode_groups=project_electrode_groups(field['geometry']))
    carrier_grid = dict(zip(("nx", "ny", "nz", "dx_mm", "dy_mm", "dz_mm"),
                            (*mesh["dimensions"], *mesh["pitch_mm"]), strict=True))
    return dict(gem=gem, grid=carrier_grid, physical_samples=mesh['physical_samples'],
                x_mirror=True, labels=mesh['collision_native_ids'],
                placement_mm=mesh['box_mm']), mesh


def plan_transport_pulse(*, scalar_fields, drive, trace_plan, trace_geometry, native_sources,
                         collision, mirror_turn=None):
    """Prepare one continuous Program independently of the reused collision carrier."""
    from msplatform.adapters.simion.field_binding import native_scalar_runtime_inputs
    from msplatform.adapters.simion.rf_tracing_program import render_assembly_pulse_controls

    program, observations = render_assembly_pulse_controls(trace_plan, scalar_fields=scalar_fields,
        collision_slots=['world'], drive=drive, geometry=trace_geometry, native_sources=native_sources,
        mirror_turn=mirror_turn)
    composition = trace_geometry['composition_plan']
    mr, = (name for name in composition['scope']['instance_ids']
           if composition['components'][name]['component_id'] == 'multi_reflection_tof')
    labels = collision['collision_native_ids']
    detector, = (row for row in labels if row['component_namespace'] == 'detector'
                 and row['component_electrode_id'] == collision['detector']['id'])
    number = detector['native_electrode_id']
    if sum(row['native_electrode_id'] == number for row in labels) != 1:
        raise ValueError('World collision detector native label is not unique.')
    contact_geometry = dict(electrode_mapping=[
        dict(native_id=number, instance_id=mr, electrode_group_id='detector')],
        members=[dict(instance_id=mr, electrode_group_id='detector', member_id='detector')])
    collision_nodes = math.prod(collision['dimensions'])
    field_records, field_nodes, adjust_source_bytes = native_scalar_runtime_inputs(scalar_fields)
    # The scalar controllers stay live. Fast Adjust runs one region at a time;
    # allow its entire response family as temporary read memory. The host
    # guard still enforces actual process memory and gives an independent margin.
    capacity_floor = dict(transient_run_directory_bytes=16 * collision_nodes,
        process_tree_working_set_bytes=max(20 * collision_nodes,
            10 * (collision_nodes + field_nodes) + adjust_source_bytes))
    return dict(program=program, observations=observations, collision=collision,
                capacity_floor=capacity_floor, field_records=field_records, contact_geometry=contact_geometry)


def _transport_world_instance(prepared, carrier_records):
    mesh = prepared['collision']
    x0, y0, z0, x1, y1, z1 = mesh['box_mm']
    grid = dict(zip(("nx", "ny", "nz", "dx_mm", "dy_mm", "dz_mm"),
                    (*mesh["dimensions"], *mesh["pitch_mm"]), strict=True))
    samples = mesh['physical_samples']
    return dict(carrier_records, role='world', x_mirror=True, grid=grid,
        placement=dict(x_mm=x0, y_mm=y0, z_mm=z0, az_deg=0, el_deg=0, rt_deg=0, scale=1),
        active_box_mm=[[-x1, x1], [y0, y1], [z0, z1]], physical_samples=samples)


def plan_transport_workbench(prepared, *, carrier_records, geometry_identity, source_identity,
                             source_rows, run_directory, native_path_resource):
    """Mount the generated world carrier at frozen physical coordinates."""
    from msplatform.adapters.simion.tracing_workbench import plan_assembly_pulse_tracing_workbench

    world = _transport_world_instance(prepared, carrier_records)
    mesh = prepared['collision']
    x0, y0, z0 = mesh['box_mm'][:3]
    samples = world['physical_samples']
    probes = []
    for metal in (True, False):
        sample = next(row for row in samples if row['metal'] == metal)
        x, y, z = (origin + step * i for origin, step, i in
                   zip((x0, y0, z0), mesh['pitch_mm'], sample['gu'], strict=True))
        probes.append(dict(label=sample['label'], scope='raw_domain', point_mm=[-x, y, z],
                           expected_instance=1, expected_electrode=metal))
    return plan_assembly_pulse_tracing_workbench(instances=[world], geometry_identity=geometry_identity,
        source_identity=source_identity, cold_probes=probes, run_directory=run_directory,
        program=prepared['program'], native_source_rows=source_rows, native_path_resource=native_path_resource)


def prepare_transport_workbench(session, prepared, *, geometry_identity, source_identity, source_rows,
                                limits, allow_asynchronous_io, collision_product, borrowed=()):
    """Produce and cold-reopen the world workbench inside the current RunSession."""
    from msplatform.adapters.simion.lua_serialization import bind_native_wire_paths
    from msplatform.adapters.simion.resources import native_resource_path
    from msplatform.adapters.simion.surface_wire import write_private_surface_wire
    from msplatform.adapters.simion.tracing_execution import require_tracing_workbench_completion, tracing_prepare_arguments
    from msplatform.applications.simion_tracing_execution import _unique_inputs
    from msplatform.execution.resources import resource_path
    from msplatform.io.manifest_records import freeze_file, verify_record

    for key, floor in prepared['capacity_floor'].items():
        if type(limits.get(key)) is not int or limits[key] < floor:
            raise ValueError(f'Transport {key} is below the array payload floor ({floor} bytes).')

    executable = session.context.tools['simion']
    native_dir = session.input_dir / 'native_sources'
    resources = ("build_tracing_iob.lua", "iob_core.lua")
    frozen = []

    def owned(path, role='required_evidence'):
        out = session.declare_file(Path(path), role)
        out.parent.mkdir(parents=True, exist_ok=True)
        return out

    for name, source in [(name, native_resource_path(name)) for name in resources] + [
            ('native_run_path.lua', resource_path('native_run_path.lua'))]:
        frozen.append(freeze_file(source, owned(native_dir / name), retention_role='required_evidence'))
    native_path = native_dir / 'native_run_path.lua'

    def materialize(plan, *, wire_paths=None):
        paths = {}
        for path, content in plan.materializations.items():
            target = owned(path)
            with target.open('x', encoding='utf-8', newline='\n') as stream:
                stream.write(bind_native_wire_paths(content, wire_paths) if wire_paths else content)
            paths[Path(path)] = file_record(target, 'required_evidence')
        return paths

    def run(operation, records, restore=(), private_work=False):
        phase = operation['operation_id']
        argv = tracing_prepare_arguments(operation, native_source_directory=native_dir,
            resource_names=(*resources, "native_run_path.lua"), executable=executable, allow_asynchronous_io=allow_asynchronous_io)
        guards = _unique_inputs([*frozen, *borrowed, *records])
        for row in restore:
            verify_record('transport IOB companion before save', row)
        session.run_process(phase, executable=executable, arguments=argv[1:], role=operation['role'],
                            stage=operation['stage'], limits=limits, immutable_input_records=guards,
                            run_in_native_work=private_work)
        for row in restore:
            verify_record('transport IOB companion restored after save', row)
        ordinal = session.expected_operation_ids.index(phase) + 1
        require_tracing_workbench_completion((session.log_dir / f'operation_{ordinal:04d}.stdout.log').read_bytes(),
                                              operation)

    records = dict(collision_product)
    definition = records.pop('definition_record')
    definition_surface = records.pop('definition_surface_record', None)
    if definition_surface is not None:
        borrowed = (*borrowed, definition_surface)
    witness = Path(records['witness_record']['path'])
    wire = write_private_surface_wire(session, records['witness_record'], name='world_surface.csv')
    workbench = plan_transport_workbench(prepared, carrier_records=records, geometry_identity=geometry_identity,
        source_identity=source_identity, source_rows=source_rows, run_directory=session.run_dir,
        native_path_resource=native_path)
    controls = materialize(workbench, wire_paths={str(witness): wire})
    seeds = []
    for row in workbench.input_copies:
        original = row['source_record']
        copied = freeze_file(Path(original['path']), owned(row['destination']), retention_role='required_evidence')
        if any(copied[key] != original[key] for key in ('bytes', 'sha256')):
            raise ValueError('The transport structural seed changed during freezing.')
        seeds.append(copied)
    retained_inputs = [geometry_identity, source_identity, *records.values(), *seeds]
    verification_inputs = [*retained_inputs, definition, file_record(wire, 'required_evidence')]
    iob = Path(workbench.declared_outputs[0])
    for item in workbench.declared_outputs:
        owned(item, 'solver_native_binary')
    companions = tuple(controls[iob.with_suffix(suffix)] for suffix in ('.lua', '.fly2'))
    run(workbench.operations[0], [*verification_inputs, *(row for row in controls.values() if row not in companions)],
        restore=companions)
    iob_record = file_record(session.canonical_path(iob), 'solver_native_binary')
    run(workbench.operations[1], [*verification_inputs, *controls.values(), iob_record])
    contacts = {1: (_transport_world_instance(prepared, records), definition, prepared['contact_geometry'])}
    return iob, _unique_inputs([*retained_inputs, *controls.values(), *borrowed, *frozen,
                                iob_record, definition, *prepared['field_records']]), contacts


def _transport_detector_plane(composition, resolved, mr, pose):
    """Project the actual mounted detector and express its face in the Fly frame."""
    from types import SimpleNamespace

    from msplatform.assembly.detector_surface import resolve_detector_surface
    from msplatform.components.multi_reflection_tof.geometry_members import iter_geometry_members
    from msplatform.contracts.rigid_transform import PlaneSurface

    snapshot = SimpleNamespace(composition_plan=composition, components_resolved={mr: resolved})
    members = [dict(row, instance_id=mr, transform=pose.to_contract())
               for row in iter_geometry_members(resolved) if row['member_id'] == 'detector']
    face = resolve_detector_surface(snapshot, members, instance_id=mr)
    mounted = PlaneSurface(face['frame_id'], tuple(face['center_mm']), tuple(face['normal']))
    return face, pose.inverse().transform_plane(mounted)


def execute_transport_pulse(session, *, prepared, trace_plan, geometry, drive, physical_sha,
                            geometry_identity, source_identity, limits, allow_asynchronous_io, collision_product, borrowed=(),
                            contact_detector=None):
    """Continue the managed MR run from preparation to a single native Fly."""
    from msplatform.adapters.simion.resources import native_resource_path
    from msplatform.adapters.simion.terminal_recording import append_terminal_recorder
    from msplatform.applications.simion_tracing_execution import bind_assembly_pulse_evidence, fly_assembly_pulse
    from msplatform.io.manifest_records import verify_record

    recorder = native_resource_path('native_terminal_recording.lua')
    recorder_record = file_record(recorder, 'required_evidence')
    program = append_terminal_recorder(prepared['program'], recorder_source=recorder.read_text(encoding='utf-8-sig'),
                                       native_run=session.run_id)
    verify_record('transport terminal recorder', recorder_record)
    binary = file_record(session.context.tools['simion'], 'solver_native_binary')
    metadata = dict(prepared['observations'], terminal_evidence=dict(schema_version=1, native_run=session.run_id))
    records = bind_assembly_pulse_evidence(session, trace_plan, metadata)
    iob, guards, contacts = prepare_transport_workbench(session, dict(prepared, program=program),
        geometry_identity=geometry_identity, source_identity=source_identity,
        source_rows=trace_plan['native_source_rows'], limits=limits, allow_asynchronous_io=allow_asynchronous_io,
        borrowed=(*borrowed, recorder_record, *records.values()), collision_product=collision_product)
    return fly_assembly_pulse(session, plan=trace_plan, geometry=geometry, drive=drive, physical_sha=physical_sha,
        iob=iob, binary=binary, build_metadata=metadata, records=records, immutable_inputs=guards,
        limits=limits, allow_asynchronous_io=allow_asynchronous_io, collision_sources=contacts,
        contact_detector=contact_detector)


def _detector_te1_trial_voltages(held, store, drift, model, drift_result, coordinate):
    """Apply one bounded step along this saved mirror's own TE1 direction."""
    from msplatform.applications.mr_operating_point import Step, detector_mirror_direction, hold_published_workpoint
    from msplatform.components.multi_reflection_tof.mirror_sampled_axis import GROUPS
    from msplatform.components.multi_reflection_tof.physical_model import derive_mirror_voltage_bounds

    base = [0., *drift_result['voltages_v']]
    direction = detector_mirror_direction(store, drift)
    delta = direction['te1_delta_b_to_e_v']
    if (direction['mirror_voltages_v'] != base or len(delta) != 4
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in delta) or not any(delta)):
        raise ValueError('MR detector TE1 direction does not bind the selected drift mirror')
    mirror = held.enter_context(hold_published_workpoint(store, drift.previous_run_id))
    if mirror.step is not Step.MIRROR or mirror.design != drift.design:
        raise ValueError('MR detector TE1 requires the same sealed mirror working bounds')
    fit = load_json_object(store.inspect_run(mirror.run_id) / 'mirror.json')['fit_options']
    lower, upper = derive_mirror_voltage_bounds(model, selected_center_v=drift_result['axial_energy_per_charge_v'])
    trial = [v + coordinate * dv for v, dv in zip(base[1:], delta, strict=True)]
    if trial == base[1:] or any(not max(lo, fit['bounds'][group][0]) <= value <= min(hi, fit['bounds'][group][1])
            for group, lo, value, hi in zip(GROUPS, lower, trial, upper, strict=True)):
        raise ValueError('MR detector TE1 step is unresolved or exceeds the physical and working voltage bounds')
    return [0., *trial]


def trace_prism_transport(context, *, artifact_store, drift, field_manifests, field_request, oa_electrodes,
                          source_record, drive, clock_records, propagation, numerics, plane_tolerance_mm,
                          max_plane_records=None, reuse_fields=None,
                          focused_input_asset=None, approved_native=False, trial_prism_biases_v=None,
                          stripe_workpoint=None, trial_stripe_biases_v=None, detector_workpoint=None,
                          detector_particle_ids=None, detector_te1=0., detector_incident_offset_mm=None, recorded_trial_reference=None,
                          steady_prism_bank=None, continuation_trial_run_id=None, request_run_id=None):
    """Publish P1 or measure one P, S, or local detector TE1 trial from the same birth."""
    detector_trial = detector_workpoint is not None
    if detector_incident_offset_mm is not None and (
            not detector_trial or type(detector_incident_offset_mm) not in (int, float)
            or not math.isfinite(detector_incident_offset_mm) or detector_incident_offset_mm <= 0.):
        raise ValueError('TE1 incident plane requires a positive finite clearance from the detector')
    if (type(detector_te1) not in (int, float) or not -1. <= detector_te1 <= 1.
            or (detector_te1 != 0. and not detector_trial)):
        raise ValueError('MR detector TE1 trial is limited to one authored fine step from the sealed Stripe point')
    if (detector_trial != (detector_particle_ids is not None)
            or (detector_trial and any(value is not None for value in
                    (stripe_workpoint, trial_stripe_biases_v, trial_prism_biases_v)))):
        raise ValueError('MR detector trial requires the sealed Stripe workpoint and admitted cohort, without voltage overrides')
    stripe_trial = stripe_workpoint is not None
    if stripe_trial != (trial_stripe_biases_v is not None) or (stripe_trial and trial_prism_biases_v is not None):
        raise ValueError('MR Stripe voltage trial requires a sealed second prism and no replacement prism biases')
    if approved_native is not True:
        raise ValueError('MR prism transport requires its explicitly approved native run')
    if recorded_trial_reference is not None and (trial_prism_biases_v is None or stripe_trial or detector_trial):
        raise ValueError('A saved prism trial can only supply the exact P2 fit seed')
    if continuation_trial_run_id is not None:
        from msplatform.contracts.artifact_naming import validate_run_id
        validate_run_id(continuation_trial_run_id)
        if not (trial_prism_biases_v is not None or stripe_trial or detector_trial):
            raise ValueError('A continuation trial must belong to the P2, Stripe or detector stage')
        if (recorded_trial_reference is not None and
                Path(recorded_trial_reference['manifest']['path']).parent.name != continuation_trial_run_id):
            raise ValueError('Saved P2 trajectory belongs to another continuation trial')
    if steady_prism_bank is not None and (trial_prism_biases_v is None or 'pulse' in drive):
        raise ValueError('MR voltage family is supported only for a steady P2 voltage trial')
    from uuid import uuid4
    from msplatform.adapters.simion import native_completion
    from msplatform.adapters.simion.resources import native_resource_path
    from msplatform.applications.mr_condition_sources import registered_native_manifest_record
    from msplatform.applications.mr_operating_point import (
        Step, _hold_workpoint_result, first_prism_seed, hold_first_prism_trajectory, hold_focused_mirror_sources, hold_published_workpoint, hold_return_stripe_entry,
        planar_return_stripe_face, prism_transport_observation_planes, publish_workpoint, read_prism_transport_observations,
        second_prism_phase_origin_observation, hold_transport_trajectory,
    )
    from msplatform.applications.simion_tracing_plan import plan_assembly_pulse_trace
    from msplatform.components.multi_reflection_tof.voltage_authority import PS_GROUPS, resolve_voltage_authority
    from msplatform.contracts.rigid_transform import RigidTransform
    from msplatform.execution.owner import standalone_native_store
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.inputs.mr_physical_model import read_current_physical_model
    from msplatform.io.file_identity import canonical_json_sha256
    from msplatform.io.manifest_records import guarded_input_records
    from msplatform.execution.recorded_file_removal import write_json_atomic

    stage, policy = read_stage_policy(context, 'trace', required_roles=('solver_native_binary',))
    runtime = stage.get('runtime', {})
    asynchronous = runtime.get('simion_allow_asynchronous_io')
    if set(runtime) - {'simion_allow_asynchronous_io'} or (runtime and type(asynchronous) is not bool):
        raise ValueError('MR SIMION trace policy requires an explicit boolean I/O selection')
    if not context.tools['simion'].is_file():
        raise ValueError('MR prism transport requires the installed SIMION executable')
    if max_plane_records is not None and (type(max_plane_records) is not int or max_plane_records < 2):
        raise ValueError('MR prism transport needs room to record the mirror return')
    field_phases = ('off', 'on') if 'pulse' in drive else ('steady',)
    field_modes = set(field_phases)
    if reuse_fields is not None:
        if (not isinstance(reuse_fields, Mapping)
                or set(reuse_fields) != {'first_prism', 'stripe_focus', 'collision_sha256'}
                or not isinstance(reuse_fields['collision_sha256'], str)
                or not re.fullmatch('[0-9A-F]{64}', reuse_fields['collision_sha256'])
                or field_manifests or detector_te1 != 0.
                or (trial_prism_biases_v is not None and steady_prism_bank is None)):
            raise ValueError('Pinned transport requires explicit phase fields and the original collision carrier')
        selected = reuse_fields['stripe_focus' if stripe_trial or detector_trial else 'first_prism']
        if not isinstance(selected, Mapping) or set(selected) != field_modes:
            raise ValueError('Pinned transport requires every requested field phase')
        from msplatform.applications.field_admission import registered_field_paths
        field_manifests = registered_field_paths(artifact_store, selected)
    if set(field_manifests) - field_modes or (set(field_manifests) != field_modes and focused_input_asset is None):
        raise ValueError('MR prism transport needs sealed fields or the focused assembly input to produce them')
    if type(plane_tolerance_mm) not in (int, float) or not math.isfinite(plane_tolerance_mm) or plane_tolerance_mm <= 0:
        raise ValueError('MR prism transport requires a positive plane tolerance')
    native_sources = {name: file_record(native_resource_path(name), 'required_evidence')
                      for name in ('rf_tracing.lua', 'pulse_timing_hook.lua', 'voltage_waveforms.lua',
                                   'scalar_field_adapter.lua', 'split_scalar_field.lua', 'mirror_cycle_counter.lua')}
    author_record = field_request['source_request']
    budget = stage['limits']['transient_run_directory_bytes']
    with ExitStack() as held:
        saved = held.enter_context(hold_published_workpoint(artifact_store, drift.run_id))
        if saved != drift or saved.step is not Step.DRIFT_PERIOD:
            raise ValueError('MR prism transport requires a sealed drift workpoint')
        drift_result = load_json_object(artifact_store.inspect_run(saved.run_id) / 'drift_period.json')
        reference_particle_id = drift_result['reference_particle_id']
        parent_manifests = []
        if detector_trial:
            detector_parent, stripe_trace = held.enter_context(_hold_workpoint_result(
                artifact_store, detector_workpoint.run_id, expected_step=Step.STRIPE_FOCUS))
            if detector_parent != detector_workpoint or detector_parent.design != saved.design:
                raise ValueError('MR detector trial requires the sealed Stripe result for this design')
            stripe_workpoint = held.enter_context(hold_published_workpoint(artifact_store, detector_parent.previous_run_id))
            trial_stripe_biases_v = stripe_trace.metadata['stripe_biases_v']
            parent_manifests.append(file_record(artifact_store.inspect_run(detector_parent.run_id) / 'run_manifest.json'))
        if stripe_trial or detector_trial:
            p2_saved, stripe_entry, prism_biases, p2_origin_target_y = held.enter_context(
                hold_return_stripe_entry(artifact_store, stripe_workpoint))
            first = held.enter_context(hold_published_workpoint(artifact_store, p2_saved.previous_run_id))
            if (p2_saved.design != saved.design or first.previous_run_id != saved.run_id
                    or stripe_entry['particle_id'] != reference_particle_id):
                raise ValueError('MR Stripe trial requires the same sealed design, drift and reference particle')
            parent_manifests.append(file_record(artifact_store.inspect_run(p2_saved.run_id) / 'run_manifest.json'))
        if str(drift_result['births_sha256']).upper() != str(source_record['sha256']).upper():
            raise ValueError('MR prism transport requires the original OA birth packet')
        held.enter_context(guarded_input_records([author_record, source_record, *clock_records.values(),
                                                  *native_sources.values()]))
        author = load_json_object(Path(author_record['path']))
        design, _ = hold_focused_mirror_sources(held, artifact_store, author, run=drift_result['oa_focus_run'])
        if design != saved.design:
            raise ValueError('MR transport geometry differs from the saved workpoint')
        geometry_record, model_record = author['composition_plan'], author['physical_model']
        held.enter_context(guarded_input_records([geometry_record, model_record]))
        composition = load_json_object(Path(geometry_record['path']))
        components = composition['components']
        scope = composition['scope']['instance_ids']
        oa, = (key for key in scope if components[key]['component_id'] == 'orthogonal_accelerator')
        mr, = (key for key in scope if components[key]['component_id'] == 'multi_reflection_tof')
        frame = components[mr]['local_frame_id']
        model = read_current_physical_model(Path(model_record['path'])).document
        instance, = (row for row in composition['composition']['instances'] if row['instance_id'] == mr)
        to_mr = RigidTransform.from_contract(instance['transform']).inverse()
        base = field_request['analyzer_voltages_v']
        if stripe_trial or detector_trial:
            p1, p2 = prism_biases
        elif trial_prism_biases_v is None:
            p1 = first_prism_seed(drift_result, model, to_mr).prism_bias_v
            p2 = base[PS_GROUPS['p2'][0] - 1]
        else:
            from msplatform.components.multi_reflection_tof.two_prism_transport import two_prism_initial_search_bounds

            bounds = two_prism_initial_search_bounds(model, charge_state=drift_result['reference_state']['charge_state'])
            p1, p2 = trial_prism_biases_v
            if any(type(value) not in (int, float) or not lo <= value <= hi
                   for value, (lo, hi) in zip((p1, p2), bounds, strict=True)):
                raise ValueError('P1/P2 trial voltages exceed the declared initial search window')
        s1, s2 = drift_result['stripe_seed_biases_v']
        if stripe_trial or detector_trial:
            from msplatform.components.multi_reflection_tof.prism_handoff import audit_two_prism_voltage_definition
            from msplatform.components.multi_reflection_tof.workpoint_math import resolve_numerics
            from msplatform.contracts.drift_phase_contract import resolve_drift_phase_contract

            phase = resolve_drift_phase_contract(model)
            origin_target_y = audit_two_prism_voltage_definition(model)['target_project_y_mm']
            if p2_origin_target_y != origin_target_y:
                raise ValueError('MR Stripe trial requires the canonical sealed P2 phase-origin target')
            if drift_result['target_period_ratio'] != phase.target_half_oscillation_count / 2:
                raise ValueError('MR Stripe trial K differs from the recorded drift selection')

            envelope = resolve_numerics(model, dict(voltages_v=[s1, s2, p1, p2], frozen_problem=dict(
                selected_axial_energy_per_charge_v=drift_result['axial_energy_per_charge_v'],
                targets=dict(target_low_field_tangent_ratio_vy_over_vz=drift_result['target_tangent_ratio_vy_over_vz']))))
            s1, s2 = trial_stripe_biases_v
            if any(type(value) not in (int, float) or not low <= value <= high
                   for value, low, high in zip((s1, s2), envelope['lower_bounds_v'][:2],
                                               envelope['upper_bounds_v'][:2], strict=True)):
                raise ValueError('MR Stripe trial voltages exceed the declared search envelope')
        voltages = resolve_voltage_authority(dict(analyzer_electrode_voltages_v=list(base)),
            dict(p1=p1, p2=p2, s1=s1, s2=s2),
            mirror_voltages_v=[0., *drift_result['voltages_v']])
        field_request = dict(field_request, analyzer_voltages_v=voltages['analyzer_electrode_voltages_v'])
        particles = load_json_object(Path(source_record['path']))
        cohort = [row['particle_id'] for row in particles['rows']]
        if reference_particle_id not in cohort:
            raise ValueError('MR prism transport reference particle is absent from the frozen birth cohort')
        physical_sha = canonical_json_sha256(dict(field_request=field_request, drive=drive))
        if detector_trial:
            if (not isinstance(detector_particle_ids, (list, tuple)) or len(detector_particle_ids) != 3
                    or any(type(pid) is not int or pid <= 0 for pid in detector_particle_ids)
                    or len(cohort) != 3 or set(detector_particle_ids) != set(cohort)
                    or len(set(cohort)) != 3 or detector_particle_ids[1] != reference_particle_id):
                raise ValueError('MR detector trial requires exactly the admitted z triplet centred on the original reference')
            if stripe_trace.metadata.get('physical_source_sha256') != physical_sha:
                raise ValueError('MR detector base trial requires the exact sealed Stripe field and drive')
            if not detector_te1:
                stripe_fields = stripe_trace.metadata.get('transport_field_manifests', {})
                if set(stripe_fields) != field_modes or any(
                        phase not in stripe_fields or Path(path) != Path(stripe_fields[phase])
                        for phase, path in field_manifests.items()):
                    raise ValueError('MR detector baseline requires the exact stopped Stripe fields')
                field_manifests = {phase: Path(path) for phase, path in stripe_fields.items()}
        detector_voltage_evidence = (dict(te1_coordinate=detector_te1,
                                          stripe_physical_sha256=physical_sha,
                                          mirror_voltages_v=[0., *drift_result['voltages_v']])
                                     if detector_trial else {})
        if detector_te1:
            trial_mirror = _detector_te1_trial_voltages(held, artifact_store, saved, model, drift_result, detector_te1)
            detector_voltage_evidence['mirror_voltages_v'] = trial_mirror
            # The same B--E values are applied to both mirrors. A stays grounded;
            # P/S and every non-mirror physical field are already frozen above.
            field_request = dict(field_request, analyzer_voltages_v=[
                *trial_mirror, *trial_mirror, *field_request['analyzer_voltages_v'][10:]])
            physical_sha = canonical_json_sha256(dict(field_request=field_request, drive=drive))

        if recorded_trial_reference is not None:
            from msplatform.applications.mr_condition_sources import enter_native_stage

            if (not isinstance(recorded_trial_reference, Mapping)
                    or set(recorded_trial_reference) != {'manifest', 'product_id'}
                    or recorded_trial_reference['product_id'] != 'trajectory'):
                raise ValueError('Saved prism trial requires one exact trajectory reference')
            _, seed_manifest, _, _, hold_seed_outputs = enter_native_stage(
                held, artifact_store, recorded_trial_reference['manifest'], mode='mr_prism_transport', ready=True)
            seed_request = load_json_object(Path(seed_manifest['inputs']['execution_request']['path']))
            references = [row['manifest_record'] for row in seed_request['capacity']['source_references']]
            collision_reference_row = seed_request['payload'].get('collision_carrier')
            if (len(references) != len(field_phases) + int(collision_reference_row is not None)
                    or (collision_reference_row is not None and references.pop() != collision_reference_row)):
                raise ValueError('Saved prism trial does not bind the exact field phases and collision source')
            seed_fields = {phase: Path(registered_native_manifest_record(artifact_store, record['path'])['path'])
                           for phase, record in zip(field_phases, references, strict=True)}
            if any(seed_fields.get(phase) != Path(path) for phase, path in field_manifests.items()):
                raise ValueError('Saved prism trial uses different field producers')
            field_manifests = seed_fields
        voltage_family = {}
        required_assets = ()
        if steady_prism_bank is not None:
            required = None
            if recorded_trial_reference is not None:
                saved_family = seed_request['payload'].get('regional_voltage_family')
                if (not isinstance(saved_family, dict) or set(saved_family) != {
                        'cache_key', 'generation_sha256', 'settings_v'}
                        or any(not isinstance(saved_family[key], str)
                               or not re.fullmatch('[0-9A-F]{64}', saved_family[key])
                               for key in ('cache_key', 'generation_sha256'))):
                    raise ValueError('MR steady P2 replay requires its recorded current regional voltage family')
                required = saved_family['generation_sha256']
            bank, base_manifest, base_field, canonical, vectors = steady_prism_bank(
                field_request, oa, required_generation=required)
            if field_manifests and field_manifests != {'steady': Path(base_manifest['path'])}:
                raise ValueError('MR steady P2 replay differs from the original baseline field')
            request = transport_field_requests(field_request, drive=drive, oa_instance=oa,
                                               oa_electrodes=oa_electrodes)['steady']
            binding, voltage_family = _steady_prism_candidate(bank, base_field, canonical, vectors, request)
            fields, field_parents = (binding,), {'steady': base_manifest}
            required_assets = (bank['asset_id'],)
        else:
            if recorded_trial_reference is not None and any(
                    key in seed_request['payload'] for key in ('regional_voltage_family', 'steady_prism_basis')):
                raise ValueError('Archived regional voltage trials are not ordinary scalar field replays')
            if set(field_manifests) != field_modes:
                field_manifests = solve_transport_fields(context, artifact_store=artifact_store,
                    focused_input_asset=focused_input_asset, field_request=field_request, drive=drive,
                    oa_instance=oa, oa_electrodes=oa_electrodes, field_manifests=field_manifests,
                    approved_native=approved_native)
            field_parents = {phase: registered_native_manifest_record(artifact_store, str(field_manifests[phase]))
                             for phase in field_phases}
            fields = hold_transport_fields(held, artifact_store, field_manifests=field_manifests,
                field_request=field_request, drive=drive, oa_instance=oa, oa_electrodes=oa_electrodes)
        planes = prism_transport_observation_planes(model, frame_id=frame)
        phase_plane, phase_origin = second_prism_phase_origin_observation(
            model, fields[0]['geometry'], frame_id=frame, reference_particle_id=reference_particle_id)
        if max_plane_records is None:
            max_plane_records = _DEFAULT_PRISM_PLANE_RECORDS
            if trial_prism_biases_v is not None or stripe_trial or detector_trial:
                # A transverse plane may be crossed each half-cycle. Leave room
                # for crossings before and after the target, keeping overflow strict.
                max_plane_records = max(max_plane_records, 2 * phase_origin['target_half_oscillation_count'])
        if stripe_trial:
            phase_origin['observe_stripe_phase'] = True
        planes[phase_origin['arm_observation_id']] = phase_plane
        stripe = planar_return_stripe_face(model, fields[0]['geometry'], frame_id=frame)
        stripe_gap = None
        if stripe is not None:
            planes['return_stripe_outer_face'], stripe_gap = stripe
        geometry = dict(role='simion_assembly_pulse_geometry', composition_plan=composition,
                        native_frame_id=frame, birth_instance_id=oa, ideal_surface_projections=[],
                        passive_observation_planes={mr: planes})
        observations = dict(plane_observations=[
            dict(schema_version=3, observation_id=name, source_instance_id=mr, surface_id=name,
                 particle_id=reference_particle_id, max_records=max_plane_records)
            for name in planes], observation_times_us=[])
        contact_detector = None
        incident_plane = None
        if detector_trial:
            from msplatform.assembly.detector_surface import detector_surface_contains, project_incident_detector_plane
            from msplatform.contracts.rigid_transform import FramedPosition

            pose = to_mr.inverse()
            face, native_plane = _transport_detector_plane(composition, fields[0]['geometry'], mr, pose)
            surface = face['surface_id']
            if detector_incident_offset_mm is not None:
                native_plane, incident_plane = project_incident_detector_plane(
                    face, pose.inverse(), offset_mm=detector_incident_offset_mm, plane_tolerance_mm=plane_tolerance_mm)
                surface = incident_plane['surface_id']
            planes[surface] = native_plane
            selection = {pid: f'{surface}:{pid}' for pid in detector_particle_ids}
            observations['plane_observations'].extend(
                dict(schema_version=3, observation_id=obs, source_instance_id=mr, surface_id=surface,
                     particle_id=pid, max_records=max_plane_records) for pid, obs in selection.items())
            def contains(position):
                mounted = pose.transform_position(FramedPosition(frame, position)).coordinates_mm
                return detector_surface_contains(face, mounted, plane_tolerance_mm=plane_tolerance_mm)

            if incident_plane is None:
                contact_detector = dict(observation_ids=selection, instance=1, electrode_id=face['member_id'],
                                        contains=contains)
        plan = plan_assembly_pulse_trace(particles=particles, geometry=geometry,
            drive=drive, clock_records=clock_records, propagation=propagation, observations=observations, numerics=numerics)
        ids = ('build_tracing_iob', 'verify_tracing_iob', 'fly')
        plan['expected_operation_ids'] = ids

        def execute(session):
            prepared = plan_transport_pulse(scalar_fields=fields, drive=drive,
                trace_plan=plan, trace_geometry=geometry,
                native_sources={key: Path(value['path']).read_text(encoding='utf-8-sig')
                                for key, value in native_sources.items()},
                collision=collision_mesh, mirror_turn=phase_origin)
            traced = execute_transport_pulse(session, prepared=prepared, trace_plan=plan, geometry=geometry,
                drive=drive, physical_sha=physical_sha, geometry_identity=geometry_record, source_identity=source_record,
                limits=stage['limits'], allow_asynchronous_io=asynchronous,
                borrowed=(author_record, model_record, *clock_records.values(), *native_sources.values()),
                collision_product=collision_product,
                **({'contact_detector': contact_detector} if detector_trial else {}))
            trajectory = traced['manifest_extra_fields']['products']['trajectory']
            metadata = trajectory['metadata']
            metadata.update(drift_workpoint=saved.run_id, prism_biases_v=[p1, p2])
            try:
                if detector_trial and incident_plane is not None:
                    metadata['detector_incident_plane'] = incident_plane
                elif detector_trial:
                    integrity = metadata['particle_data_integrity']
                    if integrity['detector_observation']['status'] != 'complete':
                        missing = integrity['detector_observation']['missing_particle_ids']
                        raise ValueError(f'TE1 detector observation is incomplete for particle IDs {missing}')
                else:
                    event, post_prism = read_prism_transport_observations(session.result_dir / 'particle_data',
                        reference_particle_id=reference_particle_id, to_mr=RigidTransform.identity(frame),
                        physical_model=model, plane_tolerance_mm=plane_tolerance_mm,
                        post_prism_declaration=phase_origin, stripe_gap=stripe_gap)
                    if trial_prism_biases_v is not None and post_prism is None:
                        raise ValueError('P1/P2 trial did not observe the first post-P2 positive-mirror turn')
                    # Keep an exact row selector, not another trajectory/event table.
                    metadata['second_prism_entry'] = {
                        key: event[key] for key in ('particle_id', 'surface_id', 'time_s')}
                    if post_prism is not None:
                        metadata['post_prism_observation'] = post_prism
            except ValueError as failure:
                # The completed flight remains diagnostic evidence even when it cannot advance the design.
                failure.failure_output_paths = traced['required_output_paths']
                raise
            if voltage_family:
                trajectory['metadata']['regional_voltage_family'] = voltage_family
            if detector_trial:
                trajectory['metadata'].update(source_stripe_workpoint=detector_parent.run_id,
                    detector_particle_ids=list(detector_particle_ids), **detector_voltage_evidence)
            if stripe_trial:
                trajectory['metadata'].update(stripe_biases_v=[s1, s2],
                    source_second_prism=p2_saved.run_id,
                    transport_field_manifests={key: record['path'] for key, record in field_parents.items()})
            return traced

        trace_payload = dict(action='trace_prism_transport', physical_sha256=physical_sha, drive=drive,
                             propagation=propagation, numerics=numerics, observations=observations,
                             reference_particle_id=reference_particle_id, plane_tolerance_mm=plane_tolerance_mm,
                             mirror_turn=phase_origin, **detector_voltage_evidence)
        if incident_plane is not None:
            trace_payload['detector_incident_plane'] = incident_plane
        if continuation_trial_run_id is not None:
            trace_payload['continuation_trial_run_id'] = continuation_trial_run_id
            trace_payload['continuation_trial_voltages_v'] = [p1, p2]
        if voltage_family:
            trace_payload['regional_voltage_family'] = voltage_family
        trace_inputs = [author_record, geometry_record, model_record, source_record,
                        file_record(artifact_store.inspect_run(saved.run_id) / 'run_manifest.json'),
                        *parent_manifests, *clock_records.values(), *native_sources.values(), *field_parents.values()]
        if recorded_trial_reference is not None:
            from msplatform.applications.mr_condition_sources import same_stage_record

            recorded = seed_request['payload']
            commitments = seed_request['capacity']['commitment_inputs']
            frozen_fields = seed_request['capacity']['source_references']
            def identity(record):
                return Path(record['path']).name, record['bytes'], record['sha256'].upper()

            if (any(recorded.get(name) != value for name, value in trace_payload.items())
                    or not {identity(row) for row in trace_inputs} <= {identity(row) for row in commitments}
                    or any(not same_stage_record(row['manifest_record'], field_parents[phase])
                           for phase, row in zip(field_phases, frozen_fields[:len(field_phases)], strict=True))):
                raise ValueError('Saved prism trial differs from the resolved current transport request')
            trajectory, asset = hold_first_prism_trajectory(
                held, artifact_store, recorded_trial_reference, drift_run=saved.run_id)
            hold_seed_outputs([record for name, record in trajectory.data_records.items()
                               if name.startswith('particle_data_')], outputs_only=True)
            entry, post_prism = read_prism_transport_observations(
                trajectory.data_path('particle_data_execution_json').parent,
                reference_particle_id=reference_particle_id, to_mr=RigidTransform.identity(frame),
                physical_model=model, plane_tolerance_mm=plane_tolerance_mm,
                post_prism_declaration=phase_origin, stripe_gap=stripe_gap)
            meta = trajectory.metadata
            if (post_prism is None or meta.get('physical_source_sha256') != physical_sha
                    or meta.get('prism_biases_v') != [p1, p2]
                    or meta.get('second_prism_entry') != {key: entry[key] for key in ('particle_id', 'surface_id', 'time_s')}
                    or meta.get('post_prism_observation') != post_prism
                    or meta.get('regional_voltage_family', {}) != voltage_family):
                raise ValueError('Saved prism trial does not reproduce its sealed P2 observations')
            return dict(trajectory=recorded_trial_reference, trajectory_asset_id=asset,
                        observation=post_prism, prism_biases_v=[p1, p2])

        from msplatform.applications.simion_tracing_execution import hold_world_collision_carrier

        collision_inputs, collision_mesh = _transport_collision_inputs(fields[0])
        required = {'required_assets': required_assets} if required_assets else {}
        with standalone_native_store(artifact_store, task_key='mr-prism-transport', budget=budget, **required) as owned:
            collision_product, collision_reference = hold_world_collision_carrier(context, artifact_store, held,
                **({'required_manifest_sha256': reuse_fields['collision_sha256']} if reuse_fields is not None else {}),
                inputs=collision_inputs, stage=stage, policy=policy, budget=budget)
            result = run_managed_stage(context,
                descriptor=dict(project='multi_reflection_tof', mode='mr_prism_transport', software=['SIMION']),
                run_id=(continuation_trial_run_id or
                        datetime.now().strftime('%Y%m%d_%H%M%S') + '__sim__simion__mr-prism-' + uuid4().hex[:12]),
                payload=dict(trace_payload, stage_policy=stage, collision_carrier=collision_reference['manifest']),
                committed_new_bytes=budget, commitment_inputs=[policy, *trace_inputs],
                retention=stage['artifact_retention'], expected_operation_ids=ids,
                operation_dependencies={child: [previous] for previous, child in zip(ids, ids[1:], strict=False)},
                action=execute, action_record=file_record(Path(__file__), 'required_evidence'),
                source_references=[{'manifest_record': record} for record in
                                   (*field_parents.values(), collision_reference['manifest'])],
                use_short_execution_path=True, completion_api=lambda: native_completion, artifact_store=artifact_store)
            owned['reported_status'] = result['status']
        reference = dict(manifest=result['manifest'], product_id='trajectory')
        hold_trial = hold_transport_trajectory if detector_trial else hold_first_prism_trajectory
        trajectory, asset = hold_trial(held, artifact_store, reference, drift_run=saved.run_id)
        applied = trajectory.metadata['prism_biases_v']
        if applied != [p1, p2]:
            raise ValueError('recorded P1/P2 voltages differ from the applied pair')
        if detector_trial:
            if (trajectory.metadata.get('source_stripe_workpoint') != detector_parent.run_id
                    or trajectory.metadata.get('detector_particle_ids') != list(detector_particle_ids)
                    or trajectory.metadata.get('physical_source_sha256') != physical_sha
                    or any(trajectory.metadata.get(key) != value for key, value in detector_voltage_evidence.items())):
                raise ValueError('recorded detector trial differs from its admitted cohort, field or sealed Stripe parent')
            return dict(trajectory=reference, trajectory_asset_id=asset, detector_particle_ids=list(detector_particle_ids),
                        **detector_voltage_evidence)
        if stripe_trial:
            if (trajectory.metadata.get('stripe_biases_v') != [s1, s2]
                    or trajectory.metadata.get('source_second_prism') != p2_saved.run_id):
                raise ValueError('recorded Stripe trial differs from its voltages or sealed parent')
            from msplatform.applications.mr_operating_point import _measure_stripe_trial

            observation = _measure_stripe_trial(trajectory, model, reference_particle_id, origin_target_y)
            return dict(trajectory=reference, trajectory_asset_id=asset, observation=observation,
                        prism_biases_v=applied, stripe_biases_v=[s1, s2])
        if trial_prism_biases_v is not None:
            observation = trajectory.metadata['post_prism_observation']
            return dict(trajectory=reference, trajectory_asset_id=asset, observation=observation, prism_biases_v=applied)
        run, work = artifact_store.begin_run(scope="mrtof", operation="field-execution")
        with artifact_store.run_writer(run):
            artifact_store.mark_running(run)
            write_json_atomic(work / 'first_prism.json', dict(trajectory=reference))
            return publish_workpoint(artifact_store, work, saved.design, Step.FIRST_PRISM, saved,
                                     run_id=run, required_assets=(asset,), request_run_id=request_run_id)


def _prism_continuation_trial_id(continuation_run_id, continuation_stamp, ordinal, *, stage='p2'):
    """Derive a single native stage identity from an admitted continuation."""
    import re
    from msplatform.contracts.artifact_naming import validate_run_id

    if (not isinstance(continuation_run_id, str)
            or re.fullmatch(r'[0-9a-f]{32}', continuation_run_id) is None
            or not isinstance(continuation_stamp, str)
            or type(ordinal) is not int or ordinal < 1 or stage not in ('p2', 'stripe', 'te1')):
        raise ValueError('MR prism continuation requires its sealed run, timestamp and positive trial ordinal')
    identifier = f'{continuation_stamp}__sim__simion__{stage}-{continuation_run_id}-{ordinal}'
    validate_run_id(identifier)
    return identifier


def _recover_prism_continuation_trial(held, store, run_id):
    """Resolve one deterministic stage identity through the same Store."""
    from msplatform.applications.mr_condition_sources import enter_native_stage, registered_native_manifest_record
    from msplatform.execution.native_source_guard import select_stage_terminal_record
    from msplatform.io.strict_json import load_json_object

    status = store.native_run_status(run_id)
    if status is None:
        return None
    if status['state'] not in ('ready', 'failed'):
        raise ValueError(f'MR prism trial {run_id} is not stopped and sealed: {status["state"]}')
    path = status['path'] / 'runs' / run_id / 'run_manifest.json'
    record = (registered_native_manifest_record(store, str(path)) if status['state'] == 'ready'
              else file_record(path, 'required_evidence'))
    record, manifest, _, _, _ = enter_native_stage(
        held, store, record, mode='mr_prism_transport', ready=status['state'] == 'ready')
    request = load_json_object(Path(manifest['inputs']['execution_request']['path']))
    if request['payload'].get('continuation_trial_run_id') != run_id:
        raise ValueError(f'MR prism trial {run_id} differs from its sealed continuation identity')
    if status['state'] == 'failed':
        completion_record = select_stage_terminal_record(manifest['outputs'], path.parent, 'execution_completion.json')
        completion = load_json_object(Path(completion_record['path']))
        operations = completion['writer_completion']['operations']
        fly_started = any(item['operation_id'] == 'fly' for item in operations)
        if not fly_started:
            raise ValueError(f'MR prism trial {run_id} failed before native Fly; no flight was charged')
        raise ValueError(f'MR prism trial {run_id} already failed after native Fly; its flight is charged')
    return {'manifest': record, 'product_id': 'trajectory'}


def _run_or_recover_transport_trial(store, request_run_id, stamp, stage, ordinal, run_trial):
    run_id = _prism_continuation_trial_id(request_run_id, stamp, ordinal, stage=stage)
    with ExitStack() as held:
        recorded = _recover_prism_continuation_trial(held, store, run_id)
        if recorded is not None:
            return {'trajectory': recorded}
        return run_trial(run_id)


def _prism_trial_field(pair, drift_result, trace_inputs):
    from msplatform.components.multi_reflection_tof.voltage_authority import resolve_voltage_authority
    from msplatform.io.file_identity import canonical_json_sha256

    p1, p2 = pair
    s1, s2 = drift_result['stripe_seed_biases_v']
    voltages = resolve_voltage_authority(
        dict(analyzer_electrode_voltages_v=trace_inputs['field_request']['analyzer_voltages_v']),
        dict(p1=p1, p2=p2, s1=s1, s2=s2), mirror_voltages_v=[0., *drift_result['voltages_v']])
    field_request = dict(trace_inputs['field_request'], analyzer_voltages_v=voltages['analyzer_electrode_voltages_v'])
    return field_request, canonical_json_sha256(dict(field_request=field_request, drive=trace_inputs['drive']))


def _hold_spent_prism_trial(held, store, attempt, *, drift, drift_result, trace_inputs, first_request,
                            ready=False):
    """Authenticate a stopped Fly and its commanded pair independently from its observation."""
    from msplatform.adapters.simion.standalone_pa_response_set import affine_native_voltages
    from msplatform.applications.mr_condition_sources import enter_native_stage, same_stage_record
    from msplatform.applications.pa_family_store import hold_store_pa_family_generation
    from msplatform.components.multi_reflection_tof.voltage_authority import PS_GROUPS
    from msplatform.execution.native_source_guard import select_stage_terminal_record
    from msplatform.io.strict_json import load_json_object

    if (not isinstance(attempt, Mapping) or set(attempt) != {'manifest', 'voltages_v'}
            or not isinstance(attempt['voltages_v'], (tuple, list)) or len(attempt['voltages_v']) != 2
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in attempt['voltages_v'])):
        raise ValueError('Spent MR prism flight needs its exact manifest and finite commanded voltage pair')
    record, manifest, _, _, hold = enter_native_stage(
        held, store, attempt['manifest'], mode='mr_prism_transport', ready=ready)
    request = load_json_object(Path(manifest['inputs']['execution_request']['path']))
    completion_record = select_stage_terminal_record(manifest['outputs'], Path(record['path']).parent,
                                                      'execution_completion.json')
    hold([completion_record], outputs_only=True)
    completion = load_json_object(Path(completion_record['path']))
    flights = [row for row in completion['writer_completion']['operations'] if row['operation_id'] == 'fly']
    if len(flights) != 1 or flights[0]['observation'].get('exit_confirmed') is not True:
        raise ValueError('Spent MR prism attempt has no confirmed stopped native Fly')
    payload = request['payload']
    if (payload.get('action') != 'trace_prism_transport'
            or any(payload.get(name) != trace_inputs[name] for name in
                   ('drive', 'propagation', 'numerics', 'plane_tolerance_mm'))
            or payload.get('reference_particle_id') != drift_result['reference_particle_id']):
        raise ValueError('Spent MR prism flight differs from the admitted transport controls')
    recorded_pair = payload.get('continuation_trial_voltages_v')
    if recorded_pair is not None and recorded_pair != list(attempt['voltages_v']):
        raise ValueError('Spent MR prism flight pair differs from its frozen continuation request')
    source_request = trace_inputs['field_request']['source_request']
    author = load_json_object(Path(source_request['path']))
    required = [source_request, author['composition_plan'], author['physical_model'],
                trace_inputs['source_record'], file_record(store.inspect_run(drift.run_id) / 'run_manifest.json')]
    commitments = request['capacity']['commitment_inputs']
    for wanted in required:
        if not any(same_stage_record(wanted, candidate) for candidate in commitments):
            raise ValueError('Spent MR prism flight differs from the sealed source, geometry or drift')
    for wanted in trace_inputs['clock_records'].values():
        if not any(Path(row.get('path', '')).name == Path(wanted['path']).name
                   and row.get('bytes') == wanted['bytes']
                   and str(row.get('sha256', '')).upper() == wanted['sha256'].upper() for row in commitments):
            raise ValueError('Spent MR prism flight differs from the sealed instrument clock')
    prior = first_request['capacity']['source_references']
    sources = request['capacity']['source_references']
    if not prior or not sources or not same_stage_record(prior[0]['manifest_record'], sources[0]['manifest_record']):
        raise ValueError('Spent MR prism flight differs from the admitted baseline field')

    field_request, physical_sha = _prism_trial_field(attempt['voltages_v'], drift_result, trace_inputs)
    if physical_sha != payload.get('physical_sha256'):
        raise ValueError('Spent MR prism voltage pair does not match the frozen physical source')
    family = payload.get('regional_voltage_family')
    if not isinstance(family, Mapping) or set(family) != {'cache_key', 'generation_sha256', 'settings_v'}:
        raise ValueError('Spent MR prism flight lacks its exact regional field generation')
    _, _, generation = held.enter_context(hold_store_pa_family_generation(
        store, family['cache_key'], family['generation_sha256'], verify_payload=False))
    identity = generation['identity']
    candidate = transport_field_requests(field_request, drive=trace_inputs['drive'],
        oa_instance='oa', oa_electrodes=trace_inputs['oa_electrodes'])['steady']
    if ({key: value for key, value in candidate.items() if key != 'analyzer_voltages_v'}
            != identity['geometry']['authority']
            or identity['geometry']['baseline_sha256'].upper() != prior[0]['manifest_record']['sha256'].upper()):
        raise ValueError('Spent MR prism field generation has different physical authority')
    basis = identity['basis_namespace']
    axes = tuple(str(PS_GROUPS[name][0] - 1) for name in ('p1', 'p2'))
    if basis.get('phase') != 'steady' or tuple(basis.get('axes', ())) != axes:
        raise ValueError('Spent MR prism field generation has different response axes')
    raw_vectors = basis['voltages']
    vectors = [{str(index): row[str(index)] for index in range(len(row))} for row in raw_vectors]
    candidate_vector = dict(zip(vectors[0], candidate['analyzer_voltages_v'], strict=True))
    if affine_native_voltages(vectors[0], vectors[1:], candidate_vector) != family['settings_v']:
        raise ValueError('Spent MR prism pair differs from its frozen native voltage settings')
    return str(Path(record['path']).resolve()), tuple(map(float, attempt['voltages_v'])), payload['physical_sha256']


def reuse_measured_prism_transport(store, first, selection, *, request_run_id, **inputs):
    """Reopen an authored measured P2 without starting any process or granting qualification."""
    from msplatform.applications.mr_condition_sources import enter_native_stage
    from msplatform.applications.mr_operating_point import (
        Step, _hold_workpoint_result, _prism_fit_angle_degrees, hold_first_prism_trajectory,
        hold_published_workpoint, measured_prism_producer, prism_target_tangent_ratio, publish_second_prism_workpoint,
    )
    from msplatform.components.multi_reflection_tof.prism_handoff import audit_two_prism_voltage_definition
    from msplatform.inputs.mr_physical_model import read_current_physical_model

    with (hold_published_workpoint(store, first.previous_run_id) as drift, ExitStack() as held):
        saved, original = held.enter_context(_hold_workpoint_result(store, first.run_id, expected_step=Step.FIRST_PRISM))
        if saved != first or drift.step is not Step.DRIFT_PERIOD or drift.design != first.design:
            raise ValueError("measured P2 requires the original P1 and drift workpoints")
        producer = measured_prism_producer(store, selection, saved)
        stage_id = _prism_continuation_trial_id(producer["run_id"], producer["stamp"], selection["ordinal"])
        reference = _recover_prism_continuation_trial(held, store, stage_id)
        if reference is None:
            raise ValueError("measured P2 trial was never sealed")
        trajectory, _ = hold_first_prism_trajectory(held, store, reference, drift_run=drift.run_id)
        _, first_manifest, _, _, _ = enter_native_stage(
            held, store, original.reference["manifest"], mode="mr_prism_transport", ready=True)
        first_request = load_json_object(Path(first_manifest["inputs"]["execution_request"]["path"]))
        drift_result = load_json_object(store.inspect_run(drift.run_id) / "drift_period.json")
        _hold_spent_prism_trial(held, store,
            {"manifest": reference["manifest"], "voltages_v": trajectory.metadata["prism_biases_v"]},
            drift=drift, drift_result=drift_result, trace_inputs=inputs, first_request=first_request, ready=True)
        conditions = held.enter_context(store.claim_verified(drift.design.conditions_asset_id))
        model = read_current_physical_model(conditions / "physical_model.json").document
        definition = audit_two_prism_voltage_definition(model)
        return publish_second_prism_workpoint(store, saved, trajectory_reference=reference,
            targets={"positive_mirror_turn_y_mm": definition["target_project_y_mm"],
                     "signed_low_field_angle_degrees": _prism_fit_angle_degrees(prism_target_tangent_ratio(drift_result))},
            tolerances=None, request_run_id=request_run_id)


def fit_prism_transport(
    context, *, artifact_store, first_prism,
    turn_y_tolerance_mm=None, angle_tolerance_degrees=None,
    maximum_trials, approved_native=False, recorded_trials=(), historical_trials=(), spent_trials=(),
    initial_voltages_v=None, stopped_regional_source=None, reuse_family=None,
    continuation_run_id=None, continuation_stamp=None, **trace_inputs,
):
    """Replay the saved trial prefix, then fit and publish the measured P1/P2 result."""
    import numpy as np
    from scipy.optimize import lsq_linear

    from msplatform.analysis.two_coordinate_control import accepted_secant_update

    from msplatform.applications.mr_operating_point import (
        Step, _hold_workpoint_result, hold_first_prism_trajectory, hold_published_workpoint,
        prism_target_tangent_ratio, publish_second_prism_workpoint, second_prism_seed,
        _prism_fit_angle_degrees,
    )
    from msplatform.components.multi_reflection_tof.prism_handoff import audit_two_prism_voltage_definition
    from msplatform.components.multi_reflection_tof.two_prism_transport import two_prism_initial_search_bounds
    from msplatform.components.multi_reflection_tof.workpoint_controller_state import relative_voltage_step
    from msplatform.inputs.mr_physical_model import read_current_physical_model
    from msplatform.io.strict_json import load_json_object

    if approved_native is not True:
        raise ValueError('MR prism fitting requires an explicitly approved native run')
    limits = (turn_y_tolerance_mm, angle_tolerance_degrees)
    if reuse_family is not None and (stopped_regional_source is not None or 'drive' not in trace_inputs
                                     or 'pulse' in trace_inputs['drive']):
        raise ValueError('Pinned PA generation requires a steady transport without a pending build')
    measured_only = all(value is None for value in limits)
    if (type(maximum_trials) is not int or maximum_trials < 1
            or (not measured_only and any(type(value) not in (float, int) or not math.isfinite(value) or value <= 0
                                         for value in limits))):
        raise ValueError('MR prism fitting requires paired positive finite criteria or neither, and a positive trial budget')
    if measured_only and continuation_run_id is None:
        raise ValueError('MR prism measurement needs a sealed author to account for every trial')
    if (not isinstance(recorded_trials, (list, tuple)) or len(recorded_trials) > maximum_trials
            or any(not isinstance(reference, Mapping) for reference in recorded_trials)):
        raise ValueError('Saved prism trials must be an ordered trajectory prefix within the total trial budget')
    recorded_trials = tuple(recorded_trials)
    if (continuation_run_id is None) != (continuation_stamp is None):
        raise ValueError('MR prism continuation requires both its sealed run and creation timestamp')
    if continuation_run_id is not None:
        _prism_continuation_trial_id(continuation_run_id, continuation_stamp, 1)
        if recorded_trials:
            raise ValueError('MR prism continuation discovers its own exact trial stages')
    if (not isinstance(historical_trials, (list, tuple))
            or not isinstance(spent_trials, (list, tuple))
            or len(historical_trials) + len(recorded_trials) + len(spent_trials) > maximum_trials
            or any(not isinstance(reference, Mapping) for reference in historical_trials)):
        raise ValueError('Historical prism trials must fit within the total trial budget')
    if (historical_trials or spent_trials) and initial_voltages_v is None:
        raise ValueError('Historical prism trials require an explicit new starting voltage pair')

    with hold_published_workpoint(artifact_store, first_prism.run_id) as parent:
        if parent != first_prism or parent.step is not Step.FIRST_PRISM:
            raise ValueError('MR prism fitting requires the sealed first-prism workpoint')
    with hold_published_workpoint(artifact_store, parent.previous_run_id) as saved, ExitStack() as bank_holds:
        if saved.design != parent.design or saved.step is not Step.DRIFT_PERIOD:
            raise ValueError('MR prism fitting requires the sealed drift workpoint')
        drift_result = load_json_object(artifact_store.inspect_run(saved.run_id) / 'drift_period.json')
        tangent_ratio = prism_target_tangent_ratio(drift_result)
        with artifact_store.claim_verified(saved.design.conditions_asset_id) as inputs:
            model = read_current_physical_model(inputs / 'physical_model.json').document
        definition = audit_two_prism_voltage_definition(model)
        bounds = two_prism_initial_search_bounds(model, charge_state=drift_result['reference_state']['charge_state'])
        lower, upper = zip(*bounds, strict=True)
        p1, p2 = second_prism_seed(artifact_store, parent)
        seed = p1, p2.prism_bias_v
        if any(type(value) not in (float, int) or not lo <= value <= hi
               for value, lo, hi in zip(seed, lower, upper, strict=True)):
            raise ValueError('P1/P2 seed voltages exceed the declared initial search window')

        history_pairs = set()
        history_order = []
        history_ids = set()
        spent_pairs = set()
        spent_physics = set()
        first_request = None
        if historical_trials or spent_trials:
            from msplatform.applications.mr_condition_sources import enter_native_stage, same_stage_record

            with _hold_workpoint_result(artifact_store, parent.run_id, expected_step=Step.FIRST_PRISM) as (point, original):
                if point != parent:
                    raise ValueError('Historical prism trials require the original first-prism workpoint')
                original_reference = original.reference
                _, first_manifest, _, _, _ = enter_native_stage(
                    bank_holds, artifact_store, original_reference['manifest'], mode='mr_prism_transport', ready=True)
                first_request = load_json_object(Path(first_manifest['inputs']['execution_request']['path']))
                source_request = trace_inputs['field_request']['source_request']
                author = load_json_object(Path(source_request['path']))
                required = [source_request, author['composition_plan'], author['physical_model'],
                            trace_inputs['source_record'],
                            file_record(artifact_store.inspect_run(saved.run_id) / 'run_manifest.json')]
                clocks = list(trace_inputs['clock_records'].values())
                def includes(records, item):
                    return any(row.get('bytes') == item['bytes']
                               and str(row.get('sha256', '')).lower() == item['sha256'].lower()
                               and same_stage_record(item, row) for row in records)

                def includes_clock(records, item):
                    return any(Path(row.get('path', '')).name == Path(item['path']).name
                               and row.get('bytes') == item['bytes']
                               and str(row.get('sha256', '')).lower() == item['sha256'].lower()
                               for row in records)

                first_inputs = first_request['capacity']['commitment_inputs']
                if (any(not includes(first_inputs, item) for item in required)
                        or any(not includes_clock(first_inputs, item) for item in clocks)):
                    raise ValueError('Historical prism source differs from the original first-prism input')
                payload_names = ('action', 'drive', 'propagation', 'numerics', 'reference_particle_id',
                                 'plane_tolerance_mm', 'mirror_turn')
                anchor = first_request['payload']
                if any(anchor[name] != trace_inputs[name] for name in
                       ('drive', 'propagation', 'numerics', 'plane_tolerance_mm')):
                    raise ValueError('Historical prism trace settings differ from the current request')
                if anchor['reference_particle_id'] != drift_result['reference_particle_id']:
                    raise ValueError('Historical prism reference particle differs from the drift workpoint')
                first_sources = [row['manifest_record'] for row in first_request['capacity']['source_references']]
                if not first_sources:
                    raise ValueError('Historical prism source requires the original field producer')
                for reference in historical_trials:
                    if set(reference) != {'manifest', 'product_id'} or reference['product_id'] != 'trajectory':
                        raise ValueError('Historical prism trial requires one exact trajectory reference')
                    trajectory, _ = hold_first_prism_trajectory(
                        bank_holds, artifact_store, reference, drift_run=saved.run_id)
                    _, manifest, _, _, _ = enter_native_stage(
                        bank_holds, artifact_store, reference['manifest'], mode='mr_prism_transport', ready=True)
                    prior = load_json_object(Path(manifest['inputs']['execution_request']['path']))
                    commitments = prior['capacity']['commitment_inputs']
                    prior_sources = [row['manifest_record'] for row in prior['capacity']['source_references']]
                    if (any(anchor[name] != prior['payload'].get(name) for name in payload_names)
                            or len(first_sources) != len(prior_sources)
                            or any(not same_stage_record(a, b) for a, b in zip(first_sources, prior_sources, strict=True))
                            or any(not includes(commitments, item) for item in required)
                            or any(not includes_clock(commitments, item) for item in clocks)
                            or trajectory.metadata.get('clock') != original.metadata.get('clock')):
                        raise ValueError('Historical prism trial differs from the original source or clock')
                    pair = trajectory.metadata.get('prism_biases_v')
                    if (not isinstance(pair, list) or len(pair) != 2
                            or any(type(value) not in (int, float) or not math.isfinite(value) for value in pair)):
                        raise ValueError('Historical prism trial lacks its finite applied voltage pair')
                    pair = tuple(map(float, pair))
                    if pair in history_pairs:
                        raise ValueError('Historical prism trial voltage pairs must be unique')
                    history_pairs.add(pair)
                    history_order.append(pair)
                    run_id = str(Path(reference['manifest']['path']).resolve())
                    if run_id in history_ids:
                        raise ValueError('Historical prism trial native identities must be unique')
                    history_ids.add(run_id)

                for attempt in spent_trials:
                    run_id, pair, physical_sha = _hold_spent_prism_trial(bank_holds, artifact_store, attempt,
                        drift=saved, drift_result=drift_result,
                        trace_inputs=trace_inputs, first_request=first_request)
                    if run_id in history_ids or pair in history_pairs or physical_sha in spent_physics:
                        raise ValueError('Spent MR prism flight is already included in the trial budget')
                    if any(str(Path(reference['manifest']['path']).resolve()) == run_id for reference in recorded_trials):
                        raise ValueError('Spent MR prism flight cannot also be a replayed trajectory')
                    history_ids.add(run_id)
                    history_pairs.add(pair)
                    spent_pairs.add(pair)
                    spent_physics.add(physical_sha)

        if initial_voltages_v is not None:
            if (not isinstance(initial_voltages_v, (list, tuple)) or len(initial_voltages_v) != 2
                    or any(type(value) not in (int, float) or not math.isfinite(value) or not lo <= value <= hi
                           for value, lo, hi in zip(initial_voltages_v, lower, upper, strict=True))):
                raise ValueError('MR prism starting voltages exceed the declared initial search window')

        recovered_count = 0
        if continuation_run_id is not None:
            missing = False
            for ordinal in range(len(history_pairs) + 1, maximum_trials + 1):
                trial_id = _prism_continuation_trial_id(continuation_run_id, continuation_stamp, ordinal)
                status = artifact_store.native_run_status(trial_id)
                if status is None:
                    missing = True
                elif missing:
                    raise ValueError('MR prism continuation has a gap in its exact trial stages')
                else:
                    recovered_count += 1

        targets = np.array([definition['target_project_y_mm'], _prism_fit_angle_degrees(tangent_ratio)])
        tolerances = None if measured_only else np.array(limits)
        profile = model['downstream_fixed_grid_workpoint_profile']
        scales = np.array([profile['position_residual_scale_mm'], profile['angle_residual_scale_degrees']])
        rank_tolerance = model['dual_stripe_l0']['determination_numerics']['relative_singular_value_rank_tolerance']
        trials = {}
        retained_bank = None
        def steady_bank(candidate, oa, *, required_generation):
            nonlocal retained_bank
            if retained_bank is None:
                retained_bank = _hold_steady_prism_voltage_family(bank_holds, context, store=artifact_store,
                    first=parent, field_request=candidate, drive=trace_inputs['drive'], oa_instance=oa,
                    oa_electrodes=trace_inputs['oa_electrodes'],
                    focused_input_asset=trace_inputs['focused_input_asset'], seed=seed, bounds=bounds,
                    profile=profile, required_generation=required_generation,
                    **({'reuse_family': reuse_family} if reuse_family is not None else {}),
                    **({'stopped_source': stopped_regional_source} if stopped_regional_source is not None else {}))
            if required_generation is not None and retained_bank[0]['generation_sha256'] != required_generation:
                raise ValueError('MR voltage family differs from its sealed recovery generation')
            return retained_bank

        bank_options = ({'steady_prism_bank': steady_bank}
                        if 'drive' in trace_inputs and 'pulse' not in trace_inputs['drive'] else {})

        class SpentPrismTrial(Exception):
            """The selected native Fly is stopped and already charged to this request."""

        class NoDistinctPrismProposal(ValueError):
            """No unused continuation voltage is representable within the authorized step."""

        recovered_seen = 0

        def budget_exhausted(reason):
            observed = next(reversed(trials.values()))[1] if trials else None
            return ValueError(f"{reason}: trials {len(history_pairs) + len(trials)}/{maximum_trials}, "
                              f"last turn Y (mm) and angle (degrees) "
                              f"{None if observed is None else observed.tolist()}, "
                              f"targets {targets.tolist()}, limits "
                              f"{None if tolerances is None else tolerances.tolist()}")

        def measure(voltages):
            nonlocal recovered_seen
            pair = tuple(map(float, voltages))
            if pair not in trials:
                if pair in history_pairs:
                    raise ValueError('MR prism trial was already flown in the recorded history')
                if spent_physics and _prism_trial_field(pair, drift_result, trace_inputs)[1] in spent_physics:
                    raise SpentPrismTrial()
                if len(history_pairs) + len(trials) >= maximum_trials:
                    raise budget_exhausted('MR prism fitting exhausted the native trial budget without convergence')
                replay = ({'recorded_trial_reference': recorded_trials[len(trials)]}
                          if len(trials) < len(recorded_trials) else {})
                if continuation_run_id is not None:
                    trial_id = _prism_continuation_trial_id(
                        continuation_run_id, continuation_stamp, len(history_pairs) + len(trials) + 1)
                    replay['continuation_trial_run_id'] = trial_id
                    recovered = _recover_prism_continuation_trial(bank_holds, artifact_store, trial_id)
                    if recovered is not None:
                        recovered_seen += 1
                        replay['recorded_trial_reference'] = recovered
                trial = trace_prism_transport(context, artifact_store=artifact_store, drift=saved,
                    trial_prism_biases_v=pair, approved_native=True, **replay, **bank_options, **trace_inputs)
                if trial['prism_biases_v'] != list(pair):
                    raise ValueError('MR prism trial observation belongs to a different voltage pair')
                measured = trial['observation']
                observed = np.array([measured['positive_mirror_turn_y_mm'],
                                     _prism_fit_angle_degrees(measured['tangent_ratio_vy_over_vz'])])
                if not np.isfinite(observed).all():
                    raise ValueError('MR prism fitting requires a finite turn and positive signed direction')
                trials[pair] = trial, observed
            return trials[pair][1]

        def passes(observed):
            return not measured_only and ((targets - tolerances <= observed) & (observed <= targets + tolerances)).all()

        def measure_from(anchor, candidate):
            candidate = np.array(candidate, dtype=float)
            while True:
                if tuple(candidate) in spent_pairs:
                    consumed = True
                else:
                    try:
                        return candidate, measure(candidate)
                    except SpentPrismTrial:
                        consumed = True
                if consumed:
                    if anchor is None:
                        raise ValueError('Spent MR prism initial flight has no measured or historical bounded anchor')
                    next_candidate = (np.array(anchor, dtype=float) + candidate) / 2
                    if np.array_equal(next_candidate, candidate) or np.array_equal(next_candidate, anchor):
                        raise NoDistinctPrismProposal('MR prism continuation has no distinct bounded voltage proposal')
                    candidate = next_candidate

        center = np.array(seed if initial_voltages_v is None else initial_voltages_v, dtype=float)
        anchor = history_order[-1] if history_order else None
        center, observed = measure_from(anchor, center)
        jacobian = None
        def has_trial_budget():
            return len(history_pairs) + len(trials) < maximum_trials

        while not passes(observed):
            if not has_trial_budget():
                if measured_only:
                    break
                raise budget_exhausted('MR prism fitting has no budget for a complete measured proposal')
            error = (observed - targets) / scales
            scale = np.maximum(np.abs(center), 1.0)
            radius = relative_voltage_step(profile, float(np.max(np.abs(error)))) * scale
            local_lo = np.maximum(lower, center - radius)
            local_hi = np.minimum(upper, center + radius)
            if not np.all(local_lo < local_hi):
                if measured_only:
                    break
                raise ValueError('MR prism fitting lacks a representable local voltage interval')
            if jacobian is None:
                columns = []
                for axis, value in enumerate(center):
                    if not has_trial_budget():
                        break
                    probe = center.copy()
                    probe[axis] = local_hi[axis] if value >= 0 else local_lo[axis]
                    if probe[axis] == value:
                        probe[axis] = local_lo[axis] if value >= 0 else local_hi[axis]
                    if measured_only and probe[axis] == value:
                        break
                    try:
                        probe, measured = measure_from(center, probe)
                    except NoDistinctPrismProposal:
                        if not measured_only:
                            raise
                        break
                    if passes(measured):
                        center, observed = probe, measured
                        break
                    columns.append((measured - observed) / scales / (probe[axis] - value))
                if passes(observed):
                    break
                if len(columns) != len(center) or not has_trial_budget():
                    if measured_only:
                        break
                    raise budget_exhausted('MR prism fitting has no budget for a complete measured proposal')
                jacobian = np.column_stack(columns)
            singular = np.linalg.svd(jacobian * scale, compute_uv=False)
            if singular[-1] <= singular[0] * rank_tolerance:
                if measured_only:
                    break
                raise ValueError('MR prism voltages do not independently control both observations')
            proposal = lsq_linear(jacobian, -error, bounds=(local_lo - center, local_hi - center))
            if not np.isfinite(proposal.x).all():
                raise ValueError('MR prism fitting produced a non-finite voltage proposal')
            if not proposal.success:
                if measured_only:
                    break
                raise ValueError('MR prism fitting has no bounded voltage proposal')
            candidate = np.clip(center + proposal.x, local_lo, local_hi)
            if tuple(candidate) in trials:
                if measured_only:
                    break
                raise ValueError('MR prism fitting has no distinct bounded voltage proposal')
            try:
                candidate, measured = measure_from(center, candidate)
            except NoDistinctPrismProposal:
                if not measured_only:
                    raise
                break
            if not passes(measured):
                if np.linalg.norm((measured - targets) / scales) >= np.linalg.norm(error):
                    if measured_only:
                        break
                    raise ValueError('MR prism bounded proposal did not improve the measured residual')
                jacobian = accepted_secant_update(jacobian, candidate - center, (measured - observed) / scales)
            center, observed = candidate, measured

        if len(trials) < len(recorded_trials):
            raise ValueError('Saved prism trial prefix extends beyond the accepted solution')
        if recovered_seen < recovered_count:
            raise ValueError('MR prism continuation has saved trial stages beyond the accepted solution')
        selected = next(reversed(trials)) if measured_only else tuple(center)
        axes = ('positive_mirror_turn_y_mm', 'signed_low_field_angle_degrees')
        return publish_second_prism_workpoint(artifact_store, parent,
            trajectory_reference=trials[selected][0]['trajectory'],
            targets=dict(zip(axes, map(float, targets), strict=True)),
            tolerances=None if measured_only else dict(zip(axes, map(float, tolerances), strict=True)),
            **({'request_run_id': continuation_run_id} if continuation_run_id is not None else {}))


def _planned_mirror_levels(plan):
    """Project the exact stored grid and published priority of a compiled plan."""
    levels=plan['levels']
    def grid(label):
        row=levels[label].get('consumer_grid',levels[label])
        return dict(origin_mm=row['box_mm'][:3],pitch_mm=row['pitch_mm'],dimensions=row['dimensions'],symmetry='x')
    return dict(parent=dict(grid=grid('parent')),refinement_windows=[
        dict(level_label=label,parent_label=levels[label]['parent_label'],active_box_mm=levels[label]['active_box_mm'],
             grid=grid(label),name=levels[label]['name']) for label in plan.get('window_labels',[])])


def plan_focused_mirror_sampling(source_request: Path, *, x_grid: Mapping, z_grid: Mapping) -> dict:
    """Compile the sampler's native ownership from one physical lattice and focused field request."""
    from msplatform.applications.mr_initial_field import compile_geometry_mirror_responses
    from msplatform.inputs.mr_physical_model import read_current_physical_model

    source = load_json_object(source_request)
    plans = compile_geometry_mirror_responses(source)['plans']
    model = read_current_physical_model(Path(source['physical_model']['path'])).document
    axis = model['mirror']['theory_requirements']['real_3d_l0_voltage_family_profile']['axis_probe_y_mm']
    plan = dict(schema_version=2, role='mr_mirror_response_sampling_plan', source_request=file_record(source_request),
                axis_y_mm=axis, x_grid=dict(x_grid), z_grid=dict(z_grid))
    regions = _mirror_regional_segments({group: _planned_mirror_levels(member) for group, member in plans.items()},
                                      plan, None)
    plan['regional_ownership'] = [dict(level_label=label, count=z['count']) for label, _, z in regions]
    _validate_mirror_sampling_scope(plan, model, plans['B']['levels']['parent'])
    return plan


@contextmanager
def _hold_focused_mirror_request(store, oa, *, controls, x_grid, z_grid):
    """Bind the native request and physical sampling plan at a stable Store path."""
    from msplatform.applications.mr_initial_field import GEOMETRY_MIRROR_RESPONSE_ROLE
    from msplatform.applications.mr_operating_point import hold_published_workpoint, resolve_focused_assembly
    from msplatform.applications.oa_focus_results import hold_focus_trace
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.inputs.mr_operations import MirrorResponseBasisRequest
    from msplatform.io.file_identity import canonical_json_sha256, file_sha256

    with hold_published_workpoint(store, oa.run_id) as saved:
        if saved != oa:
            raise ValueError('Mirror response requires the same sealed OA focus')
        composition = resolve_focused_assembly(store, saved)
        if 'oa_geometry_profile_id' in controls:
            raise ValueError('OA geometry profile is selected by the sealed Assembly, not mirror controls')
        oa_id = next(member['instance_id'] for member in composition['composition']['instances']
                     if member['component_id'] == 'orthogonal_accelerator')
        profile_id = composition['components'][oa_id].get('geometry_profile_id')
        focus = load_json_object(store.inspect_run(saved.run_id) / 'oa_focus.json')
        with (store.claim_verified(saved.design.conditions_asset_id) as inputs,
              hold_focus_trace(store, focus['source_run_id']) as observed):
            profile = load_json_object(inputs / 'oa_component_contract.json')['geometry_profiles'].get(
                profile_id)
            # For the closed two-zone OA, the provider profile owns the physical
            # solids. Placement, numerical grid and particle release may differ.
            if (file_sha256(observed['manifest_path']) != focus['source_manifest_sha256']
                    or profile is None or profile != observed['authority'].get('geometry_profile')):
                raise ValueError('Measured OA focus is not from the selected MR accelerator geometry')
            source = dict({'oa_geometry_profile_id': profile_id, **controls},
                          schema_version=1, role=GEOMETRY_MIRROR_RESPONSE_ROLE,
                          response_groups=['B', 'C', 'D', 'E'], basis_normalization_v=10000.,
                          diagnostic_ground_oa_detector=True)
            source.update({role: file_record(inputs / (role + '.json')) for role in MIRROR_GEOMETRY_INPUTS})
            key = 'mr-focused-response:' + canonical_json_sha256([oa.run_id, source, x_grid, z_grid])
            with store.claim_or_produce(key) as cached:
                if cached is not None:
                    asset, root = cached
                    yield asset, MirrorResponseBasisRequest(root / 'request.json', root / 'sampling_plan.json')
                    return
                with store.inplace_asset('conditions', key) as (asset, root, _, seal):
                    assembly_path = root / 'composition_plan.json'
                    request_path = root / 'request.json'
                    sampling_path = root / 'sampling_plan.json'
                    write_json_atomic(assembly_path, composition)
                    write_json_atomic(request_path, dict(source, composition_plan=file_record(assembly_path)))
                    try:
                        plan = plan_focused_mirror_sampling(request_path, x_grid=x_grid, z_grid=z_grid)
                    except (OSError, ValueError) as failure:
                        seal(failure_reason=str(failure))
                        raise
                    write_json_atomic(sampling_path, plan)
                    seal()
                    yield asset, MirrorResponseBasisRequest(request_path, sampling_path)


def run_focused_mirror_response(store, oa, *, context, controls, x_grid, z_grid, committed_new_bytes,
                                approved_native=False, run_id=None):
    """Run the existing guarded regional solver directly from the saved OA focus."""
    if approved_native is not True:
        raise ValueError('Focused mirror response requires explicit native approval')
    with _hold_focused_mirror_request(store, oa, controls=controls, x_grid=x_grid, z_grid=z_grid) as (asset, req):
        return run_mirror_response_basis(req, context=context, artifact_store=store,
            approved_native=approved_native, run_id=run_id, committed_new_bytes=committed_new_bytes,
            oa_focus_run=oa.run_id, focused_input_asset=asset)


def _admit_mirror_response_member(held, artifact_store, record, *, group, expected, source, source_record):
    from msplatform.applications.mr_condition_sources import enter_native_stage, stage_output
    from msplatform.io.manifest_records import record_path

    _, manifest, _, _, hold = enter_native_stage(held, artifact_store, record,
        mode='mirror_response_field_provider', ready=True)
    descriptor_record, member = stage_output(held, manifest, hold, 'response_basis.json')
    if (member.get('role') != 'mrtof_paired_mirror_response_member'
            or member.get('response_group') != group
            or member.get('active_electrode_ids') != expected['active_electrode_ids']
            or member.get('basis_normalization_v') != 10000.
            or member.get('fly_authorized') is not False or member.get('qualification_passed') is not False
            or member.get('source_records', {}).get('source_request') != source_record
            or any(member['source_records'].get(key) != source[key] for key in ('physical_model', 'numerical_contract'))):
        raise ValueError('Mirror response member identity differs: ' + group)
    layout=_planned_mirror_levels(expected)
    windows=layout['refinement_windows']
    observed=member.get('refinement_windows',[])
    if (member.get('schema_version')!=(2 if windows else 1) or member['parent']['grid']!=layout['parent']['grid']
            or not isinstance(observed,list) or len(observed)!=len(windows)
            or any(any(got.get(key)!=value for key,value in wanted.items()) for got,wanted in zip(observed,windows,strict=True))):
        raise ValueError('Mirror response member grid or regional priority differs: '+group)
    root=Path(record['path']).parent
    levels=[('parent',member['parent']),*((row['level_label'],row) for row in observed)]
    pa_outputs=[row for row in manifest['outputs'] if record_path(row,base_dir=root).suffix.lower()=='.pa']
    selected={}
    for label,level in levels:
        pa=Path(level['pa_path']).resolve(strict=True)
        matches=[row for row in pa_outputs if record_path(row,base_dir=root)==pa]
        if len(matches)!=1 or any(row==matches[0] for row in selected.values()):
            raise ValueError('Mirror response member requires unique sealed ordinary PA levels: '+group)
        if windows:
            basename='c0_static.pa' if label=='parent' else 'c0_local.pa'
            if (pa!=root/'simion'/label/basename
                    or level.get('manifest')!=str(root/'run_manifest.json')
                    or (label!='parent' and level.get('parent_manifest')!=str(root/'run_manifest.json'))):
                raise ValueError('Mirror response member PA escapes its sealed level: '+label)
        selected[label]=matches[0]
    if len(selected)!=len(pa_outputs):
        raise ValueError('Mirror response member contains extra ordinary PA levels: '+group)
    hold(list(selected.values()),outputs_only=True)
    member['pa_record']=selected['parent']
    if windows:
        member['regional_pa_records']=selected
    return member,descriptor_record


def _simion_field_process_limits(limits):
    """Project the field contract's SIMION duration into the managed process cap."""
    required = {'wall_clock_seconds_by_solver', 'transient_run_directory_bytes',
                'process_tree_working_set_bytes', 'minimum_system_available_memory_bytes',
                'compact_final_retained_bytes','automatic_retry_count'}
    if not isinstance(limits, Mapping) or set(limits) != required:
        raise ValueError('SIMION fields require their exact common bounded limits')
    values = {name: limits[name] for name in required - {'wall_clock_seconds_by_solver'}}
    by_solver = limits['wall_clock_seconds_by_solver']
    seconds = by_solver.get('simion') if isinstance(by_solver, Mapping) else None
    if (type(seconds) is not int or seconds <= 0
            or type(values['automatic_retry_count']) is not int or values['automatic_retry_count'] != 0
            or any(type(value) is not int or value <= 0 for name,value in values.items()
                   if name != 'automatic_retry_count')):
        raise ValueError('SIMION fields require their exact common bounded limits')
    return dict(values,wall_clock_seconds=seconds)


def run_mirror_response_basis(request, *, context, artifact_store, approved_native=False,
                              run_id=None, committed_new_bytes=None, oa_focus_run=None, focused_input_asset=None):
    """Publish four distinct paired responses and one sampled basis under one Store owner."""
    from msplatform.applications import mr_condition_sources, mr_operating_point
    from msplatform.applications.mr_condition_sources import enter_native_stage, registered_native_manifest_record
    from msplatform.applications.mr_initial_field import (
        GEOMETRY_MIRROR_RESPONSE_ROLE, compile_geometry_mirror_responses, compile_mirror_response_request,
    )
    from msplatform.execution.native_artifact_controls import current_native_artifact_scope
    from msplatform.execution.owner import standalone_native_store
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.execution.stage_sources import guard_source_file
    from msplatform.contracts.artifact_naming import validate_run_id
    from msplatform.inputs.mr_operations import MirrorResponseBasisRequest
    from msplatform.inputs.mr_physical_model import read_current_physical_model
    from msplatform.io.manifest_records import validate_file_record

    if type(request) is not MirrorResponseBasisRequest:
        raise TypeError('expected MirrorResponseBasisRequest')
    if approved_native is not True or not context.tools.get('simion'):
        raise ValueError('Mirror response basis requires explicit native approval and SIMION')
    if not Path(context.tools['simion']).is_file():
        raise FileNotFoundError('The explicit SIMION executable does not exist')
    if os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN'):
        raise ValueError('Mirror response basis cannot inherit an outer host resource token')
    if current_managed_native_store() is not None:
        raise ValueError('Mirror response basis requires its own reservation')
    if type(committed_new_bytes) is not int or committed_new_bytes <= 0:
        raise ValueError('Mirror response basis requires an explicit positive commitment')
    if request.members is not None and not isinstance(request.members, Mapping):
        raise ValueError('Mirror response reuse requires an explicit member mapping')
    supplied = dict(request.members or {})
    groups = ('B', 'C', 'D', 'E')
    if set(supplied) - set(groups):
        raise ValueError('Mirror response reuse has an unknown group')
    supplied = {group: Path(path).resolve(strict=True) for group, path in supplied.items()}
    if len(set(supplied.values())) != len(supplied):
        raise ValueError('Mirror response reuse cannot alias member stages')
    stage, policy = read_stage_policy(context, 'mr_mirror_response_basis', required_roles=('required_evidence', 'solver_native_binary'))
    limits = stage['limits']
    run_id = run_id or datetime.now().strftime('%Y%m%d_%H%M%S') + '__sim__simion__mirror-response-basis'
    validate_run_id(run_id)
    for suffix in ('b', 'c', 'd', 'e', 'samples'):
        validate_run_id(run_id + '__' + suffix)
    with ExitStack() as held:
        host_policy_record = guard_source_file(held, context.policy_path)
        host_policy = load_json_object(context.policy_path)
        profile_name = host_policy.get('stages', {}).get('SIMION/mirror_response_sampling')
        profile = host_policy.get('profiles', {}).get(profile_name, {})
        if (type(profile.get('memory_bytes')) is not int
                or profile['memory_bytes'] < limits['process_tree_working_set_bytes']):
            raise ValueError('Mirror sampling requires an explicit host stage profile covering its memory cap')
        source_guard = guard_source_file(held, Path(request.request))
        sampling_record = guard_source_file(held, Path(request.sampling_plan))
        source = load_json_object(Path(source_guard['path']))
        sampling = load_json_object(Path(sampling_record['path']))
        fresh = source.get('role') == GEOMETRY_MIRROR_RESPONSE_ROLE
        if fresh != (oa_focus_run is not None) or fresh != (focused_input_asset is not None):
            raise ValueError('Geometry-first response requires its sealed OA focus workpoint and solver input')
        if fresh:
            archive = held.enter_context(artifact_store.claim_verified(focused_input_asset))
            if (Path(source_guard['path']), Path(sampling_record['path'])) != (
                archive / 'request.json', archive / 'sampling_plan.json',
            ) or Path(source['composition_plan']['path']) != archive / 'composition_plan.json':
                raise ValueError('Focused response paths differ from the sealed solver input')
        source_record = validate_file_record(sampling.get('source_request'), 'sampling source request')
        if any(source_record.get(key) != source_guard.get(key) for key in ('path', 'bytes', 'sha256', 'exists')):
            raise ValueError('Mirror sampling plan must bind the exact source request')
        bound = {'source_request': source_guard, 'sampling_plan': sampling_record, 'host_policy': host_policy_record}
        roles = (*MIRROR_GEOMETRY_INPUTS, 'composition_plan')
        for key in roles if fresh else (*roles, 'exact_k_manifest'):
            record = source[key]
            current = guard_source_file(held, Path(record['path']))
            if any(current.get(name) != record.get(name) for name in ('path', 'bytes', 'sha256', 'exists')):
                raise ValueError('Mirror response source record differs: ' + key)
            bound[key] = current
        if fresh:
            design, bound['oa_focus_manifest'] = mr_operating_point.hold_focused_mirror_sources(held, artifact_store, bound, run=oa_focus_run)
            source_assets = (design.assembly_asset_id, design.conditions_asset_id, focused_input_asset)
            plans = compile_geometry_mirror_responses(source)
        else:
            exact = registered_native_manifest_record(artifact_store, bound['exact_k_manifest']['path'])
            _, exact_manifest, _, _, exact_hold = enter_native_stage(held, artifact_store, exact,
                mode='analytic_mirror_exact_k_operating_point', ready=True)
            exact_hold(list(exact_manifest['outputs']), outputs_only=True)
            source_assets = (artifact_store.native_run_status(Path(exact['path']).parent.name)['asset_id'],)
            plans = compile_mirror_response_request(source)
        model = read_current_physical_model(Path(bound['physical_model']['path'])).document
        _validate_mirror_sampling_scope(sampling, model, plans['plans']['B']['levels']['parent'])
        if any(not plan.get('window_labels') for plan in plans['plans'].values()):
            raise ValueError('Mirror response requires a regional field plan for every group')
        layout = {group: _planned_mirror_levels(plan) for group, plan in plans['plans'].items()}
        expected = sampling['regional_ownership']
        _mirror_regional_segments(layout, sampling, expected)  # Check before any field starts.
        operations = [f'sample_mirror_responses_{i:02d}' for i in range(1, len(expected) + 1)]
        source_limits = plans['plans']['B']['levels']['parent']['resource_limits']
        field_limits = _simion_field_process_limits(source_limits)
        if any(level['resource_limits'] != source_limits
               for plan in plans['plans'].values() for level in plan['levels'].values()):
            raise ValueError('SIMION fields require their exact common bounded limits')
        missing = tuple(group for group in groups if group not in supplied)
        required_bytes = sum(plans['plans'][group]['committed_new_bytes'] for group in missing)
        if committed_new_bytes < required_bytes + limits['transient_run_directory_bytes']:
            raise ValueError('Mirror response commitment must include missing plans and the full sampling budget')
        members, reused_assets = {}, []
        for group in groups:
            if group not in supplied:
                continue
            record = registered_native_manifest_record(artifact_store, str(supplied[group]))
            member, descriptor_record = _admit_mirror_response_member(held, artifact_store, record,
                group=group, expected=plans['plans'][group], source=source, source_record=source_record)
            members[group] = member
            bound['member_' + group], bound['member_descriptor_' + group] = record, descriptor_record
            reused_assets.append(artifact_store.native_run_status(Path(record['path']).parent.name)['asset_id'])
        host = {name: str(getattr(context, name)) for name in
                ('workspace', 'python_executable', 'powershell_executable', 'host_state_path', 'policy_path', 'execution_root')}
        host['tools'] = {name: str(path) for name, path in context.tools.items()}
        exporter = Path(str(files('msplatform').joinpath(_MIRROR_RESPONSE_EXPORTER))).resolve(strict=True)
        exporter_record = guard_source_file(held, exporter)
        owner_record = guard_source_file(held, Path(__file__))
        source_code = [guard_source_file(held, Path(mr_condition_sources.__file__))]
        if fresh:
            source_code.append(guard_source_file(held, Path(mr_operating_point.__file__)))
        deadline = time.monotonic() + limits['wall_clock_seconds']
        def remaining_limits(original):
            remaining = math.floor(deadline - time.monotonic())
            if remaining <= 0:
                raise TimeoutError('Mirror response case wall budget exhausted before the next stage')
            return dict(original, wall_clock_seconds=min(original['wall_clock_seconds'], remaining))
        with standalone_native_store(artifact_store, task_key='mirror-response:' + run_id,
                                     budget=committed_new_bytes, required_assets=(*source_assets, *reused_assets)) as scope:
            controls = current_native_artifact_scope()
            if (controls is None or controls['store'] is not artifact_store
                    or controls['run_id'] != scope['parent_run_id']):
                raise ValueError('Mirror response requires its protected Store parent')
            for group in missing:
                member_run = run_id + '__' + group.lower()
                member_request = controls['work_directory'] / ('mirror_response_' + group + '.json')
                write_json_atomic(member_request, dict(schema_version=1, role='mr_mirror_response_member_request',
                    source_request=source_record, response_group=group))
                child = run_provider(context, artifact_store=artifact_store, kind='field_simion',
                    arguments=dict(RequestPath=str(member_request), RunId=member_run, Approved=True,
                        PythonExe=str(context.python_executable), HostContextJson=json.dumps(host)),
                    policy=policy, limits=remaining_limits(field_limits))
                if child.get('status') != 'success' or child.get('writers_confirmed') is not True:
                    raise ValueError('Mirror response member did not finish and stop: ' + group)
                record = registered_native_manifest_record(artifact_store, child['manifest']['path'])
                member, descriptor_record = _admit_mirror_response_member(held, artifact_store, record,
                    group=group, expected=plans['plans'][group], source=source, source_record=source_record)
                members[group] = member
                bound['member_' + group] = record
                bound['member_descriptor_' + group] = descriptor_record
            sample_id = run_id + '__samples'
            sampling_limits = remaining_limits(limits)
            result = run_managed_stage(context, artifact_store=artifact_store,
                descriptor=dict(project='multi_reflection_tof', mode='mirror_paired_response_samples', software=['SIMION 2020', 'Python 3.11']),
                run_id=sample_id, payload=dict(source_records=bound, qualification='not_an_operating_point'),
                committed_new_bytes=limits['transient_run_directory_bytes'], commitment_inputs=[policy, owner_record, exporter_record, *source_code, *bound.values()],
                retention=stage['artifact_retention'], expected_operation_ids=operations,
                operation_dependencies={op:[prior] for prior,op in zip(operations,operations[1:])},
                action=partial(_sample_mirror_responses, members=members, sampling_plan=sampling, sources=bound,
                               exporter=exporter, limits=sampling_limits,
                               reused_groups=tuple(group for group in groups if group in supplied),
                               new_groups=missing), action_record=owner_record,
                use_short_execution_path=True, completion_api=no_particle_batch_completion_api)
            scope['reported_status'] = result['status']
        return dict(result, store_run_id=scope['parent_run_id'])


@contextmanager
def transport_from_first_prism(store, first, context):
    """Recover the original transport inputs from one sealed first-prism flight."""
    import base64
    import hashlib
    from importlib.resources import files

    from msplatform.adapters.simion.two_zone_electrodes import resolve_closed_two_zone_electrodes
    from msplatform.applications.mr_condition_sources import enter_native_stage, same_stage_record
    from msplatform.applications.mr_operating_point import Step, _hold_workpoint_result, hold_published_workpoint
    from msplatform.applications.mr_geometry_admission import read_accelerator_geometry_authority
    from msplatform.inputs.mr_physical_model import read_current_physical_model
    from msplatform.io.file_identity import canonical_json_sha256

    with ExitStack() as held:
        point, trajectory = held.enter_context(_hold_workpoint_result(store, first.run_id, expected_step=Step.FIRST_PRISM))
        if point != first:
            raise ValueError('Transport recovery requires the exact saved first-prism workpoint')
        drift = held.enter_context(hold_published_workpoint(store, point.previous_run_id))
        if drift.step is not Step.DRIFT_PERIOD or drift.design != point.design:
            raise ValueError('Transport recovery requires the matching saved drift workpoint')
        sources = held.enter_context(hold_prism_transport_sources(store, drift))
        _, manifest, _, _, _ = enter_native_stage(
            held, store, trajectory.reference['manifest'], mode='mr_prism_transport', ready=True)
        request = load_json_object(Path(manifest['inputs']['execution_request']['path']))
        payload = request['payload']
        if payload.get('action') != 'trace_prism_transport' or 'pulse' in payload['drive']:
            raise ValueError('Transport recovery requires the original steady first-prism flight')
        references = [row['manifest_record'] for row in request['capacity']['source_references']]
        if len(references) != 2 or not same_stage_record(references[-1], payload['collision_carrier']):
            raise ValueError('Transport recovery requires one original field and collision producer')
        _, field_manifest, _, _, field_hold = enter_native_stage(
            held, store, references[0], mode='native_static_field_provider', ready=True)
        field_record = field_manifest['inputs']['request']
        field_hold([field_record])
        frozen_field = load_json_object(Path(field_record['path']))
        if not same_stage_record(frozen_field['source_request'], sources['source_request']):
            raise ValueError('Transport field belongs to a different focused source')
        field_request = {name: frozen_field[name] for name in
                         ('source_request', 'analyzer_voltages_v', 'detector_voltage_v')}

        oa_root = Path(sources['source_record']['path']).parent
        oa_manifest = load_json_object(oa_root / 'run_manifest.json')
        def source_document(name):
            record = oa_manifest['files'][name]
            path = oa_root / name
            held.enter_context(guarded_file_identity(path, expected_bytes=record['bytes'],
                                                     expected_sha256=record['sha256']))
            return load_json_object(path)

        author = source_document('author.json')
        oa_model = source_document('oa_focus_model.json')
        snapshots = source_document('resolved.json')['resource_snapshots']
        epoch = source_document('oa_focus_source_packet.json')['clock']
        plan = load_json_object(Path(sources['source_request']['path']))
        model = read_current_physical_model(Path(plan['physical_model']['path'])).document
        authority = read_accelerator_geometry_authority(model,
            component_contract_path=Path(plan['oa_component_contract']['path']),
            geometry_profile_id=plan['oa_geometry_profile_id'])
        groups = resolve_closed_two_zone_electrodes(authority['accelerator_requirements'],
            geometry_profile_id=plan['oa_geometry_profile_id'], geometry_profile=authority['geometry_profile']).to_dict()
        mapping = {row['local_pa_electrode_id']: row['component_electrode_id'] for row in
                   (groups['grounded_enclosure'], groups['repeller'], *groups['grid_supports'], *groups['rings'])}
        oa_electrodes = {row['electrode_group_id']: mapping[row['native_targets'][0]['electrode_id']]
                         for row in oa_model['native_drive_rows']}
        composition = load_json_object(Path(plan['composition_plan']['path']))
        components = composition['components']
        oa, = (key for key in composition['scope']['instance_ids']
               if components[key]['component_id'] == 'orthogonal_accelerator')
        source_oa, = author['drive']['groups']
        drive = dict(groups={oa: author['drive']['groups'][source_oa]}, clock=epoch)
        if drive != payload['drive'] or transport_field_requests(
                field_request, drive=drive, oa_instance=oa, oa_electrodes=oa_electrodes) != {'steady': frozen_field}:
            raise ValueError('Transport recovery differs from the original field or drive')
        physical_sha = canonical_json_sha256(dict(field_request=field_request, drive=drive))
        if (str(payload.get('physical_sha256', '')).upper() != physical_sha.upper()
                or str(trajectory.metadata.get('physical_source_sha256', '')).upper() != physical_sha.upper()):
            raise ValueError('Transport recovery differs from the original flight physical identity')
        clocks = {}
        for key, name in (('clock_authority', 'instrument_clock_authority_v1.json'),
                          ('instrument_epoch', 'instrument_epoch_v1.json')):
            record = file_record(Path(str(files('msplatform').joinpath('examples', name))), 'required_evidence')
            original = snapshots[name]
            frozen = base64.b64decode(original['bytes_base64'], validate=True)
            if (record['bytes'] != len(frozen)
                    or record['sha256'].lower() != original['sha256'].lower()
                    or hashlib.sha256(frozen).hexdigest() != original['sha256'].lower()):
                raise ValueError('Transport recovery clock resource differs from the original release')
            held.enter_context(guarded_file_identity(Path(record['path']), expected_bytes=record['bytes'],
                                                     expected_sha256=record['sha256']))
            clocks[key] = record
        if trajectory.metadata.get('clock') != epoch:
            raise ValueError('Transport recovery clock differs from the original first-prism trajectory')
        yield dict(field_request={key: value for key, value in field_request.items() if key != 'source_request'},
                   oa_electrodes=oa_electrodes, drive=drive, clock_records=clocks,
                   propagation=payload['propagation'], numerics=payload['numerics'],
                   plane_tolerance_mm=payload['plane_tolerance_mm'])


def _last_contract_workpoint(store, request_run_id, anchor, explicit_resume, detector_step, *,
                             start_from=None, stop_after=None):
    """Follow the unique contiguous chain of published workpoints for this author."""
    from msplatform.applications.mr_operating_point import (
        Step, hold_published_workpoint, operating_point_predecessor, operating_point_steps,
        require_operating_point_stop,
    )

    previous = anchor
    start = stopped = None
    predecessor = operating_point_predecessor(start_from, detector_step, stop_after) if start_from is not None else None
    predecessor_run = None
    steps = operating_point_steps(detector_step)
    if anchor is not None:
        with hold_published_workpoint(store, anchor) as point:
            if point.step not in steps:
                raise ValueError("change the detector policy from the saved Stripe workpoint, not a detector result")
            start = point.step
            if start is predecessor:
                predecessor_run = anchor
            steps = steps[steps.index(start) + 1:]
    children = {}
    for row in store.list_runs(scope='mrtof'):
        if (row['execution_status'] != 'succeeded' or
                Path(row['run_path']).parent.name not in {'field-execution', 'operating-point'}):
            continue
        path = store.inspect_run(row['run_id']) / 'summary.json'
        summary = load_json_object(path)
        if summary.get('request_run_id') != request_run_id:
            continue
        parent = summary['previous_run_id']
        if summary['role'] != 'mr_operating_point' or parent in children:
            raise ValueError('MR operating request has a conflicting published workpoint')
        children[parent] = (Step(summary['step']), row['run_id'])
    matched = explicit_resume in (None, anchor)
    for step in steps:
        child = children.pop(previous, None)
        if child is None:
            break
        found, previous = child
        if found != step:
            raise ValueError('MR operating request skips a required workpoint')
        if explicit_resume == previous:
            matched = True
            start = found
        if found is stop_after:
            stopped = previous
        if found is predecessor:
            predecessor_run = previous
    if children or not matched:
        raise ValueError('MR workpoint does not belong to one continuous request lineage')
    require_operating_point_stop(stop_after, detector_step, after=start)
    selected = stopped if stopped is not None else previous
    if start_from is not None:
        if (explicit_resume is not None and start is not predecessor) or (predecessor is None and anchor is not None):
            raise ValueError('MR start_from does not match the resume workpoint')
        if predecessor is not None and predecessor_run is None:
            raise ValueError(f'MR start_from needs a sealed {predecessor.value} workpoint in this request')
        if predecessor_run not in (None, anchor, explicit_resume, selected):
            with hold_published_workpoint(store, predecessor_run) as point:
                if point.step is not predecessor:
                    raise ValueError('MR start_from predecessor differs from the sealed workpoint')
    return selected


def run_native_operating_point(request: "MrOperatingPointRequest", *, artifact_store, context,
                               approved_native: bool = False, source_revision: str | None = None) -> Workpoint:
    """Execute the authorized author or resume its last published, matching workpoint."""
    from dataclasses import fields, replace
    from msplatform.applications.mr_operating_point import (
        Step, detector_request_step, hold_operating_point_request,
    )
    from msplatform.io.file_identity import file_sha256

    if approved_native is not True:
        raise ValueError("MR native operating point requires explicit execution approval")
    start_from = Step(request.start_from) if request.start_from is not None else None
    stop_after = Step(request.stop_after) if request.stop_after is not None else None
    bare_resume = request.resume is not None and all(
        getattr(request, field.name) is None for field in fields(request)
        if field.name not in {'resume', 'start_from', 'stop_after'})
    selector = {'resume_run_id': request.resume} if bare_resume else {'request': request}
    with hold_operating_point_request(artifact_store, context=context, source_revision=source_revision,
                                      **selector) as contract:
        contract_id, stamp, original, policy, overrides, revision = contract
        if source_revision is not None and revision != source_revision:
            raise ValueError('Current MR software revision differs from the authorized request')
        environment = context.environment
        if bare_resume:
            if (context.stage_policy_path is not None and
                    file_sha256(context.stage_policy_path) != file_sha256(policy)):
                raise ValueError('Current MR stage policy differs from the authorized request')
            if (environment or {}).get('overrides', {}) != overrides:
                raise ValueError('Current MR engineering overrides differ from the authorized request')
        if environment is not None:
            environment.update(overrides=overrides, stage_policy_path=str(policy))
        context = replace(context, stage_policy_path=policy,
                          _environment_json=json.dumps(environment) if environment is not None else None)
        explicit = None if request.resume == contract_id else request.resume
        latest = _last_contract_workpoint(artifact_store, contract_id, original.resume, explicit,
                                          detector_request_step(original.detector_fit),
                                          start_from=start_from, stop_after=stop_after)
        try:
            return _continue_operating_point(original, artifact_store=artifact_store, context=context,
                source_revision=revision, request_run_id=contract_id, stamp=stamp, resume=latest,
                stop_after=stop_after)
        except (Exception, KeyboardInterrupt) as failure:
            failure.add_note(f'MR operating request run_id: {contract_id}')
            raise


def _continue_operating_point(request, *, artifact_store, context, source_revision, request_run_id, stamp, resume,
                              stop_after=None):
    """Consume the frozen scientific and engineering inputs for remaining stages."""
    from msplatform.applications.mr_operating_point import (
        Design, Step, _require_detector_focus, detector_request_step, fit_stripe_workpoint, hold_published_workpoint,
        measure_detector_focus,
        publish_detector_workpoint, publish_drift_period_workpoint, publish_oa_focus_workpoint,
        publish_sampled_mirror_workpoint, solve_operating_point,
    )
    from msplatform.applications.native_tracing import run_native_trace
    from msplatform.io.strict_json import load_json_object

    store = artifact_store
    hold = partial(hold_published_workpoint, store)
    detector_step = detector_request_step(request.detector_fit)

    def options(value, stage):
        if value is None:
            raise ValueError(f"MR {stage} requires its authored calculation inputs")
        return value

    def publish(function, start, **inputs):
        run, work = store.begin_run(scope="mrtof", operation="operating-point")
        with store.run_writer(run):
            store.mark_running(run)
            try:
                return function(store, work, start, run_id=run, request_run_id=request_run_id, **inputs)
            except BaseException as failure:
                status = store.run_status(run)
                if status["execution_status"] == "running" and status["publication_status"] != "publishing":
                    store.finish_run(run, "cancelled" if isinstance(failure, KeyboardInterrupt) else "failed",
                                     reason=str(failure))
                failure.add_note("Store run_id: " + run)
                raise

    @contextmanager
    def transport_inputs(start, *, first=None):
        with ExitStack() as held:
            authored = (held.enter_context(transport_from_first_prism(store, first, context))
                        if request.transport is None and first is not None else options(request.transport, "transport"))
            if 'reuse_fields' in authored and (not isinstance(authored['reuse_fields'], Mapping)
                    or not isinstance((request.prism_fit or {}).get('reuse_family'), Mapping)):
                raise ValueError('Pinned transport requires the original regional PA generation')
            sources = held.enter_context(hold_prism_transport_sources(store, start))
            yield dict(authored, field_manifests={}, focused_input_asset=sources["focused_input_asset"],
                       source_record=sources["source_record"], field_request=dict(
                           authored["field_request"], source_request=sources["source_request"]))

    def trace(start, inputs, **trial):
        return trace_prism_transport(context, artifact_store=store, drift=start,
                                            approved_native=True, **inputs, **trial)

    def publish_oa_ingress(chosen):
        inputs = options(request.oa, "OA focus")
        source = inputs.get("source_run_id")
        oa_request = inputs.get("request")
        if (source is None) == (oa_request is None):
            raise ValueError("MR OA focus needs either a native trace request or a sealed source run")
        if oa_request is not None:
            source = run_native_trace(oa_request, context=context, artifact_root=store.root,
                                      high_water_bytes=store.high, low_water_bytes=store.low,
                                      safety_bytes=store.safety, reserve_bytes=inputs["reserve_bytes"],
                                      source_revision=source_revision)["run_id"]
        return publish_oa_focus_workpoint(store, chosen, source_run_id=source, request_run_id=request_run_id,
                                          reference_particle_id=inputs["reference_particle_id"])

    class NativeCalculations:
        def solve_mirror(self, _chosen, start):
            fit = options(request.mirror_fit, "mirror fit")
            field = options(request.mirror_field, "mirror field")
            if "response_reuse" in fit:
                raise ValueError("Mirror source reuse is selected in mirror_field, not mirror_fit")
            if isinstance(field, Mapping) and "reuse_response_run" in field:
                from msplatform.applications.mr_condition_sources import registered_native_manifest_record

                field = dict(field)
                response_run = field.pop("reuse_response_run")
                source = store.native_run_status(response_run) if isinstance(response_run, str) and response_run else None
                if source is None or source["state"] != "ready":
                    raise ValueError("Mirror reuse requires an explicit ready sampled response run in this Store")
                path = source["path"] / "runs" / response_run / "run_manifest.json"
                record = registered_native_manifest_record(store, str(path))
                field.pop("committed_new_bytes", None)  # No native field is allocated on a reuse request.
                with _hold_focused_mirror_request(store, start, **field) as (asset, _):
                    return publish(publish_sampled_mirror_workpoint, start, response_run=response_run,
                        response_reuse=dict(focused_input_asset=asset, response_manifest_sha256=record["sha256"]), **fit)
            response = run_focused_mirror_response(store, start, context=context, approved_native=True, **field)
            if response["status"] != "success" or response["writers_confirmed"] is not True:
                raise ValueError("MR mirror response did not complete and stop")
            response_run = Path(response["manifest"]["path"]).parent.name
            return publish(publish_sampled_mirror_workpoint, start, response_run=response_run, **fit)

        def select_drift_period(self, _chosen, start):
            return publish(publish_drift_period_workpoint, start)

        def tune_first_prism(self, _chosen, start):
            with transport_inputs(start) as inputs:
                return trace(start, inputs, request_run_id=request_run_id)

        def tune_second_prism(self, _chosen, start):
            from msplatform.applications.mr_operating_point import measured_prism_trial

            fit = dict(request.prism_fit or {})
            if 'reuse_family' in fit and not isinstance(fit['reuse_family'], Mapping):
                raise ValueError('Regional PA reuse requires an explicit sealed generation')
            selection = measured_prism_trial(fit)
            with hold(start.previous_run_id) as drift, transport_inputs(drift, first=start) as inputs:
                if selection is not None:
                    return reuse_measured_prism_transport(store, start, selection, request_run_id=request_run_id,
                                                          **inputs)
                fit.setdefault("maximum_trials", 1)
                return fit_prism_transport(
                    context, artifact_store=store, first_prism=start, approved_native=True,
                    continuation_run_id=request_run_id, continuation_stamp=stamp,
                    **fit, **inputs)

        def focus_stripes(self, _chosen, start):
            maximum_trials = 1 if request.stripe_maximum_trials is None else request.stripe_maximum_trials
            with (hold(start.previous_run_id) as first, hold(first.previous_run_id) as drift,
                  transport_inputs(drift, first=first) as inputs):
                ordinal = 0

                def trial(pair):
                    nonlocal ordinal
                    ordinal += 1
                    return _run_or_recover_transport_trial(store, request_run_id, stamp, 'stripe', ordinal,
                        lambda run_id: trace(drift, inputs, stripe_workpoint=start, trial_stripe_biases_v=pair,
                                             continuation_trial_run_id=run_id))['trajectory']

                corrections = request.stripe_maximum_corrections
                return fit_stripe_workpoint(store, start, trial, maximum_trials=maximum_trials,
                                           request_run_id=request_run_id,
                                           acceptance_tolerances=request.stripe_acceptance_tolerances,
                                           **({"maximum_corrections": corrections} if corrections is not None else {}))

        def focus_detector(self, _chosen, start):
            from msplatform.applications.oa_mr_timing import detector_plane_secant

            fit = options(request.detector_fit, "detector fit")
            measurement = detector_step is Step.DETECTOR_MEASUREMENT
            slope_key = "incident_plane_tof_slope_us_per_mm" if measurement else "detector_slope_us_per_mm"
            limit = None if measurement else fit["maximum_abs_slope_us_per_mm"]
            maximum_trials = fit.get("maximum_trials", 1)
            incident_offset = fit.get("incident_plane_offset_mm")
            if measurement and incident_offset is None:
                raise ValueError("TE1 requires an explicit incident_plane_offset_mm in the verified vacuum gap")
            if not measurement:
                _require_detector_focus(0., limit)  # Validate the authored limit before any trial.
            with (hold(start.previous_run_id) as second, hold(second.previous_run_id) as first,
                  hold(first.previous_run_id) as drift, transport_inputs(drift, first=first) as inputs):
                record = load_json_object(store.inspect_run(drift.run_id) / "drift_period.json")

                ordinal = 0

                def trial(particle_ids, coordinate):
                    nonlocal ordinal
                    ordinal += 1
                    return _run_or_recover_transport_trial(store, request_run_id, stamp, 'te1', ordinal,
                        lambda run_id: trace(drift, inputs, detector_workpoint=start, detector_particle_ids=particle_ids,
                                             detector_te1=coordinate, detector_incident_offset_mm=incident_offset,
                                             continuation_trial_run_id=run_id))

                def measure(coordinate):
                    return measure_detector_focus(
                        store, start, trial, reference_particle_id=record["reference_particle_id"],
                        half_span_mm=fit["half_span_mm"], te1_coordinate=coordinate,
                        incident_plane_offset_mm=incident_offset)

                probe = fit.get("te1_coordinate")
                single_observation = measurement and (maximum_trials == 1 or probe == 0.)
                coordinate = probe if single_observation else 0.
                measured = measure(coordinate)
                baseline = measured[slope_key]
                if (not single_observation and maximum_trials >= 2
                        and (measurement or abs(baseline) > limit)):
                    if type(probe) not in (int, float) or not -1. <= probe <= 1. or probe == 0.:
                        raise ValueError("detector tuning requires an authored nonzero signed TE1 probe within one fine step")
                    second = measure(probe)
                    response = second[slope_key]
                    if not measurement or abs(response) < abs(baseline):
                        coordinate, measured = probe, second
                    if maximum_trials >= 3 and (measurement or abs(response) > limit):
                        if not measurement or response != baseline:
                            proposed = detector_plane_secant(0., probe, baseline, response)
                            if -1. <= proposed <= 1. and proposed not in (0., probe):
                                third = measure(proposed)
                                if not measurement or abs(third[slope_key]) < abs(
                                        measured[slope_key]):
                                    coordinate, measured = proposed, third
                            elif not measurement:
                                raise ValueError("detector TE1 root does not give a new coordinate within one fine step")
                if limit is not None:
                    try:
                        _require_detector_focus(measured[slope_key], limit)
                    except ValueError as failure:
                        failure.add_note(f"TE1 trials {ordinal}/{maximum_trials}; last coordinate {coordinate}")
                        raise
                return publish_detector_workpoint(
                    store, start, trajectory_reference=measured["trajectory"], te1_coordinate=coordinate,
                    maximum_abs_slope_us_per_mm=limit, request_run_id=request_run_id)

    design = (Design(request.assembly_asset_id, request.conditions_asset_id)
              if request.assembly_asset_id is not None else None)
    return solve_operating_point(NativeCalculations(), hold, design=design, resume=resume,
                                 publish_ingress=publish_oa_ingress, detector_step=detector_step, stop_after=stop_after)

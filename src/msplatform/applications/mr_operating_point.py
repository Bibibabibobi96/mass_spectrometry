"""The MR design order, independent of geometry generation, storage and solvers.

Each operation publishes its complete input for the next operation as a stopped
Store run. This coordinator deals in sealed run references, not intermediate
files, solver commands, numerical defaults or legacy workflow state.
"""
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from functools import partial
from pathlib import Path
import json
import math
import re
from typing import TYPE_CHECKING, Protocol

from msplatform.contracts.rigid_transform import FramedPosition, FramedVector, PlaneSurface, RigidTransform

if TYPE_CHECKING:
    from msplatform.components.multi_reflection_tof.mirror_sampled_axis import AxisBasis


def mirror_turning_bands(
    axis: "AxisBasis", voltages_v: Sequence[float],
    axial_energies_per_charge_v: Sequence[float], *, margin_mm: float, derivative_step_v: float = 0.0,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """Cover both turns of the fitted energies and their derivative probes."""
    from msplatform.components.multi_reflection_tof.mirror_sampled_axis import first_mirror_turns

    if not math.isfinite(margin_mm) or margin_mm < 0.0:
        raise ValueError("mirror turn margin must be finite and nonnegative")
    if not math.isfinite(derivative_step_v) or derivative_step_v < 0.0:
        raise ValueError("mirror derivative step must be finite and nonnegative")
    potential = axis.potential(voltages_v)
    offsets = (-derivative_step_v, 0.0, derivative_step_v) if derivative_step_v else (0.0,)
    turns = [first_mirror_turns(potential, energy + offset)
             for energy in axial_energies_per_charge_v for offset in offsets]
    if not turns:
        raise ValueError("mirror refinement requires at least one axial energy")
    negative, positive = zip(*turns, strict=True)
    left = min(negative) - margin_mm, max(negative) + margin_mm
    right = min(positive) - margin_mm, max(positive) + margin_mm
    if not potential.x[0] <= left[0] <= left[1] < 0.0 < right[0] <= right[1] <= potential.x[-1]:
        raise ValueError("mirror turning bands extend outside the sampled field or across its center")
    return left, right


def _mr_focus_target(mr_pose: RigidTransform, station_y_mm: float) -> FramedPosition:
    """Select a station on the intersection of MR's x=0 and z=0 planes."""
    return mr_pose.transform_position(FramedPosition(mr_pose.from_frame_id, (0., station_y_mm, 0.)))


def align_oa_focus(
    focus: FramedPosition,
    symmetry_axis_point: FramedPosition,
    oa_pose: RigidTransform,
) -> RigidTransform:
    """Translate the resolved mounting pose so OA focus meets the MR axis.

    The OA calculation supplies its local focal point. MR geometry supplies
    the target point on its axis; neither an exit gap nor a grid is authority.
    """
    projected = oa_pose.transform_position(focus)
    if projected.frame_id != symmetry_axis_point.frame_id:
        raise ValueError("the MR symmetry-axis point must be in the OA pose's destination frame")
    return replace(oa_pose, translation_mm=tuple(
        old + (target - position)
        for old, target, position in zip(
            oa_pose.translation_mm, symmetry_axis_point.coordinates_mm,
            projected.coordinates_mm, strict=True,
        )
    ))


def place_observed_oa_focus(
    measurements: Mapping, reference_birth: Mapping, *,
    mr_focus_y_mm: float, oa_pose: RigidTransform, mr_pose: RigidTransform,
    source_pose: RigidTransform | None = None,
) -> tuple[RigidTransform, dict, float]:
    """Use the selected focus-plane observation, not a terminal state or ideal seed."""
    from msplatform.contracts.particle_physics import AMU_KG, kinetic_energy_ev_from_speed_m_s

    if measurements["role"] != "oa_focus_plane_measurements":
        raise ValueError("MR needs OA focus-plane observations")
    particle_id = reference_birth["particle_id"]
    observation = next((row for row in measurements["selected_focus_states"]
                        if row["particle_id"] == particle_id), None)
    if observation is None:
        raise ValueError("OA reference particle has no observed focus crossing")
    if observation["species_id"] != reference_birth["species_id"]:
        raise ValueError("OA focus crossing differs from the reference species")
    charge_state = reference_birth["charge_state"]
    if type(charge_state) is not int or charge_state <= 0:
        raise ValueError("MR mirror design requires a positively charged reference particle")
    frame = measurements["frame_id"]
    focus = FramedPosition(frame, tuple(1e3 * x for x in observation["position_m"]))
    direction = FramedVector(frame, tuple(observation["velocity_m_s"]))
    if source_pose is not None:
        source_to_local = source_pose.inverse()
        focus = source_to_local.transform_position(focus)
        direction = source_to_local.transform_vector(direction)
    pose = align_oa_focus(focus, _mr_focus_target(mr_pose, mr_focus_y_mm), oa_pose)
    position = pose.transform_position(focus)
    velocity = pose.transform_vector(direction)
    axial_speed = mr_pose.inverse().transform_vector(velocity).components[2]
    reference = dict(frame_id=position.frame_id, position_mm=position.coordinates_mm,
                     velocity_m_s=velocity.components, mass_kg=reference_birth["mass_kg"], charge_state=charge_state)
    return pose, reference, kinetic_energy_ev_from_speed_m_s(
        reference_birth["mass_kg"] / AMU_KG, abs(axial_speed)
    ) / charge_state



class Step(str, Enum):
    OA_FOCUS = "oa_focus"
    MIRROR = "mirror"
    DRIFT_PERIOD = "drift_period"
    FIRST_PRISM = "first_prism"
    SECOND_PRISM = "second_prism"
    STRIPE_FOCUS = "stripe_focus"
    DETECTOR_FOCUS = "detector_focus"
    DETECTOR_MEASUREMENT = "detector_measurement"


def operating_point_steps(detector_step: Step) -> tuple[Step, ...]:
    steps = tuple(Step)
    return (*steps[:steps.index(Step.DETECTOR_FOCUS)], detector_step)


def require_operating_point_stop(stop_after: Step | None, detector_step: Step, *, after: Step | None = None) -> None:
    if stop_after is None:
        return
    steps = operating_point_steps(detector_step)
    if stop_after not in steps or (after is not None and (after not in steps or
                                                         steps.index(stop_after) <= steps.index(after))):
        raise ValueError('MR stop_after is not reachable after the selected workpoint with this detector policy')


def operating_point_predecessor(start_from: Step, detector_step: Step, stop_after: Step | None) -> Step | None:
    steps = operating_point_steps(detector_step)
    if start_from not in steps:
        raise ValueError('MR start_from is not reachable with this detector policy')
    index = steps.index(start_from)
    if stop_after is not None and stop_after not in steps[index:]:
        raise ValueError('MR stop_after cannot precede start_from or select a different detector policy')
    return steps[index - 1] if index else None


@dataclass(frozen=True)
class Design:
    assembly_asset_id: str  # Sealed geometry and authored Assembly before the OA focus adjustment.
    conditions_asset_id: str  # Sealed physical and numerical inputs for this operating point.


@dataclass(frozen=True)
class Workpoint:
    run_id: str
    design: Design
    step: Step
    previous_run_id: str | None


def publish_workpoint(store, work, design: Design, step: Step, previous: Workpoint | None,
                      *, run_id: str, required_assets: tuple[str, ...], request_run_id: str | None = None) -> str:
    """Seal a completed step inside its managed writer, with its input assets."""
    from msplatform.execution.recorded_file_removal import write_json_atomic

    if previous is not None and previous.design != design:
        raise ValueError("previous MR workpoint belongs to a different design")
    if previous is not None and request_run_id is not None:
        from msplatform.io.strict_json import load_json_object

        parent_summary = load_json_object(store.inspect_run(previous.run_id) / "summary.json")
        parent_request = parent_summary.get("request_run_id")
        if request_run_id != parent_request:
            contract = _read_operating_request(store, request_run_id)
            data = contract["identity"]
            if (data["anchor"] is None or data["anchor"]["run_id"] != previous.run_id
                    or data["assets"]["assembly"]["asset_id"] != design.assembly_asset_id
                    or data["assets"]["conditions"]["asset_id"] != design.conditions_asset_id):
                raise ValueError("MR request does not authorize this predecessor")
    elif previous is None and request_run_id is not None:
        data = _read_operating_request(store, request_run_id)["identity"]
        if (data["anchor"] is not None or data["assets"]["assembly"]["asset_id"] != design.assembly_asset_id
                or data["assets"]["conditions"]["asset_id"] != design.conditions_asset_id):
            raise ValueError("MR request does not authorize this ingress")
    summary = {
        "role": "mr_operating_point", "schema_version": 1, "step": step.value,
        "assembly_asset_id": design.assembly_asset_id, "conditions_asset_id": design.conditions_asset_id,
        "previous_run_id": previous.run_id if previous is not None else None,
    }
    if request_run_id is not None:
        summary["request_run_id"] = request_run_id
    write_json_atomic(work / "summary.json", summary)
    run, _ = store.publish_run(
        work, run_id=run_id, required_assets=(design.assembly_asset_id, design.conditions_asset_id, *required_assets)
    )
    return run


def _read_operating_request(store, run_id):
    """Cold-open one completed Store request and verify its canonical identity."""
    from msplatform.io.file_identity import canonical_json_sha256, file_sha256
    from msplatform.io.strict_json import load_json_object

    status = store.run_status(run_id)
    if status['execution_status'] != 'succeeded' or status['publication_status'] != 'ready':
        raise ValueError('MR operating request is not a stopped successful Store run')
    root = store.inspect_run(run_id)
    document = load_json_object(root / 'operating_request.json')
    if (set(document) != {'schema_version', 'role', 'run_id', 'identity', 'identity_sha256', 'stamp'}
            or type(document['schema_version']) is not int or document['schema_version'] != 1
            or document['role'] != 'mr_operating_request'
            or document['run_id'] != run_id
            or not {'start_from', 'stop_after'}.isdisjoint(document['identity']['request'])
            or canonical_json_sha256(document['identity']) != document['identity_sha256']
            or run_id != document['identity_sha256'][:32].lower()
            or file_sha256(root / 'stage_policy.json') != document['identity']['stage_policy_sha256']):
        raise ValueError('MR operating request or its frozen stage policy differs')
    try:
        if datetime.strptime(document['stamp'], '%Y%m%d_%H%M%S').strftime('%Y%m%d_%H%M%S') != document['stamp']:
            raise ValueError('timestamp is not canonical')
    except (TypeError, ValueError) as error:
        raise ValueError('MR operating request timestamp differs') from error
    return document


def _incident_successor_prefix(point, detector_fit, revision, predecessor_id, predecessor):
    """Only an authored incident measurement may consume a differently produced Stripe result."""
    import re

    previous_revision = predecessor["source_revision"]
    if (point.step is not Step.STRIPE_FOCUS or detector_fit is None
            or detector_request_step(detector_fit) is not Step.DETECTOR_MEASUREMENT
            or detector_fit.get("incident_plane_offset_mm") is None
            or any(not isinstance(sha, str) or re.fullmatch(r"[0-9a-f]{40}", sha) is None
                   for sha in (previous_revision, revision))
            or previous_revision == revision):
        raise ValueError('MR anchor cannot verify a changed consumed source revision')
    return dict(request_run_id=predecessor_id, source_revision=previous_revision)


@contextmanager
def hold_operating_point_request(store, *, request=None, resume_run_id=None, context=None, source_revision=None):
    """Freeze or reopen one authored request and its original engineering policy.

    A request with ``resume`` explicitly anchors a new contract to that stopped
    workpoint. A later ``resume_run_id`` selects its already-bound contract.
    """
    from dataclasses import fields
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.execution.stage_policy import merge_overrides
    from msplatform.inputs.mr_operations import MrOperatingPointRequest
    from msplatform.inputs.native_trace_request import NativeTraceRequest
    from msplatform.io.file_identity import canonical_json_sha256, file_sha256, guarded_file_identity
    from msplatform.io.manifest_records import validate_file_record
    from msplatform.io.strict_json import load_json_object, parse_json_object

    if (request is None) == (resume_run_id is None):
        raise ValueError('MR operating request requires one authored request or one saved workpoint')
    with ExitStack() as held:
        if request is not None:
            if type(request) is not MrOperatingPointRequest or context is None or context.stage_policy_path is None:
                raise ValueError('MR operating request requires its author and explicit stage policy')
            anchor = None
            previous_contract = None
            consumed_prefix = None
            if request.resume is not None:
                point = held.enter_context(hold_published_workpoint(store, request.resume))
                design = point.design
                if (request.assembly_asset_id is not None and
                        (request.assembly_asset_id, request.conditions_asset_id) !=
                        (design.assembly_asset_id, design.conditions_asset_id)):
                    raise ValueError('MR request anchor belongs to a different design')
                anchor_path = store.inspect_run(point.run_id) / 'run_manifest.json'
                anchor = {'run_id': point.run_id, 'manifest_sha256': file_sha256(anchor_path)}
                previous_id = load_json_object(anchor_path.parent / 'summary.json').get('request_run_id')
                if previous_id is not None:
                    held.enter_context(hold_operating_point_request(store, resume_run_id=point.run_id))
                    previous_contract = _read_operating_request(store, previous_id)['identity']
            else:
                design = Design(request.assembly_asset_id, request.conditions_asset_id)
            predecessor = None
            if request.start_from is not None or request.stop_after is not None:
                fit = request.detector_fit
                if fit is None and previous_contract is not None:
                    fit = previous_contract['request']['detector_fit']
                detector_step = detector_request_step(fit)
                stop_after = Step(request.stop_after) if request.stop_after is not None else None
                require_operating_point_stop(stop_after, detector_step, after=point.step if anchor is not None else None)
                if request.start_from is not None:
                    predecessor = operating_point_predecessor(Step(request.start_from), detector_step, stop_after)
                    if anchor is not None and point.step is not predecessor:
                        raise ValueError('MR start_from does not match the resume workpoint')
            wire = {field.name: getattr(request, field.name) for field in fields(request)
                    if field.name not in {'start_from', 'stop_after'}}
            oa = dict(wire['oa']) if wire['oa'] is not None else None
            native_oa = oa is not None and oa.get('request') is not None
            if native_oa:
                if type(oa['request']) is not NativeTraceRequest:
                    raise ValueError('MR OA request must be a frozen NativeTraceRequest')
                oa['request'] = oa['request'].to_dict()
            wire['oa'] = oa
            input_records = {}
            def project_path(value):
                if isinstance(value, Path):
                    path = value.resolve(strict=True)
                    if not path.is_file():
                        raise ValueError('MR authored path must select a file')
                    held.enter_context(guarded_file_identity(path))
                    record = {'path': str(path), 'bytes': path.stat().st_size, 'sha256': file_sha256(path)}
                    input_records[str(path)] = record
                    return str(path)
                raise TypeError('unsupported MR authored input')
            try:
                wire = json.loads(json.dumps(wire, allow_nan=False, ensure_ascii=False, default=project_path))
            except (TypeError, ValueError) as error:
                raise ValueError('MR authored request must contain finite JSON inputs') from error
            if anchor is not None:
                consumed = {
                    Step.OA_FOCUS: ('oa',), Step.MIRROR: ('mirror_field', 'mirror_fit'),
                    Step.DRIFT_PERIOD: (), Step.FIRST_PRISM: ('transport',),
                    Step.SECOND_PRISM: ('prism_fit',),
                    Step.STRIPE_FOCUS: ('stripe_maximum_trials', 'stripe_maximum_corrections',
                                        'stripe_acceptance_tolerances'),
                    Step.DETECTOR_FOCUS: ('detector_fit',), Step.DETECTOR_MEASUREMENT: ('detector_fit',),
                }
                used = {name for stage in list(Step)[:list(Step).index(point.step) + 1] for name in consumed[stage]}
                for name in ('oa', 'mirror_field', 'mirror_fit', 'transport', 'prism_fit',
                             'stripe_maximum_trials', 'detector_fit', 'stripe_maximum_corrections',
                             'stripe_acceptance_tolerances'):
                    old = previous_contract['request'].get(name) if previous_contract is not None else None
                    if name in used and wire[name] is not None and (previous_contract is None or wire[name] != old):
                        raise ValueError('MR anchor cannot verify changed consumed input: ' + name)
                    if wire[name] is None and previous_contract is not None:
                        wire[name] = old
                if previous_contract is not None and oa is None:
                    native_oa = previous_contract['native_oa']
                if previous_contract is not None:
                    def contains_path(value, target):
                        if isinstance(value, dict):
                            return any(contains_path(item, target) for item in value.values())
                        if isinstance(value, list):
                            return any(contains_path(item, target) for item in value)
                        return isinstance(value, str) and value == target
                    for record in previous_contract.get('input_records', []):
                        if contains_path(wire, record['path']):
                            held.enter_context(guarded_file_identity(record['path'], expected_bytes=record['bytes'],
                                                                     expected_sha256=record['sha256']))
                            input_records[record['path']] = record
            def guard_recorded_sources(value):
                if isinstance(value, dict):
                    if ({'path', 'exists', 'bytes', 'sha256'} <= set(value) and value['exists'] is True
                            and isinstance(value['path'], str) and Path(value['path']).is_absolute()):
                        validate_file_record(value, 'MR authored source')
                        path = str(Path(value['path']).resolve(strict=True))
                        record = {'path': path, 'bytes': value['bytes'], 'sha256': value['sha256'].upper()}
                        if path in input_records and input_records[path] != record:
                            raise ValueError('MR source records disagree about the same file')
                        if path not in input_records:
                            held.enter_context(guarded_file_identity(path, expected_bytes=record['bytes'],
                                                                     expected_sha256=record['sha256']))
                        input_records[path] = record
                    for item in value.values():
                        guard_recorded_sources(item)
                elif isinstance(value, list):
                    for item in value:
                        guard_recorded_sources(item)
            for optional in ('stripe_maximum_corrections', 'stripe_acceptance_tolerances'):
                if wire[optional] is None:
                    del wire[optional]
            guard_recorded_sources(wire)
            oa = wire['oa']
            source = None
            if oa is not None and oa.get('source_run_id') is not None:
                source_id = oa['source_run_id']
                if store.run_status(source_id)['execution_status'] != 'succeeded':
                    raise ValueError('MR OA source must be a stopped successful same-Store run')
                source = {'run_id': source_id,
                          'manifest_sha256': file_sha256(store.inspect_run(source_id) / 'run_manifest.json')}
            assets = {}
            for name, asset in (('assembly', design.assembly_asset_id), ('conditions', design.conditions_asset_id)):
                _, _, records = held.enter_context(store.claim_token_with_records(asset, verify=True))
                assets[name] = {'asset_id': asset, 'records': records}
            policy_path = Path(context.stage_policy_path).resolve(strict=True)
            with guarded_file_identity(policy_path):
                policy_bytes = policy_path.read_bytes()
            policy = parse_json_object(policy_bytes, source='MR execution stage policy')
            if (set(policy) != {'schema_version', 'role', 'stages'}
                    or type(policy['schema_version']) is not int or policy['schema_version'] != 1
                    or policy['role'] != 'execution_stage_policy' or not isinstance(policy['stages'], dict)):
                raise ValueError('MR request requires a current execution stage policy')
            overrides = merge_overrides((context.environment or {}).get('overrides', {}))
            if set(overrides) - set(policy['stages']):
                raise ValueError('MR engineering overrides reference an undeclared stage')
            if previous_contract is not None:
                prior_policy = load_json_object(store.inspect_run(previous_id) / 'stage_policy.json')
                consumed_stages = {'trace'}
                if list(Step).index(point.step) >= list(Step).index(Step.MIRROR):
                    consumed_stages.add('mr_mirror_response_basis')
                if list(Step).index(point.step) >= list(Step).index(Step.FIRST_PRISM):
                    consumed_stages.update(('solve_fields', 'mr_native_condition'))
                if any(policy['stages'].get(name) != prior_policy['stages'].get(name)
                       or overrides.get(name, {}) != previous_contract['overrides'].get(name, {})
                       for name in consumed_stages):
                    raise ValueError('MR anchor cannot verify changed consumed stage policy')
                if source_revision is None:
                    source_revision = previous_contract['source_revision']
                elif source_revision != previous_contract['source_revision']:
                    consumed_prefix = _incident_successor_prefix(
                        point, wire['detector_fit'], source_revision, previous_id, previous_contract)
            import hashlib
            identity = dict(request=wire, native_oa=native_oa, assets=assets, anchor=anchor,
                oa_source=source, stage_policy_sha256=hashlib.sha256(policy_bytes).hexdigest().upper(),
                overrides=overrides, source_revision=source_revision,
                input_records=sorted(input_records.values(), key=lambda record: record['path']))
            if consumed_prefix is not None:
                identity['consumed_prefix'] = consumed_prefix
            digest = canonical_json_sha256(identity)
            run_id = digest[:32].lower()
            try:
                store.run_status(run_id)
            except KeyError:
                if predecessor is not None and anchor is None:
                    raise ValueError(f'MR start_from needs a sealed {predecessor.value} workpoint; select it with resume') from None
                try:
                    _, work = store.begin_run(run_id=run_id, scope='mrtof', operation='operating-request')
                except FileExistsError as error:
                    raise ValueError('MR operating request is already being registered') from error
                with store.run_writer(run_id):
                    store.mark_running(run_id)
                    try:
                        (work / 'stage_policy.json').write_bytes(policy_bytes)
                        write_json_atomic(work / 'operating_request.json', dict(
                            schema_version=1, role='mr_operating_request', run_id=run_id,
                            identity=identity, identity_sha256=digest, stamp=datetime.now().strftime('%Y%m%d_%H%M%S')))
                        store.publish_run(work, run_id=run_id, required_assets=(
                            design.assembly_asset_id, design.conditions_asset_id))
                    except BaseException as error:
                        status = store.run_status(run_id)
                        if status['execution_status'] == 'running' and status['publication_status'] != 'publishing':
                            store.finish_run(run_id, 'failed', reason=str(error))
                        raise
            document = _read_operating_request(store, run_id)
            if document['identity'] != identity:
                raise ValueError('MR operating request identity collision')
        else:
            selected = store.run_status(resume_run_id)
            direct_request = Path(selected['run_path']).parent.name == 'operating-request'
            if direct_request:
                run_id = resume_run_id
                document = _read_operating_request(store, run_id)
                identity = document['identity']
            current = None if direct_request else resume_run_id
            seen = set()
            request_id = run_id if direct_request else None
            while current is not None:
                if current in seen:
                    raise ValueError('MR workpoint lineage contains a cycle')
                seen.add(current)
                point = held.enter_context(hold_published_workpoint(store, current))
                current_root = store.inspect_run(current)
                held.enter_context(guarded_file_identity(current_root / 'run_manifest.json'))
                held.enter_context(guarded_file_identity(current_root / 'summary.json'))
                store.inspect_run(current)
                summary = load_json_object(current_root / 'summary.json')
                linked = summary.get('request_run_id')
                if request_id is None:
                    if linked is None:
                        matches = []
                        for row in store.list_runs(scope='mrtof', operation='operating-request'):
                            if row['execution_status'] != 'succeeded':
                                continue
                            candidate = _read_operating_request(store, row['run_id'])
                            saved = candidate['identity']
                            source = saved['anchor']
                            if (source is not None and source['run_id'] == point.run_id
                                    and source['manifest_sha256'] == file_sha256(current_root / 'run_manifest.json')
                                    and saved['assets']['assembly']['asset_id'] == point.design.assembly_asset_id
                                    and saved['assets']['conditions']['asset_id'] == point.design.conditions_asset_id):
                                matches.append(candidate)
                        if len(matches) != 1:
                            raise ValueError('MR workpoint has no unique sealed authored request')
                        linked = matches[0]['run_id']
                    request_id = linked
                    document = _read_operating_request(store, request_id)
                    identity = document['identity']
                    anchor_id = identity['anchor']['run_id'] if identity['anchor'] is not None else None
                if point.run_id == anchor_id:
                    break
                if (linked != request_id or point.design.assembly_asset_id != identity['assets']['assembly']['asset_id']
                        or point.design.conditions_asset_id != identity['assets']['conditions']['asset_id']):
                    raise ValueError('MR workpoint request lineage differs')
                current = point.previous_run_id
            if request_id is None:
                raise ValueError('MR workpoint has no sealed authored request')
            run_id = request_id
            if not direct_request and anchor_id is not None and anchor_id not in seen:
                raise ValueError('MR workpoint does not descend from its request anchor')
            for entry in identity['assets'].values():
                _, _, records = held.enter_context(store.claim_token_with_records(entry['asset_id'], verify=True))
                if records != entry['records']:
                    raise ValueError('MR request scientific asset identity differs')
        if request is None and 'consumed_prefix' in identity:
            point = held.enter_context(hold_published_workpoint(store, identity['anchor']['run_id']))
            summary = load_json_object(store.inspect_run(point.run_id) / 'summary.json')
            producer_id = summary.get('request_run_id')
            if producer_id is None or producer_id == run_id:
                raise ValueError('MR detector successor lacks its distinct sealed producer')
            producer = _read_operating_request(store, producer_id)['identity']
            expected = _incident_successor_prefix(point, identity['request']['detector_fit'],
                                                  identity['source_revision'], producer_id, producer)
            if expected != identity['consumed_prefix']:
                raise ValueError('MR detector successor producer revision differs')
            # Same lock order as fresh anchored authoring: held producer, then successor.
            held.enter_context(hold_operating_point_request(store, resume_run_id=point.run_id))
        held.enter_context(store.exclusive_run_control(run_id))
        root = store.inspect_run(run_id)
        for name in ('operating_request.json', 'stage_policy.json'):
            held.enter_context(guarded_file_identity(root / name))
        if _read_operating_request(store, run_id) != document:
            raise ValueError('MR operating request changed while being held')
        anchor = identity['anchor']
        if anchor is not None:
            point = held.enter_context(hold_published_workpoint(store, anchor['run_id']))
            anchor_path = store.inspect_run(point.run_id) / 'run_manifest.json'
            held.enter_context(guarded_file_identity(anchor_path, expected_bytes=anchor_path.stat().st_size,
                                                     expected_sha256=anchor['manifest_sha256']))
            if (file_sha256(anchor_path) != anchor['manifest_sha256']
                    or point.design.assembly_asset_id != identity['assets']['assembly']['asset_id']
                    or point.design.conditions_asset_id != identity['assets']['conditions']['asset_id']):
                raise ValueError('MR request anchor identity differs')
        if identity['oa_source'] is not None:
            source = identity['oa_source']
            source_path = store.inspect_run(source['run_id']) / 'run_manifest.json'
            held.enter_context(guarded_file_identity(source_path, expected_bytes=source_path.stat().st_size,
                                                     expected_sha256=source['manifest_sha256']))
            if (store.run_status(source['run_id'])['execution_status'] != 'succeeded'
                    or file_sha256(source_path) != source['manifest_sha256']):
                raise ValueError('MR request OA source identity differs')
        for record in identity['input_records']:
            held.enter_context(guarded_file_identity(record['path'], expected_bytes=record['bytes'],
                                                     expected_sha256=record['sha256']))
        values = dict(identity['request'])
        if identity['native_oa']:
            values['oa'] = dict(values['oa'], request=NativeTraceRequest(values['oa']['request']))
        yield (run_id, document['stamp'], MrOperatingPointRequest(**values), root / 'stage_policy.json',
               identity['overrides'], identity['source_revision'])


def _assembly_mount(store, design: Design, component_id: str) -> RigidTransform:
    from msplatform.assembly.resolve_assembly import read_current_assembly_plan
    from msplatform.io.strict_json import load_json_object

    with store.claim_verified(design.assembly_asset_id) as assembly:
        composition = read_current_assembly_plan(load_json_object(assembly / "composition_plan.json"))["composition"]
    member, = (row for row in composition["instances"] if row["component_id"] == component_id)
    return RigidTransform.from_contract(member["transform"])


def publish_oa_focus_workpoint(store, design: Design, *, source_run_id: str,
                               reference_particle_id: int, request_run_id: str | None = None) -> str:
    """Place OA in MR from an already sealed public OA trace; retain its existing evidence."""
    from msplatform.applications.oa_focus_results import hold_focus_trace
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.inputs.mr_physical_model import read_current_physical_model
    from msplatform.io.file_identity import file_sha256

    with (hold_focus_trace(store, source_run_id) as source,
          store.claim_verified(design.conditions_asset_id) as inputs):
        matches = [row for row in source["data"]["initial_states"] if row["particle_id"] == reference_particle_id]
        if len(matches) != 1:
            raise ValueError("OA trace does not contain the designated reference birth")
        instance, = source["composition"]["instances"]
        source_pose = RigidTransform.from_contract(instance["transform"])
        placement = read_current_physical_model(inputs / "physical_model.json").document["accelerator"]
        coordinates = placement["focus_project_position_mm"]
        if coordinates[0] != 0 or coordinates[2] != 0 or placement["focus_plane_constraint"] != "z=0":
            raise ValueError("OA focus target is outside the MR symmetry axis")
        pose, reference, axial_energy = place_observed_oa_focus(
            source["result"]["measurements"], matches[0], mr_focus_y_mm=placement["focus_y_anchor"]["project_y_mm"],
            oa_pose=_assembly_mount(store, design, "orthogonal_accelerator"),
            mr_pose=_assembly_mount(store, design, "multi_reflection_tof"), source_pose=source_pose,
        )
        run, work = store.begin_run(scope="mrtof", operation="operating-point")
        with store.run_writer(run):
            store.mark_running(run)
            write_json_atomic(work / "oa_focus.json", {
                "oa_pose": pose.to_contract(), "reference_particle_id": reference_particle_id,
                "source_run_id": source_run_id, "source_manifest_sha256": file_sha256(source["manifest_path"]),
                "births_sha256": source["birth_sha256"],
                "mirror_axial_energy_per_charge_v": axial_energy, "reference_state": reference,
            })
            return publish_workpoint(store, work, design, Step.OA_FOCUS, None,
                                     run_id=run, required_assets=source["required_assets"],
                                     request_run_id=request_run_id)


def resolve_focused_assembly(store, oa: Workpoint) -> dict:
    """Feed the measured OA mount directly into ordinary Assembly compilation."""
    from msplatform.assembly.models.oa_mr import place_measured_oa_mount
    from msplatform.assembly.resolve_assembly import read_current_assembly_plan
    from msplatform.io.strict_json import load_json_object

    with hold_published_workpoint(store, oa.run_id) as saved:
        if saved != oa or saved.step is not Step.OA_FOCUS:
            raise ValueError("mirror assembly requires the sealed OA focus workpoint")
        focus = load_json_object(store.inspect_run(saved.run_id) / "oa_focus.json")
        with store.claim_verified(saved.design.assembly_asset_id) as assembly:
            source = read_current_assembly_plan(load_json_object(assembly / "composition_plan.json"))
    return place_measured_oa_mount(source, focus["oa_pose"])


def hold_focused_mirror_sources(held, store, records, *, run):
    from msplatform.applications.mr_condition_sources import MIRROR_GEOMETRY_INPUTS
    from msplatform.execution.stage_sources import guard_source_file
    from msplatform.io.strict_json import load_json_object

    point = held.enter_context(hold_published_workpoint(store, run))
    inputs = held.enter_context(store.claim_verified(point.design.conditions_asset_id)).resolve(strict=True)
    if any(not Path(records[key]['path']).resolve(strict=True).is_relative_to(inputs) for key in MIRROR_GEOMETRY_INPUTS):
        raise ValueError('Mirror response conditions differ from the sealed OA focus inputs')
    if load_json_object(Path(records['composition_plan']['path'])) != resolve_focused_assembly(store, point):
        raise ValueError('Mirror response assembly differs from the measured OA mount')
    return point.design, guard_source_file(held, store.inspect_run(run) / 'run_manifest.json')


def _sampled_mirror_focus(run, reuse):
    if reuse is None:
        return dict(hold_focus=partial(hold_focused_mirror_sources, run=run))
    return dict(reuse_focus=(run, reuse))


def publish_sampled_mirror_workpoint(
    store, work, oa: Workpoint, *, run_id: str, response_run: str,
    seed_voltages_v: Sequence[float], voltage_bounds_v: Mapping[str, Sequence[float]],
    energy_offsets_v: tuple[float, float], slope_step_v: float,
    margin_mm: float, jacobian_relative_step: float, least_squares_relative_tolerance: float,
    slope_tolerance_per_v: float | None = None, maximum_trials: int = 1,
    maximum_evaluations: int | None = None, request_run_id: str | None = None,
    response_reuse: Mapping | None = None,
) -> str:
    """Fit against this focus's response or an explicitly verified stopped reuse source."""
    from msplatform.applications.mr_condition_sources import hold_sampled_mirror_response_pair
    from msplatform.components.multi_reflection_tof.mirror_sampled_axis import (
        GROUPS, solve_fixed_e_l0_member,
    )
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.strict_json import load_json_object

    with hold_published_workpoint(store, oa.run_id) as saved:
        if saved != oa or saved.step is not Step.OA_FOCUS:
            raise ValueError("sampled mirror requires the sealed OA focus result")
        center = load_json_object(store.inspect_run(saved.run_id) / "oa_focus.json")["mirror_axial_energy_per_charge_v"]
    low, high = energy_offsets_v
    if (not all(math.isfinite(value) for value in (low, center, high, slope_step_v))
            or not (low < 0.0 < high and 0.0 < slope_step_v < center + low)):
        raise ValueError("sampled mirror requires a finite positive energy bracket")
    if (slope_tolerance_per_v is not None and
            (type(slope_tolerance_per_v) not in (int, float)
             or not 0.0 < slope_tolerance_per_v < math.inf)):
        raise ValueError("sampled mirror slope criterion must be positive and finite")
    if (type(maximum_trials) is not int or maximum_trials < 1
            or (maximum_evaluations is not None and
                (type(maximum_evaluations) is not int or maximum_evaluations < 1))):
        raise ValueError("sampled mirror limits must be positive integers")
    energies = center + low, center, center + high
    seed = tuple(float(value) for value in seed_voltages_v)
    if len(seed) != len(GROUPS) or not all(math.isfinite(value) for value in seed):
        raise ValueError("sampled mirror requires four finite B–E seed voltages")
    if (set(voltage_bounds_v) != set(GROUPS)
            or any(len(pair) != 2 or not all(math.isfinite(value) for value in pair) or pair[0] >= pair[1]
                   for pair in voltage_bounds_v.values())
            or not voltage_bounds_v[GROUPS[-1]][0] <= seed[-1] <= voltage_bounds_v[GROUPS[-1]][1]):
        raise ValueError("sampled mirror requires valid B–E bounds and an E seed inside its bounds")
    response = store.native_run_status(response_run)
    if response is None or response["state"] != "ready":
        raise ValueError("mirror fit requires the stopped regional response in the same Store")
    manifest_path = response["path"] / "runs" / response_run / "run_manifest.json"
    with ExitStack() as held:
        _, _, _, field, _ = hold_sampled_mirror_response_pair(
            held, store, manifest_path, **_sampled_mirror_focus(oa.run_id, response_reuse))
        fit_options = dict(energies_v=energies, derivative_step_v=slope_step_v, bounds=voltage_bounds_v,
                           slope_gate_per_v=slope_tolerance_per_v, jacobian_relative_step=jacobian_relative_step,
                           least_squares_relative_tolerance=least_squares_relative_tolerance,
                           maximum_function_evaluations=(maximum_trials if maximum_evaluations is None
                                                         else maximum_evaluations),
                           maximum_trials=maximum_trials)
        fitted = solve_fixed_e_l0_member(field, e_voltage_v=seed[-1], start_bcd_v=seed[:3], **fit_options)
        slopes = fitted["normalized_period_slopes_per_v"]
        periods = fitted["reduced_periods_mm_per_sqrt_v"]
        if (len(slopes) != 3 or any(slope is None or not math.isfinite(slope) for slope in slopes)
                or len(periods) != 3 or any(not 0.0 < period < math.inf for period in periods)):
            raise ValueError("sampled mirror requires valid slopes and periods on all three energy nodes")
        if slope_tolerance_per_v is not None and not fitted["l0_feasible"]:
            raise ValueError("sampled mirror voltage fit did not satisfy the declared slope tolerance: "
                             f"trials {fitted['function_evaluations']}/{maximum_trials}, measured slopes "
                             f"{slopes} 1/V, limit {slope_tolerance_per_v} 1/V")
        volts = fitted["mirror_voltages_v"][1:]
        bands = mirror_turning_bands(field, volts, energies, margin_mm=margin_mm, derivative_step_v=slope_step_v)
        write_json_atomic(work / "mirror.json", {
            "voltages_v": volts, "energies_per_charge_v": energies,
            "normalized_period_slopes_per_v": slopes,
            "reduced_period_mm_per_sqrt_v": periods[1],
            "qualification": "measured_only" if slope_tolerance_per_v is None else "qualified",
            "trial_count": fitted["function_evaluations"],
            "turning_bands_mm": bands, "turning_margin_mm": margin_mm,
            "response_run": response_run, "fit_options": fit_options,
            **({"response_reuse": response_reuse} if response_reuse is not None else {}),
        })
        required = (response["asset_id"],)
        if response_reuse is not None:
            required += (response_reuse["focused_input_asset"],)
        return publish_workpoint(store, work, oa.design, Step.MIRROR, oa,
                                 run_id=run_id, required_assets=required, request_run_id=request_run_id)


def publish_drift_period_workpoint(store, work, mirror: Workpoint, *, run_id: str,
                                   request_run_id: str | None = None) -> str:
    """Select the same run's slow-axis energy without re-fitting its mirror."""
    from msplatform.applications.mr_condition_sources import hold_sampled_mirror_response_pair
    from msplatform.components.multi_reflection_tof.mirror_exact_k import solve_sampled_drift_period
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.inputs.mr_physical_model import read_current_physical_model
    from msplatform.io.strict_json import load_json_object

    with ExitStack() as held:
        saved = held.enter_context(hold_published_workpoint(store, mirror.run_id))
        if saved != mirror or saved.step is not Step.MIRROR:
            raise ValueError("drift-period tuning requires the sealed sampled mirror workpoint")
        upstream = load_json_object(store.inspect_run(saved.run_id) / "mirror.json")
        focus = held.enter_context(hold_published_workpoint(store, saved.previous_run_id))
        if focus.step is not Step.OA_FOCUS or focus.design != saved.design:
            raise ValueError("drift-period tuning requires the same measured OA focus")
        observed_focus = load_json_object(store.inspect_run(focus.run_id) / "oa_focus.json")
        response_run = upstream["response_run"]
        response = store.native_run_status(response_run)
        reuse = upstream.get("response_reuse")
        source, _, _, basis, _ = hold_sampled_mirror_response_pair(
            held, store, response["path"] / "runs" / response_run / "run_manifest.json",
            **_sampled_mirror_focus(saved.previous_run_id, reuse),
        )
        contract = read_current_physical_model(source.get("consumer_physical_model", source["physical_model"])["path"]).document
        result = solve_sampled_drift_period(contract, basis, upstream)
        write_json_atomic(work / "drift_period.json", dict(
            result, response_run=response_run, turning_bands_mm=upstream["turning_bands_mm"],
            reference_state=observed_focus["reference_state"],
            reference_particle_id=observed_focus["reference_particle_id"], oa_focus_run=focus.run_id,
            births_sha256=observed_focus["births_sha256"],
        ))
        required = (response["asset_id"],)
        if reuse is not None:
            required += (reuse["focused_input_asset"],)
        return publish_workpoint(store, work, saved.design, Step.DRIFT_PERIOD, saved,
                                 run_id=run_id, required_assets=required, request_run_id=request_run_id)


def detector_mirror_direction(store, drift: Workpoint) -> dict:
    """Derive TE1 at this drift point from its own guarded field samples."""
    from msplatform.applications.mr_condition_sources import hold_sampled_mirror_response_pair
    from msplatform.applications.oa_mr_timing import derive_mirror_te1_voltage_delta
    from msplatform.components.multi_reflection_tof.fixed_grid_voltage_correction import sampled_mirror_sensitivities
    from msplatform.inputs.mr_physical_model import read_current_physical_model
    from msplatform.io.strict_json import load_json_object

    with ExitStack() as held:
        saved = held.enter_context(hold_published_workpoint(store, drift.run_id))
        if saved != drift or saved.step is not Step.DRIFT_PERIOD:
            raise ValueError("TE1 requires the exact sealed drift workpoint")
        mirror = held.enter_context(hold_published_workpoint(store, saved.previous_run_id))
        if mirror.step is not Step.MIRROR or mirror.design != saved.design:
            raise ValueError("TE1 requires the same sampled mirror workpoint")
        baseline = load_json_object(store.inspect_run(mirror.run_id) / "mirror.json")
        selected = load_json_object(store.inspect_run(drift.run_id) / "drift_period.json")
        response_run = baseline["response_run"]
        if selected["response_run"] != response_run or selected["oa_focus_run"] != mirror.previous_run_id:
            raise ValueError("TE1 requires the original held field samples and OA focus")
        response = store.native_run_status(response_run)
        if response is None or response["state"] != "ready":
            raise ValueError("TE1 requires a stopped sampled mirror response")
        sources, _, _, axis, transverse = hold_sampled_mirror_response_pair(
            held, store, response["path"] / "runs" / response_run / "run_manifest.json",
            **_sampled_mirror_focus(mirror.previous_run_id, baseline.get('response_reuse')))
        contract = read_current_physical_model(sources.get("consumer_physical_model", sources["physical_model"])["path"]).document
        fit = baseline["fit_options"]
        voltages = selected["voltages_v"]
        sensitivity = sampled_mirror_sensitivities(
            contract, axis, transverse, voltages_v=voltages, fit_options=fit,
            turning_points_mm=selected["turning_points_mm"], turning_bands_mm=selected["turning_bands_mm"])
        fine = contract["downstream_fixed_grid_workpoint_profile"]["jacobian_relative_step_tiers"]["fine"]
        delta = derive_mirror_te1_voltage_delta([0., *voltages],
            sensitivity["slope_jacobian_per_v2"].tolist(),
            sensitivity["gamma_trace_half_gradient_per_v"].tolist(), fine_fraction=fine)
        return dict(mirror_voltages_v=[0., *voltages], te1_delta_b_to_e_v=delta,
                    gamma_mean_trace_half=sensitivity["gamma_mean_trace_half"])


def _prism_seed(state, contract, to_mr, *, prism_name, target_direction):
    from msplatform.components.multi_reflection_tof.prism_analytic import (
        solve_triangular_prism_seed, trace_triangular_hard_boundary_prism,
    )
    from msplatform.contracts.particle_physics import ELEMENTARY_CHARGE_C

    frame = state["frame_id"]
    x, y, z = to_mr.transform_position(FramedPosition(frame, tuple(state["position_mm"]))).coordinates_mm
    _, vy, vz = to_mr.transform_vector(FramedVector(frame, tuple(state["velocity_m_s"]))).components
    block = contract["prism_transport"]
    reference = block[prism_name]
    prism, = (row for row in contract["prisms"]["electrodes"] if row["id"] == reference["electrode_id"])
    left, right = sorted(prism["x_bands_mm"])
    front, back = prism["polygons_yz_mm"]
    if front != back or not left[1] < x < right[0]:
        raise ValueError("prism planar seed needs matched faces and a reference ray inside the gap")
    triangle = list(zip(front[::2], front[1::2], strict=True))
    charge = state["charge_state"]
    if charge == 0:
        raise ValueError("prism seed requires a charged reference particle")
    energy = state["mass_kg"] * (vy**2 + vz**2) / (2 * abs(charge) * ELEMENTARY_CHARGE_C)
    window = "prism_1" if prism_name == "first_prism" else "prism_2"
    bounds = block["two_prism_injection_l0"]["voltage_polarity_contract"]["current_initial_search_window_v"][window]
    sign = 1 if charge > 0 else -1
    if sign < 0:
        bounds = (-bounds[1], -bounds[0])
    if target_direction is None:
        # P1 only seeds the approach to the pre-reflection. The target drift
        # direction applies after P2, not at the P1 exit.
        trial = trace_triangular_hard_boundary_prism(
            triangle, (y, z), (vy, vz), energy, sum(bounds) / 2, charge_sign=sign,
        )
        if trial.status != "transmitted" or trial.resulting_unit_direction_yz[1] * vz <= 0:
            raise ValueError("first-prism discovery seed must transmit toward the pre-reflection")
        return trial
    return solve_triangular_prism_seed(triangle, (y, z), (vy, vz), target_direction(energy, vz), energy,
                                     charge_sign=sign, voltage_bounds_v=bounds)


def first_prism_seed(drift, contract, to_mr):
    """Seed one P1 trial from the measured focus and authored voltage window."""
    return _prism_seed(drift["reference_state"], contract, to_mr, prism_name="first_prism", target_direction=None)


def prism_transport_observation_planes(physical_model, *, frame_id: str) -> dict[str, PlaneSurface]:
    """The three actual MR reference planes, in the current geometry's local frame."""
    from msplatform.components.multi_reflection_tof.prism_handoff import prism_station_bounds

    y_min, y_max, entry_z, _ = prism_station_bounds(physical_model, "second_prism")
    exit_plane = physical_model["prism_transport"]["first_prism"]["target_interface"]
    mirror_face = physical_model["mirror"]["inner_face_z_mm"]
    if exit_plane["axis"] != "z" or not math.isfinite(exit_plane["coordinate_mm"]):
        raise ValueError("first-prism exit must use a finite MR axial coordinate")
    if not math.isfinite(mirror_face) or mirror_face <= 0:
        raise ValueError("negative mirror entrance requires a positive inner-face distance")
    return {
        "first_prism_exit": PlaneSurface(frame_id, (0., 0., exit_plane["coordinate_mm"]), (0., 0., 1.)),
        "negative_mirror_entrance": PlaneSurface(frame_id, (0., 0., -mirror_face), (0., 0., 1.)),
        "second_prism_entry": PlaneSurface(frame_id, (0., (y_min+y_max)/2, entry_z), (0., 0., 1.)),
    }


def second_prism_phase_origin_observation(physical_model, field_geometry, *, frame_id: str, reference_particle_id: int):
    """Observe the original ion after P2 in its own MR frame, independently of PA pitch."""
    from msplatform.components.multi_reflection_tof.mirror_geometry_parameters import derive_mirror_boundaries
    from msplatform.components.multi_reflection_tof.prism_handoff import prism_station_bounds
    from msplatform.contracts.drift_phase_contract import resolve_drift_phase_contract

    section = field_geometry['two_prism_low_field_reference_section']
    lower, upper = section['open_project_z_interval_mm']
    position = section['reference_plane_project_z_mm']
    if section['axis'] != 'z' or not lower < position < upper:
        raise ValueError('MR phase origin needs the resolved P2 reference section from its field')
    mirror = physical_model['mirror']
    inner = float(mirror['inner_face_z_mm'])
    outer = derive_mirror_boundaries(mirror)['terminal_electrode_plane_z_mm']
    if not 0 < inner < outer:
        raise ValueError('MR turn observer requires a nonempty physical mirror cavity')
    phase = resolve_drift_phase_contract(physical_model)
    aperture = section['transit_aperture_project_mm']
    entry_y_min, entry_y_max, _, _ = prism_station_bounds(physical_model, "second_prism")
    return (PlaneSurface(frame_id, (0., 0., position), (0., 0., 1.)),
            dict(frame_id=frame_id, particle_id=reference_particle_id, arm_observation_id='p2_low_field_reference',
                 arm_aperture_mm={axis: aperture[axis] for axis in ('x_mm', 'y_mm')},
                 entry_path=[
                     dict(observation_id='first_prism_exit', direction='inward'),
                     dict(observation_id='negative_mirror_entrance', direction='inward'),
                     dict(observation_id='negative_mirror_entrance', direction='outward'),
                     dict(observation_id='second_prism_entry', direction='outward',
                          y_bounds_mm=[entry_y_min, entry_y_max]),
                 ],
                 mirror_regions=dict(negative=dict(z_min_mm=-outer, z_max_mm=-inner),
                                     positive=dict(z_min_mm=inner, z_max_mm=outer)),
                 target_half_oscillation_count=phase.target_half_oscillation_count))


def planar_return_stripe_face(physical_model, field_geometry, *, frame_id: str):
    """Observe the outer face only when the effective geometry actually has a flat face."""
    from msplatform.components.multi_reflection_tof.resolved_geometry import (
        compile_dual_stripe_edge_evaluators, compile_return_stripe_entry_gap,
    )

    edge = physical_model["dual_stripe"]["theory_profile"]["set_1"]["upper_edge"]
    if edge["basis"] != "constant_z":
        return None
    evaluator = compile_dual_stripe_edge_evaluators(physical_model, "set_1", 1)
    y0, y1 = evaluator.active_y_span_mm
    z = evaluator.upper_z_mm((y0 + y1) / 2)
    gap = compile_return_stripe_entry_gap(physical_model, field_geometry)
    return PlaneSurface(frame_id, (0., 0., z), (0., 0., 1.)), gap


def _post_prism_measurement(entry, arm, turn):
    vy, vz = arm["velocity_m_s"][1:]
    if (not entry["time_s"] < arm["time_s"] < turn["time_s"]
            or arm["crossing_direction"] != 1 or arm["component_id"] != turn["component_id"]
            or min(vy, vz) <= 0 or turn["position_m"][2] <= 0
            or turn["velocity_m_s"][1] <= 0 or turn["velocity_m_s"][2] != 0.):
        raise ValueError("localized mirror turn lacks the ordered post-P2 reference crossing")
    return dict(reference_time_s=arm["time_s"], turn_time_s=turn["time_s"],
                tangent_ratio_vy_over_vz=vy / vz, positive_mirror_turn_y_mm=turn["position_m"][1] * 1000.0)


def _post_prism_observations(events, entry: dict, declaration: dict, *,
                             stripe_gap=None, plane_tolerance_mm: float = 0.0) -> dict | None:
    """Pair the localized turn with the first accepted post-P2 crossing."""
    pid = entry["particle_id"]
    if declaration["particle_id"] != pid:
        raise ValueError("post-P2 observation has a different reference particle")
    rows = [row for row in events if row["particle_id"] == pid]
    turns = [row for row in rows if row["event_kind"] == "mr_phase_origin"]
    if not turns:
        return None
    if len(turns) != 1:
        raise ValueError("post-P2 observation needs one localized positive-mirror turn")
    turn, = turns
    aperture = declaration["arm_aperture_mm"]
    arm = next((row for row in rows if row["event_kind"] == "observation"
                and row["surface_id"] == declaration["arm_observation_id"]
                and entry["time_s"] < row["time_s"] < turn["time_s"]
                and row["crossing_direction"] == 1
                and all(value > 0.0 for value in row["velocity_m_s"][1:])
                and all(aperture[axis][0] < coord * 1000.0 < aperture[axis][1]
                        for axis, coord in zip(("x_mm", "y_mm"), row["position_m"][:2], strict=True))), None)
    mirror = declaration["mirror_regions"]["positive"]
    if arm is None or not mirror["z_min_mm"] <= turn["position_m"][2] * 1000.0 <= mirror["z_max_mm"]:
        raise ValueError("localized mirror turn lacks the ordered post-P2 reference crossing")
    measured = _post_prism_measurement(entry, arm, turn)
    if stripe_gap is not None:
        for row in rows:
            if (row["event_kind"] != "observation" or row["surface_id"] != "return_stripe_outer_face"
                    or row["time_s"] <= turn["time_s"] or row["component_id"] != turn["component_id"]
                    or row["crossing_direction"] != -1 or row["velocity_m_s"][2] >= 0.0):
                continue
            gap = stripe_gap(*(value * 1000.0 for value in row["position_m"]))
            if gap is not None and abs(gap) <= plane_tolerance_mm:
                # This identifies only a geometric crossing, not an open native
                # interval, completed Stripe pass, or field-action threshold.
                measured["stripe_geometric_entry_candidate"] = {
                    key: row[key] for key in ("particle_id", "surface_id", "time_s")
                }
                break
    return measured


def read_prism_transport_observations(
    directory, *, reference_particle_id: int, to_mr: RigidTransform,
    physical_model: dict, plane_tolerance_mm: float, post_prism_declaration: dict | None = None,
    stripe_gap=None,
):
    """Read the P2 entry and any post-P2 observations in one continuous flight.

    Require the P1 exit and two directed crossings of the negative mirror's
    physical entrance before P2. This proves a turn, not its exact position.
    Neither measurement is a new birth.
    """
    from msplatform.components.multi_reflection_tof.prism_handoff import prism_station_bounds
    from msplatform.results.particle_data import read_particle_data

    if not math.isfinite(plane_tolerance_mm) or plane_tolerance_mm <= 0:
        raise ValueError("second-prism entry needs a positive finite plane tolerance")
    y_min, y_max, _, _ = prism_station_bounds(physical_model, "second_prism")
    planes = prism_transport_observation_planes(physical_model, frame_id=to_mr.to_frame_id)

    data = read_particle_data(directory)
    if (data["metadata"]["frame_id"] != to_mr.from_frame_id
            or data["execution_status"] != "succeeded" or data["data_integrity"]["status"] != "complete"):
        raise ValueError("second-prism entry requires a completed trace in the mounted frame")
    selected = (row for row in data["events"] if row["particle_id"] == reference_particle_id
                and row["event_kind"] == "observation" and row["surface_id"] in planes)
    exited_p1 = entered = returned = None
    for row in selected:
        axial = to_mr.transform_vector(FramedVector(
            to_mr.from_frame_id, tuple(row["velocity_m_s"]))).components[2]
        surface = row["surface_id"]
        _, y, z = to_mr.transform_position(FramedPosition(
            to_mr.from_frame_id, tuple(value * 1e3 for value in row["position_m"]))).coordinates_mm
        if not math.isclose(z, planes[surface].center_mm[2], rel_tol=0.0, abs_tol=plane_tolerance_mm):
            raise ValueError(f"{surface} observation is outside its physical plane")
        if surface == "first_prism_exit" and exited_p1 is None and axial < 0.0:
            exited_p1 = row["time_s"]
        elif surface == "negative_mirror_entrance":
            if entered is None and exited_p1 is not None and row["time_s"] > exited_p1 and axial < 0.0:
                entered = row["time_s"]
            elif entered is not None and returned is None and axial > 0.0 and row["time_s"] > entered:
                returned = row["time_s"]
        elif (surface == "second_prism_entry" and returned is not None
              and row["time_s"] > returned and axial > 0.0):
            if y_min <= y <= y_max:
                if post_prism_declaration is None:
                    return row, None
                if to_mr != RigidTransform.identity(post_prism_declaration["frame_id"]):
                    raise ValueError("post-P2 observations must be stored in the MR frame")
                return row, _post_prism_observations(data["events"], row, post_prism_declaration,
                    stripe_gap=stripe_gap, plane_tolerance_mm=plane_tolerance_mm)
            raise ValueError("second-prism observation is outside the resolved upstream prism entrance")
    raise ValueError("second-prism entry lacks a same-particle P1 exit and ordered mirror observations")


def hold_transport_trajectory(held, store, reference, *, drift_run):
    """Reopen the one registered continuous trajectory without copying particle data."""
    from pathlib import Path
    from msplatform.applications.mr_condition_sources import registered_native_manifest_record, same_stage_record
    from msplatform.results.artifacts import open_artifact

    path = Path(reference["manifest"]["path"])
    record = registered_native_manifest_record(store, str(path))
    status = store.native_run_status(path.parent.name)
    if (not same_stage_record(record, reference["manifest"]) or status is None or status["state"] != "ready"):
        raise ValueError("MR transport requires its exact stopped trajectory in the same Store")
    asset = status["asset_id"]
    held.enter_context(store.claim(asset))
    trajectory = open_artifact(reference, expected_kind="trajectory_result")
    if (trajectory.producer["mode"] != "mr_prism_transport" or trajectory.producer["status"] != "success"
            or trajectory.metadata.get("drift_workpoint") != drift_run):
        raise ValueError("MR transport requires a successful trajectory with its matching drift workpoint")
    return trajectory, asset


def hold_first_prism_trajectory(held, store, reference, *, drift_run):
    trajectory, asset = hold_transport_trajectory(held, store, reference, drift_run=drift_run)
    if trajectory.metadata.get("second_prism_entry", {}).get("surface_id") != "second_prism_entry":
        raise ValueError("first prism requires its successful matching P2 entry evidence")
    return trajectory, asset


def prism_target_tangent_ratio(drift_result: dict) -> float:
    """Read the nominal direction derived by the same drift/Stripe calculation."""
    ratio = drift_result.get("target_tangent_ratio_vy_over_vz")
    if type(ratio) not in (int, float) or not math.isfinite(ratio) or ratio <= 0:
        raise ValueError("saved drift workpoint lacks its positive Mirror-Stripe target direction")
    return ratio


def _read_prism_particle_data(trajectory):
    from msplatform.results.particle_data import read_particle_data

    names = ("initial_states.parquet", "terminal_states.parquet", "events.parquet",
             "trajectories.h5", "execution.json")
    paths = [trajectory.data_path("particle_data_" + name.replace(".", "_")) for name in names]
    directory = paths[0].parent
    if paths != [directory / name for name in names]:
        raise ValueError("prism workpoint requires the declared particle data set")
    data = read_particle_data(directory)
    if (data["execution_status"] != "succeeded" or data["data_integrity"]["status"] != "complete"
            or data["metadata"]["frame_id"] != trajectory.metadata["frame_id"]):
        raise ValueError("prism workpoint requires a completed trace in its published frame")
    return data


def _select_prism_entry(events, selector):
    if selector["surface_id"] != "second_prism_entry":
        raise ValueError("the sealed prism trace selects a different observation")
    rows = [row for row in events if row["event_kind"] == "observation"
            and all(row[key] == selector[key] for key in ("particle_id", "surface_id", "time_s"))]
    if len(rows) != 1:
        raise ValueError("the sealed prism trace lacks one uniquely selected P2 entry")
    return rows[0]


def _applied_prism_biases(trajectory):
    biases = trajectory.metadata.get("prism_biases_v")
    if (not isinstance(biases, list) or len(biases) != 2
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in biases)):
        raise ValueError("prism trajectory lacks the applied voltage pair")
    return biases


def second_prism_seed(store, first_prism: Workpoint):
    """Return the applied P1 voltage and the P2 seed from the original ion."""
    from msplatform.inputs.mr_physical_model import read_current_physical_model
    from msplatform.io.strict_json import load_json_object

    if first_prism.step is not Step.FIRST_PRISM:
        raise ValueError("second prism requires a saved first-prism workpoint")
    with _hold_workpoint_result(store, first_prism.run_id) as (saved, trajectory), ExitStack() as held:
        if saved != first_prism:
            raise ValueError("second prism requires the same sealed first-prism workpoint")
        drift = held.enter_context(hold_published_workpoint(store, saved.previous_run_id))
        if drift.design != saved.design or drift.step is not Step.DRIFT_PERIOD:
            raise ValueError("second prism requires the matching drift workpoint")
        ratio = prism_target_tangent_ratio(load_json_object(store.inspect_run(drift.run_id) / "drift_period.json"))
        data = _read_prism_particle_data(trajectory)
        metadata = trajectory.metadata
        p1, _ = _applied_prism_biases(trajectory)
        entry = _select_prism_entry(data["events"], metadata["second_prism_entry"])
        initial, = (row for row in data["initial_states"] if row["particle_id"] == entry["particle_id"])
        if initial["species_id"] != entry["species_id"] or entry["time_s"] <= initial["time_s"]:
            raise ValueError("the P2 entry must follow the birth of the same species and particle")
        state = dict(frame_id=metadata["frame_id"], position_mm=[v * 1e3 for v in entry["position_m"]],
                     velocity_m_s=entry["velocity_m_s"], mass_kg=initial["mass_kg"],
                     charge_state=initial["charge_state"])

        def target(_energy, vz):
            if vz <= 0:
                raise ValueError("second prism requires the original ion entering along positive MR z")
            return ratio, 1.

        mount = _assembly_mount(store, saved.design, "multi_reflection_tof")
        to_mr = (RigidTransform.identity(state["frame_id"])
                 if state["frame_id"] == mount.from_frame_id else mount.inverse())
        with store.claim_verified(saved.design.conditions_asset_id) as inputs:
            contract = read_current_physical_model(inputs / "physical_model.json").document
            return p1, _prism_seed(state, contract, to_mr, prism_name="second_prism", target_direction=target)


@contextmanager
def hold_published_workpoint(store, run: str):
    """Cold-open a successful same-Store step and hold its required assets."""
    with _hold_workpoint_result(store, run) as (point, _):
        yield point


@contextmanager
def hold_return_stripe_entry(store, second_prism: Workpoint):
    """Reopen the geometric entry evidence from the stopped, sealed P2 trace.

    Hold its Store lineage while the consumer uses the original typed event.
    This is not a Stripe fit, a complete pass, or another particle birth.
    """
    with _hold_workpoint_result(store, second_prism.run_id, expected_step=Step.SECOND_PRISM) as (saved, trace):
        if saved != second_prism:
            raise ValueError("Stripe restart requires the same sealed second-prism workpoint")
        from msplatform.io.strict_json import load_json_object

        frozen = load_json_object(store.inspect_run(saved.run_id) / "second_prism.json")
        yield (saved, _stripe_entry_from_trace(trace.metadata, _read_prism_particle_data(trace)),
               _applied_prism_biases(trace), frozen["targets"]["positive_mirror_turn_y_mm"])


def _stripe_entry_from_trace(metadata, data):
    post = metadata.get("post_prism_observation", {})
    locator = post.get("stripe_geometric_entry_candidate")
    if (not isinstance(locator, dict) or set(locator) != {"particle_id", "surface_id", "time_s"}
            or locator["surface_id"] != "return_stripe_outer_face"
            or type(locator["particle_id"]) is not int
            or locator["particle_id"] != metadata["second_prism_entry"]["particle_id"]
            or type(locator["time_s"]) not in (int, float) or not math.isfinite(locator["time_s"])):
        raise ValueError("sealed P2 trace lacks its original Stripe geometric entry selector")
    pid = locator["particle_id"]
    rows = [row for row in data["events"] if row["particle_id"] == pid]
    selected = [row for row in rows if row["event_kind"] == "observation"
                and row["surface_id"] == locator["surface_id"] and row["time_s"] == locator["time_s"]]
    turns = [row for row in rows if row["event_kind"] == "mr_phase_origin"
             and row["time_s"] == post["turn_time_s"]]
    ends = [row for row in data["terminal_states"] if row["particle_id"] == pid]
    if len(selected) != 1 or len(turns) != 1 or len(ends) != 1:
        raise ValueError("Stripe entry does not select one event in the original closed native flight")
    event, turn, end = selected[0], turns[0], ends[0]
    if (event["component_id"] != turn["component_id"] or not event["component_id"]
            or event["crossing_direction"] != -1 or event["velocity_m_s"][2] >= 0
            or event["position_m"][2] <= 0 or end["time_s"] is None
            or not turn["time_s"] < event["time_s"] <= end["time_s"]):
        raise ValueError("Stripe entry must be the original inward crossing after the positive mirror turn")
    return event


def _measure_stripe_trial(trajectory, model, reference_particle_id, origin_target_y, *, data=None):
    """One live and cold interpretation of native Stripe events."""
    from msplatform.components.multi_reflection_tof.workpoint_math import first_slow_turn_signature

    data = _read_prism_particle_data(trajectory) if data is None else data
    rows = [event for event in data['events']
            if event['particle_id'] == reference_particle_id]
    origin = [event for event in rows if event['event_kind'] == 'mr_phase_origin']
    slows = [event for event in rows if event['event_kind'] == 'mr_first_slow_turn']
    targets = [event for event in rows if event['event_kind'] == 'mr_target_k']
    observation = trajectory.metadata.get('post_prism_observation')
    if (observation is None or len(origin) != 1 or len(slows) != 1 or len(targets) != 1
            or not origin[0]['time_s'] < slows[0]['time_s'] < targets[0]['time_s']):
        raise ValueError('MR Stripe trial lacks the measured first slow turn before its exact target K')
    phase_rows = []
    fast_number = 0
    for event in rows:
        event_kind = event['event_kind']
        if event_kind in ('mr_phase_origin', 'mr_fast_turn', 'mr_target_k'):
            phase_rows.append(dict(kind='fast_turn', ion=reference_particle_id,
                t_us=event['time_s'] * 1e6, n=fast_number, vy_mm_us=event['velocity_m_s'][1] / 1000))
            fast_number += 1
        elif event_kind == 'mr_central_plane':
            phase_rows.append(dict(kind='central_plane_directional', ion=reference_particle_id,
                t_us=event['time_s'] * 1e6, direction_z=event['crossing_direction']))
    signature = first_slow_turn_signature(phase_rows,
        dict(ion=reference_particle_id, t_us=slows[0]['time_s'] * 1e6))
    if signature['status'] == 'observed':
        signature = dict(status='observed', phase_key=signature['phase_key'])
    observation = dict(observation, first_slow_turn_signature=signature,
        Stripe_slow_turn_y_minus_L_mm=(slows[0]['position_m'][1] * 1000
            - model['dual_stripe_l0']['manufactured_design_abs_drift_length_L_mm']),
        Stripe_target_phase_y_minus_origin_mm=(targets[0]['position_m'][1] * 1000
            - origin_target_y))
    return observation


_STRIPE_RESIDUALS = ("Stripe_slow_turn_y_minus_L_mm", "Stripe_target_phase_y_minus_origin_mm")


def _select_stripe_trial(model, numerics, seed, run_trial, *, maximum_trials, maximum_corrections=None,
                         acceptance_tolerances=None, measured_only=False):
    """Return only a remeasured accepted pair; field admission belongs to run_trial."""
    import numpy as np

    from msplatform.analysis.two_coordinate_control import bounded_coordinate_step, scaled_two_coordinate_step
    from msplatform.components.multi_reflection_tof.workpoint_controller_state import relative_voltage_step
    from msplatform.components.multi_reflection_tof.workpoint_math import resolve_active_stripe_axes

    if type(maximum_trials) is not int or maximum_trials < 1:
        raise ValueError("Stripe fitting needs a positive native trial cap")
    profile = model["downstream_fixed_grid_workpoint_profile"]
    loop = profile["automatic_iteration"]
    axes = np.array(resolve_active_stripe_axes(profile), dtype=int)
    lower, upper, scale = (np.asarray(numerics[key], dtype=float)[:2][axes]
                           for key in ("lower_bounds_v", "upper_bounds_v", "parameter_scales_v"))
    scaling = loop["acceptance_tolerances"] if acceptance_tolerances is None else acceptance_tolerances
    tolerance = np.asarray([scaling[name] for name in _STRIPE_RESIDUALS])
    if np.any(~np.isfinite(tolerance)) or np.any(tolerance <= 0) or np.any(scale <= 0):
        raise ValueError("Stripe fitting requires positive finite scales and tolerances")
    samples = {}
    phase = None

    def nonclosure(reason):
        pair, (_, observed) = next(reversed(samples.items()))
        return ValueError(f"{reason}: trials {len(samples)}/{maximum_trials}, "
                          f"last Stripe voltage {pair} V, residuals {observed.tolist()} mm, "
                          f"limits {tolerance.tolist()} mm")

    def measured(pair):
        nonlocal phase
        key = tuple(float(value) for value in pair)
        if len(axes) == 1 and key[1] != 0.0:
            raise ValueError("inactive S2 must remain grounded")
        if any(not math.isfinite(value) for value in key) or np.any(pair[axes] < lower) or np.any(pair[axes] > upper):
            raise ValueError("Stripe fitting trial is outside the authored voltage bounds")
        if key not in samples:
            if len(samples) >= maximum_trials:
                raise nonclosure("Stripe fitting exhausted the native trial budget")
            trial = run_trial(key)
            sig = trial["observation"]["first_slow_turn_signature"]
            if (list(key) != trial["stripe_biases_v"] or sig.get("status") != "observed"
                    or not sig.get("phase_key") or (phase is not None and sig["phase_key"] != phase)):
                raise ValueError("Stripe trial changed or did not observe the original slow-turn phase")
            phase = sig["phase_key"]
            residual = np.asarray([trial["observation"][name] for name in _STRIPE_RESIDUALS], dtype=float)
            if np.any(~np.isfinite(residual)):
                raise ValueError("Stripe residuals must be finite native measurements")
            samples[key] = trial, residual
        return samples[key]

    def can_measure(pair):
        return tuple(pair) in samples or len(samples) < maximum_trials

    def last_measurement():
        return next(reversed(samples.values()))[0]

    point = np.asarray(seed, dtype=float)
    correction_limit = loop["maximum_iterations"]
    if maximum_corrections is not None:
        if type(maximum_corrections) is not int or maximum_corrections < 0:
            raise ValueError("Stripe maximum corrections must be a nonnegative integer")
        correction_limit = min(correction_limit, maximum_corrections)
    for _ in range(correction_limit):
        trial, residual = measured(point)
        error = float(np.max(np.abs(residual / tolerance)))
        if not measured_only and error <= 1.0:
            return trial
        if measured_only and len(samples) >= maximum_trials:
            return last_measurement()
        relative = relative_voltage_step(profile, error)
        maximum = relative * np.maximum(np.abs(point[axes]), 1.0)
        columns = []
        for index, axis in enumerate(axes):
            plus, minus = upper[index] - point[axis], point[axis] - lower[index]
            step = min(maximum[index], plus if plus >= minus else minus)
            if step <= 0:
                if measured_only:
                    return last_measurement()
                raise ValueError("Stripe active voltage has no measurable stencil")
            step *= 1 if plus >= minus else -1
            sample = point.copy()
            sample[axis] += step
            if measured_only and not can_measure(sample):
                return last_measurement()
            sample_trial, response = measured(sample)
            if not measured_only and np.max(np.abs(response / tolerance)) <= 1.0:
                return sample_trial
            columns.append((response - residual) / step)
        jacobian = np.column_stack(columns)
        scaled = jacobian * scale / tolerance[:, None]
        if np.linalg.matrix_rank(scaled) != len(axes):
            if measured_only:
                return last_measurement()
            raise ValueError("Stripe voltages do not independently control the measured active response")
        raw, _, _ = scaled_two_coordinate_step(jacobian, residual, scale, tolerance)
        raw *= loop["damping_factor"]
        change, alpha = bounded_coordinate_step(point[axes], raw, maximum, lower, upper)
        if alpha <= 0 or np.max(np.abs(change)) < loop["minimum_step_linf_v"]:
            if measured_only:
                return last_measurement()
            raise ValueError("Stripe fitting cannot move within its authored bounds")
        proposed = point.copy()
        proposed[axes] += change
        if measured_only and not can_measure(proposed):
            return last_measurement()
        _, proposed_residual = measured(proposed)
        if not measured_only and np.max(np.abs(proposed_residual / tolerance)) >= error:
            raise ValueError("Stripe measured correction did not improve both-axis scaled closure")
        point = proposed
    trial, residual = measured(point)
    if measured_only:
        return last_measurement()
    if np.max(np.abs(residual / tolerance)) <= 1.0:
        return trial
    if maximum_corrections is not None and correction_limit == maximum_corrections:
        raise nonclosure("Stripe fitting did not close within the authored correction limit")
    raise nonclosure("Stripe fitting exceeded its iteration limit")


@dataclass(frozen=True)
class _StripeInputs:
    parent: Workpoint
    trajectory: object
    particle_data: dict
    particle_id: int
    origin_target: float
    prism_fit: dict
    drift_run_id: str
    model: dict
    seed: Sequence[float]
    numerics: dict


def _hold_stripe_inputs(held, store, p2_run_id):
    from msplatform.components.multi_reflection_tof.workpoint_math import resolve_numerics
    from msplatform.components.multi_reflection_tof.prism_handoff import audit_two_prism_voltage_definition
    from msplatform.inputs.mr_physical_model import read_current_physical_model
    from msplatform.io.strict_json import load_json_object

    parent, trajectory = held.enter_context(_hold_workpoint_result(
        store, p2_run_id, expected_step=Step.SECOND_PRISM))
    data = _read_prism_particle_data(trajectory)
    entry = _stripe_entry_from_trace(trajectory.metadata, data)
    first, _ = held.enter_context(_hold_workpoint_result(
        store, parent.previous_run_id, expected_step=Step.FIRST_PRISM))
    drift = held.enter_context(hold_published_workpoint(store, first.previous_run_id))
    if drift.step is not Step.DRIFT_PERIOD or drift.design != parent.design:
        raise ValueError("Stripe fitting requires the original recorded drift")
    drift_result = load_json_object(store.inspect_run(drift.run_id) / "drift_period.json")
    frozen = load_json_object(store.inspect_run(parent.run_id) / "second_prism.json")
    inputs = held.enter_context(store.claim_verified(parent.design.conditions_asset_id))
    model = read_current_physical_model(inputs / "physical_model.json").document
    origin_target = audit_two_prism_voltage_definition(model)["target_project_y_mm"]
    if origin_target != frozen["targets"]["positive_mirror_turn_y_mm"]:
        raise ValueError("Stripe fitting needs the canonical P2 origin target")
    seed = drift_result["stripe_seed_biases_v"]
    prism_biases = _applied_prism_biases(trajectory)
    numerics = resolve_numerics(model, dict(voltages_v=[*seed, *prism_biases], frozen_problem=dict(
        selected_axial_energy_per_charge_v=drift_result["axial_energy_per_charge_v"],
        targets=dict(target_low_field_tangent_ratio_vy_over_vz=drift_result["target_tangent_ratio_vy_over_vz"]))))
    return _StripeInputs(parent=parent, trajectory=trajectory, particle_data=data,
                         particle_id=entry["particle_id"], origin_target=origin_target,
                         prism_fit=frozen, drift_run_id=drift.run_id, model=model, seed=seed, numerics=numerics)


def _check_stripe_trial(held, store, inputs: _StripeInputs, reference, biases):
    from pathlib import Path
    from msplatform.applications.mr_condition_sources import registered_native_manifest_record

    limits = inputs.numerics
    if (len(biases) != 2 or any(type(v) not in (int, float) or not lo <= v <= hi
            for v, lo, hi in zip(biases, limits["lower_bounds_v"][:2], limits["upper_bounds_v"][:2], strict=True))):
        raise ValueError("Stripe trial is outside the authored voltage envelope")
    trajectory, asset = hold_first_prism_trajectory(held, store, reference, drift_run=inputs.drift_run_id)
    if (trajectory.metadata.get("source_second_prism") != inputs.parent.run_id
            or trajectory.metadata.get("stripe_biases_v") != list(biases)
            or _applied_prism_biases(trajectory) != _applied_prism_biases(inputs.trajectory)):
        raise ValueError("Stripe trial belongs to different voltages or a different second prism")
    data = _read_prism_particle_data(trajectory)
    if (data["initial_states"] != inputs.particle_data["initial_states"]
            or data["metadata"]["clock"] != inputs.particle_data["metadata"]["clock"]):
        raise ValueError("Stripe trial changed the original P2 release or instrument clock")
    _check_fitted_transport(trajectory, inputs.trajectory,
                            inputs.prism_fit["targets"], inputs.prism_fit["tolerances"], data=data)
    observation = _measure_stripe_trial(trajectory, inputs.model, inputs.particle_id, inputs.origin_target, data=data)
    phases = trajectory.metadata.get("transport_field_manifests", {})
    if set(phases) not in ({"steady"}, {"off", "on"}):
        raise ValueError("Stripe trial lacks its stopped transport fields")
    field_assets = []
    for phase in phases:
        record = registered_native_manifest_record(store, phases[phase])
        status = store.native_run_status(Path(record["path"]).parent.name)
        field_assets.append(status["asset_id"])
        held.enter_context(store.claim(status["asset_id"]))
    return dict(trajectory=reference, trajectory_asset_id=asset, stripe_biases_v=list(biases),
                observation=observation, field_assets=field_assets), trajectory


def _require_stripe_closure(trial, tolerances):
    observation = trial["observation"]
    if (observation["first_slow_turn_signature"]["status"] != "observed"
            or not observation["first_slow_turn_signature"].get("phase_key")
            or any(not math.isfinite(observation[name]) or (tolerances is not None
                   and (not math.isfinite(tolerances[name]) or tolerances[name] <= 0
                        or abs(observation[name]) > tolerances[name])) for name in _STRIPE_RESIDUALS)):
        raise ValueError("Stripe trial did not measure the admitted slow-turn phase and both residuals")


def fit_stripe_workpoint(store, second_prism: Workpoint, run_trial, *, maximum_trials: int,
                         request_run_id: str | None = None, maximum_corrections: int | None = None,
                         acceptance_tolerances=None) -> str:
    """Fit the active Stripe voltages from one sealed P2, then publish a measured checkpoint.

    The injected operation runs a trial at the given pair and returns its sealed
    trajectory reference. There is no detector qualification in this step.
    """
    from msplatform.execution.recorded_file_removal import write_json_atomic

    with ExitStack() as held:
        inputs = _hold_stripe_inputs(held, store, second_prism.run_id)
        if inputs.parent != second_prism:
            raise ValueError("Stripe fitting needs the same sealed second prism")

        def measure(pair):
            reference = run_trial(pair)
            with ExitStack() as trial_hold:
                trial, _ = _check_stripe_trial(trial_hold, store, inputs, reference, pair)
                return trial

        selected = _select_stripe_trial(inputs.model, inputs.numerics, inputs.seed, measure,
                                        maximum_trials=maximum_trials, maximum_corrections=maximum_corrections,
                                        acceptance_tolerances=acceptance_tolerances,
                                        measured_only=acceptance_tolerances is None)
        verified, _ = _check_stripe_trial(held, store, inputs, selected["trajectory"], selected["stripe_biases_v"])
        if selected != verified:
            raise ValueError("selected Stripe trial changed upon reopening")
        _require_stripe_closure(verified, acceptance_tolerances)
        run, work = store.begin_run(scope="mrtof", operation="operating-point")
        with store.run_writer(run):
            store.mark_running(run)
            write_json_atomic(work / "stripe_focus.json", {
                **{key: selected[key] for key in ("trajectory", "stripe_biases_v", "observation")},
                "qualification": "measured_only" if acceptance_tolerances is None else "qualified",
                "acceptance_tolerances": acceptance_tolerances,
            })
            return publish_workpoint(store, work, second_prism.design, Step.STRIPE_FOCUS, second_prism,
                                     run_id=run, required_assets=(selected["trajectory_asset_id"], *selected["field_assets"]),
                                     request_run_id=request_run_id)


def measure_detector_focus(store, stripe: Workpoint, run_trial, *,
                           reference_particle_id: int, half_span_mm: float, te1_coordinate: float = 0.,
                           incident_plane_offset_mm=None):
    """Measure the detector time slope (µs/mm) at the sealed Stripe bias or one bounded TE1 step."""
    from msplatform.analysis.oa_mr_timing import detector_focus_particle_ids

    if type(te1_coordinate) not in (int, float) or not -1. <= te1_coordinate <= 1.:
        raise ValueError("detector focus trial requires a coordinate within one TE1 fine step")
    with ExitStack() as held:
        parent, stripe_trace = held.enter_context(_hold_workpoint_result(
            store, stripe.run_id, expected_step=Step.STRIPE_FOCUS))
        if parent != stripe:
            raise ValueError("detector focus requires the exact sealed Stripe workpoint")
        original = _read_prism_particle_data(stripe_trace)
        _, birth_axis = _detector_geometry(held, store, stripe.design, original["metadata"]["frame_id"])
        detector_particles = detector_focus_particle_ids(original["initial_states"],
            reference_particle_id=reference_particle_id, half_span_mm=half_span_mm, birth_axis=birth_axis)
        reference = run_trial(detector_particles, te1_coordinate)["trajectory"]
        return _read_detector_trial(held, store, stripe, stripe_trace, original, reference,
                                    detector_particles=detector_particles, te1_coordinate=te1_coordinate,
                                    incident_plane_offset_mm=incident_plane_offset_mm)[0]


def _read_detector_trial(held, store, stripe, stripe_trace, original, reference, *,
                         detector_particles, te1_coordinate, incident_plane_offset_mm=None):
    from msplatform.analysis.oa_mr_timing import measure_incident_plane_focus, measure_typed_detector_focus

    trajectory, asset = hold_transport_trajectory(
        held, store, reference, drift_run=stripe_trace.metadata["drift_workpoint"])
    trial = trajectory.metadata
    base_sha = stripe_trace.metadata["physical_source_sha256"]
    ids = tuple(trial.get("detector_particle_ids", ()))
    if (trial.get("stripe_physical_sha256") != base_sha
            or trial.get("te1_coordinate") != te1_coordinate
            or (trial["physical_source_sha256"] == base_sha) != (te1_coordinate == 0.)
            or trial.get("source_stripe_workpoint") != stripe.run_id
            or (detector_particles is not None and ids != tuple(detector_particles))
            or set(ids) != {row["particle_id"] for row in original["initial_states"]}):
        raise ValueError("detector trial must keep its sealed physical state and original controlled triplet")
    data = _read_prism_particle_data(trajectory)
    if data["initial_states"] != original["initial_states"]:
        raise ValueError("detector trial changed the original release")
    metadata = original["metadata"]
    detector_instance, birth_axis = _detector_geometry(held, store, stripe.design, metadata["frame_id"])
    result = dict(trajectory=reference, trajectory_asset_id=asset, mirror_voltages_v=trial["mirror_voltages_v"])
    plane = trial.get("detector_incident_plane")
    if incident_plane_offset_mm is not None:
        if (plane is None or plane["offset_mm"] != incident_plane_offset_mm
                or plane["instance_id"] != detector_instance):
            raise ValueError("TE1 incident plane differs from the frozen request")
        from msplatform.assembly.detector_surface import detector_surface_contains

        def contains(position):
            return detector_surface_contains(plane, position, plane_tolerance_mm=plane["plane_tolerance_mm"])

        times, slope = measure_incident_plane_focus(data, particle_ids=ids, frame_id=metadata["frame_id"],
            clock=metadata["clock"], plane=plane, contains=contains, birth_axis=birth_axis)
        result.update(incident_plane=plane, incident_plane_tof=[dict(particle_id=pid, tof_s=t)
                      for pid, t in zip(ids, times, strict=True)], incident_plane_tof_slope_us_per_mm=slope)
    else:
        if plane is not None:
            raise ValueError("incident-plane evidence cannot replace sealed detector-hit evidence")
        result["detector_slope_us_per_mm"] = measure_typed_detector_focus(
            data, particle_ids=ids, frame_id=metadata["frame_id"], clock=metadata["clock"],
            detector_identity=(detector_instance, "detector", "detector_active_face"), birth_axis=birth_axis)
    return result, trajectory


def _detector_geometry(held, store, design, frame_id):
    from msplatform.assembly.resolve_assembly import read_current_assembly_plan
    from msplatform.contracts.rigid_transform import relative_transform
    from msplatform.io.strict_json import load_json_object

    assembly = held.enter_context(store.claim_verified(design.assembly_asset_id))
    plan = read_current_assembly_plan(load_json_object(assembly / "composition_plan.json"))
    def mount(component_id):
        member, = (row for row in plan["composition"]["instances"]
                   if row["component_id"] == component_id and row["instance_id"] in plan["scope"]["instance_ids"])
        return member["instance_id"], RigidTransform.from_contract(member["transform"])

    _, oa = mount("orthogonal_accelerator")
    detector_instance, mr = mount("multi_reflection_tof")
    # Focus alignment adjusts translation only, so the authored rotation still fixes OA birth z.
    direction = relative_transform(oa, mr).transform_vector(FramedVector(oa.from_frame_id, (0., 0., 1.)))
    if direction.frame_id != frame_id:
        raise ValueError("detector birth axis does not reach the native particle frame")
    return detector_instance, direction.components


def publish_detector_workpoint(store, stripe: Workpoint, *, trajectory_reference,
                               te1_coordinate: float, maximum_abs_slope_us_per_mm: float | None = None,
                               request_run_id: str | None = None) -> str:
    """Seal a detector observation, qualifying it only with an authored slope limit."""
    from msplatform.execution.recorded_file_removal import write_json_atomic

    with ExitStack() as held:
        parent, stripe_trace = held.enter_context(_hold_workpoint_result(
            store, stripe.run_id, expected_step=Step.STRIPE_FOCUS))
        if parent != stripe:
            raise ValueError("detector focus requires the exact sealed Stripe workpoint")
        measured, _ = _read_detector_trial(held, store, stripe, stripe_trace,
            _read_prism_particle_data(stripe_trace), trajectory_reference,
            detector_particles=None, te1_coordinate=te1_coordinate,
            incident_plane_offset_mm=_detector_request_offset(store, request_run_id))
        step = detector_terminal_step(store, request_run_id, te1_coordinate, maximum_abs_slope_us_per_mm)
        if step is Step.DETECTOR_FOCUS:
            _require_detector_focus(measured["detector_slope_us_per_mm"], maximum_abs_slope_us_per_mm)
        asset = measured.pop("trajectory_asset_id")
        run, work = store.begin_run(scope="mrtof", operation="operating-point")
        with store.run_writer(run):
            store.mark_running(run)
            record = dict(measured, te1_coordinate=te1_coordinate)
            if step is Step.DETECTOR_FOCUS:
                record["maximum_abs_slope_us_per_mm"] = maximum_abs_slope_us_per_mm
            write_json_atomic(work / f"{step.value}.json", record)
            return publish_workpoint(store, work, stripe.design, step, stripe,
                                     run_id=run, required_assets=(asset,), request_run_id=request_run_id)


def _detector_request_offset(store, run_id):
    if run_id is not None:
        options = _read_operating_request(store, run_id)["identity"]["request"]["detector_fit"]
        return options.get("incident_plane_offset_mm")


def detector_terminal_step(store, request_run_id, coordinate, slope_limit):
    """A threshold-free result is allowed only by a matching sealed measurement request."""
    if request_run_id is not None:
        request = _read_operating_request(store, request_run_id)["identity"]["request"]["detector_fit"]
        if detector_request_step(request) is Step.DETECTOR_MEASUREMENT:
            probe = request["te1_coordinate"]
            cap = request.get("maximum_trials", 1)
            if (slope_limit is not None or (cap == 1 or probe == 0.) and coordinate != probe
                    or cap == 2 and coordinate not in (0., probe)):
                raise ValueError("detector result conflicts with its sealed measurement-only request")
            return Step.DETECTOR_MEASUREMENT
    if slope_limit is not None:
        return Step.DETECTOR_FOCUS
    raise ValueError("detector measurement requires a matching sealed measurement-only request")


def detector_request_step(options):
    """Resolve the mutually exclusive terminal result types before dispatch."""
    if options is None:
        return Step.DETECTOR_FOCUS
    cap = options.get("maximum_trials", 1)
    if type(cap) is not int or cap < 1:
        raise ValueError("detector trial budget must be a positive integer")
    offset = options.get("incident_plane_offset_mm")
    if "incident_plane_offset_mm" in options and (
            type(offset) not in (int, float) or not math.isfinite(offset) or offset <= 0.):
        raise ValueError("TE1 incident_plane_offset_mm must be positive and finite")
    if "maximum_abs_slope_us_per_mm" in options:
        if offset is not None:
            raise ValueError("incident-plane TOF is measurement-only, not detector-hit qualification")
        return Step.DETECTOR_FOCUS
    coordinate = options.get("te1_coordinate")
    span = options.get("half_span_mm")
    if (set(options) - {"te1_coordinate", "half_span_mm", "maximum_trials", "incident_plane_offset_mm"}
            or type(coordinate) not in (int, float) or not -1. <= coordinate <= 1.
            or type(span) not in (int, float) or not math.isfinite(span) or span <= 0.):
        raise ValueError("detector measurement requires an explicit TE1 coordinate, birth half-span and no slope limit")
    return Step.DETECTOR_MEASUREMENT


def _require_detector_focus(slope, limit):
    if type(limit) not in (int, float) or not math.isfinite(limit) or limit <= 0.:
        raise ValueError("detector focus requires a positive declared slope limit")
    if not math.isfinite(slope) or abs(slope) > limit:
        raise ValueError(f"measured detector slope exceeds the declared focus limit: {slope} us/mm, limit {limit} us/mm")


def _prism_fit_angle_degrees(tangent_ratio):
    if (type(tangent_ratio) not in (int, float) or not math.isfinite(tangent_ratio)
            or tangent_ratio <= 0):
        raise ValueError("fitted prism trajectory requires a positive signed direction")
    return math.degrees(math.atan(tangent_ratio))


def _check_fitted_transport(trajectory, first_trajectory, targets, tolerances, *, data=None, require_stripe_entry=False):
    """Reproduce native P2 observations, then apply fit limits only if declared."""
    metadata = trajectory.metadata
    observation = metadata.get("post_prism_observation", {})
    angle_axis = "signed_low_field_angle_degrees"
    axes = ("positive_mirror_turn_y_mm", angle_axis)
    entry = metadata["second_prism_entry"]
    first = first_trajectory.metadata
    frame = metadata.get("frame_id")
    particle_id = entry.get("particle_id")
    if (not isinstance(frame, str) or not frame or frame != first.get("frame_id")
            or type(particle_id) is not int or particle_id != first["second_prism_entry"].get("particle_id")):
        raise ValueError("fitted prism trajectory differs from the saved reference ion or frame")
    observed = (observation.get(axes[0]), _prism_fit_angle_degrees(observation.get("tangent_ratio_vy_over_vz")))
    for axis, value in zip(axes, observed, strict=True):
        target = targets.get(axis)
        if any(type(item) not in (int, float) or not math.isfinite(item) for item in (value, target)):
            raise ValueError(f"fitted prism trajectory does not record {axis}")
    if not 0 < targets[angle_axis] < 90:
        raise ValueError("fitted prism trajectory requires a positive signed direction")
    _applied_prism_biases(trajectory)
    data = _read_prism_particle_data(trajectory) if data is None else data
    events = data["events"]
    entry = _select_prism_entry(events, entry)
    rows = [row for row in events if row["particle_id"] == particle_id]
    reference = [row for row in rows if row["event_kind"] == "observation"
                 and row["surface_id"] == "p2_low_field_reference"
                 and row["time_s"] == observation.get("reference_time_s")]
    turns = [row for row in rows if row["event_kind"] == "mr_phase_origin"]
    if len(reference) != 1 or len(turns) != 1:
        raise ValueError("fitted prism trace must retain the original reference and localized positive-mirror turn")
    measured = _post_prism_measurement(entry, reference[0], turns[0])
    if any(observation.get(key) != value for key, value in measured.items()):
        raise ValueError("fitted prism trace does not reproduce the recorded angle and positive-mirror turn")
    if require_stripe_entry or "stripe_geometric_entry_candidate" in observation:
        _stripe_entry_from_trace(metadata, data)
    if tolerances is not None:
        for axis, value in zip(axes, observed, strict=True):
            target, tolerance = targets[axis], tolerances.get(axis)
            if (type(tolerance) not in (int, float) or not math.isfinite(tolerance)
                    or tolerance <= 0 or not target - tolerance <= value <= target + tolerance):
                raise ValueError(f"fitted prism trajectory does not meet {axis}")


def measured_prism_trial(fit):
    """Select an immutable producer trial only for an explicitly measurement-only request."""
    if fit is None or "measured_trial" not in fit:
        return None
    trial = fit["measured_trial"]
    if (set(fit) != {"measured_trial"} or not isinstance(trial, dict)
            or set(trial) != {"producer_request_id", "ordinal"}
            or not isinstance(trial["producer_request_id"], str)
            or not re.fullmatch(r"[0-9a-f]{32}", trial["producer_request_id"])
            or type(trial["ordinal"]) is not int or trial["ordinal"] < 1):
        raise ValueError("measured P2 requires one sealed producer trial and no fit criteria")
    return trial


def measured_prism_producer(store, selection, first):
    """Reopen the original sealed producer without altering its request or source revision."""
    from msplatform.io.file_identity import file_sha256

    document = _read_operating_request(store, selection["producer_request_id"])
    identity = document["identity"]
    from msplatform.io.strict_json import load_json_object

    root = store.inspect_run(first.run_id)
    anchor = {"run_id": first.run_id, "manifest_sha256": file_sha256(root / "run_manifest.json")}
    same_author = load_json_object(root / "summary.json").get("request_run_id") == document["run_id"]
    fit = identity["request"]["prism_fit"]
    if fit is None:
        fit = {}
    if ((identity["anchor"] != anchor and not same_author)
            or identity["assets"]["assembly"]["asset_id"] != first.design.assembly_asset_id
            or identity["assets"]["conditions"]["asset_id"] != first.design.conditions_asset_id
            or not isinstance(fit, dict) or type(fit.get("maximum_trials", 1)) is not int
            or selection["ordinal"] > fit.get("maximum_trials", 1)):
        raise ValueError("measured P2 producer differs from the original P1, design or trial budget")
    return document


def _check_prism_result_policy(held, store, request_run_id, first, trajectory, first_trajectory, tolerances):
    from msplatform.applications.mr_condition_sources import enter_native_stage
    from msplatform.applications.pa_family_store import hold_store_pa_family_generation
    from msplatform.io.strict_json import load_json_object

    fit = (_read_operating_request(store, request_run_id)["identity"]["request"]["prism_fit"]
           if request_run_id is not None else None)
    selection = measured_prism_trial(fit)
    reference = trajectory.reference["manifest"] if tolerances is None else None
    criteria = ("turn_y_tolerance_mm", "angle_tolerance_degrees")
    no_criteria = request_run_id is not None and (
        fit is None or (isinstance(fit, dict) and all(fit.get(key) is None for key in criteria)))
    if tolerances is not None and no_criteria:
        raise ValueError("measured P2 cannot satisfy a qualification request without authored criteria")
    if tolerances is None and selection is None and no_criteria:
        # A newly executed measurement is charged to its own sealed author.
        ordinal = Path(reference["path"]).parent.name.rsplit("-", 1)[-1]
        if ordinal.isdecimal() and ordinal == str(int(ordinal)) and int(ordinal) > 0:
            selection = {"producer_request_id": request_run_id, "ordinal": int(ordinal)}
    if (selection is None) != (tolerances is not None):
        raise ValueError("measured P2 cannot satisfy a qualification request or omit its sealed producer")
    if selection is None:
        return
    producer = measured_prism_producer(store, selection, first)
    expected = f'{producer["stamp"]}__sim__simion__p2-{producer["run_id"]}-{selection["ordinal"]}'
    if Path(reference["path"]).parent.name != expected:
        raise ValueError("measured P2 is not its authored native trial")
    _, manifest, _, _, _ = enter_native_stage(held, store, reference, mode="mr_prism_transport", ready=True)
    payload = load_json_object(Path(manifest["inputs"]["execution_request"]["path"]))["payload"]
    family = trajectory.metadata.get("regional_voltage_family")
    if (payload.get("continuation_trial_run_id") != expected or family != payload.get("regional_voltage_family")
            or (family is None and selection["producer_request_id"] != request_run_id)):
        raise ValueError("measured P2 differs from its sealed native trial or field generation")
    if family is not None:
        if not isinstance(family, dict) or not family.get("generation_sha256"):
            raise ValueError("measured P2 lacks its sealed regional generation")
        held.enter_context(hold_store_pa_family_generation(
            store, family["cache_key"], family["generation_sha256"], verify_payload=False))
    actual, original = map(_read_prism_particle_data, (trajectory, first_trajectory))
    if (actual["initial_states"] != original["initial_states"]
            or actual["metadata"]["clock"] != original["metadata"]["clock"]
            or actual["metadata"]["frame_id"] != original["metadata"]["frame_id"]):
        raise ValueError("measured P2 differs from original P1 births, frame or clock")


def publish_second_prism_workpoint(store, first_prism: Workpoint, *, trajectory_reference, targets, tolerances,
                                   request_run_id: str | None = None):
    """Retain just the selected transport result and its fit limits, not the individual trials."""
    from msplatform.execution.recorded_file_removal import write_json_atomic

    with (_hold_workpoint_result(store, first_prism.run_id, expected_step=Step.FIRST_PRISM)
          as (saved, first_trajectory), ExitStack() as held):
        if saved != first_prism:
            raise ValueError("fitted prism checkpoint requires its exact saved first prism")
        trajectory, asset = hold_first_prism_trajectory(
            held, store, trajectory_reference, drift_run=saved.previous_run_id)
        _check_prism_result_policy(held, store, request_run_id, saved, trajectory, first_trajectory, tolerances)
        _check_fitted_transport(trajectory, first_trajectory, targets, tolerances,
                                require_stripe_entry=tolerances is None)
        run, work = store.begin_run(scope="mrtof", operation="operating-point")
        with store.run_writer(run):
            store.mark_running(run)
            record = dict(trajectory=trajectory_reference, targets=targets, tolerances=tolerances)
            if tolerances is None:
                record["qualification"] = "measured_only"
            write_json_atomic(work / "second_prism.json", record)
            return publish_workpoint(store, work, saved.design, Step.SECOND_PRISM, saved,
                                     run_id=run, required_assets=(asset,), request_run_id=request_run_id)


@contextmanager
def _hold_workpoint_result(store, run: str, *, expected_step: Step | None = None):
    from msplatform.io.strict_json import load_json_object

    root = store.inspect_run(run)
    if store.run_status(run)["execution_status"] != "succeeded":
        raise ValueError("MR workpoint requires a successful publication")
    summary = load_json_object(root / "summary.json")
    if summary.get("role") != "mr_operating_point":
        raise ValueError("published run is not an MR workpoint")
    if type(summary.get("schema_version")) is not int or summary["schema_version"] != 1:
        raise ValueError("unsupported MR workpoint schema version")
    manifest = load_json_object(root / "run_manifest.json")
    step = Step(summary["step"])
    if expected_step is not None and step is not expected_step:
        raise ValueError(f"MR workpoint requires a saved {expected_step.value}")
    if step is Step.OA_FOCUS:
        from msplatform.io.file_identity import file_sha256

        if summary["previous_run_id"] is not None or "oa_focus.json" not in manifest["files"]:
            raise ValueError("OA focus workpoint lacks its recorded particle result")
        focus = load_json_object(root / "oa_focus.json")
        source = store.inspect_run(focus["source_run_id"])
        if file_sha256(source / "run_manifest.json") != focus["source_manifest_sha256"]:
            raise ValueError("OA focus workpoint does not retain its original sealed trace")
    elif step in (Step.MIRROR, Step.DRIFT_PERIOD):
        record = "mirror.json" if step is Step.MIRROR else "drift_period.json"
        if not summary["previous_run_id"] or record not in manifest["files"]:
            raise ValueError(f"{step.value} workpoint lacks its recorded result")
        data = load_json_object(root / record)
        if step is Step.MIRROR and "qualification" in data:
            options = data["fit_options"]
            criterion = options["slope_gate_per_v"]
            slopes = data["normalized_period_slopes_per_v"]
            cap, count = options["maximum_trials"], data["trial_count"]
            expected = "measured_only" if criterion is None else "qualified"
            if (data["qualification"] != expected or type(cap) is not int or type(count) is not int
                    or not 1 <= count <= cap or len(slopes) != 3
                    or any(type(slope) not in (int, float) or not math.isfinite(slope) for slope in slopes)
                    or not 0. < data["reduced_period_mm_per_sqrt_v"] < math.inf
                    or criterion is not None and
                    (not 0. < criterion < math.inf or max(map(abs, slopes)) > criterion)):
                raise ValueError("mirror checkpoint has invalid measurements or qualification")
        response = store.native_run_status(data["response_run"])
        if response is None or response["state"] != "ready" or response["asset_id"] not in manifest["required_assets"]:
            raise ValueError(f"{step.value} workpoint lacks its retained regional response")
        reuse = data.get("response_reuse")
        if reuse is not None and (step is not Step.MIRROR or not isinstance(reuse, Mapping)
                or reuse.get("focused_input_asset") not in manifest["required_assets"]):
            raise ValueError("Mirror workpoint lacks its retained reuse consumer input")
    else:
        if not summary["previous_run_id"] or f"{step.value}.json" not in manifest["files"]:
            raise ValueError(f"{step.value.replace('_', ' ')} workpoint lacks its trajectory reference")
    design = Design(summary["assembly_asset_id"], summary["conditions_asset_id"])
    if not {design.assembly_asset_id, design.conditions_asset_id} <= set(manifest["required_assets"]):
        raise ValueError("published MR workpoint does not retain its design assets")
    with ExitStack() as held:
        for asset in manifest["required_assets"]:
            held.enter_context(store.claim(asset))
        trajectory = None
        if step in (Step.FIRST_PRISM, Step.SECOND_PRISM):
            record = load_json_object(root / f"{step.value}.json")
            drift_run = summary["previous_run_id"]
            if step is Step.SECOND_PRISM:
                parent, first_trajectory = held.enter_context(
                    _hold_workpoint_result(store, drift_run, expected_step=Step.FIRST_PRISM))
                if parent.design != design:
                    raise ValueError("fitted prism workpoint design differs from its first prism")
                drift_run = parent.previous_run_id
            trajectory, asset = hold_first_prism_trajectory(held, store, record["trajectory"], drift_run=drift_run)
            if asset not in manifest["required_assets"]:
                raise ValueError("prism workpoint does not retain its native trajectory")
            if step is Step.SECOND_PRISM:
                if (record.get("qualification") == "measured_only") != (record["tolerances"] is None):
                    raise ValueError("P2 checkpoint qualification differs from its stored observation")
                _check_prism_result_policy(held, store, summary.get("request_run_id"), parent,
                                           trajectory, first_trajectory, record["tolerances"])
                _check_fitted_transport(trajectory, first_trajectory, record["targets"], record["tolerances"],
                                        require_stripe_entry=record["tolerances"] is None)
        elif step is Step.STRIPE_FOCUS:
            inputs = _hold_stripe_inputs(held, store, summary["previous_run_id"])
            if inputs.parent.design != design:
                raise ValueError("Stripe workpoint design differs from its second prism")
            frozen = load_json_object(root / "stripe_focus.json")
            base_fields = {"trajectory", "stripe_biases_v", "observation"}
            if set(frozen) == base_fields:
                tolerances = inputs.model["downstream_fixed_grid_workpoint_profile"]["automatic_iteration"]["acceptance_tolerances"]
            elif set(frozen) == base_fields | {"qualification", "acceptance_tolerances"}:
                tolerances = frozen["acceptance_tolerances"]
                expected = "measured_only" if tolerances is None else "qualified"
                if (frozen["qualification"] != expected or (tolerances is not None
                        and (not isinstance(tolerances, dict) or set(tolerances) != set(_STRIPE_RESIDUALS)))):
                    raise ValueError("Stripe workpoint qualification has no matching acceptance criteria")
                if request_id := summary.get("request_run_id"):
                    authored = _read_operating_request(store, request_id)["identity"]["request"]
                    if authored.get("stripe_acceptance_tolerances") != tolerances:
                        raise ValueError("Stripe workpoint acceptance differs from its frozen request")
            else:
                raise ValueError("Stripe workpoint lacks its exact measured trial")
            trial, trajectory = _check_stripe_trial(held, store, inputs,
                                                    frozen["trajectory"], frozen["stripe_biases_v"])
            if (not {trial["trajectory_asset_id"], *trial["field_assets"]} <= set(manifest["required_assets"])
                    or trial["observation"] != frozen["observation"]):
                raise ValueError("Stripe workpoint differs from its native selected trial")
            _require_stripe_closure(trial, tolerances)
        elif step in (Step.DETECTOR_FOCUS, Step.DETECTOR_MEASUREMENT):
            parent, stripe_trace = held.enter_context(_hold_workpoint_result(
                store, summary["previous_run_id"], expected_step=Step.STRIPE_FOCUS))
            if parent.design != design:
                raise ValueError("detector workpoint design differs from its Stripe workpoint")
            frozen = load_json_object(root / f"{step.value}.json")
            coordinate = frozen.pop("te1_coordinate")
            if step is Step.DETECTOR_MEASUREMENT and "maximum_abs_slope_us_per_mm" in frozen:
                raise ValueError("detector measurement must not contain a qualification threshold")
            limit = frozen.pop("maximum_abs_slope_us_per_mm", None)
            if detector_terminal_step(store, summary.get("request_run_id"), coordinate, limit) is not step:
                raise ValueError("detector record differs from its declared terminal step")
            measured, trajectory = _read_detector_trial(held, store, parent, stripe_trace,
                _read_prism_particle_data(stripe_trace), frozen["trajectory"],
                detector_particles=None, te1_coordinate=coordinate,
                incident_plane_offset_mm=_detector_request_offset(store, summary.get("request_run_id")))
            if measured.pop("trajectory_asset_id") not in manifest["required_assets"] or measured != frozen:
                raise ValueError("detector workpoint differs from its native selected trial")
            if step is Step.DETECTOR_FOCUS:
                _require_detector_focus(measured["detector_slope_us_per_mm"], limit)
        yield Workpoint(run, design, step, summary["previous_run_id"]), trajectory


class Calculations(Protocol):
    def solve_mirror(self, design: Design, start: Workpoint) -> str: ...
    def select_drift_period(self, design: Design, start: Workpoint) -> str: ...
    def tune_first_prism(self, design: Design, start: Workpoint) -> str: ...
    def tune_second_prism(self, design: Design, start: Workpoint) -> str: ...
    def focus_stripes(self, design: Design, start: Workpoint) -> str: ...
    def focus_detector(self, design: Design, start: Workpoint) -> str: ...


def solve_operating_point(
    calculations: Calculations,
    hold_workpoint: Callable[[str], AbstractContextManager[Workpoint]],
    *,
    design: Design | None = None,
    resume: str | None = None,
    publish_ingress: Callable[[Design], str] | None = None,
    detector_step: Step = Step.DETECTOR_FOCUS,
    stop_after: Step | None = None,
) -> Workpoint:
    """Continue one MR voltage search from a published ingress or later workpoint.

    The holder is the existing Store boundary: it must verify stopped successful
    publication, identities, immutable contents and the scientific output role.
    A failed calculation never returns a workpoint and cannot advance the chain.
    """
    require_operating_point_stop(stop_after, detector_step)
    steps = (
        (Step.MIRROR, calculations.solve_mirror),
        (Step.DRIFT_PERIOD, calculations.select_drift_period),
        (Step.FIRST_PRISM, calculations.tune_first_prism),
        (Step.SECOND_PRISM, calculations.tune_second_prism),
        (Step.STRIPE_FOCUS, calculations.focus_stripes),
        (detector_step, calculations.focus_detector),
    )
    with ExitStack() as held:
        prior = held.enter_context(hold_workpoint(resume)) if resume is not None else None
        if prior is not None:
            if prior.run_id != resume or (design is not None and prior.design != design):
                raise ValueError("saved MR workpoint belongs to a different design or run")
            design = prior.design
            if not isinstance(prior.step, Step):
                raise ValueError("saved MR workpoint has an unknown calculation step")
            if prior.step in (Step.DETECTOR_FOCUS, Step.DETECTOR_MEASUREMENT) and prior.step is not detector_step:
                raise ValueError("change the detector policy from the saved Stripe workpoint, not a detector result")
            if prior.step is stop_after:
                return prior
            require_operating_point_stop(stop_after, detector_step, after=prior.step)
            position = (0 if prior.step is Step.OA_FOCUS else
                        next(i for i, (step, _) in enumerate(steps) if step is prior.step) + 1)
        else:
            if design is None:
                raise ValueError("a new MR operating point requires a design")
            if publish_ingress is None:
                raise ValueError("a new MR operating point requires its Assembly ingress publisher")
            run_id = publish_ingress(design)
            if not run_id:
                raise ValueError("MR ingress did not publish a new workpoint")
            prior = held.enter_context(hold_workpoint(run_id))
            if prior != Workpoint(run_id, design, Step.OA_FOCUS, None):
                raise ValueError("MR ingress did not publish the root workpoint required by the mirror")
            if stop_after is Step.OA_FOCUS:
                return prior
            position = 0

        for step, run in steps[position:]:
            try:
                run_id = run(design, prior)
                previous_run = prior.run_id if prior else None
                if not run_id or run_id == previous_run:
                    raise ValueError(f"{step.value} did not publish a new workpoint")
                point = held.enter_context(hold_workpoint(run_id))
                if point != Workpoint(run_id, design, step, previous_run):
                    raise ValueError(f"{step.value} did not publish the workpoint required by the next step")
            except (Exception, KeyboardInterrupt) as failure:
                if prior is not None:
                    failure.add_note(f"MR resume run_id: {prior.run_id}")
                raise
            prior = point
            if step is stop_after:
                break

        assert prior is not None  # The fresh sequence is nonempty.
        return prior

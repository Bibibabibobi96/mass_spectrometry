"""Optional CadQuery STEP writer and cold reader for admitted projections."""
from __future__ import annotations
import math
import re
from importlib.metadata import version
from pathlib import Path, PureWindowsPath
from collections.abc import Mapping

from msplatform.components.cad_geometry import _finite
from msplatform.adapters.cadquery.geometry import _shape, _cad_precision_profile, _member_location


STEP_REPRESENTATIONS = frozenset({"physical_solids", "exchange_geometry"})


def _require_exchange_face(spec):
    kind = spec['kind']
    if kind == 'box' and spec['size_mm'].count(0) == 1:
        return
    if kind == 'annulus' and spec['z_min_mm'] == spec['z_max_mm']:
        return
    raise ValueError('unsupported zero-thickness STEP reference shape: ' + kind)


def validate_step_exchange_faces(members):
    """Admit each declared reference face before opening the STEP writer."""
    for member in members:
        if member['representation_role'] == 'ideal_surface':
            _require_exchange_face(member['shape'])


def _exchange_face(cq, spec):
    """Project explicit canonical planar geometry, without adding thickness."""
    _require_exchange_face(spec)
    kind = spec['kind']
    if kind == 'box':
        center, spans = spec['center_mm'], spec['size_mm']
        first, second = [axis for axis, size in enumerate(spans) if size > 0]
        points = []
        for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            point = list(center)
            point[first] += a * spans[first] / 2
            point[second] += b * spans[second] / 2
            points.append(tuple(point))
        return cq.Face.makeFromWires(cq.Wire.makePolygon(points, close=True))
    center = (*spec['center_xy_mm'], spec['z_min_mm'])
    normal = (0, 0, 1)
    outer = cq.Wire.makeCircle(spec['outer_radius_mm'], center, normal)
    inner = spec['inner_radius_mm']
    holes = [cq.Wire.makeCircle(inner, center, normal)] if inner else []
    return cq.Face.makeFromWires(outer, holes)


def _read_neutral_solid(cq, path: Path):
    shape = cq.importers.importStep(str(path)).val()
    solids = shape.Solids()
    if (not shape.isValid() or len(solids) != 1 or not math.isfinite(solids[0].Volume())
            or solids[0].Volume() <= 0 or len(shape.Faces()) != len(solids[0].Faces())):
        raise ValueError('Neutral STEP source requires exactly one valid solid and no independent faces')
    return shape


def verify_neutral_step_body(path: Path, bounds) -> None:
    """Check an existing STEP body against its frozen world placement."""
    try:
        import cadquery as cq
    except ImportError as error:
        raise RuntimeError('Neutral STEP inspection requires the optional cad-step CadQuery dependency') from error
    box = _read_neutral_solid(cq, path).BoundingBox()
    tolerance = _cad_precision_profile()['length_error_bound_mm']
    if any(abs(getattr(box, key) - value) > tolerance for key, value in zip(
            ('xmin', 'ymin', 'zmin', 'xmax', 'ymax', 'zmax'), bounds, strict=True)):
        raise ValueError('Neutral STEP source bounds differ from its declared world placement')


def _exchange_shape(cq, member, neutral_paths=None):
    if member['shape']['kind'] == 'sealed_neutral_step':
        key = member['shape']['source_id']
        if neutral_paths is None or key not in neutral_paths:
            raise ValueError('Exact CAD body has no admitted neutral STEP input')
        return _read_neutral_solid(cq, neutral_paths[key])
    if member['representation_role'] == 'physical_solid':
        return _shape(cq, member['shape'])
    return _exchange_face(cq, member['shape'])


def step_export_filename(options: Mapping) -> str:
    """Validate the sole CAD option boundary and return its owned STEP leaf.

    Optional name is a user file stem and root product display name. Win32
    filename restrictions apply only here; export names are printable ASCII
    per the caller display contract. Source/member display labels are not
    filesystem paths. No case, Unicode normalization or lossy slugging is used.
    """
    if (not isinstance(options, Mapping)
            or not {'write_pcurves', 'precision_mode'} <= set(options)
            or set(options) - {'write_pcurves', 'precision_mode', 'name'}):
        raise ValueError('explicit STEP write_pcurves and precision_mode required')
    if (type(options['write_pcurves']) is not bool or type(options['precision_mode']) is not int
            or options['precision_mode'] not in (-1, 0, 1)):
        raise ValueError('invalid STEP export options')
    if 'name' not in options:
        return 'assembly.step'
    name = options['name']
    if isinstance(name, str) and any(not 32 <= ord(c) <= 126 for c in name):
        raise ValueError('STEP name requires printable English/ASCII characters')
    # Microsoft Win32 Naming Files, Paths and Namespaces. PureWindowsPath owns
    # reserved DOS device recognition; the existing RunSession owns containment.
    if (not isinstance(name, str) or not name or name in {'.', '..'}
            or name[-1:] in {' ', '.'} or name[:1] == ' '
            or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name)
            or PureWindowsPath(name).is_reserved()):
        raise ValueError('STEP name must be a legal single Windows filename stem')
    return name + '.step'


def _verify_neutral_inputs(projection, paths):
    records = projection['neutral_members']
    if set(paths or ()) != set(records):
        raise ValueError('Frozen engineering neutral STEP input closure differs')
    if records:
        from msplatform.io.manifest_records import verify_record
        for key, path in paths.items():
            verify_record('frozen engineering STEP body', dict(records[key]['content'], path=str(path)))


def export_assembly_step(projection: Mapping, *, destination: Path, neutral_paths=None) -> dict:
    """Write an explicit STEP representation; never open GUI or launch a solver.

    Requires the optional CadQuery installation. Caller owns workspace/capacity/
    publication and freezes the returned member/exclusion list with its output.
    Assembly locations apply proper R+t once, in mm; no manufacturing thickness
    is invented for ideal sheets. Export tolerance settings must be explicit.
    """
    _verify_neutral_inputs(projection, neutral_paths)
    representation, options = projection['representation'], projection['step_options']
    filename, members = projection['filename'], projection['members']
    names, root_name = projection['names'], projection['root_name']
    destination=Path(destination)
    if 'name' in options and destination.name != filename:
        raise ValueError('STEP destination differs from the explicit export name')
    if destination.exists() or destination.suffix.lower() not in {'.step','.stp'}: raise ValueError('new STEP destination required')
    try: import cadquery as cq
    except ImportError as error: raise RuntimeError('STEP export requires the optional cad-step CadQuery dependency') from error
    profile = _cad_precision_profile()
    model=cq.Assembly(name=root_name)
    exported,excluded=[],[]
    groups = {}
    local_component = projection['local_component']
    for member in members:
        is_surface = member['representation_role'] == 'ideal_surface'
        if is_surface and representation == 'physical_solids':
            excluded.append(dict(instance_id=member['instance_id'],member_id=member['member_id'],source_refs=member['source_refs'],reason='ideal_zero_thickness_surface_not_mechanical_solid'))
            continue
        shape = _exchange_shape(cq, member, neutral_paths)
        if not shape.isValid() or (is_surface and (shape.Solids() or len(shape.Faces()) != 1 or shape.Area() <= 0)):
            raise ValueError('invalid STEP member: ' + member['member_id'])
        if not is_surface and (not shape.Solids() or shape.Volume() <= 0):
            raise ValueError('invalid or empty physical member: ' + member['member_id'])
        instance = member['instance_id']
        name=names[(instance,member['member_id'])]
        if local_component:
            model.add(shape, name=name)
        else:
            if instance not in groups:
                node = cq.Assembly(name=projection['node_names'][instance])
                groups[instance] = (node, _member_location(cq, member['transform']))
            groups[instance][0].add(shape,name=name)
        exported.append(dict(instance_id=member['instance_id'],member_id=member['member_id'],step_name=name,
            electrode_group_id=member['electrode_group_id'],representation_role=member['representation_role'],source_refs=member['source_refs'],transform=member['transform'],
            volume_mm3=0.0 if is_surface else shape.Volume(),surface_area_mm2=shape.Area(),solid_count=len(shape.Solids())))
        if 'electrical_identity' in member:
            exported[-1]['electrical_identity'] = member['electrical_identity']
    for node, pose in groups.values():
        model.add(node, name=node.name, loc=pose)
    destination.parent.mkdir(parents=True,exist_ok=True)
    try:
        model.export(str(destination),exportType='STEP',mode='default',write_pcurves=options['write_pcurves'],precision_mode=options['precision_mode'])
        if not destination.is_file() or destination.stat().st_size==0: raise RuntimeError('STEP exporter produced no data')
    except BaseException:
        if destination.exists(): destination.unlink()
        raise
    return dict(schema_version=1,role='assembly_step_projection',representation=representation,length_unit='mm',
        parent_instance_ids=projection['parent_instance_ids'],
        selected_instance_ids=projection['selected_instance_ids'],
        source_member_count=len(members),boolean_tool_policy='nested_CSG_tools_not_exported_as_separate_members',
        transform_policy='component_standard_local_frame' if local_component else 'local_bodies_plus_single_component_location',
        structure='component_member' if local_component else 'assembly_component_member',
        cad_profile=profile,exported_members=exported,excluded_members=excluded,
        step_path=str(destination),engine=dict(cadquery=cq.__version__,cadquery_ocp=version('cadquery-ocp')),
        step_file_schema=re.search(r'FILE_SCHEMA\s*\((.*?)\);',destination.read_text(encoding='utf-8'),re.S).group(1),options=dict(options),
        claim='parameterized simplified physical geometry; not manufacturing or field qualification')


def _inspection_probes(probes):
    points, seen = [], set()
    for probe in probes:
        if (not isinstance(probe, Mapping) or set(probe) != {"probe_id", "point_mm"}
                or not isinstance(probe["probe_id"], str) or not probe["probe_id"] or probe["probe_id"] in seen
                or not isinstance(probe["point_mm"], (list,tuple)) or len(probe["point_mm"]) != 3):
            raise ValueError("STEP probes require unique explicit IDs and world point_mm")
        _finite(probe["point_mm"])
        seen.add(probe["probe_id"]); points.append(dict(probe_id=probe["probe_id"],point_mm=list(probe["point_mm"])))
    return points


def _probe_solid_bounds(solids):
    """Cache conservative world-space CadQuery bounds for explicit probes."""
    cached = []
    for solid in solids:
        box = solid.BoundingBox()
        bounds = (box.xmin, box.xmax, box.ymin, box.ymax, box.zmin, box.zmax)
        cached.append((solid, bounds))
    return cached


def _probe_inside(cached, point, tolerance):
    """Use isInside unchanged for every solid whose expanded bounds admit point."""
    for solid, bounds in cached:
        # Nonfinite bounds cannot safely exclude a point; retain the original call.
        if all(math.isfinite(value) for value in bounds) and all(
            bounds[2 * axis] <= bounds[2 * axis + 1] for axis in range(3)
        ):
            if any(point[axis] < bounds[2*axis] - tolerance or
                   point[axis] > bounds[2*axis+1] + tolerance for axis in range(3)):
                continue
        if solid.isInside(point, tolerance):
            return True
    return False


def inspect_assembly_step(step_path: Path, *, source_projection: Mapping, export_report: Mapping,
                          probes=(), neutral_paths=None) -> dict:
    """Cold-read an existing STEP; compare only named source/serialization checks.

    No export, file write, GUI or solver runs. Explicit probes compare the
    imported full assembly against source-owned CSG at world points in mm;
    they do not certify every aperture, manufacturing dimension or topology.
    """
    projection = export_report["projection"]
    if (type(export_report.get("schema_version")) is not int or export_report.get("schema_version") != 1 or export_report.get("role") != "owned_assembly_step_export"
            or type(projection.get("schema_version")) is not int or projection.get("schema_version") != 1 or projection.get("role") != "assembly_step_projection"
            or projection.get("representation") not in STEP_REPRESENTATIONS or projection.get("length_unit") != "mm"):
        raise ValueError("current STEP report required")
    points = _inspection_probes(probes)
    if (source_projection['representation'] != projection['representation']
            or source_projection['step_options'] != projection['options']):
        raise ValueError('STEP report options differ from its frozen input')
    _verify_neutral_inputs(source_projection, neutral_paths)
    members = source_projection['members']
    try: import cadquery as cq
    except ImportError as error: raise RuntimeError("STEP inspection requires the optional cad-step CadQuery dependency") from error
    profile = _cad_precision_profile()
    if projection["cad_profile"] != profile:
        raise ValueError("STEP report precision profile differs from the canonical serialization profile")
    physical = [member for member in members if member['representation_role'] == 'physical_solid']
    mixed = projection['representation'] == 'exchange_geometry'
    emitted = members if mixed else physical
    expected_keys = [(member['instance_id'],member['member_id']) for member in emitted]
    if [(member['instance_id'],member['member_id']) for member in projection['exported_members']] != expected_keys:
        raise ValueError("STEP report member coverage differs from the authoritative source")
    shapes = [_exchange_shape(cq,member,neutral_paths).moved(_member_location(cq,member['transform'])) for member in physical]
    expected_volume = sum(shape.Volume() for shape in shapes)
    expected_area = sum(shape.Area() for shape in shapes)
    expected_solids = sum(len(shape.Solids()) for shape in shapes)
    loaded = cq.importers.importStep(str(step_path)).val()
    solids = loaded.Solids()
    volume = sum(solid.Volume() for solid in solids) if mixed else loaded.Volume()
    residual = volume - expected_volume
    bound = profile['length_error_bound_mm'] * expected_area
    failed = []
    if not loaded.isValid() or not solids or not math.isfinite(volume) or volume <= 0:
        failed.append('invalid_or_empty_imported_brep')
    if len(solids) != expected_solids: failed.append('solid_count_differs')
    if abs(residual) > bound: failed.append('source_volume_serialization_bound_exceeded')
    from cadquery.occ_impl.importers.assembly import importStep
    model = cq.Assembly()
    importer_diagnostic = None
    try:
        importStep(model, str(step_path))
    except ValueError as error:
        # A valid flat solid can be the wrong STEP for this named product.
        # Keep all committed BRep/probe evidence and report the structure
        # mismatch. Other CAD reader failures must not become false success.
        if not loaded.isValid() or str(error) != 'Step file does not contain an assembly':
            raise
        importer_diagnostic = str(error)
        failed.append('step_missing_assembly_structure')
    names = {key: source_projection['names'][key] for key in expected_keys}
    hierarchy = projection.get('structure')
    policies = {'assembly_component_member': 'local_bodies_plus_single_component_location',
                'component_member': 'component_standard_local_frame',
                None: 'local_bodies_plus_single_assembly_location'}
    if hierarchy not in policies or projection.get('transform_policy') != policies[hierarchy]:
        raise ValueError('STEP structure does not match its serialized placement policy')
    if source_projection['local_component'] != (hierarchy == 'component_member'):
        raise ValueError('STEP report structure differs from its source target')
    if hierarchy == 'assembly_component_member':
        expected_nodes = {source_projection['node_names'][member['instance_id']] for member in emitted}
        actual_nodes = {node.name for node in model.children}
        if actual_nodes != expected_nodes or len(model.children) != len(actual_nodes):
            failed.append('step_component_nodes_differ')
        by_name = {}
        for node in model.children:
            if node.obj is not None or not node.children:
                failed.append('step_component_node_invalid:' + node.name)
            for child in node.children:
                if (child.name in by_name or child.children or child.obj is None
                        or not child.name.startswith(node.name.removeprefix('component.') + '.')):
                    failed.append('step_component_member_invalid:' + child.name)
                    continue
                by_name[child.name] = (child, model.loc * node.loc * child.loc)
    else:
        # Existing flat artifacts remain inspectable; they never imply hierarchy.
        by_name = {child.name: (child, model.loc * child.loc) for child in model.children}
        if len(model.children) != len(by_name):
            failed.append('duplicate_flat_step_products')
    if set(by_name) != set(names.values()):
        failed.append('named_step_products_differ')
    for index, (member, row) in enumerate(zip(emitted, projection['exported_members'], strict=True)):
        key = (member['instance_id'], member['member_id'])
        name = names[key]
        for field in ('electrode_group_id', 'representation_role', 'source_refs', 'transform'):
            if row.get(field) != member[field]:
                failed.append('step_identity:' + name)
                break
        if row.get('step_name') != name:
            failed.append('step_name:' + name)
        if name not in by_name:
            continue
        if row.get('electrical_identity') != member.get('electrical_identity'):
            failed.append('step_electrical_identity:' + name)
        expected = (_exchange_shape(cq, member, neutral_paths).moved(_member_location(cq, member['transform']))
                    if mixed else shapes[index])
        child, world_pose = by_name[name]
        if hierarchy:
            actual_pose = world_pose.wrapped.Transformation()
            declared = member['transform']
            expected_matrix = declared['rotation']
            expected_point = declared['translation_mm']
            if (any(abs(actual_pose.Value(i, j)-expected_matrix[i-1][j-1]) > 1e-12
                    for i in (1, 2, 3) for j in (1, 2, 3))
                    or any(abs(actual_pose.Value(i, 4)-expected_point[i-1]) > profile['length_error_bound_mm']
                           for i in (1, 2, 3))):
                failed.append('step_named_rigid_transform:' + name)
        actual = child.obj.moved(world_pose)
        first, second = expected.BoundingBox(), actual.BoundingBox()
        if (not actual.isValid() or len(expected.Solids()) != len(actual.Solids())
                or len(expected.Faces()) != len(actual.Faces())
                or any(abs(getattr(first, attr) - getattr(second, attr)) > profile['length_error_bound_mm']
                       for attr in ('xmin', 'xmax', 'ymin', 'ymax', 'zmin', 'zmax'))):
            failed.append('named_step_topology_or_pose:' + name)
    probe_results = []
    if points:
        source_solids = _probe_solid_bounds(solid for shape in shapes for solid in shape.Solids())
        imported_solids = _probe_solid_bounds(solids)
    for probe in points:
        point = tuple(probe['point_mm'])
        expected = _probe_inside(source_solids, point, profile['occt_confusion'])
        actual = _probe_inside(imported_solids, point, profile['occt_confusion'])
        if actual != expected: failed.append('probe:' + probe['probe_id'])
        probe_results.append(dict(probe,expected_source_inside=expected,actual_step_inside=actual,matches=actual==expected))
    box = loaded.BoundingBox()
    return dict(schema_version=1,role='assembly_step_semantic_inspection',status='mismatch' if failed else 'consistent',
        checks_performed=['cold_step_brep_validity','solid_count','source_volume_serialization_bound','explicit_world_point_probes']
                         + ['named_step_product_topology_and_bounds', 'source_member_identity']
                         + (['component_hierarchy'] if hierarchy == 'assembly_component_member' else []),
        failed_checks=failed, step_structure_diagnostic=importer_diagnostic, solid_count=len(solids),expected_solid_count=expected_solids,
        volume_mm3=volume,expected_source_volume_mm3=expected_volume,volume_residual_mm3=residual,
        volume_serialization_bound_mm3=bound,bounds_mm=dict(xmin=box.xmin,xmax=box.xmax,ymin=box.ymin,ymax=box.ymax,zmin=box.zmin,zmax=box.zmax),
        probes=probe_results,cad_profile=profile,engine=dict(cadquery=cq.__version__,cadquery_ocp=version('cadquery-ocp')),
        unavailable_checks=['all_holes_and_dimensions','full_per_member_topological_equivalence','manufacturing_or_scientific_qualification']
                           + ([] if hierarchy else ['component_hierarchy']),
        scientific_qualification='not_granted',gui_calls=0,export_calls=0)

"""Execute the existing SIMION analytic-zero carrier ABI over admitted model facts."""
from __future__ import annotations
from pathlib import Path
from msplatform.adapters.simion.native_plans import plan_analytic_ground_carriers
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.io.manifest_records import file_record, verify_record

# Exact reviewed original default homogeneous-Neumann builder implementations.
REVIEWED_BUILDERS = {
    'build_flight_tube_variant.lua': '7CBFA69D88E198302406A1FF12C6ACE071D46261C578D6349F46DFD803023B62',
    'build_detector_variant.lua': '0C56AE83B69319BAD8E7F7E6CDEBE5FCF24C0FBBB21F2F553E34E06E56292DF4',
    'gem2pa_geometry.lua': 'FF9CB54315E1FFE9CC3DA0FC108A2E0EB4E4D192007537ED78B8878877080486',
}


def validate_reviewed_ground_builder(name, frozen, builders):
    """Require this exact frozen and installed builder to match reviewed bytes."""
    reviewed_hash=REVIEWED_BUILDERS[name]
    current=file_record(native_resource_path(name),'required_evidence')
    if (frozen['sha256'].upper()!=reviewed_hash or current['sha256'].upper()!=reviewed_hash
            or builders[name].upper()!=reviewed_hash):
        raise ValueError('analytic ground source builder identity differs')


def execute_ground_carrier_plan(session, *, model, boundary_conditions, limits, frozen_resources,
                                allow_asynchronous_io=None, code_guards=()):
    """Use owner-frozen resources to materialize and run native operations."""
    from msplatform.adapters.simion.native_io import apply_native_io_mode
    root = session.run_dir
    frozen = session.input_dir/'native_sources'
    names = ('build_flight_tube_variant.lua','build_detector_variant.lua','gem2pa_geometry.lua',
             'raw_collision_pa.lua','native_run_path.lua')
    if set(frozen_resources) != set(names):
        raise ValueError('analytic ground frozen resource set differs')
    records = {}
    for name in names:
        record = frozen_resources[name]
        if Path(record['path']).resolve() != session.canonical_path(frozen/name):
            raise ValueError('analytic ground frozen resource path differs')
        verify_record('analytic ground frozen resource',record)
        records[name] = record
    resources = frozen_resources
    plan = plan_analytic_ground_carriers(model,boundary_conditions=boundary_conditions,
        run_directory=root,native_path_resource=frozen/'native_run_path.lua')
    if tuple(row['operation_id'] for row in plan.operations) != session.expected_operation_ids:
        raise ValueError('analytic ground graph differs from admitted graph')
    for path,text in plan.materializations.items():
        path = Path(path); path.parent.mkdir(parents=True,exist_ok=True)
        session.declare_file(path,'required_evidence'); path.write_text(text,encoding='utf-8',newline='\n')
        records[str(path)] = file_record(session.canonical_path(path),'required_evidence')
    for operation in plan.operations:
        for output in operation['outputs']:
            path = Path(output); path.parent.mkdir(parents=True,exist_ok=True); session.declare_file(path,'solver_native_binary')
    for path in plan.declared_outputs:
        path = Path(path); path.parent.mkdir(parents=True,exist_ok=True); session.declare_file(path,'solver_native_binary')
    logs = {}
    for index,operation in enumerate(plan.operations,1):
        args = [str(frozen/Path(x).name) if Path(x).name in resources else x for x in operation['arguments']]
        argv = apply_native_io_mode([str(session.context.tools['simion']),*args],allow_asynchronous_io=allow_asynchronous_io)
        session.run_process(operation['operation_id'],executable=session.context.tools['simion'],arguments=argv[1:],
            role='SIMION',stage='prepare',limits=limits,immutable_input_records=[*code_guards,*records.values()])
        log = session.canonical_path(session.log_dir/f'operation_{index:04d}.stdout.log')
        if operation['success_marker'].encode('ascii') not in log.read_bytes():
            raise ValueError('analytic ground native completion marker missing')
        logs[operation['operation_id']] = file_record(log,'required_evidence')
        for path in operation['outputs']:
            record = file_record(session.canonical_path(path),'solver_native_binary')
            verify_record('analytic ground output',record)
            records[str(path)] = record
    return plan, logs

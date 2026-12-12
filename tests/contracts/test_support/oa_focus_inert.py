"""Inert native-process leaf for OA focus; no solver accuracy is implied."""
import json
import math
import re
from pathlib import Path
import subprocess
import tempfile
import sys

from msplatform.io.component_particle_state_table import read_component_particle_states
from msplatform.io.manifest_records import file_record


def _geometry_spec(arguments):
    script_index, = (i for i, value in enumerate(arguments) if Path(value).name == 'build_frontend_geometry.lua')
    return Path(arguments[script_index + 1]).read_text(encoding='utf-8')


def _geometry_path(spec, field):
    matched = re.search(r'(?:[,{])'+re.escape(field)+r'=("(?:(?:\\.)|[^"\\])*")', spec)
    if matched is None:
        raise AssertionError(f'native geometry spec did not bind {field}')
    return Path(json.loads(matched.group(1)))


def geometry_capture_path(arguments, *, private_root=None):
    """Use the precise native spec/exchange path rather than inventing public CSV."""
    path = _geometry_path(_geometry_spec(arguments), 'surface_witnesses')
    if path.suffix != '.csv':
        raise AssertionError('SIMION raw geometry must write private CSV wire')
    if private_root is not None:
        owner = Path(private_root).resolve(strict=True)
        if not path.is_absolute() or path != path.resolve() or not path.is_relative_to(owner):
            raise AssertionError('SIMION raw geometry must stay inside its Store-private work')
    return path


def run_leaf(actual_process, context, **kwargs):
    """Use actual monitored Python process, replacing only proprietary output format."""
    run = kwargs['working_directory']
    args = kwargs['arguments']
    joined = ' '.join(str(value) for value in args)
    output = 'INERT_NOT_SIMION\n'
    if 'build_frontend_geometry.lua' in joined:
        spec = _geometry_spec(args)
        owner = Path(kwargs['run_directory']).resolve(strict=True)
        raw, surface_state = (_geometry_path(spec, field) for field in ('output', 'surface_state'))
        if not (raw.is_absolute() and raw.suffix == '.pa#'
                and surface_state.is_absolute() and surface_state.suffix == '.json'
                and all(path.resolve().is_relative_to(owner) for path in (raw, surface_state))):
            raise AssertionError('OA geometry output or state escapes its governed run')
        capture = geometry_capture_path(args, private_root=run)
        if capture.is_relative_to(owner):
            raise AssertionError('OA fractional capture overlaps its published run')
        grid = re.search(r'(?:[,{])grid=\{([^{}]+)\}', spec)
        if grid is None or 'mirror_x=true' not in spec:
            raise AssertionError('OA inert geometry requires its explicit mirrored grid')
        values = dict(item.split('=', 1) for item in grid.group(1).split(','))
        dims = [int(values['n'+axis]) for axis in 'xyz']
        pitch = [float(values['d'+axis+'_mm']) for axis in 'xyz']
        state = dict(schema_version=1, mode='empty', grid=dims, pitch=pitch,
                     scanned_nodes=math.prod(dims), offset_nodes=0)
        code = ('from pathlib import Path\n'
                f'Path({str(raw)!r}).write_bytes(b"INERT_RAW_NOT_PA")\n'
                f'Path({str(capture)!r}).write_bytes(b"0,0,0,nil,nil,nil\\n")\n'
                f'Path({str(surface_state)!r}).write_text({json.dumps(state)!r},encoding="utf-8")\n'
                'print("INERT_NOT_SIMION\\nBUILD_GEOMETRY=PASS ROLE=oa")\n')
        return actual_process(context, **dict(kwargs, executable=Path(sys.executable), arguments=['-I', '-c', code]))
    elif 'build_geometry_iob.lua' in joined:
        mode = args[-2]
        if mode == 'build_geometry':
            (run/'simion/geometry/geometry.iob').write_bytes(b'INERT_IOB')
            (run/'simion/geometry/geometry.fly2').write_text('particles{coordinates=0,}\n')
            (run/'simion/geometry/iob_seed/iob_seed_placeholder_01.pa0').write_bytes(b'INERT_SEED')
        output += 'INDEPENDENT_OA_GEOMETRY_IOB'+('_REOPEN' if mode=='verify_geometry' else '')+'=PASS\n'
    elif '-RequestPath' in args:
        request = json.loads(Path(args[args.index('-RequestPath')+1]).read_text(encoding='utf-8-sig'))
        outputs=[]; releases={}
        for item in request['copies']:
            original=item['source_record']; target=Path(item['destination']);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_bytes(Path(original['path']).read_bytes()); actual=file_record(target,original['retention_role']);outputs.append(actual)
            for record in (original,actual): releases[record['path']]=dict(record,write_delete_guarded=False)
        Path(request['receipt_path']).write_text(json.dumps(dict(schema_version=1,role='payload_materialization',status='success',primary=None,secondary_errors=[],outputs=outputs,source_and_destination_releases=list(releases.values()))))
    elif 'build_model_iob.lua' in joined:
        mode=args[-2]
        if mode=='build_model':
            (run/'simion/geometry/geometry.iob').write_bytes(b'INERT_IOB')
            (run/'simion/geometry/geometry.fly2').write_text('particles{coordinates=0,}\n')
            (run/'simion/geometry/iob_seed/iob_seed_placeholder_01.pa0').write_bytes(b'INERT_SEED')
        else:(run/'results/model_drive_readback.txt').write_text('INERT_NOT_NATIVE')
        output+='INDEPENDENT_OA_MODEL_'+('BUILD' if mode=='build_model' else 'READBACK')+'=PASS\n'
    elif 'refine_rf_field_family.lua' in joined:
        from msplatform.adapters.simion.rf_fields import _domain_labels
        model=json.loads((run/'inputs/compiled_model.json').read_text())
        labels=_domain_labels(model['geometry']['frontend_geometry'],'oa')
        raw=run/'simion/fields/oa/oa.pa#'
        for eid in [0,*labels]:raw.with_suffix('.pa'+str(eid)).write_bytes(b'INERT_RESPONSE')
        output+='INDEPENDENT_RF_REFINE=PASS\n'
    elif 'audit_rf_field_family.lua' in joined:
        (run/'results/rf_field_audit.json').write_text(json.dumps(dict(role='simion_rf_fractional_field_audit',status='success',checked_domains=['oa'],fixture='INERT_ONLY')))
        output+='INDEPENDENT_RF_FIELDS_READBACK=PASS\n'
    elif 'build_tracing_iob.lua' in joined:
        mode=args[-2];native_root=Path(args[-3]).parent.parent
        if mode=='build':
            (native_root/'simion/tracing/instrument.iob').write_bytes(b'INERT_IOB')
            (native_root/'simion/geometry/iob_seed/iob_seed_placeholder_01.pa0').write_bytes(b'INERT_SEED')
        output+='INDEPENDENT_OA_TRACING_IOB'+('_REOPEN' if mode=='verify' else '')+'=PASS\n'
    elif 'fly' in args:
        output += focus_lua_output(run)
    else:
        raise AssertionError('unhandled inert focus native operation: '+joined)
    return actual_process(context,**dict(kwargs,executable=Path(sys.executable),arguments=['-I','-c','print('+repr(output)+')']))


def focus_lua_output(run):
    """Run generated callbacks under Lua with inert SIMION globals and TestPlane."""
    from tests.contracts.test_simion_prepared_model import LUA
    rows=read_component_particle_states(run/'inputs/canonical_source_states.parquet')
    program=(run/'simion/tracing/instrument.lua').read_text(encoding='utf-8')
    head="simion={workbench_program=function() segment={} end,import=function() return function(...) return {tstep_adjust=function() end,other_actions=function() end} end end};sim_grouped=1;adj_elect={};ion_instance=1;ion_run=1;ion_time_of_birth=0;ion_time_step=.05;ion_splat=0;ion_time_of_flight=0;\n"
    tail='\nsegment.initialize_run()\n'
    for ion,row in enumerate(rows,1):
        tail += f"ion_number={ion};ion_splat=0;ion_time_of_flight=0;ion_mass={row['mass_amu']!r};ion_charge={row['charge_state']!r};\n"
        tail += ''.join(f"ion_p{axis}_mm={row['position_'+axis+'_mm']!r};ion_v{axis}_mm={row['velocity_'+axis+'_m_s']/1000!r};\n" for axis in 'xyz')
        # Match the native focus-stop lifecycle: schedule at the crossing,
        # request a splat on the next callback, then publish the accepted endpoint.
        tail += ('segment.initialize();segment.other_actions();'
                 'ion_time_of_flight=.05;ion_pz_mm=-1;segment.other_actions();assert(ion_splat==0);'
                 'ion_time_of_flight=.10;ion_pz_mm=-2;segment.other_actions();assert(ion_splat==-1);'
                 'ion_time_of_flight=.05;ion_pz_mm=-1;segment.terminate()\n')
    with tempfile.TemporaryDirectory(prefix='inert-focus-lua-') as directory:
        script=Path(directory)/'callback.lua';script.write_text(head+program+tail,encoding='utf-8',newline='\n')
        process=subprocess.run([str(LUA),str(script)],capture_output=True,text=True,timeout=30,check=True,cwd=script.parent)
    return process.stdout+f'\nstatus,Fly completed. {len(rows)} splats\n'

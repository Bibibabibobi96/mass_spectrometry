"""Native GUI layout inspection and nonphysical OA seed preparation."""
from __future__ import annotations

from msplatform.io.manifest_records import file_record
from msplatform.results.simion_layout_registration import RF_LAYOUT_KIND, OA_LAYOUT_KIND, validate_structure_report


def inspect_layout(session, *, layout_kind, paths, inspector, report, limits) -> None:
    """Use each installed inspector's real contract; never launch Fly or Refine."""
    records = [file_record(path,'required_evidence') for path in (*paths.values(),inspector)]
    if layout_kind == RF_LAYOUT_KIND:
        environment = {'MULTIPOLE_TEMPLATE_REPORT':str(report),'MULTIPOLE_TEMPLATE_IOB':str(paths['iob']),
            'MULTIPOLE_TEMPLATE_BUNDLE_ROOT':str(paths['iob'].parent)}
    elif layout_kind == OA_LAYOUT_KIND:
        environment = {'OATOF_SIMION_IOB_REPORT':str(report),'OATOF_SIMION_IOB_PATH':str(paths['iob']),
            'OATOF_SIMION_EXPECTED_INSTANCES':'4','OATOF_SIMION_TEMPLATE_STRUCTURE_ONLY':'1',
            'OATOF_SIMION_EXPECTED_QUALITY':'8','OATOF_SIMION_PROGRAM_LOAD_REPORT':str(report.with_suffix('.program.txt'))}
    else:
        raise ValueError('unknown SIMION layout kind')
    session.run_process('inspect_layout',executable=session.context.tools['simion'],
        arguments=['--nogui','--noprompt','lua',str(inspector)],role='SIMION',stage='inspect',limits=limits,
        environment=environment,immutable_input_records=records)
    validate_structure_report(report,layout_kind=layout_kind)


def build_oa_placeholders(session, *, builder, gem, directory, limits):
    """Compile the unchanged tiny GEM into four independent editable slot seeds."""
    session.run_process('build_layout_placeholders',executable=session.context.tools['simion'],
        arguments=['--nogui','lua',str(builder),str(gem),str(directory)],role='SIMION',stage='prepare',limits=limits,
        immutable_input_records=[file_record(builder,'required_evidence'),file_record(gem,'required_evidence')])
    stdout=session.log_dir/'operation_0001.stdout.log'
    if 'OA_LAYOUT_PLACEHOLDERS=PASS' not in stdout.read_text(encoding='utf-8-sig').splitlines():
        raise ValueError('OA placeholder builder did not confirm completion')

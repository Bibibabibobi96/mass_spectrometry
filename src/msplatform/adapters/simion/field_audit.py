"""Bounded SIMION native field-audit TSV encoding and exact input identity."""
from pathlib import Path
from msplatform.io.file_identity import canonical_json_sha256

def render_audit_spec(plan: dict, raw: Path, payload: Path) -> str:
    """Render the same bounded native audit transport without writing."""
    rows = ['frontend_working_fields_audit_v2', 'domain\t'+plan['domain_id'], 'boundary\t'+plan['boundary_policy'], 'grid\t'+'\t'.join(map(str, plan['grid'])), 'raw\t'+str(raw), 'electrodes\t'+','.join(map(str, plan['physical_electrode_ids']))]
    for sample in plan['physical_samples']:
        rows.append('\t'.join(map(str, ['physical', sample['label'], sample['electrode_id'], *sample['gu']])))
    for point in plan['working_points']:
        rows.append('\t'.join(['working', point['kind'], str(point.get('path', payload / point['filename']))]))
        rows.append('\t'.join(['voltages', point['kind'], point['voltage_argument']]))
    return '\n'.join(rows)+'\n'


def audit_input_identity(plan: dict) -> str:
    return canonical_json_sha256(dict(domain_id=plan['domain_id'], grid=plan['grid'],
        boundary_policy=plan['boundary_policy'], gem=plan['identity']['gem'],
        physical_electrode_ids=plan['physical_electrode_ids'],
        physical_samples=[{key: row[key] for key in ('electrode_id', 'gu')} for row in plan['physical_samples']],
        working_points=[{key: row[key] for key in ('kind', 'voltage_argument')} for row in plan['working_points']]))


def write_audit_spec(plan: dict, raw: Path, payload: Path, output: Path) -> None:
    """Write the canonical bounded audit transport."""
    output.write_text(render_audit_spec(plan,raw,payload),encoding='utf-8',newline='\n')

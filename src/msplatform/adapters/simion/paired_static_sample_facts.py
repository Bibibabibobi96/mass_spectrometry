"""Versioned SIMION paired native sampling headers; native point rows stay intact."""
from pathlib import Path


def read_sample_facts(path: Path, *, allow_legacy: bool = False) -> dict[str, str]:
    """Decode the header before its native point witness, rejecting ambiguity."""
    facts = {}
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        if line == 'point_id,x_mm,y_mm,z_mm,Ex_V_per_gu,Ey_V_per_gu,Ez_V_per_gu':
            break
        if not line:
            continue
        if '=' not in line:
            raise ValueError('paired SIMION sample facts header differs')
        key, value = line.split('=', 1)
        if key in facts:
            raise ValueError('paired SIMION sample facts duplicate header: ' + key)
        facts[key] = value
    if 'schema_version' not in facts:
        if (not allow_legacy or facts.get('backend') != 'SIMION'
                or 'role' in facts or 'field_sampler' in facts):
            raise ValueError('paired SIMION sample facts require current version or exact legacy source')
    elif (facts['schema_version'] != '2'
          or facts.get('role') != 'paired_accelerator_field_sample_facts'
          or facts.get('field_sampler') != 'simion' or 'backend' in facts):
        raise ValueError('paired SIMION sample facts version or sampling technology differs')
    return facts


def validate_native_facts(path: Path, count: int, *, allow_legacy: bool = False) -> None:
    headers = read_sample_facts(path, allow_legacy=allow_legacy)
    if (headers.get('api') != 'pa:field_vc'
            or headers.get('native_field_unit') != 'V/gu' or headers.get('export_field_unit') != 'V/m'
            or headers.get('field_sign') != 'negative_potential_gradient'
            or int(headers.get('point_count',-1)) != count):
        raise ValueError('paired static native sampling facts differ')

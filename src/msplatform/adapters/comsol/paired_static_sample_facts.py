"""Versioned COMSOL paired field-sampling facts, including sealed legacy reads."""
from pathlib import Path

from msplatform.io.strict_json import load_json_object


def read_sample_facts(path: Path, *, allow_legacy: bool = False) -> dict:
    """Decode sampling technology without granting a solution or solver claim."""
    facts = load_json_object(path)
    if 'schema_version' not in facts:
        if (not allow_legacy or facts.get('backend') != 'COMSOL'
                or 'role' in facts or 'field_sampler' in facts):
            raise ValueError('paired COMSOL sample facts require current version or exact legacy source')
    elif (type(facts['schema_version']) is not int or facts['schema_version'] != 2
          or facts.get('role') != 'paired_accelerator_field_sample_facts'
          or facts.get('field_sampler') != 'comsol' or 'backend' in facts):
        raise ValueError('paired COMSOL sample facts version or sampling technology differs')
    return facts

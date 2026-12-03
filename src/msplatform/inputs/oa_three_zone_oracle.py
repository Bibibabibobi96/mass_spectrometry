"""One direct OA–TOF analytic oracle request; no campaign or stage admission."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from msplatform.contracts.machine_contracts import validate_schema
from msplatform.io.strict_json import load_json_object
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import AffineSource, OuterGeometry
from msplatform.components.single_reflection_oa_tof.three_zone_ideal_theory import InnerSolution, ReflectronGeometry

SCHEMA = 'oa_three_zone_oracle_input.schema.json'


@dataclass(frozen=True)
class OaThreeZoneOracleRequest:
    input_path: Path
    budget_bytes: int = 8 * 1024 * 1024


def load_oracle_input(path: Path):
    """Decode only explicit current physical contracts and declared expectations."""
    document = load_json_object(path)
    if type(document.get('schema_version')) is not int:
        raise ValueError('oracle schema_version must be an integer')
    validate_schema(document, SCHEMA)
    source_values = {key: value for key, value in document['source'].items() if key != 'charge_sign'}
    source = AffineSource.from_velocity(**source_values)
    return document, (source, ReflectronGeometry(**document['reflectron']),
                      OuterGeometry(**document['outer']), InnerSolution(**document['inner']))

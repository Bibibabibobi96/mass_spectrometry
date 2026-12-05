"""Read an immutable prepared-model oracle; never compile historical geometry."""
import hashlib
import json
from pathlib import Path
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.adapters.simion.prepared_model import require_prepared_model

from tests.contracts.test_support.legacy_plan5_geometry import load_legacy_geometry_payload


DOCUMENT_SHA256 = "53243d68d7a5bb6f07564707903c063ca38b5e48d7bb5de57fc5a07403d947c1"


def load_legacy_prepared_model():
    """Verify historical bytes and original model identity before read-only use."""
    path = Path(__file__).resolve().parents[1] / 'fixtures/legacy_plan5_prepared_model.json'
    fixture = json.loads(path.read_text(encoding='utf-8'))
    if fixture['schema_version'] != 2 or fixture['role'] != 'frozen_legacy_plan5_prepared_model':
        raise ValueError('unsupported frozen plan5 prepared model')
    # Restore only byte-identical frozen values, not today's geometry compiler output.
    # In particular, keep the recorded downstream_specs (integer/float encodings differ).
    compiled = load_legacy_geometry_payload()['compiled']
    document = fixture['document']
    document.update(geometry=compiled, components_resolved=compiled['components_resolved'])
    for key in ('components_resolved', 'frontend_geometry', 'frontend_gems', 'provider_content_identities'):
        document['downstream_geometry'][key] = compiled[key]
    encoded = json.dumps(document, sort_keys=True, separators=(',', ':'), allow_nan=False)
    if fixture['document_sha256'] != DOCUMENT_SHA256 or hashlib.sha256(encoded.encode()).hexdigest() != DOCUMENT_SHA256:
        raise ValueError('frozen plan5 model payload identity differs')
    model = CompiledPreparedModel(encoded)
    require_prepared_model(model)
    return model

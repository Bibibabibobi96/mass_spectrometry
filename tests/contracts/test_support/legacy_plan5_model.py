"""Read an immutable prepared-model oracle; never compile historical geometry."""
import hashlib
import json
from pathlib import Path
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.adapters.simion.prepared_model import require_prepared_model


def load_legacy_prepared_model():
    """Verify historical bytes and original model identity before read-only use."""
    path = Path(__file__).resolve().parents[1] / 'fixtures/legacy_plan5_prepared_model.json'
    fixture = json.loads(path.read_text(encoding='utf-8'))
    if fixture['schema_version'] != 1 or fixture['role'] != 'frozen_legacy_plan5_prepared_model':
        raise ValueError('unsupported frozen plan5 prepared model')
    encoded = json.dumps(fixture['document'], sort_keys=True, separators=(',', ':'), allow_nan=False)
    if hashlib.sha256(encoded.encode()).hexdigest() != fixture['document_sha256']:
        raise ValueError('frozen plan5 model payload identity differs')
    model = CompiledPreparedModel(encoded)
    require_prepared_model(model)
    return model

"""Select one published current OA model for read-only static-field sampling."""
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from msplatform.io.manifest_records import validate_file_record


@dataclass(frozen=True)
class OaSavedTransverseFieldRequest:
    saved_model_reference: Mapping[str, Any]

    def __post_init__(self):
        value = self.saved_model_reference
        if not isinstance(value, Mapping) or set(value) != {'manifest', 'product_id'} or value['product_id'] != 'saved_model':
            raise ValueError('transverse sampling requires an explicit current saved_model product')
        object.__setattr__(self, 'saved_model_reference', dict(manifest=validate_file_record(value['manifest'], 'saved OA model manifest'), product_id='saved_model'))

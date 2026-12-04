"""Read ordinary reference parameter files and preflight the complete expansion."""
from pathlib import Path
from hashlib import sha256
import tomllib

from msplatform.inputs.tracing_author import read_trace_author
from .reference_trace import ReferenceTraceRequest
from .sampling import expand_parameters


def load_reference_requests(path: str | Path) -> tuple[ReferenceTraceRequest, ...]:
    """Resolve one existing author, then freeze all SI requests before execution.

    Record both source identities alongside the frozen scientific documents.
    Research paths, names and source metadata do not change cache identity.
    """
    path = Path(path)
    author_bytes = path.read_bytes()
    author = tomllib.loads(author_bytes.decode("utf-8"))
    if set(author) != {"base", "parameters"} or not isinstance(author["base"], str):
        raise ValueError("reference parameters require only base and parameters")
    parameters = author['parameters']
    if not isinstance(parameters, dict) or 'mode' not in parameters or set(parameters) - {'mode', 'axes', 'pairs'}:
        raise ValueError("parameters require mode and explicit axes or pairs")
    base_author = read_trace_author(path.parent / author['base'])
    base = base_author.to_dict()
    if base['schema_version'] != 3:
        raise ValueError('reference batch requires a reference tracing author')
    for name in ('assembly', 'input_id', 'label'):
        base.pop(name, None)
    documents = expand_parameters(base, **parameters)
    sources = {"parameters_sha256": sha256(author_bytes).hexdigest().upper(),
               "base_author_sha256": sha256(base_author.source_bytes).hexdigest().upper(),
               "mode": parameters["mode"]}
    return tuple(ReferenceTraceRequest(document, input_provenance={**sources, "ordinal": ordinal})
                 for ordinal, document in enumerate(documents, start=1))

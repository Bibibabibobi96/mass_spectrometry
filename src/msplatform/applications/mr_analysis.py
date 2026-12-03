"""Submit the explicit MR mirror-family request through the common managed owner."""
from __future__ import annotations
from contextlib import ExitStack
from importlib.resources import files
from pathlib import Path
from msplatform.inputs.mr_operations import MirrorFamilyRequest
from msplatform.applications._mr_action import hold_sources, submit_action


def _contract(value: Path | None) -> Path:
    if value is None:
        raise ValueError('Mirror family requires an explicit physical contract')
    return Path(value).resolve(strict=True)

def _submit(action, mode, suffix, arguments, records, execution, *, scipy=False, script=None):
    if script is None:
        script = Path(str(files('msplatform.applications').joinpath('resources', action + '_action.ps1')))
    return submit_action(
        action=action,
        mode=mode,
        suffix=suffix,
        software=["Python 3.11", "SciPy"] if scipy else ["Python 3.11"],
        arguments=arguments,
        source_records=records,
        owner_source=Path(__file__),
        script=script,
        **execution,
    )

def mirror_family(request: MirrorFamilyRequest, **execution):
    contract = _contract(request.contract)
    with ExitStack() as guards:
        records = hold_sources(guards, [contract])
        return _submit(
            "mirror_family",
            "analytic_mirror_family",
            "mirror-l0-l1-family",
            dict(ContractPath=str(contract)),
            records,
            execution,
            scipy=True,
            script=Path(str(files('msplatform.applications').joinpath('resources/mr_mirror_geometry_action.ps1'))),
        )

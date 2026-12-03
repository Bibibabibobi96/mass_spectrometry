"""Submit the explicit MR mirror-family request through the common managed owner."""
from __future__ import annotations
from contextlib import ExitStack
from importlib.resources import files
from pathlib import Path
import math
from msplatform.execution.stage_sources import guard_source_output, guard_source_output_path
from msplatform.inputs.mr_operations import MirrorFamilyRequest, TimestepConvergenceRequest, BunchPulseScheduleRequest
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


def timestep_convergence(request: TimestepConvergenceRequest, **execution):
    from msplatform.execution.stage_sources import guard_source_output
    manifests = tuple(Path(value).resolve(strict=True) for value in request.run_manifests)
    if len(manifests) != 3 or len(set(manifests)) != 3:
        raise ValueError('Single-centre convergence requires three distinct source manifests')
    with ExitStack() as guards:
        records = hold_sources(guards, manifests)
        for manifest in manifests:
            for relative in ('summary.json', 'results/two_prism_trial_materialization.json',
                             'results/two_prism_trial_observation.json', 'logs/native_two_prism_flight.log'):
                records.append(guard_source_output(guards, manifest, relative))
        return _submit('single_center_timestep_convergence', 'single_center_timestep_convergence',
            'mrtof-single-center-timestep-convergence', dict(RunManifestPaths=list(map(str, manifests))),
            records, execution)


def bunch_pulse_schedule(request: BunchPulseScheduleRequest, **execution):
    if (
        isinstance(request.guard_us, bool)
        or not isinstance(request.guard_us, (int, float))
        or not math.isfinite(request.guard_us)
        or request.guard_us < 0
    ):
        raise ValueError("Bunch pulse guard_us must be a finite nonnegative number")
    off = request.pulse_off_time_us
    if off is not None and (isinstance(off, bool) or not isinstance(off, (int, float)) or not math.isfinite(off)):
        raise ValueError("Bunch pulse pulse_off_time_us must be finite")
    source, pilot, receipt, log = (
        Path(value).resolve(strict=True)
        for value in (
            request.bunch_source_manifest,
            request.static_pilot_manifest,
            request.pilot_trial_receipt,
            request.pilot_log,
        )
    )
    with ExitStack() as guards:
        records = hold_sources(guards, [source, pilot, receipt, log])
        records.append(guard_source_output(guards, source, "results/bunch_source_receipt.json"))
        records.append(guard_source_output_path(guards, pilot, receipt))
        records.append(guard_source_output_path(guards, pilot, log))
        # Keep the exact admitted payloads protected through managed publication.
        from msplatform.applications.mr_bunch_source import load_verified_bunch_source_receipt
        admitted = load_verified_bunch_source_receipt(source.parent / "results/bunch_source_receipt.json")
        records.extend(hold_sources(guards, [Path(admitted[key]["path"])
            for key in ("state_table", "fly2", "definition", "geometry_contract", "accelerator_provider_receipt")
            if key in admitted]))
        return _submit(
            "freeze_bunch_pulse_schedule",
            "bunch_global_pulse_schedule_freeze",
            "mrtof-bunch-pulse-schedule",
            dict(
                BunchSourceRunManifest=str(source),
                StaticPilotRunManifest=str(pilot),
                PilotTrialReceiptPath=str(receipt),
                PilotLogPath=str(log),
                GuardUs=request.guard_us,
                PulseOffTimeUs=off,
            ),
            records,
            execution,
        )

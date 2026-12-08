"""Submit a typed OA focus operation in an explicitly selected Store and host context."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from msplatform.inputs.oa_focus_request import (
    FocusAdjustmentRequest, FocusControllerRequest, FocusFieldContrastRequest,
    FocusFlightRequest, FocusMrHandoffRequest,
)


def execute_focus_request(request, **options):
    """Dispatch the same typed request for the SDK and either process entry."""
    if isinstance(request, FocusControllerRequest):
        from msplatform.applications.oa_focus_controller import build_focus_controller

        return build_focus_controller(request, **options)
    if isinstance(request, FocusFlightRequest):
        from msplatform.applications.oa_focus_flight import fly_focus

        return fly_focus(request, **options)
    if isinstance(request, FocusAdjustmentRequest):
        from msplatform.applications.oa_focus_adjustment import adjust_focus

        return adjust_focus(request, **options)
    if isinstance(request, FocusFieldContrastRequest):
        from msplatform.applications.oa_focus_field_contrast import contrast_focus_fields

        return contrast_focus_fields(request, **options)
    if isinstance(request, FocusMrHandoffRequest):
        from msplatform.applications.oa_focus_handoff import publish_focus_handoff

        return publish_focus_handoff(request, **options)
    raise TypeError("expected a native OA focus request")


def submit_focus_file(command, request_path, artifact_root, host_context, run_id, output=None,
                      *, trial_run_prefix=None, contrast_run_prefix=None) -> int:
    """Shared file submission; open a standalone Store in the calling process."""
    from msplatform.execution.context import execution_context_from_record
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.strict_json import load_json_object
    from msplatform.storage import ArtifactStore

    request_type = {
        "oa-focus-controller": FocusControllerRequest,
        "oa-focus-flight": FocusFlightRequest,
        "oa-focus-adjustment": FocusAdjustmentRequest,
        "oa-focus-field-contrast": FocusFieldContrastRequest,
        "oa-focus-mr-handoff": FocusMrHandoffRequest,
    }[command]
    inputs = load_json_object(request_path)
    if "runtime_controller" in inputs:
        inputs["runtime_controller"] = Path(inputs["runtime_controller"])
    if request_type is FocusControllerRequest and "mesh_mm_per_gu" in inputs:
        if not isinstance(inputs["mesh_mm_per_gu"], list):
            raise ValueError("focus controller mesh_mm_per_gu must be an explicit three-axis array")
        inputs["mesh_mm_per_gu"] = tuple(inputs["mesh_mm_per_gu"])
    options = {key: value for key, value in (
        ("trial_run_prefix", trial_run_prefix), ("contrast_run_prefix", contrast_run_prefix),
    ) if value is not None}
    result = execute_focus_request(
        request_type(**inputs), context=execution_context_from_record(host_context),
        artifact_store=ArtifactStore(artifact_root.absolute()), run_id=run_id, **options,
    )
    if output is not None:
        write_json_atomic(output, result)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
    status = result.get("status")
    if status not in {"success", "failed", "cancelled", "interrupted"}:
        raise ValueError("native stage returned an unsupported execution status")
    return 0 if status == "success" else 1


def _main(argv) -> int:
    try:
        if len(argv) not in (6, 7):
            raise ValueError("OA focus submission requires action, request, Store, host context, run ID and output")
        command, request, root, host, run_id, output, *prefix = argv
        options = {}
        if prefix:
            key = {"oa-focus-adjustment": "trial_run_prefix",
                   "oa-focus-field-contrast": "contrast_run_prefix"}.get(command)
            if key is None:
                raise ValueError("OA focus submission prefix requires adjustment or field contrast")
            options[key] = prefix[0]
        return submit_focus_file(command, Path(request), Path(root), Path(host), run_id, Path(output), **options)
    except (ValueError, OSError, RuntimeError, KeyError) as error:
        print(f"msplatform: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))

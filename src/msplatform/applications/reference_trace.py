"""Run a direct prescribed-field reference trace and publish its evidence.

Field and complete particle batches have dependency keys independent of labels
and repository HEAD. Evidence is retained in each run, separate from expendable
performance caches. This calculation never invokes a commercial backend.
"""
from __future__ import annotations

import copy
from contextlib import ExitStack
from dataclasses import dataclass
from importlib.metadata import version
import json
from pathlib import Path
import re
from typing import Any, Callable, Mapping

import numpy as np
import scipy

from msplatform.io.file_identity import canonical_json_sha256, file_sha256
from msplatform.inputs.tracing_author import TraceAuthorSnapshot
from msplatform.results.particle_data import read_particle_data, summarize_particle_data, write_particle_data
from msplatform.storage import ArtifactStore
from msplatform.tracing import preflight, trace_particles
from msplatform.fields import field_from_contract
from msplatform.results.model import merge_trace_batches
import msplatform.fields as fields_implementation
import msplatform.tracing as tracer_implementation
import msplatform.analysis.particle_census as census_implementation
import msplatform.results.particle_data as data_implementation


@dataclass(frozen=True, init=False)
class ReferenceTraceRequest:
    """Prescribed-field trace inputs in SI and optional captured author provenance."""

    _document: dict[str, Any]
    source_bytes: bytes | None
    _input_provenance: dict
    field_reference: ReferenceFieldReference | None

    def __init__(self, resolved: Mapping[str, Any], *, input_provenance: Mapping | None = None,
                 field_reference: ReferenceFieldReference | None = None):
        if not isinstance(resolved, Mapping):
            raise ValueError("resolved reference trace must be a mapping")
        document = copy.deepcopy(dict(resolved))
        preflight(document)
        if ('input_id' in document and document['input_id'] != canonical_json_sha256(
                {key: value for key, value in document.items() if key not in {'label', 'input_id'}})):
            raise ValueError('reference input identity differs from its scientific contents')
        object.__setattr__(self, "_document", document)
        object.__setattr__(self, "source_bytes", None)
        if input_provenance is not None and not isinstance(input_provenance, Mapping):
            raise ValueError("input_provenance must be a mapping")
        if field_reference is not None and not isinstance(field_reference, ReferenceFieldReference):
            raise ValueError("field_reference must be a ReferenceFieldReference")
        object.__setattr__(self, "_input_provenance", copy.deepcopy(dict(input_provenance or {})))
        object.__setattr__(self, "field_reference", field_reference)

    @property
    def input_provenance(self) -> dict:
        """Return captured non-cache author/overlay provenance without mutation."""
        return copy.deepcopy(self._input_provenance)

    @classmethod
    def from_author(cls, author: TraceAuthorSnapshot, *, field_reference: ReferenceFieldReference | None = None,
                    input_provenance: Mapping | None = None) -> ReferenceTraceRequest:
        """Use the same frozen inputs and single external read as the TOML author."""
        request = cls(author.to_dict(), field_reference=field_reference, input_provenance=input_provenance)
        object.__setattr__(request, "source_bytes", author.source_bytes)
        return request

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self._document)


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")


@dataclass(frozen=True, init=False)
class ReferenceFieldRequest:
    """Independent prescribed static field declaration; no particle or solver."""
    frame_id: str
    _field_source: dict

    def __init__(self, frame_id: str, field_source: Mapping):
        field_from_contract(field_source, frame_id)
        object.__setattr__(self, 'frame_id', frame_id)
        object.__setattr__(self, '_field_source', copy.deepcopy(dict(field_source)))

    def to_dict(self) -> dict:
        """Return the complete SI declaration."""
        return copy.deepcopy(self._field_source)


@dataclass(frozen=True)
class ReferenceFieldReference:
    """An exact immutable field product in the explicitly selected Store."""
    asset_id: str
    task_key: str

    def __post_init__(self):
        if (not isinstance(self.asset_id, str) or not re.fullmatch(r'[0-9a-f]{32}', self.asset_id)
                or not isinstance(self.task_key, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', self.task_key)):
            raise ValueError('field reference requires an exact Store asset ID and task key')


def _field_key(frame_id: str, field: Mapping) -> str:
    return canonical_json_sha256({'role': 'uniform_field', 'field': field,
        'frame_id': frame_id, 'implementation': file_sha256(fields_implementation.__file__)})


def _publish_field(store, claims, request, *, retention):
    key = _field_key(request.frame_id, request.to_dict())
    work = store.new_work()
    _write_json(work / 'field.json', request.to_dict())
    _write_json(work / 'field_identity.json', {'frame_id': request.frame_id, 'task_key': key})
    size = sum(path.stat().st_size for path in work.iterdir())
    identity, path = claims.enter_context(store.put_asset_claimed('field', key, work, retention=retention))
    return identity, path, size


def prepare_reference_field(request: ReferenceFieldRequest, *, artifact_root: str | Path) -> ReferenceFieldReference:
    """Publish or retain an independently useful static field through the Store."""
    store = ArtifactStore(artifact_root)
    key = _field_key(request.frame_id, request.to_dict())
    with ExitStack() as claims:
        existing = claims.enter_context(store.claim_key(key))
        if existing is not None and (existing[1] / 'field_identity.json').is_file():
            identity, path = existing
            if json.loads((path / 'field_identity.json').read_text(encoding='utf-8')) != {
                    'frame_id': request.frame_id, 'task_key': key}:
                raise ValueError('published field identity does not match declaration')
            if json.loads((path / 'field.json').read_text(encoding='utf-8')) != request.to_dict():
                raise ValueError('published field does not match declaration')
            store.pin(identity)
        else:
            payload = json.dumps(request.to_dict(), allow_nan=False).encode('utf-8')
            with store.reserve(len(payload) + 4096):
                identity, _, _ = _publish_field(store, claims, request, retention='preserve')
        return ReferenceFieldReference(identity, key)


def _claim_field_reference(store, claims, inputs, reference):
    key = _field_key(inputs['frame_id'], inputs['field_source'])
    if reference.task_key != key:
        raise ValueError('field reference differs from requested field, frame or implementation')
    path = claims.enter_context(store.claim_verified(reference.asset_id))
    identity = json.loads((path / 'field_identity.json').read_text(encoding='utf-8'))
    if identity != {'frame_id': inputs['frame_id'], 'task_key': key}:
        raise ValueError('field reference identity differs from requested field')
    if json.loads((path / 'field.json').read_text(encoding='utf-8')) != inputs['field_source']:
        raise ValueError('field reference payload differs from requested field')
    return reference.asset_id, path


def _implementations() -> dict[str, str]:
    return {"tracer": file_sha256(tracer_implementation.__file__),
            "fields": file_sha256(fields_implementation.__file__),
            "cohort": file_sha256(census_implementation.__file__),
            "particle_data": file_sha256(data_implementation.__file__),
            "numpy": np.__version__, "scipy": scipy.__version__,
            "distribution": version("mass-spectrometry-analysis"), "data_schema": "si_particle_data_3"}


def _batch(store: ArtifactStore, inputs: Mapping[str, Any], particle: dict, field_key: str,
           implementation: dict, cancelled: Callable[[], bool] | None,
           stack: ExitStack) -> tuple[dict, dict]:
    scientific = {k: inputs[k] for k in ("frame_id", "clock", "constants", "gas_environment", "numerics",
                                       "surfaces", "recording", "particle_tracer", "species")}
    if "assembly" in inputs:
        scientific["assembly"] = inputs["assembly"]
    key = canonical_json_sha256({"role": "complete_particle_batch", "field": field_key,
                                "input": scientific, "particle": particle, "implementation": implementation})
    cached = stack.enter_context(store.claim_key(key)) if cancelled is None else None
    reused = cached is not None and cancelled is None
    if reused:
        asset_id, path = cached
        data = read_particle_data(path)
        written = 0
    else:
        batch_inputs = {**inputs, "initial_states": [particle]}
        result = trace_particles(batch_inputs, cancelled=cancelled)
        work = store.new_work()
        write_particle_data(work, result, metadata={"schema_version": 3, "frame_id": inputs["frame_id"], "clock": inputs["clock"], "species": inputs["species"]})
        written = sum(p.stat().st_size for p in work.iterdir() if p.is_file())
        # Failed/cancelled execution is retained as run evidence, never a reusable success cache.
        if result.execution_status == "succeeded":
            asset_id, path = stack.enter_context(store.put_asset_claimed("particle_batch", key, work, retention="cache"))
        else:
            asset_id, path = None, work
        data = read_particle_data(path)
        if asset_id is None:
            store.discard_work(work)
            written = 0
    return data, {"particle_id": particle["particle_id"], "task_key": key,
                  "asset_id": asset_id, "reused": reused, "new_payload_bytes": written}


def run_reference_trace(request: ReferenceTraceRequest, *, artifact_root: str | Path,
               high_water_bytes: int | None = None, low_water_bytes: int | None = None,
               safety_bytes: int = 0, reserve_bytes: int = 0,
               source_revision: str | None = None,
               cancelled: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Run a reference request and return independently reread statistics.

The deployment supplies disk watermarks and an optional additional peak budget.
Numerical failures and cancellation publish explicit incomplete evidence.
"""
    inputs = request.to_dict()
    if source_revision is not None and not re.fullmatch(r"[0-9a-fA-F]{40}", source_revision):
        raise ValueError("source_revision must be an explicit full repository SHA")
    if type(reserve_bytes) is not int or reserve_bytes < 0:
        raise ValueError("reserve_bytes must be a nonnegative integer")
    store = ArtifactStore(artifact_root, high_water_bytes=high_water_bytes,
                          low_water_bytes=low_water_bytes, safety_bytes=safety_bytes)
    with ExitStack() as upstream:
        selected_field = (_claim_field_reference(store, upstream, inputs, request.field_reference)
                          if request.field_reference is not None else None)
        run_id, run_work = store.begin_run(scope="reference", operation="particle-tracing")
        _write_json(run_work / "resolved.json", inputs)
        if request.source_bytes is not None:
            (run_work / "author.toml").write_bytes(request.source_bytes)
        # Dense samples require 64 bytes/row. Reserve for cache and run copies plus
        # conservative table/container metadata; deployments can increase the peak.
        estimated = len(inputs["initial_states"]) * (128 * inputs["numerics"]["sample_count"] + 1048576)
        budget = max(reserve_bytes, estimated)
        with store.run_writer(run_id):
            try:
                with store.reserve(budget) as reservation:
                    store.mark_running(run_id)
                    _execute_reference(store, inputs, run_work, run_id, reservation, budget, source_revision, cancelled,
                        selected_field=selected_field, input_provenance=request.input_provenance)
            except OSError as error:
                state = store.run_status(run_id)
                if state["execution_status"] == "queued":
                    store.set_queued_reason(run_id, str(error))
                else:
                    store.finish_run(run_id, "failed", reason=str(error))
                raise OSError(f"run {run_id}: {error}") from error
            except KeyboardInterrupt:
                store.finish_run(run_id, "cancelled", reason="keyboard_interrupt")
                raise
            except Exception as error:
                store.finish_run(run_id, "failed", reason=str(error))
                raise
        from msplatform.applications.tracing import inspect_results
        inspected = inspect_results(run_id, artifact_root=artifact_root)
        return {"run_id": run_id, "artifact_root": str(Path(artifact_root).resolve()), **inspected}


def _execute_reference(store: ArtifactStore, inputs: dict, run_work: Path, run_id: str,
                    reservation: str, budget: int, source_revision: str | None,
                    cancelled: Callable[[], bool] | None, *, selected_field=None, input_provenance=None) -> None:
    """Compute and publish one admitted run without changing its frozen identity."""
    implementation = _implementations()
    field_key = _field_key(inputs['frame_id'], inputs['field_source'])
    stopped = False

    def cancellation() -> bool:
        nonlocal stopped
        stopped = stopped or bool(cancelled and cancelled())
        return stopped

    with ExitStack() as claims:
        written = 0
        field = selected_field if selected_field is not None else claims.enter_context(store.claim_key(field_key))
        field_reused = field is not None
        if field is None:
            field_id, field_path, field_bytes = _publish_field(store, claims,
                ReferenceFieldRequest(inputs['frame_id'], inputs['field_source']), retention='cache')
            written += field_bytes
        else:
            field_id, field_path = field
        actual_field = json.loads((field_path / "field.json").read_text(encoding="utf-8"))
        if actual_field != inputs["field_source"]:
            raise ValueError("published field does not match resolved inputs")
        results, batches = [], []
        for particle in inputs["initial_states"]:
            data, receipt = _batch(store, {**inputs, "field_source": actual_field}, particle, field_key, implementation,
                                   cancellation if cancelled else None, claims)
            results.append(data)
            batches.append(receipt)
            # R means still-unwritten growth, not bytes already deducted from real free space.
            written += receipt["new_payload_bytes"]
            store.reservation_written(reservation, max(0, budget - written))
        merged = merge_trace_batches(results)
        work = run_work
        write_particle_data(work, merged, metadata={"schema_version": 3, "frame_id": inputs["frame_id"], "clock": inputs["clock"], "species": inputs["species"]})
        author = work / "author.toml"
        _write_json(work / "provenance.json", {"schema_version": 1, "implementation": implementation,
                    "author_sha256": file_sha256(author) if author.is_file() else None,
                    "input_sources": input_provenance or {},
                    "execution_owner": "reference_tracing",
                    "repository_source": {"sha": source_revision, "status": "declared" if source_revision else "unavailable",
                                          "basis": "explicit_run_provenance"},
                    "field": {"task_key": field_key, "asset_id": field_id, "reused": field_reused},
                    "batches": batches})
        _write_json(work / "summary.json", summarize_particle_data(read_particle_data(work)))
        written += sum(p.stat().st_size for p in work.iterdir() if p.is_file())
        store.reservation_written(reservation, max(0, budget - written))
        provenance = [field_id] + [b["asset_id"] for b in batches if b["asset_id"]]
        store.publish_run(work, run_id=run_id, execution_status=merged.execution_status, provenance_assets=provenance)

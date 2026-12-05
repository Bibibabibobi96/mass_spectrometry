"""Capture the explicit author-side native tracing files once."""
from __future__ import annotations

import copy
import hashlib
from importlib.resources import files
from pathlib import Path

from msplatform.inputs.native_trace_contract import (
    NATIVE_AUTHOR_FIELDS, NATIVE_PHYSICAL_FIELDS, NATIVE_TECHNICAL_FIELDS, NATIVE_SCHEMA_VERSION,
    build_native_inputs, physical_input_document, _json, _keys, _options,
    _relative_file_record, _snapshot, validate_scientific_inputs,
)
from msplatform.particle_release.realization import RECORDED_BIRTH_RESOURCE


def _resource_snapshots(inputs: dict, author_path: Path) -> dict:
    gas = inputs["gas_environment"]
    clock = inputs["drive"].get("clock_authority")
    if clock != {"example_resource": "instrument_clock_authority_v1.json"}:
        raise ValueError("native trace input requires the supported package clock authority resource")
    root = files("msplatform.examples")
    snapshots = {name: _snapshot(root.joinpath(name).read_bytes()) for name in
                 ("instrument_clock_authority_v1.json", "instrument_epoch_v1.json")}
    provenance = inputs["model_input_sources"].get("compensation_provenance")
    if provenance is not None:
        _keys(provenance, {"path", "sha256"}, "compensation provenance reference")
        path = provenance["path"]
        digest = provenance["sha256"]
        if (not isinstance(path, str) or not path or Path(path).is_absolute() or ".." in Path(path).parts
                or not isinstance(digest, str) or len(digest) != 64
                or any(char not in "0123456789abcdefABCDEF" for char in digest)):
            raise ValueError("compensation provenance requires an explicit relative path and SHA-256")
        payload = (author_path.parent / path).read_bytes()
        if hashlib.sha256(payload).hexdigest().upper() != digest.upper():
            raise ValueError("compensation provenance differs from its author identity")
        snapshots["compensation_provenance.json"] = _snapshot(payload)
    focus = inputs["model_input_sources"].get("oa_focus_campaign")
    if focus is not None:
        _keys(focus, {"path", "sha256"}, "OA focus campaign")
        path = focus["path"]
        if (not isinstance(path, str) or not path or Path(path).is_absolute() or ".." in Path(path).parts
                or not isinstance(focus["sha256"], str) or len(focus["sha256"]) != 64
                or any(c not in "0123456789abcdefABCDEF" for c in focus["sha256"])):
            raise ValueError("OA focus campaign requires a relative path and SHA-256")
        data = (author_path.parent / path).read_bytes()
        if hashlib.sha256(data).hexdigest().upper() != focus["sha256"].upper():
            raise ValueError("OA focus campaign differs from its author identity")
        snapshots["oa_focus_campaign.json"] = _snapshot(data)
        snapshots["oa_focus_component_contract.json"] = _snapshot(
            files("msplatform.components.orthogonal_accelerator").joinpath("component_contract.json").read_bytes())
    release = inputs["release"]
    if release.get("role") == "canonical_recorded_birth_request":
        record = release["source_record"]
        payload = (author_path.parent / record["path"]).read_bytes()
        if len(payload) != record["bytes"] or hashlib.sha256(payload).hexdigest().upper() != record["sha256"].upper():
            raise ValueError("recorded birth source bytes differ from the declared identity")
        snapshots[RECORDED_BIRTH_RESOURCE] = _snapshot(payload)
    if gas.get("status") == "hs1":
        request_path = author_path.parent / gas["path"]
        payload = request_path.read_bytes()
        if hashlib.sha256(payload).hexdigest().upper() != gas["sha256"].upper():
            raise ValueError("HS1 request snapshot differs from its declared identity")
        request = _json(payload)
        _keys(request, {"bath_domain", "outer_domain", "numerics", "environment_instance_id", "environment_record", "vendor_record"}, "HS1 request")
        snapshots["hs1_request.json"] = _snapshot(payload)
        for name, resource_name in (("environment_record", "hs1_environment.json"), ("vendor_record", "hs1_vendor.lua")):
            record = request[name]
            _relative_file_record(record, name)
            data = (request_path.parent / record["path"]).read_bytes()
            if len(data) != record["bytes"] or hashlib.sha256(data).hexdigest().upper() != str(record["sha256"]).upper():
                raise ValueError(name + " differs from its declared identity")
            snapshots[resource_name] = _snapshot(data)
    if gas.get("status") == "sds":
        from .dual_cone_tracing import freeze_sds_resources
        snapshots["sds"] = freeze_sds_resources(author_path.parent / gas["path"], gas["sha256"])
    return snapshots


def resolve_native(raw: dict, author_path: Path) -> dict:
    """Capture resources for one direct native trace input."""
    physical_snapshot = None
    resource_author_path = author_path
    if 'physical_input' in raw:
        _keys(raw, NATIVE_TECHNICAL_FIELDS, 'native technical input')
        if (type(raw['schema_version']) is not int or raw['schema_version'] != NATIVE_SCHEMA_VERSION
                or not isinstance(raw['label'], str) or not raw['label'].strip()):
            raise ValueError('native technical input requires schema 4 and a nonempty display label')
        record = raw['physical_input']
        _relative_file_record(record, 'physical input')
        resource_author_path = (author_path.parent / record['path']).resolve(strict=True)
        # A single external read supplies validation, provenance and the frozen
        # snapshot. No subsequent validation reopens this physical source.
        payload = resource_author_path.read_bytes()
        if len(payload) != record['bytes'] or hashlib.sha256(payload).hexdigest().upper() != record['sha256'].upper():
            raise ValueError('physical input differs from its declared byte identity')
        physical = physical_input_document(payload)
        raw = {**copy.deepcopy(raw), **{key: copy.deepcopy(physical[key]) for key in NATIVE_PHYSICAL_FIELDS}}
        if 'local_scope' in physical:
            raw['local_scope'] = copy.deepcopy(physical['local_scope'])
        physical_snapshot = _snapshot(payload)
    author_fields = NATIVE_AUTHOR_FIELDS | ({"local_scope"} if "local_scope" in raw else set())
    if physical_snapshot is not None:
        author_fields |= {'physical_input'}
    _keys(raw, author_fields, "native trace input")
    _options(raw)
    validate_scientific_inputs(raw)
    from .native_trace_assets import freeze_field_source

    captured = copy.deepcopy(raw)
    captured["field_source"] = freeze_field_source(raw["field_source"], author_path)
    resources = _resource_snapshots(raw, resource_author_path)
    if physical_snapshot is not None:
        resources['physical_input.json'] = physical_snapshot
    return build_native_inputs(captured, resources)

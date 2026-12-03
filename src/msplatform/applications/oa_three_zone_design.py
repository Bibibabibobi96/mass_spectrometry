"""Compile explicitly authored three-zone design inputs."""
from __future__ import annotations
import json
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from msplatform.contracts.machine_contracts import load_json, validate_schema
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record
from msplatform.inputs.oa_ideal_selection import capture_ideal_selection
from msplatform.assembly.models.oa_tof.three_zone_resolved_design import (
    derive_working_point_design, derive_selected_ideal_design, realize_ideal_design_grid,
    derive_c3_control_family, derive_c3_variant_design,
)

def _file_record(path: Path) -> dict[str, Any]:
    resolved = path.resolve()
    if not resolved.is_file():
        raise ValueError(f"bound file is missing: {resolved}")
    recorded=file_record(resolved)
    return {key:recorded[key] for key in ('path','bytes','sha256')}

def compile_working_point_design(working_point_path: Path) -> dict[str, Any]:
    """Hold the explicit authored input while deriving the selected design."""
    record = _file_record(working_point_path)
    with guarded_file_identity(working_point_path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]):
        author = load_json(working_point_path)
        validate_schema(author, "oa_three_zone_working_point.schema.json")
        return derive_working_point_design(author, author_record=record)


def write_working_point_design(working_point_path: Path, output_path: Path) -> dict[str, Any]:
    return _write_resolved_design(compile_working_point_design(working_point_path), output_path)


def _write_author_json(document,output_path):
    output_path=output_path.resolve()
    output_path.parent.mkdir(parents=True,exist_ok=True)
    with output_path.open('x',encoding='utf-8') as stream:
        json.dump(document,stream,indent=2,allow_nan=False)
        stream.write('\n')
    return document


def _write_resolved_design(design,output_path):
    validate_schema(design,'oa_three_zone_resolved_design.schema.json')
    return _write_author_json(design,output_path)


def compile_ideal_resolved_design(configuration_path: Path, run_manifest_path: Path, selected_result_path: Path,
                                  *,total_length_mm=300.0,axial_grid_z_mm=None):
    """Consume only explicit frozen selected evidence, optionally re-closing on a declared grid."""
    if total_length_mm not in (250.0,300.0):
        raise ValueError('ideal design supports exactly 250 mm or 300 mm total length')
    with capture_ideal_selection(configuration_path,run_manifest_path,selected_result_path) as captured:
        configuration,reference,selected,configuration_record,manifest_record,selected_record=captured
        design=derive_selected_ideal_design(configuration,reference,selected,configuration_record=configuration_record,
            manifest_record=manifest_record,selected_record=selected_record,total_length_mm=total_length_mm)
        if axial_grid_z_mm is not None:
            design=realize_ideal_design_grid(design,configuration,reference,
                axial_grid_z_mm=axial_grid_z_mm,total_length_mm=total_length_mm)
        return design


def write_ideal_resolved_design(configuration_path: Path, run_manifest_path: Path, selected_result_path: Path,
                                output_path: Path,*,total_length_mm=300.0,axial_grid_z_mm=None):
    design=compile_ideal_resolved_design(configuration_path,run_manifest_path,selected_result_path,
        total_length_mm=total_length_mm,axial_grid_z_mm=axial_grid_z_mm)
    return _write_resolved_design(design,output_path)


def compile_c3_control_family(input_path: Path,c2_result_path: Path,source_id: str,base_design_path: Path|None=None):
    """Capture the explicit C2 source and optional zero-point design for all five physical controls."""
    paths={'input':input_path,'result':c2_result_path}
    if base_design_path is not None:
        paths['base']=base_design_path
    with ExitStack() as held:
        records={name:_file_record(path) for name,path in paths.items()}
        for record in records.values():
            held.enter_context(guarded_file_identity(Path(record['path']),expected_bytes=record['bytes'],expected_sha256=record['sha256']))
        author=load_json(input_path)
        validate_schema(author,'oa_three_zone_c3_input.schema.json')
        result=load_json(c2_result_path)
        base=None if base_design_path is None else load_json(base_design_path)
        if base is not None:
            validate_schema(base,'oa_three_zone_resolved_design.schema.json')
        return derive_c3_control_family(author,result,source_id,author_record=records['input'],
            result_record=records['result'],base_design=base,base_design_record=records.get('base'))


def write_c3_control_family(input_path: Path,c2_result_path: Path,source_id: str,
                            base_design_path: Path|None,output_path: Path):
    family=compile_c3_control_family(input_path,c2_result_path,source_id,base_design_path)
    return _write_author_json(family,output_path)


def compile_c3_variant_design(base_design_path: Path,physical_family_path: Path,scale_h: float):
    """Read the authenticated current family and select one explicit finite-difference point."""
    with ExitStack() as held:
        records={name:_file_record(path) for name,path in {'base':base_design_path,'family':physical_family_path}.items()}
        for record in records.values():
            held.enter_context(guarded_file_identity(Path(record['path']),expected_bytes=record['bytes'],expected_sha256=record['sha256']))
        return derive_c3_variant_design(load_json(base_design_path),load_json(physical_family_path),scale_h,
            base_record=records['base'],family_record=records['family'])


def write_c3_variant_design(base_design_path: Path,physical_family_path: Path,scale_h: float,output_path: Path):
    return _write_resolved_design(compile_c3_variant_design(base_design_path,physical_family_path,scale_h),output_path)

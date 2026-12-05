"""Compile and verify explicit current assembly files through the sole physical compiler."""
from pathlib import Path
from msplatform.assembly.resolve_assembly import compile_assembly_layout
from msplatform.contracts.machine_contracts import validate_composition_plan_contract
from msplatform.contracts.machine_contracts import ContractError
from msplatform.inputs.assembly import capture_assembly_sources,capture_recorded_assembly_sources
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.strict_json import parse_json_object
from msplatform.results.assembly import read_current_assembly_plan
from msplatform.execution.recorded_file_removal import write_json_atomic


def _compile_captured(documents,records):
    plan=compile_assembly_layout(documents['composition'],documents['components'],local_scope=documents.get('local_scope'))
    plan['input_files']=records
    validate_composition_plan_contract(plan)
    return plan


def compile_assembly_files(composition_path,components_path,source_root,*,local_scope_path=None,artifact_root=None):
    with capture_assembly_sources(composition_path,components_path,source_root,
            local_scope_path=local_scope_path,artifact_root=artifact_root) as (documents,records):
        plan=_compile_captured(documents,records)
        return plan


def write_assembly_plan(composition_path,components_path,source_root,plan_output,*,local_scope_path=None,artifact_root=None):
    output=Path(plan_output)
    with capture_assembly_sources(composition_path,components_path,source_root,
            local_scope_path=local_scope_path,artifact_root=artifact_root,output_paths=(output,)) as (documents,records):
        plan=_compile_captured(documents,records)
        write_json_atomic(output,plan,allow_nan=False)
        return output


def verify_assembly_plan_file(plan_path,*,source_root=None,artifact_root=None):
    path=Path(plan_path)
    with guarded_file_identity(path):
        plan=read_current_assembly_plan(parse_json_object(path.read_bytes(),source=str(path)))
        if 'input_files' in plan:
            with capture_recorded_assembly_sources(plan['input_files'],source_root=source_root,artifact_root=artifact_root) as sources:
                for name,document in sources.items():
                    if document!=plan[name]:
                        raise ContractError('assembly '+name+' source identity is stale')

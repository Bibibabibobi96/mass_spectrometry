"""Validate current embedded assembly facts without reopening author paths."""
import copy
from msplatform.assembly.resolve_assembly import compile_assembly_layout
from msplatform.contracts.machine_contracts import validate_composition_plan_contract
from msplatform.contracts.machine_contracts import ContractError


def read_current_assembly_plan(plan):
    """Admit canonical plan7/8 only; old sealed plans use their explicit historical decoder."""
    validate_composition_plan_contract(plan)
    expected=compile_assembly_layout(plan['composition'],plan['components'],local_scope=plan.get('local_scope'))
    if 'input_files' in plan:
        expected['input_files']=plan['input_files']
    if plan!=expected:
        raise ContractError('assembly plan differs from its frozen direct inputs')
    return copy.deepcopy(plan)

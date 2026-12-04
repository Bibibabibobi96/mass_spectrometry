"""Admit independent OA/RF model geometry before native re-rendering."""
from __future__ import annotations

from msplatform.adapters.simion.model_types import CompiledSimionGeometry
from msplatform.adapters.simion.prepared_model import compile_prepared_model, project_resolved_drive
from msplatform.assembly.resolve_assembly import compile_assembly_layout


def _independent_canonical_plan(compiled):
    """Rebuild the selected parent/scope; a frozen candidate plan is not its own authority."""
    if not isinstance(compiled, CompiledSimionGeometry):
        raise TypeError('prepared model requires compiled SIMION geometry')
    geometry = compiled.frontend_geometry
    providers = {
        'simion_independent_oa_geometry': 'orthogonal_accelerator',
        'simion_independent_rf_geometry': 'rf_multipole_ion_optics',
    }
    provider = providers.get(geometry.get('role'))
    if provider is None:
        return None
    plan = geometry['composition_plan']
    canonical = compile_assembly_layout(plan['composition'], plan['components'], local_scope=plan.get('local_scope'))
    if canonical != plan:
        raise ValueError('independent model plan differs from its canonical mechanical parent')
    selected = canonical['scope']['instance_ids']
    if not selected or any(canonical['components'][name]['component_id'] != provider for name in selected):
        raise ValueError('independent model geometry role does not match the selected providers')
    return canonical


def compile_admitted_prepared_model(compiled, components_resolved, *, drive, physics, split_facts=None):
    """Compile the same model with exactly one independent source-plan admission."""
    return compile_prepared_model(compiled, components_resolved, drive=drive, physics=physics,
                                  split_facts=split_facts, canonical_plan=_independent_canonical_plan(compiled))


def project_admitted_resolved_drive(compiled, components_resolved, *, clock, pulse=None):
    """Project independent RF defaults only from the same admitted geometry."""
    return project_resolved_drive(compiled, components_resolved, clock=clock, pulse=pulse,
                                  canonical_plan=_independent_canonical_plan(compiled))

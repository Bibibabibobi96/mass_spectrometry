"""Real RF/OA/TOF split fixture from the canonical independent author document."""

from msplatform.applications.capability_planning import compile_admitted_simion_geometry as compile_assembly_geometry
from msplatform import assembly, components, examples
from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
from msplatform.adapters.simion.prepared_model import PHYSICS
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model


def split_case(clock, pulse):
    case = examples.load_example_document('rf_split_oatof_native_small_v1')
    parts = {name: components.resolve_component(request)
             for name, request in case['component_requests'].items()}
    recipe = case['composition']
    joined = assembly.assemble(recipe, parts)
    facts = admit_split_geometry_facts(joined)
    compiled = compile_assembly_geometry(joined, split_facts=facts, numerics=case['numerics']['geometry'])
    drive = dict(groups=case['drive']['groups'], clock=clock, pulse=pulse)
    model = compile_admitted_prepared_model(compiled, joined.components_resolved, drive=drive, physics=PHYSICS, split_facts=facts)
    return case, recipe, compiled, model


def compiled_split_facts(compiled):
    """Admit actual fixture source before exercising a technical consumer."""
    return admit_split_geometry_facts(dict(composition_plan=compiled.frontend_geometry["composition_plan"],
        components_resolved=compiled.components_resolved))


def model_split_facts(model):
    from msplatform.adapters.simion.prepared_model import model_geometry
    return compiled_split_facts(model_geometry(model))

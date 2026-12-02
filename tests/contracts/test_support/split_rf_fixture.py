"""Real RF/OA/TOF split fixture from the canonical independent author document."""
from msplatform import assembly, components, examples
from msplatform.backends import simion
from msplatform.backends.simion.model import compile_prepared_model, PHYSICS


def split_case(clock, pulse):
    case = examples.load_example('rf_split_oatof_native_small_v1')
    parts = {name: components.resolve_component(request)
             for name, request in case.component_requests.items()}
    recipe = case.recipe
    joined = assembly.assemble(recipe, parts)
    compiled = simion.compile_geometry(joined, numerics=case.geometry_numerics)
    drive = dict(groups=case.drive['groups'], clock=clock, pulse=pulse)
    model = compile_prepared_model(compiled, joined.components_resolved, drive=drive, physics=PHYSICS)
    return case, recipe, compiled, model

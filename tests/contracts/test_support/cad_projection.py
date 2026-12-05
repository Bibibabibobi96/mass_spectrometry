"""Exercise the application projection before a real technical STEP operation."""
from msplatform.adapters.cadquery import step
from msplatform.applications.cad_projection import resolve_step_projection


def export_assembly_step(assembly, *, destination, representation, options, neutral_paths=None):
    source = resolve_step_projection(assembly, representation=representation, options=options)
    return step.export_assembly_step(source, destination=destination, neutral_paths=neutral_paths)


def inspect_assembly_step(step_path, *, assembly, export_report, probes=(), neutral_paths=None):
    report = export_report["projection"]
    source = resolve_step_projection(assembly, representation=report["representation"], options=report["options"])
    return step.inspect_assembly_step(step_path, source_projection=source, export_report=export_report, probes=probes, neutral_paths=neutral_paths)

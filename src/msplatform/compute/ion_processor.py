"""Submit an independently owned recorded IP population analysis."""
from msplatform.inputs.ion_processor_records import IonProcessorRecordedAnalysisRequest


def analyze_recorded_ion_processor(request: IonProcessorRecordedAnalysisRequest, *, artifact_store, budget_bytes):
    from msplatform.applications.ip_population_analysis import analyze_recorded_population

    return analyze_recorded_population(request, artifact_store=artifact_store, budget_bytes=budget_bytes)

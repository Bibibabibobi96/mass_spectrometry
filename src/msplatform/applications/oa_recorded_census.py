"""Read and analyze recorded SIMION detector census without publishing files."""
from pathlib import Path


def analyze_simion_census(request):
    """Analyze held log and release bytes without publishing a second table."""
    from msplatform.adapters.simion.detector_census import analyze_simion_log
    from msplatform.io.manifest_records import file_record, guarded_input_records
    from msplatform.inputs.oa_simion_detector import SimionDetectorAnalysisRequest
    if not isinstance(request, SimionDetectorAnalysisRequest):
        raise TypeError("SIMION detector analysis requires its explicit request")
    records = [file_record(Path(request.log_path), "required_evidence"),
               file_record(Path(request.ion_path), "required_evidence")]
    with guarded_input_records(records) as verify:
        particles, summary = analyze_simion_log(request.log_path, request.ion_path,
            mode=request.mode, distribution=request.distribution, detector_radius_mm=request.detector_radius_mm,
            allow_incomplete_census=request.allow_incomplete_census)
        verify()
        return {"particles": particles, "summary": summary}

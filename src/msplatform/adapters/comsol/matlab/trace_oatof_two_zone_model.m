function trace_oatof_two_zone_model(contractPath,ionPath,artifactRoot,modelPath,reportPath)
% Original two-zone N100 calculation, with explicit immutable scientific inputs.
assert(~isempty(reportPath), 'COMSOL_BOOTSTRAP_REPORT is required.');
testDir = fileparts(mfilename('fullpath'));
previousPath = path;
pathRestore = onCleanup(@() path(previousPath)); %#ok<NASGU>
addpath(testDir);
fid = fopen(reportPath, 'w');
assert(fid >= 0, 'Could not open report: %s', reportPath);
cleanup = onCleanup(@() fclose(fid));
try
    contract=load_oatof_contract(contractPath);
    assert(~isfield(contract,'accelerator_topology'),'Only the original two-zone model is supported.');
    assert(isfile(ionPath),'Frozen N=100 ION source is missing.');
    result=oatof_execute_model("managed_two_zone_cpt",Label="ContractCandidate", ...
        ParticleCount=100,FixedParticleTable=string(ionPath),ArtifactRoot=string(artifactRoot), ...
        OutputModelPath=string(modelPath),ContractPath=string(contractPath));
    assert(isfile(result.saved_solution_context_path), 'Saved solution context was not persisted.');
    fprintf(fid,'SAVED_SOLUTION_CONTEXT=%s\n',result.saved_solution_context_path);
    assert(isfile(modelPath), 'Candidate MPH was not saved.');
    import com.comsol.model.util.*
    model = ModelUtil.model('ModelOATOFRing');
    validation=oatof_validate_candidate_solution(model,result,contract);
    stage1Rings=validation.stage1_rings;stage2Rings=validation.stage2_rings;
    fprintf(fid, ['MODEL=%s\nCONTRACT=%s\nPARTICLES=%d\nDETECTED=%d\n' ...
        'DETECTOR_HIT_CLASSIFICATIONS=%d\nSTAGE1_RINGS=%d\n' ...
        'STAGE2_RINGS=%d\nTIME_WINDOW_TOKEN_COUNT=%d\n' ...
        'PARTICLE_DATASET=pdset1:sol2\nRAW_DETECTOR_EVENTS=%s\n' ...
        'PYTHON_ANALYSIS_REQUEST=%s\nSTATUS=PASS\n'], ...
        modelPath, contractPath, result.nP, result.nDet, ...
        sum(result.detectorStatus == "detector_hit"), stage1Rings, ...
        stage2Rings, validation.time_window_token_count, result.raw_detector_events_path, ...
        result.analysis_request_path);
catch exception
    fprintf(fid, 'STATUS=FAIL\nERROR=%s\n', getReport(exception, 'extended', 'hyperlinks', 'off'));
    rethrow(exception)
end
clear cleanup

end

function result = oatof_finalize_saved_solution(model,context,state)
%OATOF_FINALIZE_SAVED_SOLUTION Export observations and update the saved GUI model.
arguments
    model
    context (1,1) struct
    state (1,1) struct
end
assert(context.schema_version==2 && strcmp(context.role,'oa_tof_two_zone_saved_particle_solution') && ...
    isfield(context,'native_mode') && strcmp(context.native_mode,'oa_two_zone_comsol') && ...
    isfield(context,'label') && strcmp(context.label,'OaTwoZoneN100'), ...
    'oatof:CurrentSavedContext','Fresh model finalization requires the current two-zone identity.');
paths=state.paths;output_model_path=state.output_model_path;
modelPath=state.modelPath;
ownerRoot=string(getenv('MASS_SPECTROMETRY_RUN_DIRECTORY'));
executionRoot=string(getenv('MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY'));
assert(strlength(ownerRoot)>0 && strlength(executionRoot)>0, ...
    'oatof:ManagedRunOwner','Managed finalization requires the public RunSession directories.');
canonicalOwner=string(resolve_path_identity(ownerRoot));
canonicalExecution=string(resolve_path_identity(executionRoot));
assert(strcmpi(canonicalOwner,canonicalExecution), ...
    'oatof:ManagedRunOwner','Execution view differs from the public run owner.');
canonicalModel=string(resolve_path_identity(output_model_path));
assert(startsWith(lower(canonicalModel),lower(canonicalOwner+filesep)) && ...
    strcmpi(canonicalModel,string(resolve_path_identity(modelPath))), ...
    'oatof:OutputModelPath','Saved model must be the exact current run model.');
resultsDir=fullfile(char(executionRoot),'results');
assert(isfolder(resultsDir) && ...
    strcmpi(string(resolve_path_identity(resultsDir)),fullfile(canonicalOwner,"results")), ...
    'oatof:ManagedResultsDirectory','Managed results must be the current run results directory.');
detectorWireDir=string(getenv('MSPLATFORM_OA_DETECTOR_WIRE'));
assert(strlength(detectorWireDir)>0 && isfolder(detectorWireDir), ...
    'oatof:ManagedDetectorWire','Fresh detector exchange requires a private wire directory.');
detectorWireDir=string(resolve_path_identity(detectorWireDir));
assert(~strcmpi(detectorWireDir,canonicalOwner) && ...
    ~startsWith(lower(detectorWireDir),lower(canonicalOwner+filesep)), ...
    'oatof:ManagedDetectorWire','Fresh detector exchange cannot enter the published run.');
[result,postprocessPhases]=oatof_postprocess_saved_solution(model,context,resultsDir,detectorWireDir);
result.saved_solution_context_path=[char(modelPath) '.postprocess.json'];

t_save1_start=tic;
% Update GUI nodes at the same persisted path. The raw full-population solution
% was already saved before extraction and MATLAB rendering began.
oatof_write_saved_particle_context(modelPath,context,"gui_update_started");
modelPath = oatof_save_run_model(model,output_model_path,paths);
result.model_path = modelPath;
modelFile=dir(modelPath);context.saved_model_bytes=modelFile.bytes;
oatof_write_saved_particle_context(modelPath,context,"gui_update_complete");
t_save1 = toc(t_save1_start);
oatof_report_model_timing(state.label,result.nP,state.phase_times,postprocessPhases, ...
    state.t_raw_save,t_save1,state.t_total_start);
end

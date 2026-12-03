function result = oatof_execute_model(scope, options)
%OATOF_EXECUTE_MODEL Admit a preparation or the managed two-zone trace.

arguments
    scope (1,1) string {mustBeMember(scope,["prepare_only","managed_two_zone_cpt"])}
    options.MassAmu (1,1) double = NaN
    options.Label (1,1) string = ""
    options.SolverMode (1,1) string {mustBeMember(options.SolverMode,["cpu","gpu"])} = "cpu"
    options.FieldMode (1,1) string = "real"
    options.ReflectronStage1Mm (1,1) double = NaN
    options.ReflectronStage2RingCount (1,1) double = NaN
    options.ReflectronMeshHmaxMm (1,1) double = NaN
    options.BoreRadiusMm (1,1) double = NaN
    options.RingThicknessMm (1,1) double = NaN
    options.ParticleCount (1,1) double = NaN
    options.ReflectronStage1RingCount (1,1) double = NaN
    options.AcceleratorBoreHalfMm (1,1) double = NaN
    options.FixedParticleTable (1,1) string = ""
    options.CartesianRelease (1,1) string = ""
    options.FineTimestepNs (1,1) double = NaN
    options.AcceleratorMeshHmaxMm (1,1) double = NaN
    options.DriftTimestepNs (1,1) double = NaN
    options.OutputModelPath (1,1) string = ""
    options.ArtifactRoot (1,1) string = ""
    options.ContractPath (1,1) string = ""
    options.AllowParticleLoss (1,1) logical = false
    options.AcceleratorGeometry (1,1) struct = struct()
    options.AcceleratorElectricalDesign (1,1) struct = struct()
    options.SideOpening (1,1) struct = struct()
    options.FieldDesignOnly (1,1) logical = false
    options.GeometryOnly (1,1) logical = false
end

if scope == "prepare_only" && ~options.GeometryOnly && ~options.FieldDesignOnly
    error('oatof:RetiredCompositeFlight', ...
        'Legacy OA-TOF composite particle flight is retired; use msplatform run with a public Study recipe.');
end

matlabRoot = fileparts(fileparts(mfilename('fullpath')));
msplatformRoot = fileparts(fileparts(fileparts(matlabRoot)));
projectRoot = fullfile(msplatformRoot, 'components', 'single_reflection_oa_tof');
originalPath = path;
pathRestore = onCleanup(@() path(originalPath)); %#ok<NASGU>
addpath(matlabRoot);
contractPath = options.ContractPath;
if options.GeometryOnly
    assert(strlength(contractPath)>0 && strlength(options.OutputModelPath)>0, ...
        'oatof:GeometryOnlyPaths', ...
        'GeometryOnly requires explicit ContractPath and OutputModelPath.');
    assert(~options.FieldDesignOnly && strlength(options.FixedParticleTable)==0 && ...
        strlength(options.CartesianRelease)==0, 'oatof:GeometryOnlyScope', ...
        'GeometryOnly cannot configure fields or particle sources.');
end
assert(strlength(contractPath) > 0, 'oatof:MissingResolvedContract', ...
    'An explicit resolved contract path is required; project scientific inputs are not implicit package resources.');
contract = load_oatof_contract(contractPath);
if scope == "managed_two_zone_cpt"
    assert(options.Label=="OaTwoZoneN100", 'oatof:ManagedTwoZoneIdentity', ...
        'Managed two-zone CPT requires its current native model identity.');
    assert(~options.GeometryOnly && ~options.FieldDesignOnly && ~isfield(contract,'accelerator_topology'), ...
        'oatof:ManagedTwoZoneTrace', 'Managed two-zone CPT requires the resolved two-zone particle model.');
    assert(options.ParticleCount==100 && isfile(options.FixedParticleTable) && ...
        strlength(options.ArtifactRoot)>0 && strlength(options.OutputModelPath)>0, ...
        'oatof:ManagedTwoZoneTrace', 'Managed two-zone CPT requires the frozen N=100 source and run output.');
end
assert(strlength(options.FixedParticleTable)==0 || strlength(options.CartesianRelease)==0, ...
    'oatof:ParticleSource','FixedParticleTable and CartesianRelease are mutually exclusive.');
assert(strlength(options.CartesianRelease)==0 || options.FieldDesignOnly, ...
    'oatof:CartesianBuildScope', ...
    'CartesianRelease configures a FieldDesignOnly source model; use the retrace runner for original-ID CPT census.');
options = apply_defaults(options, contract);
positiveNames = ["MassAmu","ReflectronStage1Mm","ReflectronMeshHmaxMm", ...
    "BoreRadiusMm","RingThicknessMm","ParticleCount", ...
    "ReflectronStage1RingCount","ReflectronStage2RingCount", ...
    "AcceleratorBoreHalfMm","FineTimestepNs", ...
    "AcceleratorMeshHmaxMm","DriftTimestepNs"];
for name = positiveNames
    mustBePositive(options.(name));
end
mustBeInteger(options.ParticleCount);
mustBeInteger(options.ReflectronStage1RingCount);
mustBeInteger(options.ReflectronStage2RingCount);
if strlength(options.Label) == 0
    options.Label = compose("%gamu", options.MassAmu);
end
if strlength(options.OutputModelPath) > 0
    paths = oatof_paths(options.ArtifactRoot, projectRoot);
    outputPath = string(resolve_path_identity(options.OutputModelPath));
    allowedRoots = string({paths.runsRoot, paths.scratchRoot});
    allowed = false;
    for root = allowedRoots
        canonicalRoot = string(resolve_path_identity(root));
        allowed = allowed || startsWith(lower(outputPath), lower(canonicalRoot + filesep));
    end
    if scope == "managed_two_zone_cpt"
        % The existing RunSession is the write authority for Store-native runs.
        % Both spellings must identify the same directory; an arbitrary Store
        % prefix or an unrelated execution alias is never sufficient.
        ownerRoot=string(getenv('MASS_SPECTROMETRY_RUN_DIRECTORY'));
        executionRoot=string(getenv('MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY'));
        assert(strlength(ownerRoot)>0 && strlength(executionRoot)>0, ...
            'oatof:ManagedRunOwner','Managed CPT requires the public RunSession directories.');
        canonicalOwner=string(resolve_path_identity(ownerRoot));
        canonicalExecution=string(resolve_path_identity(executionRoot));
        assert(strcmpi(canonicalOwner,canonicalExecution), ...
            'oatof:ManagedRunOwner','Execution view differs from the public run owner.');
        executionResults=fullfile(char(executionRoot),'results');
        assert(isfolder(executionResults) && ...
            strcmpi(string(resolve_path_identity(executionResults)),fullfile(canonicalOwner,"results")), ...
            'oatof:ManagedResultsDirectory','Managed results must be the current run results directory.');
        allowed=startsWith(lower(outputPath),lower(canonicalOwner+filesep));
    end
    assert(allowed, 'oatof:OutputModelPath', ...
        'Normal COMSOL runs may write only under runs or scratch; Formal requires promotion.');
    [~,~,extension] = fileparts(outputPath);
    assert(strcmpi(extension, '.mph'), 'OutputModelPath must end in .mph.');
    % Canonical spelling is only an authority check; native writes use the
    % public owner's supplied execution path, including its short alias.
end

[result,model,context,state] = oatof_build_saved_particle_solution( ...
    options.MassAmu, char(options.Label), char(options.SolverMode), ...
    char(options.FieldMode), options.ReflectronStage1Mm, ...
    options.ReflectronStage2RingCount, options.ReflectronMeshHmaxMm, ...
    options.BoreRadiusMm, options.RingThicknessMm, options.ParticleCount, ...
    options.ReflectronStage1RingCount, options.AcceleratorBoreHalfMm, ...
    char(options.FixedParticleTable), options.FineTimestepNs, ...
    options.AcceleratorMeshHmaxMm, options.DriftTimestepNs, ...
    char(options.OutputModelPath), char(contractPath), options.AllowParticleLoss, ...
    options.AcceleratorGeometry,options.AcceleratorElectricalDesign,options.SideOpening, ...
    options.FieldDesignOnly,char(options.CartesianRelease),char(options.ArtifactRoot),options.GeometryOnly);
if isempty(result)
    result = oatof_finalize_saved_solution(model,context,state);
end
end

function options = apply_defaults(options, contract)
g = contract.geometry_mm;
defaults = struct( ...
    'MassAmu', contract.validation_target.mass_amu, ...
    'ReflectronStage1Mm', g.L_stage1, ...
    'ReflectronStage2RingCount', contract.rings.stage2_count, ...
    'ReflectronMeshHmaxMm', contract.comsol_runtime.routine_reflectron_hmax_mm, ...
    'BoreRadiusMm', g.bore_r, ...
    'RingThicknessMm', g.ring_thickness, ...
    'ParticleCount', contract.validation_target.particles, ...
    'ReflectronStage1RingCount', contract.rings.stage1_count, ...
    'AcceleratorBoreHalfMm', g.accelerator_bore_half, ...
    'FineTimestepNs', contract.comsol_runtime.fine_output_step_ns, ...
    'AcceleratorMeshHmaxMm', contract.comsol_runtime.routine_accelerator_hmax_mm, ...
    'DriftTimestepNs', contract.comsol_runtime.field_free_output_step_ns);
names = fieldnames(defaults);
for index = 1:numel(names)
    name = names{index};
    if isnan(options.(name)), options.(name) = defaults.(name); end
end
end

addpath(fileparts(mfilename('fullpath')));
addpath(fileparts(fileparts(mfilename('fullpath'))));
reportPath = getenv('COMSOL_BOOTSTRAP_REPORT');
scanConfigPath = getenv('RFQUAD_SCAN_CONFIG');
try
    nativeWork = getenv('RFQUAD_MASS_FILTER_NATIVE_WORK');
    assert(~isempty(nativeWork) && isfolder(nativeWork), 'Mass-filter requires managed private native work.');
    scan = jsondecode(fileread(scanConfigPath));
    assert(~isempty(scan.cases), 'Mass-filter scan contains no cases.');
    for index = 1:numel(scan.cases)
        caseConfigPath=scan.cases(index).run_config;
        setenv('RFQUAD_RUN_CONFIG',caseConfigPath);
        caseConfig=jsondecode(fileread(caseConfigPath));
        assert(isfield(caseConfig,'mode') && strcmp(caseConfig.mode,'mass_filter_reference'), ...
            'Mass-filter scan received a non-mass-filter case.');
        % No invocation-local locator enters the frozen scan/case configs.
        assert(~caseConfig.output_policy.write_detailed_outputs, 'Mass-filter must use compact native outputs.');
        caseConfig.particle_state_wire=fullfile(nativeWork,sprintf('particle_state_wire_%04d.csv',index));
        caseConfig.trajectory_wire=fullfile(nativeWork,sprintf('unused_trajectory_wire_%04d.csv',index));
        caseConfig.release_mapping_wire=fullfile(nativeWork,sprintf('release_mapping_wire_%04d.json',index));
        solve_deterministic_rf_quadrupole_particles(caseConfig);
    end
    setenv('RFQUAD_RUN_CONFIG', '');
    fid = fopen(reportPath, 'w');
    fprintf(fid, 'STATUS=PASS\nCASES=%d\n', numel(scan.cases));
    fclose(fid);
catch ME
    setenv('RFQUAD_RUN_CONFIG', '');
    fid = fopen(reportPath, 'w');
    fprintf(fid, 'STATUS=FAIL\nERROR=%s\n', getReport(ME,'extended'));
    fclose(fid);
    rethrow(ME)
end

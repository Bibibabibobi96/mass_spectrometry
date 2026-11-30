reportPath = getenv('COMSOL_BOOTSTRAP_REPORT');
assert(~isempty(reportPath), 'COMSOL_BOOTSTRAP_REPORT is required.');

testSupportDir = fileparts(mfilename('fullpath'));
testDir = fileparts(testSupportDir);
projectRoot = fileparts(fileparts(testDir));
addpath(projectRoot);
addpath(fullfile(projectRoot, 'comsol'));
addpath(fullfile(projectRoot, 'cad'));
paths = oatof_paths();
formalModel = fullfile(paths.comsolFormalDir, ...
    'single_reflection_oa_tof_mass_analyzer__model.mph');
formalCad = paths.cadFormalDir;
assert(isfile(formalModel), 'Formal COMSOL model is missing: %s', formalModel);

previousTransaction = getenv('OATOF_PROMOTION_TRANSACTION');
cleanupEnvironment = onCleanup(@() setenv( ...
    'OATOF_PROMOTION_TRANSACTION', previousTransaction));
setenv('OATOF_PROMOTION_TRANSACTION', 'transaction-content-is-not-an-authorization');

comsolRejected = catches_error( ...
    @() run_oatof_model(OutputModelPath=string(formalModel), ...
        ContractPath=string(fullfile(projectRoot,'config','resolved_geometry.json'))), ...
    'Normal COMSOL runs may write only under runs or scratch');
cadRejected = catches_error( ...
    @() export_oatof_cad_step( ...
        string(formalModel), string(formalCad), "export"), ...
    'Historical release outputs are read-only');
assert(comsolRejected, 'Normal COMSOL entry accepted a historical release destination.');
assert(cadRejected, 'CAD entry accepted a historical release destination with a transaction present.');

cadRootRejected = catches_error( ...
    @() oatof_assert_historical_output_protected(formalCad, paths.cadFormalDir), ...
    'Historical release outputs are read-only');
cadChildRejected = catches_error( ...
    @() oatof_assert_historical_output_protected(fullfile(formalCad,'child'), paths.cadFormalDir), ...
    'Historical release outputs are read-only');
assert(cadRootRejected && cadChildRejected, 'Historical CAD root or descendant was writable.');
ordinaryDirectory = string(tempname);
oatof_assert_historical_output_protected(ordinaryDirectory, paths.cadFormalDir);

fid = fopen(reportPath, 'w');
assert(fid >= 0, 'Could not open report: %s', reportPath);
cleanupReport = onCleanup(@() fclose(fid));
fprintf(fid, 'NORMAL_COMSOL_HISTORICAL_WRITE_REJECTED=1\n');
fprintf(fid, 'TRANSACTION_CAD_HISTORICAL_WRITE_REJECTED=1\n');
fprintf(fid, 'HISTORICAL_ROOT_AND_DESCENDANT_REJECTED=1\n');
fprintf(fid, 'ORDINARY_OUTPUT_ALLOWED=1\n');
fprintf(fid, 'STATUS=PASS\n');
clear cleanupReport cleanupEnvironment

function matched = catches_error(operation, messageFragment)
matched = false;
try
    operation();
catch exception
    matched = contains(exception.message, messageFragment);
end
end

function result = ms_export_oatof_to_solidworks(modelPath, outputDir, visibleSolidWorks,options)
%MS_EXPORT_OATOF_TO_SOLIDWORKS Export physical oa-TOF solids to an assembly.
%
% No solve is run and the source MPH is never overwritten.  The output is a
% Each physical COMSOL solid becomes one imported-body SLDPRT.  Those parts
% are inserted at their preserved global origin into one SLDASM; the imported
% geometry is directly editable but cannot recreate COMSOL feature history.

    arguments
        modelPath (1,1) string = ""
        outputDir (1,1) string = ""
        visibleSolidWorks (1,1) logical = false
        options.ArtifactRoot (1,1) string = ""
    end

    thisDir = fileparts(mfilename('fullpath'));
    msplatformRoot = fileparts(fileparts(fileparts(thisDir)));
    projectRoot = fullfile(msplatformRoot, 'components', 'single_reflection_oa_tof');
    paths = oatof_paths(options.ArtifactRoot, projectRoot);
    solidworksRoot = fullfile(msplatformRoot, 'exporters', 'solidworks', 'resources');
    addpath(thisDir, solidworksRoot);
    if strlength(modelPath) == 0
        modelPath = fullfile(paths.comsolFormalDir, ...
            "single_reflection_oa_tof_mass_analyzer__model.mph");
    end
    assert(strlength(outputDir)>0, ...
        'outputDir is required; historical release CAD outputs are read-only.');
    oatof_assert_historical_output_protected(outputDir,paths.cadFormalDir);

    exportResult = export_oatof_cad_step(modelPath, outputDir,ArtifactRoot=options.ArtifactRoot);
    partStepPaths = string(exportResult.partStepPaths);
    [~, partBases, ~] = fileparts(partStepPaths);
    [~, modelBase, ~] = fileparts(modelPath);
    partsDir = fullfile(outputDir, string(modelBase) + "_parts");
    partPaths = fullfile(partsDir, partBases + ".sldprt");
    assemblyPath = fullfile(outputDir, string(modelBase) + "_physical_components.sldasm");
    solidWorksResult = import_step_to_solidworks( ...
        partStepPaths, partPaths, visibleSolidWorks, assemblyPath, ...
        exportResult.partTranslationsMm);

    result = struct('export', exportResult, 'solidWorks', solidWorksResult);
    reportPath = fullfile(outputDir, "oaTOF_solidworks_export_report.json");
    fid = fopen(reportPath, 'w');
    assert(fid ~= -1, 'oatofCadExport:ReportWriteFailed', 'Cannot write "%s".', reportPath);
    cleanupFile = onCleanup(@() fclose(fid));
    fwrite(fid, jsonencode(result), 'char');
    result.reportPath = char(reportPath);
end

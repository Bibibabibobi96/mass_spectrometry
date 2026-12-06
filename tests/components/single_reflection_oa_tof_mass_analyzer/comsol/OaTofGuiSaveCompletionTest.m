classdef OaTofGuiSaveCompletionTest < matlab.unittest.TestCase
    properties
        modelPath
        context
        state
    end
    methods (TestMethodSetup)
        function prepare(testCase)
            repositoryRoot=fileparts(fileparts(fileparts(fileparts(fileparts(mfilename('fullpath'))))));
            resourceRoot=fullfile(repositoryRoot,'src','msplatform','adapters','comsol','matlab');
            testCase.applyFixture(matlab.unittest.fixtures.PathFixture(resourceRoot));
            testCase.applyFixture(matlab.unittest.fixtures.WorkingFolderFixture);
            previous=struct('results',getenv('OATOF_RESULTS_DIR'), ...
                'model',getenv('OATOF_SAVE_FIXTURE_MODEL'),'failure',getenv('OATOF_SAVE_FIXTURE_FAIL'), ...
                'owner',getenv('MASS_SPECTROMETRY_RUN_DIRECTORY'), ...
                'execution',getenv('MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY'), ...
                'wire',getenv('MSPLATFORM_OA_DETECTOR_WIRE'));
            testCase.addTeardown(@() restoreSaveEnvironment(previous));
            testCase.addTeardown(@clearSaveFixtures);
            testCase.modelPath=fullfile(pwd,'model.mph');
            mkdir(fullfile(pwd,'results'));
            mkdir(fullfile(pwd,'unrelated'));
            fid=fopen(fullfile(pwd,'unrelated','sentinel.txt'),'w');fprintf(fid,'unchanged');fclose(fid);
            wire=tempname;mkdir(wire);testCase.addTeardown(@() rmdir(wire,'s'));
            setenv('MSPLATFORM_OA_DETECTOR_WIRE',wire);
            setenv('OATOF_RESULTS_DIR',fullfile(pwd,'unrelated'));
            setenv('MASS_SPECTROMETRY_RUN_DIRECTORY',pwd);
            setenv('MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY',pwd);
            setenv('OATOF_SAVE_FIXTURE_MODEL',testCase.modelPath);
            setenv('OATOF_SAVE_FIXTURE_FAIL','0');
            fid=fopen(testCase.modelPath,'w');
            fprintf(fid,'RAW'); fclose(fid);
            testCase.context=struct('schema_version',2,'role','oa_tof_two_zone_saved_particle_solution', ...
                'native_mode','oa_two_zone_comsol','label','OaTwoZoneN100','saved_model_bytes',3);
            testCase.state=struct('paths',struct(),'output_model_path',testCase.modelPath, ...
                'label','OaTwoZoneN100','modelPath',testCase.modelPath,'phase_times',ones(1,7),'t_raw_save',0,'t_total_start',tic());
            oatof_write_saved_particle_context(testCase.modelPath,testCase.context);
            writeSaveFixture('oatof_postprocess_saved_solution.m',[
                "function [r,p]=oatof_postprocess_saved_solution(varargin)"
                "arguments (Repeating)"
                "varargin"
                "end"
                "assert(strcmp(string(varargin{4}),string(getenv('MSPLATFORM_OA_DETECTOR_WIRE')));"
                "fid=fopen(fullfile(varargin{3},'fixture-output.txt'),'w');fprintf(fid,'private');fclose(fid);"
                "r=struct('nP',100);p=struct('extraction',0,'plot_view',0,'matlab_plot',0,'result_nodes',0,'plot_count',50);"
                "end"]);
            writeSaveFixture('oatof_save_run_model.m',[
                "function f=oatof_save_run_model(varargin)"
                "arguments (Repeating)"
                "varargin"
                "end"
                "f=getenv('OATOF_SAVE_FIXTURE_MODEL');c=jsondecode(fileread([f '.postprocess.json']));"
                "assert(strcmp(c.model_save_state,'gui_update_started'),'fixture:BeginMarkerMissing','GUI marker must be persistent before save.');"
                "fid=fopen(f,'w');fprintf(fid,'BAD');fclose(fid);"
                "if strcmp(getenv('OATOF_SAVE_FIXTURE_FAIL'),'1'),error('fixture:GuiSaveFailure','Same-size partial GUI save');end"
                "end"]);
            clearSaveFixtures;
            testCase.assertEqual(which('oatof_finalize_saved_solution'),fullfile(resourceRoot,'oatof_finalize_saved_solution.m'));
            testCase.assertEqual(which('oatof_write_saved_particle_context'),fullfile(resourceRoot,'oatof_write_saved_particle_context.m'));
        end
    end
    methods (Test)
        function archivedContextCannotFinalizeFreshModel(testCase)
            original=fileread(testCase.modelPath);
            context=testCase.context;context.schema_version=1;context.role='oatof_saved_particle_solution';
            context=rmfield(context,'native_mode');context.label='ContractCandidate';
            testCase.verifyError(@() oatof_finalize_saved_solution(struct(),context,testCase.state), ...
                'oatof:CurrentSavedContext');
            testCase.verifyEqual(fileread(testCase.modelPath),original);
        end
        function sameSizeInterruptedGuiSaveRetainsStartedMarker(testCase)
            setenv('OATOF_SAVE_FIXTURE_FAIL','1');
            testCase.verifyError(@() oatof_finalize_saved_solution(struct(),testCase.context,testCase.state), ...
                'fixture:GuiSaveFailure');
            saved=jsondecode(fileread([testCase.modelPath '.postprocess.json']));
            info=dir(testCase.modelPath);
            testCase.verifyEqual(saved.model_save_state,'gui_update_started');
            testCase.verifyEqual(info.bytes,saved.saved_model_bytes,AbsTol=0);
            testCase.verifyEqual(fileread(testCase.modelPath),'BAD');
        end
        function missingRunOwnerRefusesBeforeOutput(testCase)
            setenv('MASS_SPECTROMETRY_RUN_DIRECTORY','');
            testCase.verifyError(@() oatof_finalize_saved_solution(struct(),testCase.context,testCase.state), ...
                'oatof:ManagedRunOwner');
            testCase.verifyFalse(isfile(fullfile(pwd,'results','fixture-output.txt')));
            testCase.verifyEqual(fileread(testCase.modelPath),'RAW');
        end
        function differentExecutionRootRefusesBeforeOutput(testCase)
            setenv('MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY',tempdir);
            testCase.verifyError(@() oatof_finalize_saved_solution(struct(),testCase.context,testCase.state), ...
                'oatof:ManagedRunOwner');
            testCase.verifyFalse(isfile(fullfile(pwd,'results','fixture-output.txt')));
            testCase.verifyEqual(fileread(testCase.modelPath),'RAW');
        end
        function missingResultsDirectoryRefusesBeforeOutput(testCase)
            rmdir(fullfile(pwd,'results'));
            testCase.verifyError(@() oatof_finalize_saved_solution(struct(),testCase.context,testCase.state), ...
                'oatof:ManagedResultsDirectory');
            testCase.verifyEqual(fileread(testCase.modelPath),'RAW');
        end
        function externalModelRefusesBeforeOutput(testCase)
            state=testCase.state;state.output_model_path=fullfile(tempdir,'outside-model.mph');
            testCase.verifyError(@() oatof_finalize_saved_solution(struct(),testCase.context,state), ...
                'oatof:OutputModelPath');
            testCase.verifyFalse(isfile(fullfile(pwd,'results','fixture-output.txt')));
            testCase.verifyEqual(fileread(testCase.modelPath),'RAW');
        end
        function successfulGuiSavePersistsCompletionAfterWrite(testCase)
            result=oatof_finalize_saved_solution(struct(),testCase.context,testCase.state);
            saved=jsondecode(fileread([testCase.modelPath '.postprocess.json']));
            testCase.verifyEqual(saved.model_save_state,'gui_update_complete');
            testCase.verifyEqual(result.model_path,testCase.modelPath);
            testCase.verifyEqual(fileread(fullfile(pwd,'results','fixture-output.txt')),'private');
            testCase.verifyEqual(fileread(fullfile(pwd,'unrelated','sentinel.txt')),'unchanged');
            testCase.verifyFalse(isfile(fullfile(pwd,'unrelated','fixture-output.txt')));
            testCase.verifyEqual(saved.saved_model_bytes,3,AbsTol=0);
        end
    end
end
function writeSaveFixture(name,lines)
fid=fopen(name,'w');cleanup=onCleanup(@() fclose(fid));
fprintf(fid,'%s\n',join(lines,newline));
end
function clearSaveFixtures()
clear oatof_postprocess_saved_solution oatof_save_run_model
rehash
end
function restoreSaveEnvironment(previous)
setenv('OATOF_RESULTS_DIR',previous.results);
setenv('MASS_SPECTROMETRY_RUN_DIRECTORY',previous.owner);
setenv('MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY',previous.execution);
setenv('MSPLATFORM_OA_DETECTOR_WIRE',previous.wire);
setenv('OATOF_SAVE_FIXTURE_MODEL',previous.model);
setenv('OATOF_SAVE_FIXTURE_FAIL',previous.failure);
end

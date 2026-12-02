classdef OaTofArtifactContextTest < matlab.unittest.TestCase
    properties
        activeProject
        repositoryRoot
        folder
    end
    methods (TestMethodSetup)
        function prepare(testCase)
            clear oatof_paths workspace_paths resolve_path_identity run_oatof_model oatof_execute_model oatof_build_saved_particle_solution
            testCase.repositoryRoot=fileparts(fileparts(fileparts(fileparts(fileparts(mfilename('fullpath'))))));
            testCase.activeProject=fullfile(testCase.repositoryRoot,'src','msplatform','components','single_reflection_oa_tof');
            testCase.applyFixture(matlab.unittest.fixtures.PathFixture(testCase.activeProject));
            testCase.applyFixture(matlab.unittest.fixtures.EnvironmentVariableFixture('OATOF_PROJECT_ROOT',testCase.activeProject));
            testCase.applyFixture(matlab.unittest.fixtures.EnvironmentVariableFixture('OATOF_REPOSITORY_ROOT',testCase.repositoryRoot));
            testCase.applyFixture(matlab.unittest.fixtures.PathFixture(fullfile(testCase.repositoryRoot,'src','msplatform','adapters','comsol','matlab')));
            fixture=testCase.applyFixture(matlab.unittest.fixtures.TemporaryFolderFixture);
            testCase.folder=fixture.Folder;
        end
    end
    methods (Test)
        function namedEntryAuthorizesFutureAliasButPreservesNativeSpelling(testCase)
            testCase.assumeTrue(ispc);
            [project,artifact,contract]=testCase.snapshot();
            context=fullfile(artifact,'components','single_reflection_oa_tof_mass_analyzer','runs','alias_case');
            mkdir(context);
            alias=fullfile(testCase.folder,'execution_alias');
            makeFixtureJunction(alias,context);
            testCase.addTeardown(@() removeFixtureJunction(alias));
            writeCoreTransportFixture(fullfile(project,'..','..','adapters','comsol','matlab','private','oatof_build_saved_particle_solution.m'));
            clear oatof_execute_model oatof_build_saved_particle_solution
            rehash
            output=fullfile(alias,'comsol','future','model.mph');
            result=run_oatof_model(ArtifactRoot=artifact,ContractPath=contract,OutputModelPath=output,FieldDesignOnly=true);
            testCase.verifyEqual(string(result.execution_output),string(output));
            testCase.verifyEqual(string(resolve_path_identity(output)),string(fullfile(context,'comsol','future','model.mph')));
            testCase.verifyFalse(isfile(fullfile(context,'comsol','future','model.mph')));
        end
        function namedEntryRejectsExternalJunction(testCase)
            testCase.assumeTrue(ispc);
            [~,artifact,contract]=testCase.snapshot();
            outside=fullfile(testCase.folder,'outside');
            mkdir(outside);
            alias=fullfile(artifact,'components','single_reflection_oa_tof_mass_analyzer','runs','escape');
            mkdir(fileparts(alias));
            makeFixtureJunction(alias,outside);
            testCase.addTeardown(@() removeFixtureJunction(alias));
            testCase.verifyError(@() run_oatof_model(ArtifactRoot=artifact,ContractPath=contract, ...
                OutputModelPath=fullfile(alias,'future.mph'),FieldDesignOnly=true),'oatof:OutputModelPath');
        end
        function namedEntryRejectsFormalJunction(testCase)
            testCase.assumeTrue(ispc);
            [~,artifact,contract]=testCase.snapshot();
            formal=fullfile(artifact,'components','single_reflection_oa_tof_mass_analyzer','formal','comsol');
            mkdir(formal);
            alias=fullfile(testCase.folder,'formal_alias');
            makeFixtureJunction(alias,formal);
            testCase.addTeardown(@() removeFixtureJunction(alias));
            testCase.verifyError(@() run_oatof_model(ArtifactRoot=artifact,ContractPath=contract, ...
                OutputModelPath=fullfile(alias,'future.mph'),FieldDesignOnly=true),'oatof:OutputModelPath');
        end
        function ordinaryDefaultPathsUseComponentRoot(testCase)
            paths=oatof_paths();
            repo=testCase.repositoryRoot;
            expected=fullfile(fileparts(repo),'artifacts','components','single_reflection_oa_tof_mass_analyzer');
            testCase.verifyEqual(paths.artifactRoot,expected);
            testCase.verifyEqual(paths.projectRoot,string(testCase.activeProject));
            testCase.verifyEqual(paths.runsRoot,fullfile(expected,'runs'));
            testCase.verifyEqual(paths.comsolFormalDir,fullfile(expected,'formal','comsol'));
        end
        function assemblyInputUsesAssemblyArtifactRoot(testCase)
            artifact=string(fullfile(testCase.folder,'artifacts'));
            paths=workspace_paths('instrument_assembly',ArtifactRoot=artifact,OwnerKind="assembly");
            expected=fullfile(artifact,'assemblies','instrument_assembly');
            testCase.verifyEqual(paths.projectArtifactRoot,expected);
            testCase.verifyNotEqual(paths.projectArtifactRoot, ...
                fullfile(artifact,'components','instrument_assembly'));
        end
        function legacyProjectLocationIsNotACurrentFallback(testCase)
            artifact=string(fullfile(testCase.folder,'artifacts'));
            legacy=fullfile(artifact,'projects','single_reflection_oa_tof_mass_analyzer');
            mkdir(fullfile(legacy,'runs','historical'));
            paths=workspace_paths('single_reflection_oa_tof_mass_analyzer',ArtifactRoot=artifact);
            testCase.verifyEqual(paths.projectArtifactRoot, ...
                fullfile(artifact,'components','single_reflection_oa_tof_mass_analyzer'));
            testCase.verifyTrue(isfolder(legacy));
        end
        function frozenSourceUsesExplicitArtifactRoot(testCase)
            [project,artifact,~]=testCase.snapshot();
            paths=oatof_paths(artifact);
            expected=char(fullfile(artifact,'components','single_reflection_oa_tof_mass_analyzer'));
            testCase.verifyEqual(paths.projectRoot,string(project));
            testCase.verifyEqual(paths.artifactRoot,expected);
            testCase.verifyEqual(paths.runsRoot,fullfile(expected,'runs'));
            testCase.verifyEqual(string(paths.commonComsolDir), ...
                string(resolve_path_identity(fullfile(project,'..','..','adapters','comsol','matlab'))));
        end
        function namedEntryAcceptsManagedScratchBeforeNativeBoundary(testCase)
            [~,artifact,contract]=testCase.snapshot();
            output=fullfile(artifact,'components','single_reflection_oa_tof_mass_analyzer','scratch','probe','model.mph');
            testCase.verifyError(@() run_oatof_model(ArtifactRoot=artifact,ContractPath=contract, ...
                OutputModelPath=output,AcceleratorGeometry=struct('invalid',1),FieldDesignOnly=true), ...
                'oatof:AcceleratorProjection');
        end
        function namedEntryPreservesExecutionOutputSpelling(testCase)
            [project,artifact,contract]=testCase.snapshot();
            scratch=fullfile(artifact,'components','single_reflection_oa_tof_mass_analyzer','scratch','probe');
            mkdir(fullfile(scratch,'nested'));
            output=fullfile(scratch,'nested','..','model.mph');
            writeCoreTransportFixture(fullfile(project,'..','..','adapters','comsol','matlab','private','oatof_build_saved_particle_solution.m'));
            clear oatof_execute_model oatof_build_saved_particle_solution
            rehash
            testCase.verifyEmpty(which('oatof_build_saved_particle_solution'));
            result=run_oatof_model(ArtifactRoot=artifact,ContractPath=contract,OutputModelPath=output,FieldDesignOnly=true);
            testCase.verifyEqual(result.execution_output,string(output));
            testCase.verifyNotEqual(result.execution_output, ...
                string(java.io.File(char(output)).getCanonicalPath()));
        end
        function namedEntryRejectsFormalFromFrozenSource(testCase)
            [~,artifact,contract]=testCase.snapshot();
            output=fullfile(artifact,'components','single_reflection_oa_tof_mass_analyzer','formal','comsol','model.mph');
            for geometryOnly=[false,true]
                testCase.verifyError(@() run_oatof_model(ArtifactRoot=artifact,ContractPath=contract, ...
                    OutputModelPath=output,GeometryOnly=geometryOnly,FieldDesignOnly=~geometryOnly),'oatof:OutputModelPath');
            end
        end
        function namedEntryRejectsOutsideLifecycleRoot(testCase)
            [~,artifact,contract]=testCase.snapshot();
            output=fullfile(testCase.folder,'outside','model.mph');
            for geometryOnly=[false,true]
                testCase.verifyError(@() run_oatof_model(ArtifactRoot=artifact,ContractPath=contract, ...
                    OutputModelPath=output,GeometryOnly=geometryOnly,FieldDesignOnly=~geometryOnly),'oatof:OutputModelPath');
            end
        end
        function managedTaskReachesPrivateNativeKernel(testCase)
            [project,artifact,contract]=testCase.snapshot();
            matlabRoot=fullfile(project,'..','..','adapters','comsol','matlab');
            output=fullfile(artifact,'components','single_reflection_oa_tof_mass_analyzer','runs','managed','model.mph');
            source=fullfile(testCase.folder,'selected.ion');
            writelines("stubbed numerical boundary",source);
            config=fullfile(testCase.folder,'run_config.json');
            writeText(config,jsonencode(struct('run_instance',struct('particle_source_seed',7, ...
                'particle_count',100),'inputs',struct('candidate_particle_table',source))));
            task=fullfile(matlabRoot,'run_candidate_contract_build.m');
            native=fullfile(matlabRoot,'private','oatof_build_saved_particle_solution.m');
            writeText(native,join(["function [r,m,c,s]=oatof_build_saved_particle_solution(varargin)"; ...
                "error('fixture:ManagedNativeReached','private numerical boundary');"; "end"],newline));
            testCase.applyFixture(matlab.unittest.fixtures.EnvironmentVariableFixture('COMSOL_BOOTSTRAP_REPORT', ...
                fullfile(testCase.folder,'build.txt')));
            testCase.applyFixture(matlab.unittest.fixtures.EnvironmentVariableFixture('OATOF_CANDIDATE_ARTIFACT_ROOT',artifact));
            testCase.applyFixture(matlab.unittest.fixtures.EnvironmentVariableFixture('OATOF_CANDIDATE_CONTRACT_PATH',contract));
            testCase.applyFixture(matlab.unittest.fixtures.EnvironmentVariableFixture('OATOF_CANDIDATE_MODEL_PATH',output));
            testCase.applyFixture(matlab.unittest.fixtures.EnvironmentVariableFixture('OATOF_CANDIDATE_RUN_CONFIG_PATH',config));
            rehash
            testCase.verifyError(@() runTaskScript(task),'fixture:ManagedNativeReached');
            testCase.verifyFalse(isfile(output));
        end
        function geometryOnlyRequiresExplicitContract(testCase)
            [~,artifact,~]=testCase.snapshot();
            output=fullfile(artifact,'components','single_reflection_oa_tof_mass_analyzer','runs','geometry','model.mph');
            testCase.verifyError(@() run_oatof_model(GeometryOnly=true,ArtifactRoot=artifact, ...
                OutputModelPath=output),'oatof:GeometryOnlyPaths');
        end
        function geometryOnlyRequiresExplicitOutput(testCase)
            [~,artifact,contract]=testCase.snapshot();
            testCase.verifyError(@() run_oatof_model(GeometryOnly=true,ArtifactRoot=artifact, ...
                ContractPath=contract),'oatof:GeometryOnlyPaths');
        end
        function geometryOnlyRejectsFieldAndSourceConfiguration(testCase)
            [~,artifact,contract]=testCase.snapshot();
            output=fullfile(artifact,'components','single_reflection_oa_tof_mass_analyzer','runs','geometry','model.mph');
            for extra={{'FieldDesignOnly',true},{'FixedParticleTable',"unused.ion"}, ...
                    {'CartesianRelease',"unused.csv"}}
                args=[{'GeometryOnly',true,'ArtifactRoot',artifact, ...
                    'ContractPath',contract,'OutputModelPath',output},extra{1}];
                testCase.verifyError(@() run_oatof_model(args{:}), ...
                    'oatof:GeometryOnlyScope');
            end
        end
        function geometryOnlyAcceptsManagedOutputBeforeNativeBoundary(testCase)
            [~,artifact,contract]=testCase.snapshot();
            output=fullfile(artifact,'components','single_reflection_oa_tof_mass_analyzer','runs','geometry','model.mph');
            testCase.verifyError(@() run_oatof_model(GeometryOnly=true,ArtifactRoot=artifact, ...
                ContractPath=contract,OutputModelPath=output,AcceleratorGeometry=struct('invalid',1)), ...
                'oatof:AcceleratorProjection');
        end
        function frozenExplicitContractUsesCanonicalResourcesAndRestoresContext(testCase)
            [project,artifact,contract]=testCase.snapshot();
            output=fullfile(artifact,'components','single_reflection_oa_tof_mass_analyzer','scratch','default','model.mph');
            writeCoreTransportFixture(fullfile(project,'..','..','adapters','comsol','matlab','private','oatof_build_saved_particle_solution.m'));
            clear run_oatof_model oatof_execute_model oatof_build_saved_particle_solution load_oatof_contract
            originalPath=path;originalFolder=pwd;
            restore=onCleanup(@() path(originalPath));
            folderRestore=onCleanup(@() cd(originalFolder));
            backend=resolve_path_identity(fullfile(project,'..','..','adapters','comsol','matlab'));
            addpath(backend);
            result=run_oatof_model(ArtifactRoot=artifact,ContractPath=contract,OutputModelPath=output,FieldDesignOnly=true);
            testCase.verifyEqual(result.execution_output,string(output));
            testCase.verifyEqual(which('run_oatof_model'),fullfile(backend,'run_oatof_model.m'));
            testCase.verifyEqual(which('load_oatof_contract'),fullfile(backend,'load_oatof_contract.m'));
            testCase.verifyEqual(path,originalPath);
            testCase.verifyEqual(pwd,originalFolder);
        end
        function omittedOrMissingContractIsRejectedBeforeNativeWithContextRestored(testCase)
            [~,artifact,~]=testCase.snapshot();
            output=fullfile(artifact,'components','single_reflection_oa_tof_mass_analyzer','scratch','missing','model.mph');
            originalPath=path;originalFolder=pwd;
            testCase.verifyError(@() run_oatof_model(ArtifactRoot=artifact, ...
                OutputModelPath=output,FieldDesignOnly=true),'oatof:MissingResolvedContract');
            testCase.verifyEqual(path,originalPath);
            testCase.verifyEqual(pwd,originalFolder);
            testCase.verifyError(@() run_oatof_model(ArtifactRoot=artifact, ...
                ContractPath=fullfile(testCase.folder,'absent.json'),OutputModelPath=output,FieldDesignOnly=true), ...
                'oatof:MissingResolvedContract');
            testCase.verifyEqual(path,originalPath);
            testCase.verifyEqual(pwd,originalFolder);
        end
        function relativeArtifactRootIsRejected(testCase)
            testCase.verifyError(@() oatof_paths('relative/artifacts'),'workspace:ArtifactRoot');
        end
    end
    methods (Access=private)
        function [project,artifact,contract]=snapshot(testCase)
            clear oatof_paths workspace_paths resolve_path_identity run_oatof_model oatof_execute_model oatof_build_saved_particle_solution
            snapshotRoot=fullfile(testCase.folder,'source_snapshot');
            artifact=string(fullfile(testCase.folder,'artifacts'));
            command=sprintf(['python -c "from pathlib import Path; ' ...
                'from msplatform.workflows.oa_candidate.candidate_source_closure import freeze_candidate_source_closure; ' ...
                'freeze_candidate_source_closure(Path(r''%s''),Path(r''%s''),science_root=Path(r''%s''))"'], ...
                snapshotRoot,artifact,testCase.repositoryRoot);
            [status,output]=system(command);
            assert(status==0,'fixture:SourceClosure','Could not create frozen source layout: %s',output);
            project=fullfile(snapshotRoot,'src','msplatform','components','single_reflection_oa_tof');
            contract=string(fullfile(testCase.folder,'resolved.json'));
            copyfile(fullfile(testCase.activeProject,'config','resolved_geometry.json'),contract);
            testCase.applyFixture(matlab.unittest.fixtures.PathFixture(project));
            testCase.applyFixture(matlab.unittest.fixtures.PathFixture(fullfile(project,'..','..','adapters','comsol','matlab')));
            testCase.applyFixture(matlab.unittest.fixtures.PathFixture(fullfile(snapshotRoot,'src','msplatform','adapters','comsol','matlab')));
            testCase.applyFixture(matlab.unittest.fixtures.EnvironmentVariableFixture('OATOF_PROJECT_ROOT',project));
        end
    end
end

function writeCoreTransportFixture(path)
fid=fopen(path,'w');assert(fid>=0);
cleanup=onCleanup(@()fclose(fid));
fprintf(fid,['function [result,model,context,state]=oatof_build_saved_particle_solution(varargin)\n' ...
    'result=struct(''execution_output'',string(varargin{17}));model=[];context=struct();state=struct();\nend\n']);
clear cleanup
end

function writeText(path,value)
fid=fopen(path,'w');assert(fid>=0);
cleanup=onCleanup(@()fclose(fid));
fprintf(fid,'%s\n',value);
end

function runTaskScript(script)
run(script);
end

function makeFixtureJunction(link,target)
script=sprintf('$ErrorActionPreference=''Stop'';New-Item -ItemType Junction -Path ''%s'' -Target ''%s'' | Out-Null', ...
    strrep(link,char(39),[char(39) char(39)]),strrep(target,char(39),[char(39) char(39)]));
[status,output]=system(sprintf('pwsh -NoProfile -Command "%s"',script));
assert(status==0,'fixture:Junction','Could not create fixture junction: %s',output);
end

function removeFixtureJunction(link)
java.nio.file.Files.deleteIfExists(java.io.File(link).toPath());
end

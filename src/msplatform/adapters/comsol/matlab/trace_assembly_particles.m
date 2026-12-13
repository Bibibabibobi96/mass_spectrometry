function trace_assembly_particles(planPath, modelPath, releasePath, outputDir, observationsWirePath, nativeReleasePath)
%TRACE_ASSEMBLY_PARTICLES COMSOL 6.4/R2025b native assembly fields and CPT.
% Caller guards the frozen authenticated model, plan and particle release.
plan=jsondecode(fileread(planPath));
assert(any(plan.schema_version==[1,2]) && strcmp(plan.role,'comsol_assembly_pulse_plan'));
assert(exist(outputDir,'dir')==7 && isfile(modelPath) && isfile(releasePath));
nativeField=plan.schema_version==2;
transientField=nativeField && strcmp(plan.field_study,'transient');
assert(isfield(plan,'native') && isfield(plan.native,'vacuum_selection'));
if nativeField
    assert((transientField || strcmp(plan.field_study,'stationary')) && ...
        ~isfield(plan.native,'background_solution_tag') && ~isfield(plan.native,'on_solution_tag'), ...
        'assembly:DrivePlan','Expected the prepared stationary or transient field plan');
else
    assert(isfield(plan.native,'background_solution_tag') && isfield(plan.native,'on_solution_tag'));
    assert(~strcmp(plan.native.background_solution_tag,plan.native.on_solution_tag));
end
assert(plan.source.mass_kg>0 && plan.source.charge_state~=0 && ...
    plan.source.charge_state==fix(plan.source.charge_state));
times=plan.observation_times_us(:);
assert(numel(times)>=2 && all(isfinite(times)) && all(diff(times)>0));
assert(times(1)==plan.source.source_time_us);
edges=[];
if ~nativeField || transientField
    edges=[plan.drive.on_us;plan.drive.off_us];
    assert(edges(1)<edges(2));
    if transientField
        assert(all(isfinite(edges)) && times(1)<edges(1) && edges(2)<times(end), ...
            'assembly:DriveClock','The witnessed ideal pulse requires both edges strictly after birth and before deadline');
    end
else
    assert(isstruct(plan.drive) && isempty(fieldnames(plan.drive)), ...
        'assembly:DrivePlan','Stationary field does not take a pulse schedule');
end
assert(plan.numerics.maximum_step_us>0 && plan.numerics.relative_tolerance>0 && ...
    plan.numerics.absolute_tolerance>0);
data=readmatrix(releasePath,'FileType','text','Delimiter',',');
assert(size(data,1)==numel(plan.source.particle_ids) && size(data,2)==6 && all(isfinite(data),'all'));
import com.comsol.model.util.*
model=mphload(modelPath,'AssemblyParticleTracing');
cleanupModel=onCleanup(@() ModelUtil.remove('AssemblyParticleTracing')); %#ok<NASGU>
soltags=string(cell(model.sol.tags));
if nativeField
    assert(isempty(soltags),'assembly:FieldSource','Expected an unsolved prepared electrostatic model');
else
    assert(any(soltags==string(plan.native.background_solution_tag)) && any(soltags==string(plan.native.on_solution_tag)));
end
comp=model.component('comp1');
assert(any(string(cell(comp.selection.tags))==string(plan.native.vacuum_selection)));
assert(~any(string(cell(comp.physics.tags))=="cpt"));
vac=comp.selection(plan.native.vacuum_selection).entities();
assert(~isempty(vac));
fieldFacts=[];
if nativeField
    [fieldFacts,fieldStudy]=solve_prepared_field(model,comp,plan,times,edges);
    values=mphinterp(model,'V','dataset','assembly_field','solnum',1, ...
        'coord',data(:,1:3).','selection',vac,'edim','domain','ext',0,'matherr','on');
else
    values=mphinterp(model,'V','coord',data(:,1:3).','selection',vac, ...
        'edim','domain','ext',0,'matherr','on');
end
assert(numel(values)==size(data,1) && all(isfinite(values)), ...
    'assembly:BirthVacuum','Every original birth must lie in the actual field domain.');
model.param.set('assembly_source_time',sprintf('%.17g[us]',plan.source.source_time_us));
if ~nativeField
    model.param.set('assembly_pulse_on',sprintf('%.17g[us]',edges(1)));
    model.param.set('assembly_pulse_off',sprintf('%.17g[us]',edges(2)));
end
cpt=comp.physics.create('cpt','ChargedParticleTracing','geom1');
cpt.selection.named(plan.native.vacuum_selection);
% Reuse the geometry producer's propagated per-member selections. Interior
% ideal sheets are transparent; actual metal and exterior boundaries freeze.
% All three classes must be non-overlapping and exhaust the vacuum boundary.
members=plan.native.members;if isstruct(members),members=num2cell(members);end
vacuumFaces=double(comp.selection('assembly_reference_vacuum_faces').entities());
vacuumFaces=vacuumFaces(:)';metal=[];sheets=[];
memberFaces=cell(size(members));
for k=1:numel(members)
    member=members{k};
    if strcmp(member.representation_role,'ideal_surface')
        selected=double(comp.selection(['geom1_' char(member.feature_tag) '_bnd']).entities());
        sheets=union(sheets,intersect(selected(:)',vacuumFaces));
    else
        selected=double(comp.selection(sprintf('assembly_member_adj_%04d',k)).entities());
        memberFaces{k}=intersect(selected(:)',vacuumFaces);
        metal=union(metal,memberFaces{k});
    end
    assert(~isempty(intersect(selected(:)',vacuumFaces)), ...
        'assembly:BoundaryMember','A declared member has no selected vacuum faces.');
end
outer=double(comp.selection('assembly_outer_boundary').entities());outer=outer(:)';
assignedFaces=union(union(metal,sheets),outer);
assert(isempty(intersect(metal,sheets)) && isempty(intersect(metal,outer)) && ...
    isempty(intersect(sheets,outer)) && ...
    isequal(sort(assignedFaces(:)),sort(vacuumFaces(:))), ...
    'assembly:BoundaryPartition','Metal, ideal sheets and outer faces must be disjoint and exhaustive.');
detector=[]; detectorCode=0;
if isfield(plan,'detector_active_face') && ~isempty(plan.detector_active_face)
    detector=verified_detector_faces(model,plan,members,vacuumFaces,metal);
    detectorCode=numel(members)+1;
end
% No code is assigned to a face with multiple physical owners.
aux=cpt.create('aux_wall_contact','AuxiliaryField',-1);
aux.set('fieldVariableName','assembly_wall_contact_code');aux.set('R','0');
aux.set('Integrate','WithRespectToTime');
coverage=zeros(size(metal));
for k=1:numel(memberFaces)
    coverage=coverage+ismember(metal,memberFaces{k});
end
assert(isempty(setdiff(detector,metal(coverage==1))), ...
    'assembly:DetectorCoverage','Native detector boundary has multiple physical owners.');
uniqueMetal=setdiff(metal(coverage==1),detector);
labelled=[];wallMembers={};
for k=1:numel(memberFaces)
    selected=intersect(memberFaces{k},uniqueMetal);
    if isempty(selected),continue;end
    add_verified_wall(cpt,sprintf('wall_assembly_member_%04d',k),selected,'Freeze',k);
    labelled=union(labelled,selected);
    member=members{k};
    wallMembers{end+1}=struct('code',k,'instance_id',member.instance_id, ...
        'member_id',member.member_id,'faces',{num2cell(selected)}); %#ok<AGROW>
end
if ~isempty(detector)
    add_verified_wall(cpt,'wall_assembly_detector',detector,'Freeze',detectorCode);
end
add_verified_wall(cpt,'wall_assembly_metal',setdiff(metal,union(labelled,detector)),'Freeze',0);
outerCode=numel(members)+2;
assert(~isempty(outer),'assembly:OuterWall','Native exterior selection is empty.');
add_verified_wall(cpt,'wall_assembly_outer',outer,'Freeze',outerCode);
add_verified_wall(cpt,'wall_assembly_ideal',sheets,'Pass',0);
cpt.feature('pp1').set('mp',sprintf('%.17g[kg]',plan.source.mass_kg));
cpt.feature('pp1').set('Z',sprintf('%.0f',plan.source.charge_state));
cpt.prop('StoreParticleStatusData').set('StoreParticleStatusData',true);
rel=cpt.create('rel1','ReleaseFromDataFile',-1);
writematrix(data,nativeReleasePath,'Delimiter','tab');
rel.set('Filename',nativeReleasePath); rel.set('icolp','0');
rel.set('VelocitySpecification','SpecifyVelocity'); rel.set('InitialVelocity','FromFile'); rel.set('icolv','3');
rel.set('rt','assembly_source_time'); rel.importData;
force=cpt.create('ef_pulse','ElectricForce',3); force.selection.named(plan.native.vacuum_selection);
if nativeField
    force.set('SpecifyForceUsing','ElectricPotential');force.set('V_src','root.comp1.V');
    assert(strcmp(char(force.getString('V_src')),'root.comp1.V'));
else
    force.set('E_src','userdef');
    gate='if(t>=assembly_pulse_on&&t<assembly_pulse_off,1,0)';
    axes='xyz'; expressions=cell(1,3);
    for k=1:3
        off=sprintf('withsol(''%s'',es.E%c)',plan.native.background_solution_tag,axes(k));
        on=sprintf('withsol(''%s'',es.E%c)',plan.native.on_solution_tag,axes(k));
        expressions{k}=sprintf('(%s)+(%s)*((%s)-(%s))',off,gate,on,off);
    end
    force.set('E',expressions);
end
study=model.study.create('std_assembly_particle'); transient=study.create('time','Transient');
solverTimes=times;
transient.setEntry('activate','es',false); transient.setEntry('activate','cpt',true);
if nativeField
    transient.set('usesol','on');transient.set('notsolmethod','sol');
    transient.set('notstudy',fieldStudy);
    if transientField
        solverTimes=union(times,edges);
        transient.setEntry('activate','ev',false);
        % COMSOL 6.4 Study API: Solve-for off alone still registers events.
        transient.set('useadvanceddisable','on');transient.set('disabledphysics',{'ev'});
        transient.set('notsolnum','all');
    end
end
transient.set('tlist',strtrim(sprintf('%.17g ',solverTimes*1e-6)));
cpt.feature('pp1').set('StudyStep','std_assembly_particle/time'); rel.set('StudyStep','std_assembly_particle/time');
aux.set('StudyStep','std_assembly_particle/time');
sol=model.sol.create('sol_assembly_particle'); sol.study('std_assembly_particle');
sol.createAutoSequence('std_assembly_particle'); sol.attach('std_assembly_particle');
variables=sol.feature('v1');variables.set('notsolmethod','sol');
if nativeField
    variables.set('notsol','sol_assembly_field');
    assert(strcmp(char(variables.getString('notsol')),'sol_assembly_field'), ...
        'assembly:FieldBinding','CPT prepared field binding differs');
    if transientField
        variables.set('notsolnum','all');
        assert(strcmp(char(variables.getString('notsolnum')),'all'), ...
            'assembly:FieldBinding','CPT temporal field binding differs');
    end
else
    variables.set('notsol',plan.native.background_solution_tag);
end
time=sol.feature('t1'); time.set('odesolvertype','implicit'); time.set('timemethod','genalpha');
oatof_cpt_solver_policy(time,struct('solver_steps','strict','times_to_store','tlist'),'apply');
time.set('maxstepconstraintgenalpha','const'); time.set('maxstepgenalpha',sprintf('%.17g',plan.numerics.maximum_step_us*1e-6));
time.set('rtol',sprintf('%.17g',plan.numerics.relative_tolerance));
time.set('atolglobalvaluemethod','manual'); time.set('atolglobalmethod','scaled');
time.set('atolglobal',sprintf('%.17g',plan.numerics.absolute_tolerance));
dataset=model.result.dataset.create('assembly_particles','Particle'); dataset.set('solution','sol_assembly_particle');
if nativeField
    sol.runAll;
else
    model.study('std_assembly_particle').run;
end
expr={'cpt.pidx','qx/1[mm]','qy/1[mm]','qz/1[mm]', ...
    'cpt.vx/1[m/s]','cpt.vy/1[m/s]','cpt.vz/1[m/s]','cpt.fs','cpt.st/1[us]', ...
    'assembly_wall_contact_code'};
if nativeField
    % Read stored strict solver endpoints, then project the authored observations.
    p=mphparticle(model,'dataset','assembly_particles','expr',expr,'dataonly','on');
    assert(numel(p.t)==numel(solverTimes) && ...
        all(abs(p.t(:)-solverTimes*1e-6)<=64*eps(solverTimes*1e-6)), ...
        'assembly:ParticleClock','Native strict CPT clock differs from the requested solver endpoints');
    [~,keep]=ismember(times,solverTimes);
    if transientField,fieldFacts.cpt_edge_times_s=reshape(p.t(ismember(solverTimes,edges)),1,[]);end
else
    p=mphparticle(model,'dataset','assembly_particles','t',times*1e-6,'expr',expr,'dataonly','on');
    assert(numel(p.t)==numel(times) && all(abs(p.t(:)*1e6-times)<=8*eps(max(1,abs(times)))));
    keep=1:numel(times);
end
count=size(data,1); nt=numel(times); ns=numel(p.t); raw=double(p.d1);
if isequal(size(raw),[ns,count]), trans=false;
elseif isequal(size(raw),[count,ns]), trans=true;
else, error('assembly:ParticleShape','Unexpected native particle layout'); end
values=nan(nt,count,numel(expr));
for k=1:numel(expr)
    v=double(p.(sprintf('d%d',k))); if trans, v=v.'; end
    assert(isequal(size(v),[ns,count])); values(:,:,k)=v(keep,:);
end
ids=reshape(values(1,:,1),1,[]);
assert(isequal(sort(ids),1:count),'assembly:ParticleIDs','Native index mapping differs');
[~,order]=sort(ids); values=values(:,order,:);
indexValues=values(:,:,1);expectedIndices=repmat(1:count,nt,1);
assert(all(~isfinite(indexValues) | indexValues==expectedIndices,'all'), ...
    'assembly:ParticleIDs','Native trajectory index changed between samples.');
initial=reshape(values(1,:,2:7),count,6);
assert(all(abs(initial-data)<=32*eps(max(ones(size(data)),max(abs(initial),abs(data)))),'all'));
codes=values(:,:,10);
allowed=[0,detectorCode,outerCode,cellfun(@(member) member.code,wallMembers)];
assert(all(codes(1,:)==0) && all(isnan(codes) | ismember(codes,allowed),'all'), ...
    'assembly:WallContactCode','Native birth or wall contact code differs');
fid=fopen(observationsWirePath,'w'); assert(fid>=0);
closer=onCleanup(@() fclose(fid));
fprintf(fid,'particle_id,native_particle_index,instrument_time_us,x_mm,y_mm,z_mm,vx_m_per_s,vy_m_per_s,vz_m_per_s,state_present,solver_raw_status,solver_stop_time_us');
if ~isempty(detector),fprintf(fid,',detector_flag');end
fprintf(fid,',wall_contact_code\n');
for j=1:count
    for i=1:nt
        v=reshape(values(i,j,2:7),1,6); present=all(isfinite(v));
        fprintf(fid,'%.0f,%.0f,%.17g,',plan.source.particle_ids(j),j,times(i));
        fprintf(fid,'%.17g,',v); fprintf(fid,'%d,%.0f,%.17g',present,values(i,j,8),values(i,j,9));
        code=codes(i,j);
        if ~isempty(detector)
            detectorFlag=code;
            if isfinite(code),detectorFlag=double(code==detectorCode);end
            fprintf(fid,',%.17g',detectorFlag);
        end
        fprintf(fid,',%.17g\n',code);
    end
end
clear closer
facts=struct('comsol_version',char(ModelUtil.getComsolVersion()), ...
    'particle_count',count,'stored_times_us',times,'study_completed',true, ...
    'boundary_policy','metal_and_outer_freeze_ideal_pass', ...
    'metal_faces',metal,'outer_faces',outer,'ideal_sheet_faces',sheets, ...
    'detector_faces',detector,'detector_observation_native',~isempty(detector), ...
    'detector_contact_code',detectorCode,'wall_contact_members',{wallMembers}, ...
    'outer_contact_code',outerCode);
if transientField
    facts.transient_field=fieldFacts;
elseif nativeField
    facts.stationary_field=fieldFacts;
end
fid=fopen(fullfile(outputDir,'assembly_particle_facts.json'),'w');assert(fid>=0);
closer=onCleanup(@() fclose(fid));fprintf(fid,'%s',jsonencode(facts));clear closer
end

function [facts,studyTag]=solve_prepared_field(model,comp,plan,times,edges)
% One prepared geometry, mesh and electrode map for either native field study.
groups=plan.prepared.projection.electrode_groups;if isstruct(groups),groups=num2cell(groups);end
rows=plan.native_electrode_voltages;if isstruct(rows),rows=num2cell(rows);end
request=plan.prepared.request;
off=request.group_voltages;if isstruct(off),off=num2cell(off);end
assert(~isempty(groups) && numel(groups)==numel(rows) && numel(rows)==numel(off));
es=comp.physics('es'); expressions=cell(size(rows));
keys=cell(size(rows)); voltages=zeros(size(rows)); faces=cell(size(rows)); hasPulse=false;
for k=1:numel(rows)
    row=rows{k};g=groups{k};w=row.waveform;baseline=off{k};
    keys{k}=[char(g.instance_id) '/' char(g.electrode_group_id)];
    assert(strcmp(g.instance_id,row.instance_id) && strcmp(g.electrode_group_id,row.electrode_group_id) && ...
        strcmp(g.instance_id,baseline.instance_id) && strcmp(g.electrode_group_id,baseline.electrode_group_id), ...
        'assembly:DriveGroup','Voltage does not name the exact prepared electrode group in geometry order');
    voltages(k)=baseline.voltage_v;faces{k}=double(comp.selection(sprintf('assembly_group_%03d',k)).entities());
    assert(~isempty(faces{k}) && isfinite(voltages(k)));
    switch char(w.kind)
        case 'constant'
            assert(w.voltage_v==voltages(k),'assembly:DriveVoltage','Constant voltage differs from the prepared model');
        case 'pulse'
            assert(~isempty(edges) && w.rise_us==0 && w.fall_us==0 && ...
                w.start_us==edges(1) && w.start_us+w.width_us==edges(2) && ...
                w.off_v==voltages(k) && isfinite(w.on_v) && isfinite(w.on_v-w.off_v) && w.on_v~=w.off_v, ...
                'assembly:UnsupportedWaveform','Only the exact shared ideal pulse is supported');
            expressions{k}=sprintf('%.17g[V]+assembly_drive_state*(%.17g[V])',w.off_v,w.on_v-w.off_v);
            hasPulse=true;
        otherwise
            error('assembly:UnsupportedWaveform','Unsupported native electrode waveform: %s',char(w.kind));
    end
end
assert(hasPulse==~isempty(edges) && numel(unique(keys))==numel(keys), ...
    'assembly:DrivePlan','Native waveform kinds disagree with the field study or groups');
selected=struct('group_faces',{faces},'vacuum_domains',double(comp.selection(plan.native.vacuum_selection).entities()), ...
    'outer_faces',double(comp.selection('assembly_outer_boundary').entities()));
verify_assembly_electrostatic_bindings(model,selected,request,keys,voltages);
limit=plan.maximum_mesh_elements;
assert(isscalar(limit) && isfinite(limit) && limit>0 && limit==fix(limit),'assembly:MeshBudget','Invalid native mesh limit');
mesh=comp.mesh('mesh1');mesh.run;elements=double(mesh.getNumElem());
assert(elements>0 && elements<=limit,'assembly:MeshBudget','Mesh element count %.0f exceeds allowed range 1..%.0f',elements,limit);
solutionTag='sol_assembly_field';
if isempty(edges)
    studyTag='std1'; % verified prepared Stationary step, with unchanged constant electrodes
    sol=model.sol.create(solutionTag);sol.study(studyTag);
    sol.createAutoSequence(studyTag);sol.attach(studyTag);
    dataset=model.result.dataset.create('assembly_field','Solution');dataset.set('solution',solutionTag);
    sol.runAll;
    facts=struct('mesh_elements',elements,'solution_tag',solutionTag);
    return;
end
studyTag='std_assembly_field';
for k=find(~cellfun('isempty',expressions(:)))'
    es.feature(sprintf('assembly_potential_%03d',k)).set('V0',expressions{k});
end
ev=comp.physics.create('ev','Events','geom1');
switches=ev.create('edge_list','ExplicitEventList',-1);
switches.set('variableName','assembly_drive_state');switches.set('initialValue',0);
switches.set('time',arrayfun(@(t) sprintf('%.17g[us]',t),edges,'UniformOutput',false)');
switches.set('reinitializationExpression',[1 0]);
study=model.study.create(studyTag);step=study.create('time','Transient');
step.setEntry('activate','es',true);step.setEntry('activate','ev',true);
fieldTimes=times(~ismember(times,edges));
step.set('tlist',strtrim(sprintf('%.17g ',fieldTimes*1e-6)));
sol=model.sol.create(solutionTag);sol.study(studyTag);
sol.createAutoSequence(studyTag);sol.attach(studyTag);
time=sol.feature('t1');time.set('odesolvertype','implicit');time.set('timemethod','bdf');
time.set('eventout','on');time.set('tout','tlist');time.set('rtol',plan.numerics.relative_tolerance);
assert(strcmp(char(time.getString('eventout')),'on'));
dataset=model.result.dataset.create('assembly_field','Solution');dataset.set('solution',solutionTag);
sol.runAll;
[t,state]=mphglobal(model,{'t','assembly_drive_state'},'dataset','assembly_field','solnum','all');
assert(numel(t)==numel(state) && ~isempty(t) && all(isfinite(t)) && all(ismember(state,[0,1])) && ...
    all(diff(t(:))>=0) && state(1)==0 && abs(t(1)-times(1)*1e-6)<=64*eps(times(1)*1e-6), ...
    'assembly:FieldClock','Native field solution must start OFF at the source time');
facts=struct('mesh_elements',elements,'edge_ordinals',zeros(2),'edge_times_s',zeros(2),'edge_states',zeros(2));
for k=1:2
    edge=edges(k)*1e-6;
    pair=find(abs(t-edge)<=64*eps(edge));
    actual=reshape(state(pair),1,[]);
    assert(numel(pair)==2 && diff(pair)==1 && abs(t(pair(2))-t(pair(1)))<=64*eps(edge) && ...
        isequal(actual,[k-1,2-k]),'assembly:FieldEdge','Native ES edge lacks its two actual consecutive states');
    facts.edge_ordinals(k,:)=pair(:)';facts.edge_times_s(k,:)=reshape(t(pair),1,[]);facts.edge_states(k,:)=actual;
end
end

function add_verified_wall(cpt,tag,faces,condition,code)
if isempty(faces),return;end
wall=cpt.create(tag,'Wall',2);
wall.selection.set(faces);wall.set('WallCondition',condition);
actualFaces=double(wall.selection.entities());
assert(strcmp(char(wall.getString('WallCondition')),condition) && ...
    isequal(sort(actualFaces(:)),sort(faces(:))), ...
    'assembly:WallReadback','CPT wall selection or condition differs.');
if code~=0
    expression=sprintf('%d',code);
    wall.set('caux_aux_wall_contact','1');wall.set('daux_aux_wall_contact',expression);
    assert(strcmp(char(wall.getString('caux_aux_wall_contact')),'1') && ...
        strcmp(char(wall.getString('daux_aux_wall_contact')),expression), ...
        'assembly:WallContactReadback','CPT wall contact code differs.');
end
end

function faces=verified_detector_faces(model,plan,members,vacuumFaces,metal)
% The selection is derived from this model's propagated detector and every
% triangle, never from particle positions or a hard-coded native face ID.
f=plan.detector_active_face;tol=double(f.geometry_validation.position_mm);
normalTol=double(f.geometry_validation.normal_abs);
assert(strcmp(char(f.qualification),'authored_surface_native_boundary_unverified') && ...
    tol==1e-6 && normalTol>=0 && normalTol<1,'assembly:DetectorContract','Invalid detector contract');
which=find(cellfun(@(v) strcmp(v.instance_id,f.instance_id) && ...
    strcmp(v.member_id,f.member_id) && strcmp(v.representation_role,'physical_solid'),members));
assert(numel(which)==1,'assembly:DetectorMember','Detector member is ambiguous');
comp=model.component('comp1');geom=comp.geom('geom1');assert(strcmp(char(geom.lengthUnit()),'mm'));
memberFaces=intersect(double(comp.selection(sprintf('assembly_member_adj_%04d',which)).entities()),vacuumFaces);
assert(~isempty(memberFaces) && isempty(setdiff(memberFaces,metal)),'assembly:DetectorCoverage','Detector faces must be metal');
[~,meshData]=mphmeshstats(model,'mesh1');types=cellstr(string(meshData.types));
ti=find(strcmp(types,'tri'));qi=find(strcmp(types,'quad'));
assert(numel(ti)==1 && (isempty(qi) || ~any(ismember(double(meshData.elementity{qi}(:)),memberFaces))), ...
    'assembly:DetectorMesh','Detector boundary mesh is unsupported');
vertices=double(meshData.vertex);tri=double(meshData.elem{ti});entities=double(meshData.elementity{ti}(:));
assert(size(vertices,1)==3 && size(tri,1)==3 && size(tri,2)==numel(entities) && ...
    all(tri(:)>=0) && all(tri(:)<size(vertices,2)),'assembly:DetectorMesh','Invalid mesh data');
center=double(f.center_mm(:));normal=double(f.normal(:));radius=double(f.radius_mm);
assert(numel(center)==3 && numel(normal)==3 && abs(norm(normal)-1)<1e-12 && radius>0);
faces=[];
for face=memberFaces(:)'
    e=tri(:,entities==face)+1;
    assert(~isempty(e),'assembly:DetectorMesh','Detector boundary has no surface mesh');
    pts=vertices(:,unique(e(:)));relative=pts-center;
    distance=normal'*relative;radial=relative-normal*distance;
    p1=vertices(:,e(1,:));p2=vertices(:,e(2,:));p3=vertices(:,e(3,:));
    n=cross(p2-p1,p3-p1,1);nmag=sqrt(sum(n.^2,1));
    assert(all(nmag>0),'assembly:DetectorMesh','Degenerate detector mesh element');
    normalAgreement=abs(normal'*n)./nmag;
    if all(abs(distance)<=tol) && all(sqrt(sum(radial.^2,1))<=radius+tol) && ...
            all(1-normalAgreement<=normalTol)
        faces(end+1)=face; %#ok<AGROW>
    end
end
assert(~isempty(faces),'assembly:DetectorFace','No native boundary matches the authored detector face');
faces=sort(faces(:)');
end

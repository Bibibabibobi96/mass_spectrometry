function receipt = export_accelerator_transverse_field_uniformity(modelPath,contractPath,outputCsv,reportPath,receiptPath)
%EXPORT_ACCELERATOR_TRANSVERSE_FIELD_UNIFORMITY Query one guarded saved static-ON field.
% No Study.run, solver run or MPH save is permitted in this read-only operation.
arguments
    modelPath (1,1) string {mustBeFile}
    contractPath (1,1) string {mustBeFile}
    outputCsv (1,1) string
    reportPath (1,1) string
    receiptPath (1,1) string
end
assert(~isfile(outputCsv) && ~isfile(receiptPath),'oatof:FreshOutput','Fresh sampling outputs required');
contract=load_oatof_contract(contractPath);
assert(~isfield(contract,'accelerator_topology') && ~isfield(contract,'accelerator_geometry'),'oatof:Family','This sampler requires the original two-zone model family');
model=mphload(modelPath,'OaTransverseReadOnly');
cleanupModel=onCleanup(@() com.comsol.model.util.ModelUtil.remove('OaTransverseReadOnly'));
geom=model.component('comp1').geom('geom1');
assert(strcmp(char(geom.lengthUnit),'mm'),'oatof:LengthUnit','Saved geometry must use mm');
assert(strcmp(char(model.result.dataset('dset1').getString('solution')),'sol1') && ...
    ~model.sol('sol1').isEmpty(),'oatof:Dataset','dset1 must bind a nonempty sol1');
assert(strcmp(char(model.sol('sol1').study),'std1') && ...
    strcmp(char(model.study('std1').feature('stat1').getType),'Stationary'), ...
    'oatof:StaticSolution','Expected saved stationary electrostatics');
verifyGeometryAndDrive(model,geom,contract);
g=contract.geometry_mm;axisX=contract.coordinate_convention.accelerator_axis_x;
positiveY=unique([0:0.25:3.5,3.6]);
yOffsets=[-fliplr(positiveY(2:end)),positiveY];
zStage1=linspace(g.accelerator_repeller_z+.1,g.accelerator_grid1_z-.1,29);
zStage2=linspace(g.accelerator_grid1_z+.1,g.accelerator_grid2_z-.1,69);
zSamples=[zStage1,zStage2];region=[repmat("stage1",1,29),repmat("stage2",1,69)];
x=repmat(axisX,3038,1);y=repelem(yOffsets(:),98);z=repmat(zSamples(:),31,1);
[ex,ey,ez,potential,units]=mphinterp(model,{'es.Ex','es.Ey','es.Ez','V'}, ...
    'coord',[x.';y.';z.'],'dataset','dset1','solnum',1,'unit',{'V/m','V/m','V/m','V'},'matherr','on');
assert(numel(ex)==3038 && all(isfinite([ex(:);ey(:);ez(:);potential(:)])), ...
    'oatof:Samples','Complete finite 31 by 98 field samples required');
assert(isequal(string(units(:)).',["V/m","V/m","V/m","V"]),'oatof:Units','Unexpected sampled field units');
samples=table(x,y,z,repmat(region(:),31,1),ex(:),ey(:),ez(:),potential(:), ...
    'VariableNames',{'x_mm','y_mm','z_mm','region','Ex_V_per_m','Ey_V_per_m','Ez_V_per_m','potential_V'});
writetable(samples,outputCsv);
receipt=struct('schema_version',1,'role','oa_saved_static_on_transverse_query', ...
    'dataset','dset1','solution','sol1','geometry_unit','mm','field_unit','V/m','potential_unit','V', ...
    'static_on_verified',true,'geometry_verified',true,'field_solve_count',0,'particle_solve_count',0, ...
    'y_count',31,'z_count',98,'row_count',3038);
fid=fopen(receiptPath,'w');assert(fid>=0,'oatof:Receipt','Cannot write receipt');
closeReceipt=onCleanup(@() fclose(fid));fprintf(fid,'%s\n',jsonencode(receipt));clear closeReceipt
fid=fopen(reportPath,'w');assert(fid>=0,'oatof:Report','Cannot write query report');
closeReport=onCleanup(@() fclose(fid));fprintf(fid,'MODEL=%s\nCONTRACT=%s\nROWS=3038\nFIELD_SOLVES=0\nSTATUS=PASS\n',modelPath,contractPath);
end

function verifyGeometryAndDrive(model,geom,contract)
g=contract.geometry_mm;v=contract.electrodes_V;
% These are the actual producer's parameter links, not component defaults.
bindings={'x_accel_center',contract.coordinate_convention.accelerator_axis_x*1e-3; ...
    'z_accel_origin',g.accelerator_repeller_z*1e-3;'z_accel_grid1',g.accelerator_grid1_z*1e-3; ...
    'z_accel_grid2',g.accelerator_grid2_z*1e-3;'L_accel',g.L_accel*1e-3; ...
    'accel_shield_half',g.accelerator_exit_grid_half_width*1e-3; ...
    'accel_shield_wall',g.accelerator_shield_wall*1e-3;'bore_r',g.bore_r*1e-3; ...
    'ring_outer_r',g.ring_outer_r*1e-3;'flight_tube_r',g.flight_tube_r*1e-3; ...
    'flight_tube_wall',g.flight_tube_wall*1e-3;'L_flight',g.L_flight*1e-3; ...
    'L_refl',g.L_reflectron*1e-3;'V_repeller',v.repeller;'V_grid1',v.grid1; ...
    'V_mid',v.midgrid;'V_mirror',v.backplate; ...
    'N_rings1',contract.rings.stage1_count;'N_rings2',contract.rings.stage2_count};
for index=1:size(bindings,1)
    actual=model.param.evaluate(bindings{index,1});expected=bindings{index,2};
    % Existing cold-sync parameter comparison precision, unchanged.
    assert(abs(actual-expected)<=max(1e-10,abs(expected)*1e-8), ...
        'oatof:Parameter','Saved model parameter differs: %s',bindings{index,1});
end
assert(strcmp(char(geom.feature('flighttubewallO').getString('r')),'flight_tube_r+flight_tube_wall') && ...
    strcmp(char(geom.feature('flighttubewallH').getString('r')),'flight_tube_r'), ...
    'oatof:Geometry','Saved flight enclosure geometry is not parameter bound');
assert(strcmp(char(geom.feature('flighttubewallO').getString('h')), ...
    'L_flight+L_refl+ring_thickness+shield_axial_gap-(z_accel_origin-accel_repeller_thickness-accel_shield_back_extra-accel_shield_wall-endcap_gap)+2*flight_tube_wall') && ...
    contains(char(geom.feature('flighttubewall').label),'one-piece shell with both ends closed'), ...
    'oatof:Geometry','The saved reference must retain its closed enclosure');
sizeExpr=string(geom.feature('wp_grid2').geom.feature('r1').getStringArray('size'));
assert(isequal(sizeExpr,["2*accel_shield_half";"2*accel_shield_half"]) || ...
    isequal(sizeExpr,["2*accel_shield_half","2*accel_shield_half"]), ...
    'oatof:Geometry','Saved grid2 geometry is not parameter bound');
es=model.component('comp1').physics('es');
assert(es.isActive() && strcmp(char(es.selection.named),'sel_vac'),'oatof:Physics','Active electrostatics vacuum binding differs');
names={'repeller','grid1','grid2','entgrid','midgrid','backplate','detector','accelshield','flighttubewall'};
values=[v.repeller,v.grid1,v.grid2,0,v.midgrid,v.backplate,0,0,0];
for index=1:numel(names)
    feature=es.feature(['pot_' names{index}]);
    assert(feature.isActive() && strcmp(char(feature.selection.named),['selb_' names{index}]), ...
        'oatof:StaticDrive','Saved static-ON electrode selection differs');
    actual=model.param.evaluate(char(feature.getString('V0')));
    assert(abs(actual-values(index))<=max(1e-10,abs(values(index))*1e-8), ...
        'oatof:StaticDrive','Saved static-ON potential differs: %s',names{index});
end
for index=1:contract.rings.accelerator_count
    verifyPotential(es,model,sprintf('accelring_%d',index),v.grid1*(1-index/(contract.rings.accelerator_count+1)));
end
for index=1:contract.rings.stage1_count
    verifyPotential(es,model,sprintf('ring1_%d',index),index*v.midgrid/(contract.rings.stage1_count+1));
end
for index=1:contract.rings.stage2_count
    verifyPotential(es,model,sprintf('ring2_%d',index),v.midgrid+index*(v.backplate-v.midgrid)/(contract.rings.stage2_count+1));
end
verifyPotential(es,model,'wall',0,'selb_outerwall');
end

function verifyPotential(es,model,name,expected,selection)
if nargin<5, selection=['selb_' name]; end
feature=es.feature(['pot_' name]);
assert(feature.isActive() && strcmp(char(feature.selection.named),selection),'oatof:StaticDrive','Saved ring/wall selection differs');
actual=model.param.evaluate(char(feature.getString('V0')));
assert(abs(actual-expected)<=max(1e-10,abs(expected)*1e-8),'oatof:StaticDrive','Saved ring/wall voltage differs');
end

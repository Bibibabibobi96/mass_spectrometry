function result = export_corridor_scalar_field(model, geometry, authority, grid, outputDirectory)
%EXPORT_CORRIDOR_SCALAR_FIELD Export native FEM scalar V with strict conductor fill.
% Normalizes the successful 003000 export; mphinterp recover=off, ext=0.
% Binary transfer is private; the managed collector owns canonical HDF5.
arguments
    model
    geometry (1,1) struct
    authority (1,1) struct
    grid (1,1) struct
    outputDirectory (1,1) string
end
dataset = model.result.dataset(char(grid.dataset_tag));
assert(strcmp(char(dataset.getType()),'Solution') && ...
    strcmp(char(dataset.getString('solution')),char(grid.solution_tag)), ...
    'MRTOF:Dataset','Export requires the declared candidate solution dataset.');
voltages = double(authority.analyzer_electrode_voltages_v(:));
components = authority.component_voltages_v;
vacuum = mphgetselection(model.component('comp1').physics('es').selection);
assert(~isempty(vacuum.entities),'MRTOF:Vacuum','Empty electrostatic vacuum selection.');
dimensions = double(grid.dimensions(:).');
pitch = double(grid.pitch_mm(:));
origin = double(grid.origin_mm(:));
pointCount = prod(dimensions);
assert(numel(pitch)==3 && all(isfinite(pitch) & pitch>0) && ...
    pointCount==grid.point_count && all(dimensions>=2) && ...
    all(abs(origin.'+(dimensions-1).*pitch.'-grid.maximum_mm(:).')<1e-10), ...
    'MRTOF:ExportGrid','Scalar export grid is inconsistent.');
sampler = @(coordinates) mphinterp(model,'V','coord',[abs(coordinates(1,:));coordinates(2:3,:)], ...
    'dataset',char(grid.dataset_tag),'ext',0,'coorderr','off', ...
    'selection',vacuum.entities,'recover','off','unit','V');
fillMissing = @(coordinates) classify_corridor_conductor_voltage(coordinates, ...
    geometry,voltages,authority.assembly,components);
[potential,valid,finiteFEM,filledConductor,querySeconds] = ...
    sample_scalar_grid_blocks(grid,sampler,fillMissing);
writeTimer = tic;
writeWire(fullfile(outputDirectory,'potential.f64'),potential);
clear potential
writeWire(fullfile(outputDirectory,'validity.f64'),double(valid));
result = struct('status','success','field_qualification',false,'points',pointCount, ...
    'fem_valid',finiteFEM,'strict_conductor_filled',filledConductor, ...
    'remaining_invalid',pointCount-nnz(valid),'dimensions',dimensions, ...
    'origin_mm',origin.','pitch_mm',pitch.','field_units','V', ...
    'dataset_tag',char(grid.dataset_tag),'solution_tag',char(grid.solution_tag), ...
    'query_seconds',querySeconds,'write_seconds',toc(writeTimer), ...
    'x_mapping','V(x,y,z)=V(abs(x),y,z) from native half-domain FEM', ...
    'invalid_policy','Unknown vacuum points remain invalid; no zero-field fallback.', ...
    'field_scope','Same frozen C0 geometry, candidate P/S voltages; no convergence or flight qualification.');
end


function writeWire(path,values)
assert(~isfile(path),'MRTOF:OutputExists','Scalar wire already exists');
fid = fopen(path,'w','ieee-le');
assert(fid>=0,'MRTOF:EvidenceWrite','Cannot open scalar wire');
try
    assert(fwrite(fid,values,'double')==numel(values), ...
        'MRTOF:EvidenceWrite','Cannot write full scalar wire');
    status = fclose(fid); fid = -1;
    assert(status==0,'MRTOF:EvidenceWrite','Cannot close scalar wire');
catch errorInfo
    if fid>=0, fclose(fid); end
    rethrow(errorInfo)
end
end

function result = run_oatof_model(varargin)
%RUN_OATOF_MODEL Prepare geometry or electrostatics from an explicit contract.
% Supply GeometryOnly=true or FieldDesignOnly=true with the intended inputs.
arguments (Repeating)
    varargin
end
result = oatof_execute_model("prepare_only", varargin{:});
end

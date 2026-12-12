"""Native COMSOL resources for the Ei unsolved model."""

from .model_execution import UnsolvedModelSpec

NATIVE_MODEL = UnsolvedModelSpec(run_label="ei-model",
    matlab_resources=("ms_stage1_ei_source.m", "load_ei_source_contract.m", "comsolstartup.m",
        "verify_ei_source_model.m", "verify_ei_source_parameter_bindings.m", "ei_source_unit_text.m"),
    build_function="ms_stage1_ei_source", verify_function="verify_ei_source_model",
    model_relative_paths=("comsol/MS_Stage1_EISource_ei_prepared_model__build_only.mph",),
    build_extra_arguments=("ei_prepared_model",))

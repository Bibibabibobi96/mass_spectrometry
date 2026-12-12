"""Native COMSOL resources for the Wehnelt unsolved model."""

from .model_execution import UnsolvedModelSpec

NATIVE_MODEL = UnsolvedModelSpec(run_label="wehnelt-model",
    matlab_resources=("build_wehnelt_model.m", "phase1_geometry_coil_transverse.m",
        "phase2_electrostatics_coil_transverse.m", "phase4_thermal_emission_coil_transverse.m",
        "load_wehnelt_contract.m", "apply_wehnelt_contract_parameters.m",
        "wehnelt_contract_parameter_bindings.m", "verify_wehnelt_contract_parameters.m",
        "verify_wehnelt_model.m", "comsolstartup.m"),
    build_function="build_wehnelt_model", verify_function="verify_wehnelt_model",
    model_relative_paths=("comsol/ElectronGun_CoilT.mph", "comsol/ElectronGun_CoilT_ES.mph",
        "comsol/transverse_helical_filament_wehnelt_electron_gun__model.mph"))

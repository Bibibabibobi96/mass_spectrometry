"""Submit independent domain calculations through their existing owners."""
from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .reference_trace import ReferenceFieldReference, ReferenceFieldRequest, ReferenceTraceRequest
    from msplatform.inputs.native_trace_request import NativeTraceRequest
    from msplatform.inputs.ion_processor_records import IonProcessorRecordedAnalysisRequest
    from msplatform.inputs.mr_condition_grid import MrConditionGridRequest
    from msplatform.inputs.ip_extraction_response import IonProcessorExtractionResponseRequest
    from msplatform.inputs.ip_prism_aperture import RecordedPrismApertureRequest
    from msplatform.inputs.ip_prism_distance_observations import RecordedPrismDistanceObservationsRequest
    from msplatform.inputs.ip_prism_recorded import RecordedPrismFocusRequest
    from msplatform.inputs.ip_prism_replay import PrismReplayAssemblyRequest
    from msplatform.inputs.ip_geometry_comparison import IonProcessorGeometryComparisonRequest
    from msplatform.inputs.ip_gui_replay import IonProcessorGuiFinalizeRequest, IonProcessorGuiPrepareRequest
    from msplatform.inputs.oa_export_comparison import OaAxisFieldComparisonRequest, OaTrajectoryComparisonRequest
    from msplatform.inputs.oa_grid_phase import OaGridPhaseRequest
    from msplatform.inputs.oa_transverse_field import TransverseFieldRequest
    from msplatform.inputs.oa_connector_residual import OaConnectorResidualPairRequest, OaConnectorResidualTripletRequest
    from msplatform.inputs.oa_focus_request import FocusFlightRequest
    from msplatform.inputs.oa_ideal_design import OaThreeZoneSearchRequest, OaThreeZoneRobustnessRequest
    from msplatform.inputs.oa_ideal_source import OaIdealSourceRequest
    from msplatform.inputs.oa_longitudinal_closure import OaAxialIdealClosureRequest, OaLongitudinalClosureRequest
    from msplatform.inputs.oa_mr import OaMrContinuousFlightRequest
    from msplatform.inputs.oa_peak_comparison import OaPeakComparisonRequest
    from msplatform.inputs.oa_peak_single import OaPeakSingleRequest, OaPeakSimionRecordingRequest
    from msplatform.inputs.oa_truncation import OaTruncationRequest
    from msplatform.inputs.oa_saved_axis_field import OaSavedAxisFieldRequest, OaSavedVectorFieldRequest
    from msplatform.inputs.oa_saved_transverse_field import OaSavedTransverseFieldRequest
    from msplatform.inputs.oa_saved_trajectory import OaSavedTrajectoryRequest
    from msplatform.inputs.oa_source_assessment import (
        OaAxialFocusabilityRequest, OaRealFieldSelectionRequest, OaSourceAssessmentRequest, OaSourceConditionComparisonRequest,
    )
    from msplatform.inputs.oa_three_zone_oracle import OaThreeZoneOracleRequest
    from msplatform.inputs.oa_three_zone_response import OaThreeZoneResponseRequest
    from msplatform.inputs.oa_two_zone_benchmark import OaTwoZoneBenchmarkRequest
    from msplatform.inputs.oa_working_point import OaWorkingPointComparisonRequest
    from msplatform.inputs.sds_collision_source import SDSCollisionSourceRequest
    from msplatform.inputs.sds_preparation import C0InputPreparationRequest, SDSUniformInputPreparationRequest
    from msplatform.results.artifacts import OpenedArtifact
    from .cad import CadExportRequest, CadInspectionRequest
    from .gas_flow import GasFlowRequest
    from .ion_processor import IonProcessorNativeRequest, IonProcessorWholeUnitReplayRequest
    from msplatform.inputs.mr_operations import (
        BunchPulseScheduleRequest, ExactKOperatingPointRequest, FixedGridVoltageCorrectionRequest,
        MirrorFamilyRequest, MirrorResponseBasisRequest, MrNativeFamilyRequest, MrOperatingPointRequest,
        SampledMirrorVoltageScreenRequest, StripeOperatingSeedRequest, TimestepConvergenceRequest,
    )
    from .oa_focus import FocusAdjustmentStepRequest, FocusTraceAnalysisRequest
    from .oa_acceptance import TransportAcceptanceRequest
    from .oa_design import OaDesignProduct, OaDesignRequest
    from msplatform.inputs.oa_detector_analysis import DetectorAnalysisRequest
    from .oa_mr_timing import OaMrTimingDiagnosticsRequest
    from msplatform.inputs.oa_simion_detector import SimionDetectorAnalysisRequest
    from msplatform.inputs.oa_simion_inputs import SimionInputsRequest
    from .oa_two_zone_comsol import OaTwoZoneComsolRequest
    from .oa_two_zone_simion import OaTwoZoneSimionEvaluationRequest
    from .paired_static_field import PairedStaticFieldRequest
    from .paired_accelerator_pulse import PairedAcceleratorPulseRequest
    from msplatform.inputs.rf_mass_filter_l1 import IdealRFMassFilterAnalysisRequest, IdealRFMassFilterRequest
    from msplatform.inputs.rf_interface_assessment import RFInterfaceAssessmentRequest
    from msplatform.inputs.rf_phase_diagnostics import RFPhaseDiagnosticsRequest
    from msplatform.inputs.rf_recorded_comparison import (
        RFMassResponseComparisonRequest, RFNumericalConvergenceRequest, RFRecordedComparisonRequest,
    )
    from msplatform.inputs.rf_analytic_transport import RFIdealTransportRequest, RFRoundRodTransportRequest
    from msplatform.inputs.rf_round_rod_field import RoundRodFieldRequest
    from .reflectron_compensation import ReflectronComparisonRequest, ReflectronCompensationRequest
    from msplatform.inputs.rf_transport import FiniteRFTransportRequest, RFInterfaceTransportRequest, RFMassFilterRequest
    from .simion_layout_registration import SimionLayoutPlaceholderRequest, SimionLayoutRegistrationRequest
    from .trajectory_analysis import TrajectoryAnalysisRequest, TrajectoryComparisonRequest
    from .wehnelt_model import WehneltBuildRequest


def __getattr__(name: str) -> Any:
    """Keep the reference exports lazy so CAD does not load tracing dependencies."""
    if name in {"ReferenceFieldReference", "ReferenceFieldRequest", "ReferenceTraceRequest",
                "prepare_reference_field", "run_reference_trace"}:
        from . import reference_trace

        return getattr(reference_trace, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def calculate(request: OaDesignRequest | ReferenceTraceRequest | ReferenceFieldRequest
                       | TransportAcceptanceRequest | SimionInputsRequest | NativeTraceRequest
                       | GasFlowRequest | SDSCollisionSourceRequest | DetectorAnalysisRequest | WehneltBuildRequest
                       | C0InputPreparationRequest | SDSUniformInputPreparationRequest
                       | CadExportRequest | CadInspectionRequest | SimionDetectorAnalysisRequest
                       | PairedStaticFieldRequest | PairedAcceleratorPulseRequest
                       | TrajectoryAnalysisRequest | TrajectoryComparisonRequest
                       | OaTwoZoneComsolRequest | OaTwoZoneSimionEvaluationRequest
                       | MirrorFamilyRequest | MirrorResponseBasisRequest | SampledMirrorVoltageScreenRequest | MrOperatingPointRequest
                       | ExactKOperatingPointRequest | StripeOperatingSeedRequest
                       | FixedGridVoltageCorrectionRequest | TimestepConvergenceRequest
                       | BunchPulseScheduleRequest | MrConditionGridRequest | MrNativeFamilyRequest
                       | SimionLayoutRegistrationRequest | SimionLayoutPlaceholderRequest | OaMrContinuousFlightRequest
                       | FiniteRFTransportRequest | RFInterfaceTransportRequest | RFMassFilterRequest
                       | RFPhaseDiagnosticsRequest | RFInterfaceAssessmentRequest | RFRecordedComparisonRequest | RFNumericalConvergenceRequest | RFMassResponseComparisonRequest
                       | RFIdealTransportRequest | RFRoundRodTransportRequest | RoundRodFieldRequest
                       | IdealRFMassFilterRequest | IdealRFMassFilterAnalysisRequest
                       | IonProcessorNativeRequest | IonProcessorRecordedAnalysisRequest | IonProcessorWholeUnitReplayRequest
                       | IonProcessorGuiPrepareRequest | IonProcessorGuiFinalizeRequest | IonProcessorGeometryComparisonRequest
                       | IonProcessorExtractionResponseRequest | RecordedPrismFocusRequest | RecordedPrismApertureRequest
                       | PrismReplayAssemblyRequest | RecordedPrismDistanceObservationsRequest
                       | OaIdealSourceRequest | OaThreeZoneOracleRequest | OaTwoZoneBenchmarkRequest
                       | OaThreeZoneResponseRequest | OaThreeZoneSearchRequest | OaThreeZoneRobustnessRequest
                       | OaAxisFieldComparisonRequest | OaTrajectoryComparisonRequest | OaPeakComparisonRequest
                       | OaGridPhaseRequest | TransverseFieldRequest
                       | OaLongitudinalClosureRequest | OaAxialIdealClosureRequest
                       | OaPeakSingleRequest | OaPeakSimionRecordingRequest
                       | OaTruncationRequest
                       | OaAxialFocusabilityRequest | OaRealFieldSelectionRequest | OaSourceAssessmentRequest | OaSourceConditionComparisonRequest
                       | OaWorkingPointComparisonRequest
                       | OaSavedTransverseFieldRequest | OaSavedTrajectoryRequest | OaSavedAxisFieldRequest | OaSavedVectorFieldRequest
                       | OaConnectorResidualPairRequest | OaConnectorResidualTripletRequest
                       | OaMrTimingDiagnosticsRequest | FocusFlightRequest | FocusTraceAnalysisRequest | FocusAdjustmentStepRequest
                       | ReflectronCompensationRequest | ReflectronComparisonRequest,
              **execution_options: Any) -> OaDesignProduct | ReferenceFieldReference | OpenedArtifact | dict:
    """Run a domain request without a research container or study directory."""
    from .cad import CadExportRequest, CadInspectionRequest, inspect_cad, run_cad_export
    if isinstance(request, CadExportRequest):
        return run_cad_export(request, **execution_options)
    if isinstance(request, CadInspectionRequest):
        if execution_options:
            raise TypeError("independent CAD inspection takes no execution options")
        return inspect_cad(request)
    from msplatform.inputs.oa_grid_phase import OaGridPhaseRequest
    if isinstance(request, OaGridPhaseRequest):
        from msplatform.applications.oa_accelerator_field import calculate_grid_phase
        return calculate_grid_phase(request, **execution_options)
    from msplatform.inputs.oa_transverse_field import TransverseFieldRequest
    if isinstance(request, TransverseFieldRequest):
        from msplatform.applications.oa_accelerator_field import calculate_transverse_field
        return calculate_transverse_field(request, **execution_options)
    from .reference_trace import (ReferenceFieldRequest, ReferenceTraceRequest,
                                  prepare_reference_field, run_reference_trace)
    if isinstance(request, ReferenceTraceRequest):
        return run_reference_trace(request, **execution_options)
    if isinstance(request, ReferenceFieldRequest):
        return prepare_reference_field(request, **execution_options)
    from msplatform.inputs.oa_saved_axis_field import OaSavedAxisFieldRequest, OaSavedVectorFieldRequest
    if isinstance(request, OaSavedAxisFieldRequest):
        from msplatform.applications.oa_saved_axis_field import sample_saved_axis_field

        return sample_saved_axis_field(request, **execution_options)
    if isinstance(request, OaSavedVectorFieldRequest):
        from msplatform.applications.oa_saved_vector_field import observe_saved_vector_fields

        return observe_saved_vector_fields(request, **execution_options)
    from msplatform.inputs.oa_saved_trajectory import OaSavedTrajectoryRequest
    if isinstance(request, OaSavedTrajectoryRequest):
        from msplatform.applications.oa_saved_trajectory import extract_saved_trajectory
        return extract_saved_trajectory(request, **execution_options)
    from msplatform.inputs.oa_saved_transverse_field import OaSavedTransverseFieldRequest
    if isinstance(request, OaSavedTransverseFieldRequest):
        from msplatform.applications.oa_saved_transverse_field import sample_saved_transverse_field

        return sample_saved_transverse_field(request, **execution_options)
    from msplatform.inputs.oa_working_point import OaWorkingPointComparisonRequest
    if isinstance(request, OaWorkingPointComparisonRequest):
        from msplatform.applications.oa_recorded_working_point import compare_recorded_working_points

        return compare_recorded_working_points(request, **execution_options)
    from msplatform.inputs.oa_connector_residual import OaConnectorResidualPairRequest, OaConnectorResidualTripletRequest
    if isinstance(request, OaConnectorResidualPairRequest):
        from msplatform.applications.oa_connector_residual import compare_recorded_connector_pair

        return compare_recorded_connector_pair(request, **execution_options)
    if isinstance(request, OaConnectorResidualTripletRequest):
        from msplatform.applications.oa_connector_residual import compare_recorded_connector_triplet

        return compare_recorded_connector_triplet(request, **execution_options)
    from msplatform.inputs.oa_source_assessment import (
        OaAxialFocusabilityRequest, OaRealFieldSelectionRequest, OaSourceAssessmentRequest, OaSourceConditionComparisonRequest,
    )
    if isinstance(request, (OaAxialFocusabilityRequest, OaRealFieldSelectionRequest,
                            OaSourceAssessmentRequest, OaSourceConditionComparisonRequest)):
        from msplatform.applications import oa_source_assessment

        if isinstance(request, OaAxialFocusabilityRequest):
            return oa_source_assessment.evaluate_recorded_focusability(request, **execution_options)
        if isinstance(request, OaRealFieldSelectionRequest):
            return oa_source_assessment.select_recorded_field_controls(request, **execution_options)
        if isinstance(request, OaSourceAssessmentRequest):
            return oa_source_assessment.assess_source(request, **execution_options)
        return oa_source_assessment.compare_source_conditions(request, **execution_options)
    from msplatform.inputs.mr_condition_grid import MrConditionGridRequest
    if isinstance(request, MrConditionGridRequest):
        from msplatform.applications.mr_condition_grid import run_condition_grid

        return run_condition_grid(request, **execution_options)
    from msplatform.inputs.mr_operations import MrNativeFamilyRequest
    if isinstance(request, MrNativeFamilyRequest):
        from msplatform.applications.mr_native_family import prepare_native_family

        return prepare_native_family(request, **execution_options)
    from .trajectory_analysis import (
        TrajectoryAnalysisRequest, TrajectoryComparisonRequest,
        calculate_trajectory_analysis, calculate_trajectory_comparison,
    )
    if isinstance(request, (TrajectoryAnalysisRequest, TrajectoryComparisonRequest)) and execution_options:
        raise TypeError("published trajectory analysis takes no execution options")
    if isinstance(request, TrajectoryAnalysisRequest):
        return calculate_trajectory_analysis(request)
    if isinstance(request, TrajectoryComparisonRequest):
        return calculate_trajectory_comparison(request)
    from .gas_flow import GasFlowRequest, calculate_gas_flow
    if isinstance(request, GasFlowRequest):
        return calculate_gas_flow(request, **execution_options)
    from msplatform.inputs.sds_collision_source import SDSCollisionSourceRequest
    if isinstance(request, SDSCollisionSourceRequest):
        from msplatform.applications.sds_collision_source import convert_sds_collision_source
        return convert_sds_collision_source(request, **execution_options)
    from msplatform.inputs.sds_preparation import C0InputPreparationRequest, SDSUniformInputPreparationRequest
    if isinstance(request, C0InputPreparationRequest):
        from msplatform.applications.sds_preparation import prepare_collisionless_inputs
        return prepare_collisionless_inputs(request, **execution_options)
    if isinstance(request, SDSUniformInputPreparationRequest):
        from msplatform.applications.sds_preparation import prepare_uniform_inputs
        return prepare_uniform_inputs(request, **execution_options)
    from .wehnelt_model import WehneltBuildRequest, calculate_wehnelt_model
    if isinstance(request, WehneltBuildRequest):
        return calculate_wehnelt_model(request, **execution_options)
    from .paired_static_field import PairedStaticFieldRequest, calculate_paired_static_field
    if isinstance(request, PairedStaticFieldRequest):
        return calculate_paired_static_field(request, **execution_options)
    from .paired_accelerator_pulse import PairedAcceleratorPulseRequest, calculate_paired_accelerator_pulse
    if isinstance(request, PairedAcceleratorPulseRequest):
        return calculate_paired_accelerator_pulse(request, **execution_options)
    from .reflectron_compensation import (
        ReflectronComparisonRequest, ReflectronCompensationRequest,
        compare_reflectron_compensation, prepare_reflectron_compensation,
    )
    if isinstance(request, ReflectronCompensationRequest):
        return prepare_reflectron_compensation(request, **execution_options)
    if isinstance(request, ReflectronComparisonRequest):
        return compare_reflectron_compensation(request, **execution_options)
    from .simion_layout_registration import (
        SimionLayoutPlaceholderRequest, SimionLayoutRegistrationRequest,
        prepare_simion_layout_placeholders, register_simion_layout,
    )
    if isinstance(request, SimionLayoutRegistrationRequest):
        return register_simion_layout(request, **execution_options)
    if isinstance(request, SimionLayoutPlaceholderRequest):
        return prepare_simion_layout_placeholders(request, **execution_options)
    from msplatform.inputs.ip_gui_replay import IonProcessorGuiFinalizeRequest, IonProcessorGuiPrepareRequest
    if isinstance(request, IonProcessorGuiPrepareRequest):
        from msplatform.applications.ip_gui_replay import prepare_gui_replay
        return prepare_gui_replay(request, **execution_options)
    if isinstance(request, IonProcessorGuiFinalizeRequest):
        from msplatform.applications.ip_gui_replay import finalize_gui_replay
        return finalize_gui_replay(request, **execution_options)
    from .ion_processor import IonProcessorNativeRequest, IonProcessorWholeUnitReplayRequest
    from msplatform.inputs.ion_processor_records import IonProcessorRecordedAnalysisRequest
    if isinstance(request, IonProcessorNativeRequest):
        from msplatform.applications.ion_processor import evaluate_ion_processor
        return evaluate_ion_processor(request, **execution_options)
    if isinstance(request, IonProcessorWholeUnitReplayRequest):
        from msplatform.applications.ion_processor import replay_whole_units
        return replay_whole_units(request, **execution_options)
    if isinstance(request, IonProcessorRecordedAnalysisRequest):
        from msplatform.applications.ip_population_analysis import analyze_recorded_population
        return analyze_recorded_population(request, **execution_options)
    from msplatform.inputs.ip_geometry_comparison import IonProcessorGeometryComparisonRequest
    if isinstance(request, IonProcessorGeometryComparisonRequest):
        from msplatform.applications.ip_geometry_comparison import compare_ion_processor_geometry
        return compare_ion_processor_geometry(request, **execution_options)
    from msplatform.inputs.ip_extraction_response import IonProcessorExtractionResponseRequest
    if isinstance(request, IonProcessorExtractionResponseRequest):
        from msplatform.applications.ip_recorded_comparison import calculate_extraction_response
        return calculate_extraction_response(request, **execution_options)
    from msplatform.inputs.ip_prism_recorded import RecordedPrismFocusRequest
    if isinstance(request, RecordedPrismFocusRequest):
        from msplatform.applications.ip_prism_recorded_focus import analyze_recorded_focus

        return analyze_recorded_focus(request, **execution_options)
    from msplatform.inputs.ip_prism_aperture import RecordedPrismApertureRequest
    if isinstance(request, RecordedPrismApertureRequest):
        from msplatform.applications.ip_prism_recorded_aperture import analyze_recorded_aperture

        return analyze_recorded_aperture(request, **execution_options)
    from msplatform.inputs.ip_prism_replay import PrismReplayAssemblyRequest
    if isinstance(request, PrismReplayAssemblyRequest):
        from msplatform.applications.ip_prism_replay import assemble_prism_replay

        return assemble_prism_replay(request, **execution_options)
    from msplatform.inputs.ip_prism_distance_observations import RecordedPrismDistanceObservationsRequest
    if isinstance(request, RecordedPrismDistanceObservationsRequest):
        from msplatform.applications.ip_prism_distance_observations import analyze_recorded_distance_observations

        return analyze_recorded_distance_observations(request, **execution_options)
    from msplatform.inputs.rf_transport import FiniteRFTransportRequest, RFInterfaceTransportRequest, RFMassFilterRequest
    from .rf_transport import (
        calculate_finite_rf_transport, calculate_rf_interface_transport, calculate_rf_mass_filter,
    )
    if isinstance(request, FiniteRFTransportRequest):
        return calculate_finite_rf_transport(request, **execution_options)
    if isinstance(request, RFInterfaceTransportRequest):
        return calculate_rf_interface_transport(request, **execution_options)
    if isinstance(request, RFMassFilterRequest):
        return calculate_rf_mass_filter(request, **execution_options)
    from msplatform.inputs.rf_round_rod_field import RoundRodFieldRequest
    if isinstance(request, RoundRodFieldRequest):
        from msplatform.applications.rf_round_rod_field import solve_round_rod_field

        return solve_round_rod_field(request, **execution_options)
    from msplatform.inputs.rf_analytic_transport import RFIdealTransportRequest, RFRoundRodTransportRequest
    if isinstance(request, RFIdealTransportRequest):
        from msplatform.applications.rf_analytic_transport import run_ideal_transport
        return run_ideal_transport(design_profile_id=request.design_profile_id, **execution_options)
    if isinstance(request, RFRoundRodTransportRequest):
        from msplatform.applications.rf_analytic_transport import run_round_rod_transport
        return run_round_rod_transport(design_profile_id=request.design_profile_id,
                                       field_screen_manifest=request.field_screen_manifest, **execution_options)
    from msplatform.inputs.rf_mass_filter_l1 import IdealRFMassFilterAnalysisRequest, IdealRFMassFilterRequest
    from .rf_mass_filter_l1 import calculate_ideal_rf_mass_filter, calculate_ideal_rf_mass_filter_analysis
    if isinstance(request, IdealRFMassFilterRequest):
        return calculate_ideal_rf_mass_filter(request, **execution_options)
    if isinstance(request, IdealRFMassFilterAnalysisRequest):
        return calculate_ideal_rf_mass_filter_analysis(request, **execution_options)
    from msplatform.inputs.mr_operations import (
        BunchPulseScheduleRequest, ExactKOperatingPointRequest, FixedGridVoltageCorrectionRequest,
        MirrorFamilyRequest, MirrorNativeDiagnosticsRequest, MirrorResponseBasisRequest, MrOperatingPointRequest,
        SampledMirrorVoltageScreenRequest,
        StripeOperatingSeedRequest, TimestepConvergenceRequest,
    )
    if type(request) is MrOperatingPointRequest:
        from msplatform.applications.mr_operating_point import run_native_operating_point

        point = run_native_operating_point(request, **execution_options)
        return {"run_id": point.run_id, "step": point.step.value, "previous_run_id": point.previous_run_id}
    if type(request) is MirrorResponseBasisRequest:
        from msplatform.applications.mr_field_execution import run_mirror_response_basis
        return run_mirror_response_basis(request, **execution_options)
    if type(request) is MirrorNativeDiagnosticsRequest:
        from msplatform.applications.mr_mirror_diagnostic import run_native_diagnostics
        return run_native_diagnostics(request, **execution_options)
    if type(request) in (MirrorFamilyRequest, SampledMirrorVoltageScreenRequest,
                         ExactKOperatingPointRequest, StripeOperatingSeedRequest,
                         FixedGridVoltageCorrectionRequest, TimestepConvergenceRequest, BunchPulseScheduleRequest):
        from msplatform.applications import mr_analysis
        operations = {
            MirrorFamilyRequest: mr_analysis.mirror_family,
            SampledMirrorVoltageScreenRequest: mr_analysis.sampled_mirror_voltage_screen,
            ExactKOperatingPointRequest: mr_analysis.exact_k_operating_point,
            StripeOperatingSeedRequest: mr_analysis.stripe_operating_seed,
            FixedGridVoltageCorrectionRequest: mr_analysis.fixed_grid_voltage_correction,
            TimestepConvergenceRequest: mr_analysis.timestep_convergence,
            BunchPulseScheduleRequest: mr_analysis.bunch_pulse_schedule,
        }
        return operations[type(request)](request, **execution_options)
    from .oa_two_zone_comsol import OaTwoZoneComsolRequest
    if isinstance(request, OaTwoZoneComsolRequest):
        from msplatform.applications.oa_two_zone_comsol import solve_two_zone_model
        return solve_two_zone_model(request, **execution_options)
    from msplatform.inputs.oa_three_zone_oracle import OaThreeZoneOracleRequest
    if isinstance(request, OaThreeZoneOracleRequest):
        from msplatform.applications.oa_three_zone_oracle import evaluate_three_zone_oracle
        return evaluate_three_zone_oracle(request, **execution_options)
    from msplatform.inputs.oa_two_zone_benchmark import OaTwoZoneBenchmarkRequest
    if isinstance(request, OaTwoZoneBenchmarkRequest):
        from msplatform.applications.oa_two_zone_benchmark import evaluate_two_zone_benchmark
        return evaluate_two_zone_benchmark(request, **execution_options)
    from msplatform.inputs.oa_three_zone_response import OaThreeZoneResponseRequest
    if isinstance(request, OaThreeZoneResponseRequest):
        from msplatform.applications.oa_three_zone_response import evaluate_three_zone_response
        return evaluate_three_zone_response(request, **execution_options)
    from msplatform.inputs.oa_ideal_design import OaThreeZoneSearchRequest, OaThreeZoneRobustnessRequest
    if isinstance(request, OaThreeZoneSearchRequest):
        from msplatform.applications.oa_three_zone_search import evaluate_three_zone_search
        return evaluate_three_zone_search(request, **execution_options)
    if isinstance(request, OaThreeZoneRobustnessRequest):
        from msplatform.applications.oa_three_zone_robustness import evaluate_three_zone_robustness
        return evaluate_three_zone_robustness(request, **execution_options)
    from msplatform.inputs.oa_ideal_source import OaIdealSourceRequest
    if isinstance(request, OaIdealSourceRequest):
        from msplatform.applications.oa_ideal_source import execute
        return execute(request.config_path, input_root=request.input_root, seed=request.seed,
                       receipt_root=request.receipt_root, **execution_options)
    from msplatform.inputs.oa_mr import OaMrContinuousFlightRequest
    if isinstance(request, OaMrContinuousFlightRequest):
        from msplatform.applications.oa_mr import execute
        return execute(request, **execution_options)
    from .oa_mr_timing import OaMrTimingDiagnosticsRequest, diagnose_timing
    if isinstance(request, OaMrTimingDiagnosticsRequest):
        if execution_options:
            raise TypeError("recorded OA–MR timing analysis takes no execution options")
        return diagnose_timing(request)
    from .oa_two_zone_simion import OaTwoZoneSimionEvaluationRequest
    if isinstance(request, OaTwoZoneSimionEvaluationRequest):
        if type(request) is not OaTwoZoneSimionEvaluationRequest:
            raise TypeError("expected OaTwoZoneSimionEvaluationRequest")
        from msplatform.applications.oa_two_zone_simion import evaluate_two_zone_simion
        return evaluate_two_zone_simion(request, **execution_options)
    from msplatform.inputs.oa_simion_inputs import SimionInputsRequest
    if isinstance(request, SimionInputsRequest):
        from msplatform.applications.oa_simion_inputs import prepare_simion_inputs
        return prepare_simion_inputs(request, **execution_options)
    from .oa_ideal_grid import NativeIdealGridCheckRequest, check_native_ideal_grid
    if isinstance(request, NativeIdealGridCheckRequest):
        return check_native_ideal_grid(request, **execution_options)
    from .oa_field_diagnostics import (
        OaFieldSweepRequest, OaIdealFieldMatrixRequest, run_oa_field_sweep, run_oa_ideal_field_matrix,
    )
    if isinstance(request, OaFieldSweepRequest):
        return run_oa_field_sweep(request, **execution_options)
    if isinstance(request, OaIdealFieldMatrixRequest):
        return run_oa_ideal_field_matrix(request, **execution_options)
    from msplatform.inputs.oa_focus_request import FocusFlightRequest
    from .oa_focus import (
        FocusAdjustmentRequest, FocusControllerRequest, FocusDesignRequest, FocusFieldContrastRequest,
        FocusMrHandoffRequest, FocusAdjustmentStepRequest, FocusTraceAnalysisRequest,
        calculate_focus_design, calculate_focus_adjustment_step, calculate_focus_trace_analysis,
    )
    if isinstance(request, FocusDesignRequest):
        if execution_options:
            raise TypeError("focus design does not accept execution options")
        return calculate_focus_design(request)
    if isinstance(request, (FocusControllerRequest, FocusFlightRequest, FocusAdjustmentRequest,
                            FocusFieldContrastRequest, FocusMrHandoffRequest)):
        from msplatform.applications.oa_focus_submission import execute_focus_request

        return execute_focus_request(request, **execution_options)
    if isinstance(request, FocusTraceAnalysisRequest):
        return calculate_focus_trace_analysis(request, **execution_options)
    if isinstance(request, FocusAdjustmentStepRequest):
        return calculate_focus_adjustment_step(request, **execution_options)
    from .oa_field_reanalysis import (
        OaFieldSweepReanalysisRequest, OaIdealFieldMatrixReanalysisRequest,
        reanalyze_oa_field_sweep, reanalyze_oa_ideal_field_matrix,
    )
    if isinstance(request, OaFieldSweepReanalysisRequest):
        return reanalyze_oa_field_sweep(request, **execution_options)
    if isinstance(request, OaIdealFieldMatrixReanalysisRequest):
        return reanalyze_oa_ideal_field_matrix(request, **execution_options)
    from .oa_cross_solver_reanalysis import OaCrossSolverReanalysisRequest, reanalyze_oa_cross_solver
    if isinstance(request, OaCrossSolverReanalysisRequest):
        return reanalyze_oa_cross_solver(request, **execution_options)
    from msplatform.inputs.oa_export_comparison import OaAxisFieldComparisonRequest, OaTrajectoryComparisonRequest
    if isinstance(request, OaAxisFieldComparisonRequest):
        from msplatform.applications.oa_cross_solver_reanalysis import compare_field_profiles
        return compare_field_profiles(request, **execution_options)
    if isinstance(request, OaTrajectoryComparisonRequest):
        from msplatform.applications.oa_cross_solver_reanalysis import compare_particle_trajectories
        return compare_particle_trajectories(request, **execution_options)
    from msplatform.inputs.oa_longitudinal_closure import OaAxialIdealClosureRequest, OaLongitudinalClosureRequest
    if isinstance(request, OaAxialIdealClosureRequest):
        if execution_options:
            raise TypeError("OA axial ideal closure takes no execution options")
        from msplatform.applications.oa_longitudinal_theory import analyze_axial_ideal_closure

        return analyze_axial_ideal_closure(request.contract, output=request.output)
    if isinstance(request, OaLongitudinalClosureRequest):
        from msplatform.applications.oa_longitudinal_closure import calculate_longitudinal_closure
        return calculate_longitudinal_closure(request, **execution_options)
    from msplatform.inputs.oa_peak_comparison import OaPeakComparisonRequest
    if isinstance(request, OaPeakComparisonRequest):
        from msplatform.applications.oa_peak_analysis import calculate_peak_comparison
        return calculate_peak_comparison(request, **execution_options)
    from msplatform.inputs.oa_peak_single import OaPeakSingleRequest, OaPeakSimionRecordingRequest
    if isinstance(request, OaPeakSimionRecordingRequest):
        from msplatform.applications.oa_peak_analysis import calculate_peak_recording
        return calculate_peak_recording(request, **execution_options)
    if isinstance(request, OaPeakSingleRequest):
        from msplatform.applications.oa_peak_analysis import calculate_peak_single
        return calculate_peak_single(request, **execution_options)
    from msplatform.inputs.oa_truncation import OaTruncationRequest
    if isinstance(request, OaTruncationRequest):
        from msplatform.applications.oa_truncation import calculate_truncation
        return calculate_truncation(request, **execution_options)
    from msplatform.inputs.rf_phase_diagnostics import RFPhaseDiagnosticsRequest
    if isinstance(request, RFPhaseDiagnosticsRequest):
        from msplatform.applications.rf_phase_diagnostics import diagnose_phase
        return diagnose_phase(request, **execution_options)
    from msplatform.inputs.rf_recorded_comparison import (
        RFMassResponseComparisonRequest, RFNumericalConvergenceRequest, RFRecordedComparisonRequest,
    )
    if isinstance(request, RFNumericalConvergenceRequest):
        from msplatform.applications.rf_numerical_convergence import run_numerical_convergence

        return run_numerical_convergence(request.solver, request.baseline_manifest,
                                         request.refined_manifest, **execution_options)
    if isinstance(request, RFMassResponseComparisonRequest):
        from msplatform.applications.rf_response_comparison import run_response_comparison

        return run_response_comparison(request.comsol_manifest, request.simion_manifest,
                                       request.l1_manifest, **execution_options)
    if isinstance(request, RFRecordedComparisonRequest):
        from msplatform.applications.rf_comparison_admission import execute_recorded_comparison
        return execute_recorded_comparison(request, **execution_options)
    from msplatform.inputs.rf_interface_assessment import RFInterfaceAssessmentRequest
    if isinstance(request, RFInterfaceAssessmentRequest):
        from msplatform.applications.rf_interface_assessment import assess_integration
        return assess_integration(request, **execution_options)
    from msplatform.inputs.oa_detector_analysis import DetectorAnalysisRequest
    if isinstance(request, DetectorAnalysisRequest):
        if execution_options:
            raise TypeError("independent detector analysis takes no execution options")
        from msplatform.applications.oa_detector_analysis import analyze_detector_events
        return analyze_detector_events(request)
    from msplatform.inputs.oa_simion_detector import SimionDetectorAnalysisRequest
    if isinstance(request, SimionDetectorAnalysisRequest):
        if execution_options:
            raise TypeError("independent detector analysis takes no execution options")
        from msplatform.applications.oa_recorded_census import analyze_simion_census
        return analyze_simion_census(request)
    from msplatform.inputs.native_trace_request import NativeTraceRequest
    if isinstance(request, NativeTraceRequest):
        from msplatform.applications.native_tracing import run_native_trace
        return run_native_trace(request, **execution_options)
    from .oa_design import OaDesignRequest, compile_oa_design
    from .oa_acceptance import TransportAcceptanceRequest, assess_transport_files
    if isinstance(request, (OaDesignRequest, TransportAcceptanceRequest)) and execution_options:
        raise TypeError("independent OA calculations take no execution options")
    if isinstance(request, OaDesignRequest):
        return compile_oa_design(request)
    if isinstance(request, TransportAcceptanceRequest):
        return assess_transport_files(request)
    raise TypeError(f"unsupported calculation request: {type(request).__name__}")


def preview_oa_ideal_source(request: OaIdealSourceRequest) -> dict | list[dict]:
    """Admit and plan the selected ideal OA source calculation without execution."""
    from msplatform.applications.oa_ideal_case import build_case_plan
    from msplatform.applications.oa_ideal_source import resolve_author_inputs
    from msplatform.inputs.oa_ideal_source import OaIdealSourceRequest

    if not isinstance(request, OaIdealSourceRequest):
        raise TypeError("expected OaIdealSourceRequest")
    config, _ = resolve_author_inputs(request.config_path, input_root=request.input_root,
                                     receipt_root=request.receipt_root)
    if config["role"] == "ideal_source_comparison":
        return build_case_plan(config, request.seed)
    return config


def calculate_many(requests: Iterable[ReferenceTraceRequest], **execution_options: Any) -> list[dict]:
    """Submit an already validated reference expansion through the same calculation."""
    from .reference_trace import ReferenceTraceRequest

    frozen = tuple(requests)
    if not frozen or any(not isinstance(request, ReferenceTraceRequest) for request in frozen):
        raise ValueError("expected a nonempty expansion of resolved reference requests")
    return [calculate(request, **execution_options) for request in frozen]

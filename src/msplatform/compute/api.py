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


def _loaded_request_type(module_name: str, type_name: str):
    """Use actual loaded request classes without importing unrelated capabilities."""
    import sys

    module = sys.modules.get(module_name)
    return vars(module).get(type_name, ()) if module is not None else ()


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
    if isinstance(request, _loaded_request_type('msplatform.compute.cad', 'CadExportRequest')):
        from .cad import run_cad_export
        return run_cad_export(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.cad', 'CadInspectionRequest')):
        from .cad import inspect_cad
        if execution_options:
            raise TypeError("independent CAD inspection takes no execution options")
        return inspect_cad(request)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_grid_phase', 'OaGridPhaseRequest')):
        from msplatform.applications.oa_accelerator_field import calculate_grid_phase
        return calculate_grid_phase(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_transverse_field', 'TransverseFieldRequest')):
        from msplatform.applications.oa_accelerator_field import calculate_transverse_field
        return calculate_transverse_field(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.applications.reference_trace', 'ReferenceTraceRequest')):
        from .reference_trace import run_reference_trace
        return run_reference_trace(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.applications.reference_trace', 'ReferenceFieldRequest')):
        from .reference_trace import prepare_reference_field
        return prepare_reference_field(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_saved_axis_field', 'OaSavedAxisFieldRequest')):
        from msplatform.applications.oa_saved_axis_field import sample_saved_axis_field

        return sample_saved_axis_field(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_saved_axis_field', 'OaSavedVectorFieldRequest')):
        from msplatform.applications.oa_saved_vector_field import observe_saved_vector_fields

        return observe_saved_vector_fields(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_saved_trajectory', 'OaSavedTrajectoryRequest')):
        from msplatform.applications.oa_saved_trajectory import extract_saved_trajectory
        return extract_saved_trajectory(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_saved_transverse_field', 'OaSavedTransverseFieldRequest')):
        from msplatform.applications.oa_saved_transverse_field import sample_saved_transverse_field

        return sample_saved_transverse_field(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_working_point', 'OaWorkingPointComparisonRequest')):
        from msplatform.applications.oa_recorded_working_point import compare_recorded_working_points

        return compare_recorded_working_points(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_connector_residual', 'OaConnectorResidualPairRequest')):
        from msplatform.applications.oa_connector_residual import compare_recorded_connector_pair

        return compare_recorded_connector_pair(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_connector_residual', 'OaConnectorResidualTripletRequest')):
        from msplatform.applications.oa_connector_residual import compare_recorded_connector_triplet

        return compare_recorded_connector_triplet(request, **execution_options)
    if isinstance(request, (_loaded_request_type('msplatform.inputs.oa_source_assessment', 'OaAxialFocusabilityRequest'), _loaded_request_type('msplatform.inputs.oa_source_assessment', 'OaRealFieldSelectionRequest'),
                            _loaded_request_type('msplatform.inputs.oa_source_assessment', 'OaSourceAssessmentRequest'), _loaded_request_type('msplatform.inputs.oa_source_assessment', 'OaSourceConditionComparisonRequest'))):
        from msplatform.applications import oa_source_assessment

        if isinstance(request, _loaded_request_type('msplatform.inputs.oa_source_assessment', 'OaAxialFocusabilityRequest')):
            return oa_source_assessment.evaluate_recorded_focusability(request, **execution_options)
        if isinstance(request, _loaded_request_type('msplatform.inputs.oa_source_assessment', 'OaRealFieldSelectionRequest')):
            return oa_source_assessment.select_recorded_field_controls(request, **execution_options)
        if isinstance(request, _loaded_request_type('msplatform.inputs.oa_source_assessment', 'OaSourceAssessmentRequest')):
            return oa_source_assessment.assess_source(request, **execution_options)
        return oa_source_assessment.compare_source_conditions(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.mr_condition_grid', 'MrConditionGridRequest')):
        from msplatform.applications.mr_condition_grid import run_condition_grid

        return run_condition_grid(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.mr_operations', 'MrNativeFamilyRequest')):
        from msplatform.applications.mr_native_family import prepare_native_family

        return prepare_native_family(request, **execution_options)
    if isinstance(request, (_loaded_request_type('msplatform.compute.trajectory_analysis', 'TrajectoryAnalysisRequest'), _loaded_request_type('msplatform.compute.trajectory_analysis', 'TrajectoryComparisonRequest'))) and execution_options:
        raise TypeError("published trajectory analysis takes no execution options")
    if isinstance(request, _loaded_request_type('msplatform.compute.trajectory_analysis', 'TrajectoryAnalysisRequest')):
        from .trajectory_analysis import calculate_trajectory_analysis
        return calculate_trajectory_analysis(request)
    if isinstance(request, _loaded_request_type('msplatform.compute.trajectory_analysis', 'TrajectoryComparisonRequest')):
        from .trajectory_analysis import calculate_trajectory_comparison
        return calculate_trajectory_comparison(request)
    if isinstance(request, _loaded_request_type('msplatform.compute.gas_flow', 'GasFlowRequest')):
        from .gas_flow import calculate_gas_flow
        return calculate_gas_flow(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.sds_collision_source', 'SDSCollisionSourceRequest')):
        from msplatform.applications.sds_collision_source import convert_sds_collision_source
        return convert_sds_collision_source(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.sds_preparation', 'C0InputPreparationRequest')):
        from msplatform.applications.sds_preparation import prepare_collisionless_inputs
        return prepare_collisionless_inputs(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.sds_preparation', 'SDSUniformInputPreparationRequest')):
        from msplatform.applications.sds_preparation import prepare_uniform_inputs
        return prepare_uniform_inputs(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.wehnelt_model', 'WehneltBuildRequest')):
        from .wehnelt_model import calculate_wehnelt_model
        return calculate_wehnelt_model(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.paired_static_field', 'PairedStaticFieldRequest')):
        from .paired_static_field import calculate_paired_static_field
        return calculate_paired_static_field(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.paired_accelerator_pulse', 'PairedAcceleratorPulseRequest')):
        from .paired_accelerator_pulse import calculate_paired_accelerator_pulse
        return calculate_paired_accelerator_pulse(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.reflectron_compensation', 'ReflectronCompensationRequest')):
        from .reflectron_compensation import prepare_reflectron_compensation
        return prepare_reflectron_compensation(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.reflectron_compensation', 'ReflectronComparisonRequest')):
        from .reflectron_compensation import compare_reflectron_compensation
        return compare_reflectron_compensation(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.simion_layout_registration', 'SimionLayoutRegistrationRequest')):
        from .simion_layout_registration import register_simion_layout
        return register_simion_layout(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.simion_layout_registration', 'SimionLayoutPlaceholderRequest')):
        from .simion_layout_registration import prepare_simion_layout_placeholders
        return prepare_simion_layout_placeholders(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.ip_gui_replay', 'IonProcessorGuiPrepareRequest')):
        from msplatform.applications.ip_gui_replay import prepare_gui_replay
        return prepare_gui_replay(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.ip_gui_replay', 'IonProcessorGuiFinalizeRequest')):
        from msplatform.applications.ip_gui_replay import finalize_gui_replay
        return finalize_gui_replay(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.ion_processor', 'IonProcessorNativeRequest')):
        from msplatform.applications.ion_processor import evaluate_ion_processor
        return evaluate_ion_processor(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.ion_processor', 'IonProcessorWholeUnitReplayRequest')):
        from msplatform.applications.ion_processor import replay_whole_units
        return replay_whole_units(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.ion_processor_records', 'IonProcessorRecordedAnalysisRequest')):
        from msplatform.applications.ip_population_analysis import analyze_recorded_population
        return analyze_recorded_population(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.ip_geometry_comparison', 'IonProcessorGeometryComparisonRequest')):
        from msplatform.applications.ip_geometry_comparison import compare_ion_processor_geometry
        return compare_ion_processor_geometry(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.ip_extraction_response', 'IonProcessorExtractionResponseRequest')):
        from msplatform.applications.ip_recorded_comparison import calculate_extraction_response
        return calculate_extraction_response(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.ip_prism_recorded', 'RecordedPrismFocusRequest')):
        from msplatform.applications.ip_prism_recorded_focus import analyze_recorded_focus

        return analyze_recorded_focus(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.ip_prism_aperture', 'RecordedPrismApertureRequest')):
        from msplatform.applications.ip_prism_recorded_aperture import analyze_recorded_aperture

        return analyze_recorded_aperture(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.ip_prism_replay', 'PrismReplayAssemblyRequest')):
        from msplatform.applications.ip_prism_replay import assemble_prism_replay

        return assemble_prism_replay(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.ip_prism_distance_observations', 'RecordedPrismDistanceObservationsRequest')):
        from msplatform.applications.ip_prism_distance_observations import analyze_recorded_distance_observations

        return analyze_recorded_distance_observations(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.rf_transport', 'FiniteRFTransportRequest')):
        from .rf_transport import calculate_finite_rf_transport
        return calculate_finite_rf_transport(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.rf_transport', 'RFInterfaceTransportRequest')):
        from .rf_transport import calculate_rf_interface_transport
        return calculate_rf_interface_transport(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.rf_transport', 'RFMassFilterRequest')):
        from .rf_transport import calculate_rf_mass_filter
        return calculate_rf_mass_filter(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.rf_round_rod_field', 'RoundRodFieldRequest')):
        from msplatform.applications.rf_round_rod_field import solve_round_rod_field

        return solve_round_rod_field(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.rf_analytic_transport', 'RFIdealTransportRequest')):
        from msplatform.applications.rf_analytic_transport import run_ideal_transport
        return run_ideal_transport(design_profile_id=request.design_profile_id, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.rf_analytic_transport', 'RFRoundRodTransportRequest')):
        from msplatform.applications.rf_analytic_transport import run_round_rod_transport
        return run_round_rod_transport(design_profile_id=request.design_profile_id,
                                       field_screen_manifest=request.field_screen_manifest, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.rf_mass_filter_l1', 'IdealRFMassFilterRequest')):
        from .rf_mass_filter_l1 import calculate_ideal_rf_mass_filter
        return calculate_ideal_rf_mass_filter(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.rf_mass_filter_l1', 'IdealRFMassFilterAnalysisRequest')):
        from .rf_mass_filter_l1 import calculate_ideal_rf_mass_filter_analysis
        return calculate_ideal_rf_mass_filter_analysis(request, **execution_options)
    if type(request) is _loaded_request_type('msplatform.inputs.mr_operations', 'MrOperatingPointRequest'):
        from msplatform.applications.mr_field_execution import run_native_operating_point

        point = run_native_operating_point(request, **execution_options)
        return {"run_id": point.run_id, "step": point.step.value, "previous_run_id": point.previous_run_id}
    if type(request) is _loaded_request_type('msplatform.inputs.mr_operations', 'MirrorResponseBasisRequest'):
        from msplatform.applications.mr_field_execution import run_mirror_response_basis
        return run_mirror_response_basis(request, **execution_options)
    if type(request) is _loaded_request_type('msplatform.inputs.mr_operations', 'MirrorNativeDiagnosticsRequest'):
        from msplatform.applications.mr_mirror_diagnostic import run_native_diagnostics
        return run_native_diagnostics(request, **execution_options)
    if type(request) in (_loaded_request_type('msplatform.inputs.mr_operations', 'MirrorFamilyRequest'), _loaded_request_type('msplatform.inputs.mr_operations', 'SampledMirrorVoltageScreenRequest'),
                         _loaded_request_type('msplatform.inputs.mr_operations', 'ExactKOperatingPointRequest'), _loaded_request_type('msplatform.inputs.mr_operations', 'StripeOperatingSeedRequest'),
                         _loaded_request_type('msplatform.inputs.mr_operations', 'FixedGridVoltageCorrectionRequest'), _loaded_request_type('msplatform.inputs.mr_operations', 'TimestepConvergenceRequest'), _loaded_request_type('msplatform.inputs.mr_operations', 'BunchPulseScheduleRequest')):
        from msplatform.applications import mr_analysis
        operations = {
            _loaded_request_type('msplatform.inputs.mr_operations', 'MirrorFamilyRequest'): mr_analysis.mirror_family,
            _loaded_request_type('msplatform.inputs.mr_operations', 'SampledMirrorVoltageScreenRequest'): mr_analysis.sampled_mirror_voltage_screen,
            _loaded_request_type('msplatform.inputs.mr_operations', 'ExactKOperatingPointRequest'): mr_analysis.exact_k_operating_point,
            _loaded_request_type('msplatform.inputs.mr_operations', 'StripeOperatingSeedRequest'): mr_analysis.stripe_operating_seed,
            _loaded_request_type('msplatform.inputs.mr_operations', 'FixedGridVoltageCorrectionRequest'): mr_analysis.fixed_grid_voltage_correction,
            _loaded_request_type('msplatform.inputs.mr_operations', 'TimestepConvergenceRequest'): mr_analysis.timestep_convergence,
            _loaded_request_type('msplatform.inputs.mr_operations', 'BunchPulseScheduleRequest'): mr_analysis.bunch_pulse_schedule,
        }
        return operations[type(request)](request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_design', 'OaTwoZoneComsolRequest')):
        from msplatform.applications.oa_two_zone_comsol import solve_two_zone_model
        return solve_two_zone_model(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_three_zone_oracle', 'OaThreeZoneOracleRequest')):
        from msplatform.applications.oa_three_zone_oracle import evaluate_three_zone_oracle
        return evaluate_three_zone_oracle(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_two_zone_benchmark', 'OaTwoZoneBenchmarkRequest')):
        from msplatform.applications.oa_two_zone_benchmark import evaluate_two_zone_benchmark
        return evaluate_two_zone_benchmark(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_three_zone_response', 'OaThreeZoneResponseRequest')):
        from msplatform.applications.oa_three_zone_response import evaluate_three_zone_response
        return evaluate_three_zone_response(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_ideal_design', 'OaThreeZoneSearchRequest')):
        from msplatform.applications.oa_three_zone_search import evaluate_three_zone_search
        return evaluate_three_zone_search(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_ideal_design', 'OaThreeZoneRobustnessRequest')):
        from msplatform.applications.oa_three_zone_robustness import evaluate_three_zone_robustness
        return evaluate_three_zone_robustness(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_ideal_source', 'OaIdealSourceRequest')):
        from msplatform.applications.oa_ideal_source import execute
        return execute(request.config_path, input_root=request.input_root, seed=request.seed,
                       receipt_root=request.receipt_root, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_mr', 'OaMrContinuousFlightRequest')):
        from msplatform.applications.oa_mr import execute
        return execute(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.oa_mr_timing', 'OaMrTimingDiagnosticsRequest')):
        from .oa_mr_timing import diagnose_timing
        if execution_options:
            raise TypeError("recorded OA–MR timing analysis takes no execution options")
        return diagnose_timing(request)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_design', 'OaTwoZoneSimionEvaluationRequest')):
        if type(request) is not _loaded_request_type('msplatform.inputs.oa_design', 'OaTwoZoneSimionEvaluationRequest'):
            raise TypeError("expected OaTwoZoneSimionEvaluationRequest")
        from msplatform.applications.oa_two_zone_simion import evaluate_two_zone_simion
        return evaluate_two_zone_simion(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_simion_inputs', 'SimionInputsRequest')):
        from msplatform.applications.oa_simion_inputs import prepare_simion_inputs
        return prepare_simion_inputs(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.oa_ideal_grid', 'NativeIdealGridCheckRequest')):
        from .oa_ideal_grid import check_native_ideal_grid
        return check_native_ideal_grid(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.oa_field_diagnostics', 'OaFieldSweepRequest')):
        from .oa_field_diagnostics import run_oa_field_sweep
        return run_oa_field_sweep(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.oa_field_diagnostics', 'OaIdealFieldMatrixRequest')):
        from .oa_field_diagnostics import run_oa_ideal_field_matrix
        return run_oa_ideal_field_matrix(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.oa_focus', 'FocusDesignRequest')):
        from .oa_focus import calculate_focus_design
        if execution_options:
            raise TypeError("focus design does not accept execution options")
        return calculate_focus_design(request)
    if isinstance(request, (_loaded_request_type('msplatform.inputs.oa_focus_request', 'FocusControllerRequest'), _loaded_request_type('msplatform.inputs.oa_focus_request', 'FocusFlightRequest'), _loaded_request_type('msplatform.inputs.oa_focus_request', 'FocusAdjustmentRequest'),
                            _loaded_request_type('msplatform.inputs.oa_focus_request', 'FocusFieldContrastRequest'), _loaded_request_type('msplatform.inputs.oa_focus_request', 'FocusMrHandoffRequest'))):
        from msplatform.applications.oa_focus_submission import execute_focus_request

        return execute_focus_request(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.oa_focus', 'FocusTraceAnalysisRequest')):
        from .oa_focus import calculate_focus_trace_analysis
        return calculate_focus_trace_analysis(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.oa_focus', 'FocusAdjustmentStepRequest')):
        from .oa_focus import calculate_focus_adjustment_step
        return calculate_focus_adjustment_step(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.oa_field_reanalysis', 'OaFieldSweepReanalysisRequest')):
        from .oa_field_reanalysis import reanalyze_oa_field_sweep
        return reanalyze_oa_field_sweep(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.oa_field_reanalysis', 'OaIdealFieldMatrixReanalysisRequest')):
        from .oa_field_reanalysis import reanalyze_oa_ideal_field_matrix
        return reanalyze_oa_ideal_field_matrix(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.compute.oa_cross_solver_reanalysis', 'OaCrossSolverReanalysisRequest')):
        from .oa_cross_solver_reanalysis import reanalyze_oa_cross_solver
        return reanalyze_oa_cross_solver(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_export_comparison', 'OaAxisFieldComparisonRequest')):
        from msplatform.applications.oa_cross_solver_reanalysis import compare_field_profiles
        return compare_field_profiles(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_export_comparison', 'OaTrajectoryComparisonRequest')):
        from msplatform.applications.oa_cross_solver_reanalysis import compare_particle_trajectories
        return compare_particle_trajectories(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_longitudinal_closure', 'OaAxialIdealClosureRequest')):
        if execution_options:
            raise TypeError("OA axial ideal closure takes no execution options")
        from msplatform.applications.oa_longitudinal_theory import analyze_axial_ideal_closure

        return analyze_axial_ideal_closure(request.contract, output=request.output)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_longitudinal_closure', 'OaLongitudinalClosureRequest')):
        from msplatform.applications.oa_longitudinal_closure import calculate_longitudinal_closure
        return calculate_longitudinal_closure(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_peak_comparison', 'OaPeakComparisonRequest')):
        from msplatform.applications.oa_peak_analysis import calculate_peak_comparison
        return calculate_peak_comparison(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_peak_single', 'OaPeakSimionRecordingRequest')):
        from msplatform.applications.oa_peak_analysis import calculate_peak_recording
        return calculate_peak_recording(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_peak_single', 'OaPeakSingleRequest')):
        from msplatform.applications.oa_peak_analysis import calculate_peak_single
        return calculate_peak_single(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_truncation', 'OaTruncationRequest')):
        from msplatform.applications.oa_truncation import calculate_truncation
        return calculate_truncation(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.rf_phase_diagnostics', 'RFPhaseDiagnosticsRequest')):
        from msplatform.applications.rf_phase_diagnostics import diagnose_phase
        return diagnose_phase(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.rf_recorded_comparison', 'RFNumericalConvergenceRequest')):
        from msplatform.applications.rf_numerical_convergence import run_numerical_convergence

        return run_numerical_convergence(request.solver, request.baseline_manifest,
                                         request.refined_manifest, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.rf_recorded_comparison', 'RFMassResponseComparisonRequest')):
        from msplatform.applications.rf_response_comparison import run_response_comparison

        return run_response_comparison(request.comsol_manifest, request.simion_manifest,
                                       request.l1_manifest, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.rf_recorded_comparison', 'RFRecordedComparisonRequest')):
        from msplatform.applications.rf_comparison_admission import execute_recorded_comparison
        return execute_recorded_comparison(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.rf_interface_assessment', 'RFInterfaceAssessmentRequest')):
        from msplatform.applications.rf_interface_assessment import assess_integration
        return assess_integration(request, **execution_options)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_detector_analysis', 'DetectorAnalysisRequest')):
        if execution_options:
            raise TypeError("independent detector analysis takes no execution options")
        from msplatform.applications.oa_detector_analysis import analyze_detector_events
        return analyze_detector_events(request)
    if isinstance(request, _loaded_request_type('msplatform.inputs.oa_simion_detector', 'SimionDetectorAnalysisRequest')):
        if execution_options:
            raise TypeError("independent detector analysis takes no execution options")
        from msplatform.applications.oa_recorded_census import analyze_simion_census
        return analyze_simion_census(request)
    if isinstance(request, _loaded_request_type('msplatform.inputs.native_trace_request', 'NativeTraceRequest')):
        from msplatform.applications.native_tracing import run_native_trace
        return run_native_trace(request, **execution_options)
    if isinstance(request, (_loaded_request_type('msplatform.compute.oa_design', 'OaDesignRequest'), _loaded_request_type('msplatform.results.oa_two_zone_products', 'TransportAcceptanceRequest'))) and execution_options:
        raise TypeError("independent OA calculations take no execution options")
    if isinstance(request, _loaded_request_type('msplatform.compute.oa_design', 'OaDesignRequest')):
        from .oa_design import compile_oa_design
        return compile_oa_design(request)
    if isinstance(request, _loaded_request_type('msplatform.results.oa_two_zone_products', 'TransportAcceptanceRequest')):
        from .oa_acceptance import assess_transport_files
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

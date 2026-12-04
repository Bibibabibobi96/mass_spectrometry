"""Submit independent domain calculations through their existing owners."""
from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from .reference_trace import (
    ReferenceFieldReference, ReferenceFieldRequest, ReferenceTraceRequest,
    prepare_reference_field, run_reference_trace,
)

if TYPE_CHECKING:
    from msplatform.inputs.native_trace_request import NativeTraceRequest
    from msplatform.inputs.mr_operations import MirrorFamilyRequest, TimestepConvergenceRequest, BunchPulseScheduleRequest
    from msplatform.compute.oa_cross_solver_reanalysis import OaCrossSolverReanalysisRequest
    from msplatform.inputs.oa_export_comparison import OaAxisFieldComparisonRequest, OaTrajectoryComparisonRequest
    from msplatform.inputs.oa_saved_axis_field import OaSavedAxisFieldRequest, OaSavedVectorFieldRequest
    from msplatform.inputs.oa_saved_trajectory import OaSavedTrajectoryRequest
    from msplatform.inputs.oa_longitudinal_closure import OaLongitudinalClosureRequest
    from msplatform.inputs.rf_phase_diagnostics import RFPhaseDiagnosticsRequest
    from msplatform.inputs.rf_mass_filter_l1 import IdealRFMassFilterAnalysisRequest, IdealRFMassFilterRequest
    from msplatform.inputs.rf_analytic_transport import RFIdealTransportRequest, RFRoundRodTransportRequest
    from msplatform.inputs.rf_round_rod_field import RoundRodFieldRequest
    from msplatform.inputs.rf_interface_assessment import RFInterfaceAssessmentRequest
    from msplatform.inputs.rf_recorded_comparison import (
        RFMassResponseComparisonRequest, RFNumericalConvergenceRequest, RFRecordedComparisonRequest,
    )
    from msplatform.inputs.rf_transport import FiniteRFTransportRequest, RFInterfaceTransportRequest, RFMassFilterRequest
    from msplatform.inputs.ip_extraction_response import IonProcessorExtractionResponseRequest
    from msplatform.inputs.ip_prism_aperture import RecordedPrismApertureRequest
    from msplatform.inputs.ip_prism_distance_observations import RecordedPrismDistanceObservationsRequest
    from msplatform.inputs.ip_prism_recorded import RecordedPrismFocusRequest
    from msplatform.inputs.ip_prism_replay import PrismReplayAssemblyRequest
    from msplatform.inputs.ip_geometry_comparison import IonProcessorGeometryComparisonRequest
    from msplatform.inputs.ip_gui_replay import IonProcessorGuiFinalizeRequest, IonProcessorGuiPrepareRequest
    from msplatform.inputs.ion_processor_records import IonProcessorRecordedAnalysisRequest
    from .ion_processor import IonProcessorNativeRequest, IonProcessorWholeUnitReplayRequest
    from msplatform.inputs.oa_connector_residual import OaConnectorResidualPairRequest, OaConnectorResidualTripletRequest
    from msplatform.inputs.oa_saved_transverse_field import OaSavedTransverseFieldRequest
    from msplatform.inputs.oa_ideal_design import OaThreeZoneSearchRequest, OaThreeZoneRobustnessRequest
    from msplatform.inputs.oa_ideal_source import OaIdealSourceRequest
    from msplatform.inputs.oa_three_zone_response import OaThreeZoneResponseRequest
    from msplatform.inputs.oa_two_zone_benchmark import OaTwoZoneBenchmarkRequest
    from msplatform.inputs.oa_working_point import OaWorkingPointComparisonRequest
    from msplatform.inputs.oa_truncation import OaTruncationRequest
    from msplatform.inputs.oa_three_zone_oracle import OaThreeZoneOracleRequest
    from msplatform.results.artifacts import OpenedArtifact
    from .simion_layout_registration import SimionLayoutPlaceholderRequest, SimionLayoutRegistrationRequest
    from .cad import CadExportRequest, CadInspectionRequest
    from .gas_flow import GasFlowRequest
    from .oa_acceptance import TransportAcceptanceRequest
    from .oa_design import OaDesignProduct, OaDesignRequest
    from .oa_detector_analysis import DetectorAnalysisRequest
    from .oa_simion_detector import SimionDetectorAnalysisRequest
    from .oa_simion_inputs import SimionInputsRequest
    from .oa_two_zone_comsol import OaTwoZoneComsolRequest
    from .oa_two_zone_simion import OaTwoZoneSimionEvaluationRequest
    from .paired_static_field import PairedStaticFieldRequest
    from .trajectory_analysis import TrajectoryAnalysisRequest, TrajectoryComparisonRequest
    from .wehnelt_model import WehneltBuildRequest


def calculate(request: OaDesignRequest | ReferenceTraceRequest | ReferenceFieldRequest
                       | TransportAcceptanceRequest | SimionInputsRequest | NativeTraceRequest
                       | GasFlowRequest | DetectorAnalysisRequest | WehneltBuildRequest
                       | CadExportRequest | CadInspectionRequest | SimionDetectorAnalysisRequest
                       | MirrorFamilyRequest | TimestepConvergenceRequest | BunchPulseScheduleRequest
                       | PairedStaticFieldRequest | TrajectoryAnalysisRequest | TrajectoryComparisonRequest
                       | OaTwoZoneComsolRequest | OaTwoZoneSimionEvaluationRequest
                       | OaThreeZoneOracleRequest
                       | OaIdealSourceRequest | OaTwoZoneBenchmarkRequest | OaThreeZoneResponseRequest
                       | OaThreeZoneSearchRequest | OaThreeZoneRobustnessRequest | IonProcessorGeometryComparisonRequest
                       | RecordedPrismFocusRequest | RecordedPrismApertureRequest | PrismReplayAssemblyRequest
                       | RecordedPrismDistanceObservationsRequest
                       | IonProcessorExtractionResponseRequest
                       | OaWorkingPointComparisonRequest | OaConnectorResidualPairRequest | OaConnectorResidualTripletRequest
                       | OaAxisFieldComparisonRequest | OaTrajectoryComparisonRequest | OaCrossSolverReanalysisRequest
                       | OaSavedAxisFieldRequest | OaSavedVectorFieldRequest | OaSavedTrajectoryRequest
                       | OaSavedTransverseFieldRequest | IonProcessorNativeRequest | IonProcessorRecordedAnalysisRequest
                       | IonProcessorWholeUnitReplayRequest | OaTruncationRequest
                       | IonProcessorGuiPrepareRequest | IonProcessorGuiFinalizeRequest
                       | RFPhaseDiagnosticsRequest | RFRecordedComparisonRequest | RFNumericalConvergenceRequest | RFMassResponseComparisonRequest | RFInterfaceAssessmentRequest | OaLongitudinalClosureRequest
                       | FiniteRFTransportRequest | RFInterfaceTransportRequest | RFMassFilterRequest
                       | IdealRFMassFilterAnalysisRequest | IdealRFMassFilterRequest
                       | RFIdealTransportRequest | RFRoundRodTransportRequest | RoundRodFieldRequest
                       | SimionLayoutRegistrationRequest | SimionLayoutPlaceholderRequest,
              **execution_options: Any) -> OaDesignProduct | ReferenceFieldReference | OpenedArtifact | dict:
    """Run a domain request without a research container or study directory."""
    # CAD is independent of simulation plans and technical adapters.
    from .cad import CadExportRequest, CadInspectionRequest, inspect_cad, run_cad_export
    if isinstance(request, CadExportRequest):
        return run_cad_export(request, **execution_options)
    if isinstance(request, CadInspectionRequest):
        if execution_options:
            raise TypeError("independent CAD inspection takes no execution options")
        return inspect_cad(request)
    from msplatform.inputs.rf_phase_diagnostics import RFPhaseDiagnosticsRequest
    if isinstance(request, RFPhaseDiagnosticsRequest):
        from msplatform.applications.rf_phase_diagnostics import diagnose_phase
        return diagnose_phase(request, **execution_options)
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
    from msplatform.inputs.rf_mass_filter_l1 import IdealRFMassFilterAnalysisRequest, IdealRFMassFilterRequest
    from .rf_mass_filter_l1 import calculate_ideal_rf_mass_filter, calculate_ideal_rf_mass_filter_analysis
    if isinstance(request, IdealRFMassFilterRequest):
        return calculate_ideal_rf_mass_filter(request, **execution_options)
    if isinstance(request, IdealRFMassFilterAnalysisRequest):
        return calculate_ideal_rf_mass_filter_analysis(request, **execution_options)
    from msplatform.inputs.rf_analytic_transport import RFIdealTransportRequest, RFRoundRodTransportRequest
    if isinstance(request, RFIdealTransportRequest):
        from msplatform.applications.rf_analytic_transport import run_ideal_transport
        return run_ideal_transport(design_profile_id=request.design_profile_id, **execution_options)
    if isinstance(request, RFRoundRodTransportRequest):
        from msplatform.applications.rf_analytic_transport import run_round_rod_transport
        return run_round_rod_transport(design_profile_id=request.design_profile_id,
                                       field_screen_manifest=request.field_screen_manifest, **execution_options)
    from msplatform.inputs.rf_round_rod_field import RoundRodFieldRequest
    if isinstance(request, RoundRodFieldRequest):
        from msplatform.applications.rf_round_rod_field import solve_round_rod_field
        return solve_round_rod_field(request, **execution_options)
    from .simion_layout_registration import (
        SimionLayoutPlaceholderRequest, SimionLayoutRegistrationRequest,
        prepare_simion_layout_placeholders, register_simion_layout,
    )
    if isinstance(request, SimionLayoutRegistrationRequest):
        return register_simion_layout(request, **execution_options)
    if isinstance(request, SimionLayoutPlaceholderRequest):
        return prepare_simion_layout_placeholders(request, **execution_options)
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
    from msplatform.inputs.oa_longitudinal_closure import OaLongitudinalClosureRequest
    if isinstance(request, OaLongitudinalClosureRequest):
        from msplatform.applications.oa_longitudinal_closure import calculate_longitudinal_closure
        return calculate_longitudinal_closure(request, **execution_options)
    from msplatform.inputs.oa_truncation import OaTruncationRequest
    if isinstance(request, OaTruncationRequest):
        from msplatform.applications.oa_truncation import calculate_truncation
        return calculate_truncation(request, **execution_options)
    from msplatform.inputs.ion_processor_records import IonProcessorRecordedAnalysisRequest
    from .ion_processor import (
        IonProcessorNativeRequest, IonProcessorWholeUnitReplayRequest,
        calculate_ion_processor_native, replay_ion_processor_units,
    )
    if isinstance(request, IonProcessorNativeRequest):
        return calculate_ion_processor_native(request, **execution_options)
    if isinstance(request, IonProcessorWholeUnitReplayRequest):
        return replay_ion_processor_units(request, **execution_options)
    from msplatform.inputs.ip_gui_replay import IonProcessorGuiFinalizeRequest, IonProcessorGuiPrepareRequest
    if isinstance(request, IonProcessorGuiPrepareRequest):
        from msplatform.applications.ip_gui_replay import prepare_gui_replay
        return prepare_gui_replay(request, **execution_options)
    if isinstance(request, IonProcessorGuiFinalizeRequest):
        from msplatform.applications.ip_gui_replay import finalize_gui_replay
        return finalize_gui_replay(request, **execution_options)
    if isinstance(request, IonProcessorRecordedAnalysisRequest):
        from .ion_processor import analyze_recorded_ion_processor

        return analyze_recorded_ion_processor(request, **execution_options)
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
    from msplatform.inputs.mr_operations import MirrorFamilyRequest, TimestepConvergenceRequest, BunchPulseScheduleRequest
    if type(request) is BunchPulseScheduleRequest:
        from msplatform.applications.mr_analysis import bunch_pulse_schedule
        return bunch_pulse_schedule(request, **execution_options)
    if type(request) is TimestepConvergenceRequest:
        from msplatform.applications.mr_analysis import timestep_convergence
        return timestep_convergence(request, **execution_options)
    if type(request) is MirrorFamilyRequest:
        from msplatform.applications.mr_analysis import mirror_family
        return mirror_family(request, **execution_options)
    from .gas_flow import GasFlowRequest, calculate_gas_flow
    if isinstance(request, GasFlowRequest):
        return calculate_gas_flow(request, **execution_options)
    from .wehnelt_model import WehneltBuildRequest, calculate_wehnelt_model
    if isinstance(request, WehneltBuildRequest):
        return calculate_wehnelt_model(request, **execution_options)
    from .paired_static_field import PairedStaticFieldRequest, calculate_paired_static_field
    if isinstance(request, PairedStaticFieldRequest):
        return calculate_paired_static_field(request, **execution_options)
    from .oa_two_zone_comsol import OaTwoZoneComsolRequest, run_two_zone_comsol
    if isinstance(request, OaTwoZoneComsolRequest):
        return run_two_zone_comsol(request, **execution_options)
    from .oa_two_zone_simion import OaTwoZoneSimionEvaluationRequest, evaluate_two_zone_simion
    if isinstance(request, OaTwoZoneSimionEvaluationRequest):
        return evaluate_two_zone_simion(request, **execution_options)
    from .oa_simion_inputs import SimionInputsRequest, prepare_simion_inputs
    if isinstance(request, SimionInputsRequest):
        return prepare_simion_inputs(request, **execution_options)
    from .oa_detector_analysis import DetectorAnalysisRequest, analyze_detector_events
    if isinstance(request, DetectorAnalysisRequest):
        if execution_options:
            raise TypeError("independent detector analysis takes no execution options")
        return analyze_detector_events(request)
    from .oa_simion_detector import SimionDetectorAnalysisRequest, analyze_simion_detector
    if isinstance(request, SimionDetectorAnalysisRequest):
        if execution_options:
            raise TypeError("independent detector analysis takes no execution options")
        return analyze_simion_detector(request)
    from msplatform.inputs.native_trace_request import NativeTraceRequest
    if isinstance(request, NativeTraceRequest):
        from msplatform.workflows.native_tracing import run_native_trace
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


def calculate_many(requests: Iterable[ReferenceTraceRequest], **execution_options: Any) -> list[dict]:
    """Submit an already validated reference expansion through the same calculation."""
    frozen = tuple(requests)
    if not frozen or any(not isinstance(request, ReferenceTraceRequest) for request in frozen):
        raise ValueError("expected a nonempty expansion of resolved reference requests")
    return [calculate(request, **execution_options) for request in frozen]

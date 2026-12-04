"""Cohort-integrity regression tests; no commercial solver or historical run writes."""
from __future__ import annotations

import copy
import builtins
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests.contracts.test_support.legacy_mr_source_record import _particle_source_record
from msplatform.analysis.peak_metrics import histogram_half_height_bin_span, peak_time_metrics
from msplatform.analysis.mr_event_analysis import _mirrored_branch_turn_diagnostics, summarize_events
from msplatform.applications.mr_event_report import write_recorded_event_report
from msplatform.results.mr_event_source import SOURCE_COUNT_KEYS, load_particle_source
from msplatform.analysis.mr_observations import collision_diagnostics, parse_events
from msplatform.adapters.simion.resources import native_resource_path


REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
PROGRAM = native_resource_path("mr_transport.lua")
PEAK_CONTRACT = json.loads((Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").read_text(encoding="utf-8"))["peak_analysis"]


def terminal(ion: int, **changes: object) -> dict[str, object]:
    return {"kind": "terminal", "ion": ion, "splat": -1, "turns": 2,
            "t_us": 100 + ion * .01, **changes}


def detector(ion: int) -> dict[str, object]:
    return {"kind": "detector", "ion": ion, "t_us": 100 + ion * .01,
            "x_mm": 0, "y_mm": 0, "z_mm": 96, "direction_z": -1}


def static_return_chain(ion: int) -> list[dict[str, object]]:
    common = {"x_mm": 0, "y_mm": 0, "z_mm": 0, "vx_mm_us": 0}
    outward = {**common, "vy_mm_us": 1, "vz_mm_us": -1}
    returned = {**common, "vy_mm_us": -1, "vz_mm_us": -1}
    return_p2 = {**returned, "vz_mm_us": 1}
    outbound_turns = [
        {"kind": "fast_turn", "ion": ion, "n": index,
         "t_us": 3.1 + 0.1 * index, "x_mm": 0.001 * index,
         "y_mm": 10.0 * (index + 1),
         "z_mm": -280.0 if index % 2 == 0 else 280.0,
         "vx_mm_us": 0.01, "vy_mm_us": 1.0, "vz_mm_us": 0.0}
        for index in range(25)
    ]
    return_turns = [
        {"kind": "fast_turn", "ion": ion, "n": 25 + index,
         "t_us": 5.7 + 0.1 * index,
         "x_mm": float(outbound_turns[24 - index]["x_mm"]),
         "y_mm": float(outbound_turns[24 - index]["y_mm"]),
         "z_mm": -float(outbound_turns[24 - index]["z_mm"]),
         "vx_mm_us": -0.01, "vy_mm_us": -1.0, "vz_mm_us": 0.0}
        for index in range(25)
    ]
    return [
        {"kind": "prism_pass", "ion": ion, "n": 1, "t_us": 1,
         **{**outward, "vz_mm_us": -1}},
        {"kind": "prism_pass", "ion": ion, "n": 2, "t_us": 2,
         **{**outward, "vz_mm_us": 1}},
        {"kind": "drift_phase_origin", "ion": ion, "t_us": 3,
         **{**outward, "z_mm": 280, "vz_mm_us": 0}},
        *outbound_turns,
        *return_turns,
        {"kind": "drift_phase_return", "ion": ion, "k": 25.5,
         "half_cycles": 51, "slow_coordinate_residual_mm": 0,
         "t_us": 9.5, **{**returned, "z_mm": -280, "vz_mm_us": 0}},
        {"kind": "target_k_phase_sample", "ion": ion, "k": 25.5,
         "half_cycles": 51, "t_us": 9.5,
         **{**returned, "z_mm": -280, "vz_mm_us": 0}},
        {"kind": "target_k", "ion": ion, "k": 25.5, "half_cycles": 51,
         "t_us": 9.5, "x_mm": 0, "y_mm": 0, "z_mm": -280},
        {"kind": "return_p2_entry", "ion": ion, "t_us": 11, **return_p2},
        {"kind": "return_p2_pass", "ion": ion, "t_us": 12, **return_p2},
        {"kind": "return_positive_mirror_turn", "ion": ion, "t_us": 13,
         **{**returned, "z_mm": 280, "vz_mm_us": 0}},
        detector(ion),
    ]


def fixture_manifest(root: Path) -> Path:
    contract = {"particle_source": {"center_particle_count": 1, "candidate_bunch_particle_count": 8},
                "nominal": {"target_drift_period_ratio": 25.5,
                            "fast_path_symmetry": "opposite_mirror_turn__z_reflected_nonoverlapping"}}
    contract_path = root / "simion_prototype_contract.json"
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    manifest = {"schema_version": 2, "derived_contract": {
        "filename": contract_path.name, "sha256": hashlib.sha256(contract_path.read_bytes()).hexdigest()}}
    for key, count_key in SOURCE_COUNT_KEYS.items():
        source = root / f"{key}.fly2"
        source.write_text(f"particles {{ standard_beam {{ n = {contract['particle_source'][count_key]} }} }}\n",
                          encoding="utf-8")
        manifest[key] = _particle_source_record(source, contract["particle_source"], count_key)
    path = root / "prototype_input_manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def recorded_schema3_fixture_manifest(root: Path) -> Path:
    """Recorded schema3 fixture; no current source creation or execution."""
    particle_source = {
        "species": {"mass_th": 524, "charge_e": 1},
        "center_particle_count": 1,
        "candidate_bunch_particle_count": 8,
        "mirror_internal_diagnostic": {"axial_kinetic_energy_ev": 4000},
        "full_mrtof_center": {"publishable": False},
    }
    contract = {
        "particle_source": particle_source,
        "nominal": {"target_drift_period_ratio": 25.5,
                    "fast_path_symmetry": "opposite_mirror_turn__z_reflected_nonoverlapping"},
        "prism_transport": {"energy_partition": {"fast_reflection_kinetic_energy_ev": 4000}},
    }
    contract_path = root / "simion_prototype_contract.json"
    contract_path.write_text(json.dumps(contract), encoding="utf-8")
    manifest = {
        "schema_version": 3,
        "derived_contract": {
            "filename": contract_path.name,
            "sha256": hashlib.sha256(contract_path.read_bytes()).hexdigest(),
        },
    }
    for source_key, profile_id in (
        ("mirror_internal_diagnostic_center_fly2", "mirror_internal_diagnostic"),
        ("full_mrtof_center_fly2", "full_mrtof_center"),
    ):
        source = root / f"{source_key}.fly2"
        source.write_text("particles { standard_beam { n = 1 } }\n", encoding="utf-8")
        manifest[source_key] = _particle_source_record(
            source, particle_source, "center_particle_count", profile_id,
        )
    path = root / "prototype_input_manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


class SimionEventAnalysisTest(unittest.TestCase):
    def test_histogram_span_preserves_disconnected_bins_and_declares_its_method(self):
        span, metadata = histogram_half_height_bin_span([0.] * 4 + [8.] * 4, unit="eV")
        self.assertEqual(span, 8.)
        self.assertEqual(metadata["method_id"], "sqrt_count_histogram_half_height_bin_span_v1")
        self.assertEqual((metadata["bin_count"], metadata["bin_width"]), (8, 1.))
        self.assertEqual(metadata["sample_count"], 8)
        self.assertEqual(metadata["unit"], "eV")
        self.assertEqual(metadata["status"], "computed")
        self.assertFalse(metadata["detector_resolution_claim_allowed"])
        self.assertIn("first_and_last", metadata["settings"]["span"])

    def test_histogram_span_empty_short_and_constant_inputs_have_explicit_status(self):
        for values in ([], [1.], list(range(7))):
            with self.subTest(values=values):
                span, metadata = histogram_half_height_bin_span(values, unit="us")
                self.assertIsNone(span)
                self.assertEqual(metadata["status"], "unavailable_fewer_than_eight_samples")
                self.assertEqual(metadata["sample_count"], len(values))
                self.assertIsNone(metadata["bin_width"])
        span, metadata = histogram_half_height_bin_span([7.] * 8, unit="us")
        self.assertEqual(span, 0.)
        self.assertEqual(metadata["status"], "zero_variance")
        self.assertEqual(metadata["bin_width"], 0.)
        for values in ([1.] * 7 + [float("nan")], [True] * 8):
            with self.subTest(values=values), self.assertRaises(ValueError):
                histogram_half_height_bin_span(values, unit="us")

    def test_missing_peak_contract_retains_input_metadata_without_clock_qualification(self):
        result = peak_time_metrics([1., 2.], mass_th=None, analysis_contract=None, cohort_role=None)
        metadata = result["analysis_metadata"]
        self.assertIsNone(result["method_id"])
        self.assertIsNone(metadata["method_id"])
        self.assertIsNone(metadata["settings"])
        self.assertEqual(metadata["sample_count"], 2)
        self.assertEqual(metadata["weight_sum"], 2.)
        self.assertEqual(metadata["effective_sample_count"], 2.)
        self.assertEqual(metadata["time_reference"]["clock_qualification"], "unspecified")
        self.assertEqual(metadata["status"], result["status"])
        self.assertIsNone(result["fwhm"])

    def test_peak_metrics_match_common_units_and_mean_resolution(self):
        from msplatform.analysis.peak_metrics import AnalysisSettings, compute_peak_metrics
        times = [700.0 + index * .001 for index in range(12)]
        original_import = builtins.__import__

        def checked_import(name, *args, **kwargs):
            if name == "common.analysis.peak_metrics":
                raise AssertionError("MR analysis must not call the retired peak-metrics bridge")
            return original_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=checked_import):
            actual = peak_time_metrics(times, mass_th=524, analysis_contract=PEAK_CONTRACT, cohort_role="formal_volume")
        expected, _ = compute_peak_metrics(times, 524, AnalysisSettings(**PEAK_CONTRACT["settings"]))
        self.assertEqual(actual["fwhm"] * 1000, expected["direct_fwhm_tof_ns"])
        self.assertEqual(actual["time_equivalent_resolution"], expected["time_equivalent_resolution"])
        self.assertEqual(actual["analysis_contract"], PEAK_CONTRACT)

    def test_current_time_method_rejects_legacy_and_unknown_methods(self):
        for method in ("common_gaussian_kde_time_v1", "unknown"):
            with self.subTest(method=method), self.assertRaisesRegex(ValueError, "unsupported peak"):
                peak_time_metrics([1., 2., 3.], mass_th=524,
                                  analysis_contract={**PEAK_CONTRACT, "method_id": method},
                                  cohort_role="formal_volume")

    def test_nonformal_unsupported_peak_method_retains_provenance_without_kde(self):
        for role in ("controlled_diagnostic", None):
            for method in ("common_gaussian_kde_time_v1", "unknown"):
                contract = {**copy.deepcopy(PEAK_CONTRACT), "method_id": method}
                before = copy.deepcopy(contract)
                with self.subTest(role=role, method=method), patch(
                    "msplatform.analysis.peak_metrics.compute_time_peak_metrics"
                ) as compute:
                    result = peak_time_metrics(
                        [700., 701., 702.], mass_th=524,
                        analysis_contract=contract, cohort_role=role,
                    )
                compute.assert_not_called()
                self.assertEqual(result["status"], "unavailable_controlled_or_unclassified_cohort")
                self.assertEqual(result["method_id"], method)
                self.assertEqual(result["analysis_contract"], before)
                self.assertEqual(contract, before)
                self.assertEqual(result["mean"], 701.)
                for key in ("fwhm", "mass_resolution_t_over_2fwhm",
                            "time_equivalent_resolution", "significant_time_kde_modes"):
                    self.assertIsNone(result[key])
                metadata = result["analysis_metadata"]
                self.assertEqual(metadata["status"], result["status"])
                self.assertEqual(metadata["sample_count"], 3)
                self.assertIsNone(metadata["method_id"])
                self.assertIsNone(metadata["settings"])
                self.assertEqual(metadata["time_reference"]["clock_qualification"], "unspecified")
                self.assertEqual(metadata["scientific_qualification"], "not_assessed")

    def test_nonformal_current_peak_method_still_validates_settings(self):
        contract = copy.deepcopy(PEAK_CONTRACT)
        del contract["settings"]["bandwidth_multiplier"]
        with self.assertRaisesRegex(ValueError, "explicit settings"):
            peak_time_metrics([1., 2., 3.], mass_th=524,
                              analysis_contract=contract, cohort_role="controlled_diagnostic")

    def test_legacy_species_ambiguity_does_not_invent_a_mass_result(self):
        for mass, charge, status in ((524, 1, "legacy_plus_one_numerical_equivalence"),
                                    (524, 2, "unavailable_ambiguous_legacy_mass_th"),
                                    (None, None, "unavailable_ambiguous_legacy_mass_th")):
            with self.subTest(mass=mass, charge=charge):
                result = peak_time_metrics([1., 1.2, 1.4, 2.], mass_th=mass, charge_state=charge,
                                          analysis_contract=PEAK_CONTRACT, cohort_role="formal_volume")
                self.assertEqual(result["status"], "evaluated")
                self.assertEqual(result["species"]["status"], status)
                self.assertEqual(result["species"]["mass_amu"], 524 if charge == 1 else None)
                self.assertIsNone(result["analysis_metadata"]["mass_axis"])
                self.assertNotIn("significant_kde_modes", result)
                self.assertIsInstance(result["significant_time_kde_modes"], int)

    def test_peak_metrics_unavailable_for_diagnostics_or_degenerate_samples(self):
        for times, role in (([], "formal_volume"), ([1.0, 2.0], "formal_volume"), ([1.0] * 13, "formal_volume"), ([1.0, 2.0, 3.0], "controlled_diagnostic")):
            with self.subTest(times=times, role=role):
                result = peak_time_metrics(times, mass_th=524, analysis_contract=PEAK_CONTRACT, cohort_role=role)
                self.assertIsNone(result["time_equivalent_resolution"])
                self.assertIsNone(result["fwhm"])
                metadata = result["analysis_metadata"]
                self.assertEqual(metadata["status"], result["status"])
                self.assertEqual(metadata["sample_count"], len(times))
                self.assertEqual(metadata["weight_sum"], float(len(times)))
                self.assertEqual(metadata["effective_sample_count"], float(len(times)))
                self.assertEqual(metadata["sample_sigma_ddof"], 1)
                self.assertEqual(metadata["weight_policy"], "equal_positive_relative_weights")
                self.assertEqual(metadata["units"]["time_width"], "ns")
                self.assertEqual(metadata["settings"], result["settings"])
                self.assertEqual(metadata["time_reference"]["clock_qualification"], "declared_by_analysis_contract")
                self.assertEqual(metadata["scientific_qualification"], "not_assessed")

    def test_peak_metrics_reject_missing_settings_and_invalid_times(self):
        contract = copy.deepcopy(PEAK_CONTRACT)
        del contract["settings"]["bandwidth_multiplier"]
        with self.assertRaises(ValueError):
            peak_time_metrics([1., 2., 3.], mass_th=524, analysis_contract=contract, cohort_role="formal_volume")
        with self.assertRaises(ValueError):
            peak_time_metrics([1., 2., float("nan")], mass_th=524, analysis_contract=PEAK_CONTRACT, cohort_role="formal_volume")

    def test_mirrored_nonretracing_turn_pairs_use_z_reflection_not_retrace(self):
        common = {"ion": 1, "vx_mm_us": 0.0, "vz_mm_us": 0.0}
        events = [
            {"kind": "drift_phase_origin", "t_us": 0.0, **common,
             "x_mm": 0.0, "y_mm": 0.0, "z_mm": 280.0, "vy_mm_us": 1.0},
            {"kind": "fast_turn", "n": 0, "t_us": 1.0, "x_mm": 0.1,
             "y_mm": 10.0, "z_mm": -280.0, "vy_mm_us": 1.0, **common},
            {"kind": "fast_turn", "n": 1, "t_us": 2.0, "x_mm": 0.2,
             "y_mm": 20.0, "z_mm": 280.0, "vy_mm_us": 1.0, **common},
            {"kind": "fast_turn", "n": 2, "t_us": 3.0, "x_mm": 0.2,
             "y_mm": 20.0, "z_mm": -280.0, "vy_mm_us": -1.0, **common},
            {"kind": "fast_turn", "n": 3, "t_us": 4.0, "x_mm": 0.1,
             "y_mm": 10.0, "z_mm": 280.0, "vy_mm_us": -1.0, **common},
            {"kind": "drift_phase_return", "k": 2.5, "t_us": 5.0, **common,
             "x_mm": 0.0, "y_mm": 0.0, "z_mm": -280.0, "vy_mm_us": -1.0},
        ]
        result = _mirrored_branch_turn_diagnostics(events, 2.5)[0]
        self.assertEqual(result["status"], "evaluated__tolerance_not_assigned")
        self.assertEqual(result["paired_turn_count"], 2)
        self.assertEqual(result["opposite_mirror_side_pair_count"], 2)
        self.assertTrue(all(value == 0.0 for value in
                            result["maximum_absolute_residuals"].values()))

        events[-1]["k"] = 3
        unavailable = _mirrored_branch_turn_diagnostics(events, 2.5)[0]
        self.assertEqual(
            unavailable["status"],
            "not_evaluated__exact_target_k_phase_return_required",
        )

    def test_single_particle_program_emits_the_required_topology_events(self):
        from msplatform.io.scientific_csv import iter_csv_rows

        lua = Path(shutil.which("lua") or shutil.which("lua5.1") or "C:/Program Files/SIMION-2020/lua.exe")
        if not lua.is_file():
            self.skipTest("Lua runtime unavailable")
        source = PROGRAM.read_text(encoding="utf-8-sig")
        output = source[source.index("-- The frozen sidecar"):
                        source.index("-- Official SIMION initialize/other_actions/terminate")]
        emitter = source[source.index("local function emit_cycle_events"):
                         source.index("function segment.initialize_run()")]
        detector_callback = source[source.index("    local detector_contact = detector_contact_sample("):
                                   source.index("  if ion_splat ~= 0 and not splat_event_emitted")]
        rejection = source[source.index("    if (not state.sequence_valid or return_sequence_error"):
                           source.index("    if pvy * ion_vy_mm < 0")]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            events = root / "events.csv"
            script = root / "events.lua"
            declaration = "{csv_writer_path=" + json.dumps(
                (REPOSITORY_ROOT / "src/msplatform/adapters/simion/resources/scientific_event_csv.lua").as_posix()
            ) + ",reconciliation_path=" + json.dumps(
                (REPOSITORY_ROOT / "src/msplatform/adapters/simion/resources/scientific_event_reconciliation.lua").as_posix()
            ) + ",events_path=" + json.dumps(events.as_posix()) + "}"
            setup = "local operating_point={scientific_event_output=" + declaration + "}\n"
            setup += r"""
ion_number=7
local function event_id() return 45 end
local prism_stage,return_sequence_error={[7]='p2_complete'},{}
local target_half_oscillation_count=2
local target_k_emitted,accelerator_safe_exit_observed={},{}
local y0_crossings,crossings,turns={},{},{}
local cycle_counters={[7]={state=function() return {accepted_main_turns=2} end}}
"""
            calls = r"""
initialize_scientific_output()
local function sample(kind, fields)
  local row={kind=kind,t_us=7.125,x_mm=1,y_mm=2,z_mm=3.125,
    vx_mm_us=4,vy_mm_us=5,vz_mm_us=6}
  for key,value in pairs(fields or {}) do row[key]=value end
  emit_cycle_events({row})
end
sample('mirror_turn',{accepted=true,half_cycles=2})
sample('central_plane',{stage='main_drift',direction=-1})
sample('slow_coordinate',{direction=1})
sample('drift_phase_origin')
sample('drift_phase_candidate',{period_ratio=1,half_cycles=2})
sample('drift_coordinate_return',{k_before=1,fractional_k=1,
  phase_crossing_t_us=7,phase_crossing_y_mm=0,phase_time_residual_us=.125,phase_period_us=2})
sample('drift_phase_return',{period_ratio=1,half_cycles=2,slow_coordinate_residual_mm=0})
assert(prism_stage[7]=='awaiting_return_p2_entry' and not return_sequence_error[7])
prism_stage[7]='awaiting_return_positive_mirror'
sample('mirror_turn',{stage='after_main_drift',side=1})
assert(prism_stage[7]=='awaiting_static_detector')
-- A second turn at this point is not a legal static return sequence.
sample('mirror_turn',{stage='after_main_drift',side=1})
assert(return_sequence_error[7]=='unexpected_post_return_mirror_turn')
"""
            detector_setup = r"""
local detected,splat_codes,splat_event_emitted,detector_native_contacts={},{},{},{}
local detector_box={0,0,0,2,4,0}
local detector_z=3
local px,py,pz,pvx,pvy,pvz,pt=1,2,4,4,5,-1,8
local dz=-2
ion_px_mm=1;ion_py_mm=2;ion_pz_mm=2
ion_vx_mm=4;ion_vy_mm=5;ion_vz_mm=-1;ion_splat=0;ion_instance=1
local function instrument_time_us() return 10 end
local function detector_contact_sample() return nil end
prism_stage[7]='awaiting_static_detector'
-- The enclosing before/after branch is represented by this fixture scope.
if true then
"""
            rejected = r"""
assert(detected[7] and prism_stage[7]=='static_detector_complete' and ion_splat==1)
ion_splat=0
local state={sequence_valid=false}
science_reconciler={record=function(kind,row,extra) write_scientific(kind,row,extra) end,finish=function() end}
local function reject_invalid_sequence()
"""
            finish = r"""
end
reject_invalid_sequence()
assert(ion_splat==4 and splat_codes[7]==4)
scientific_events:close()
"""
            script.write_text(setup + output + emitter + calls + detector_setup + detector_callback
                              + rejected + rejection + finish, encoding="utf-8")
            result = subprocess.run([str(lua), str(script)], cwd=root, capture_output=True,
                                    text=True, encoding="utf-8", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            rows = list(iter_csv_rows(events, ("kind", "ion", "t_us")))
            self.assertEqual([row["kind"] for row in rows], [
                "turn", "fast_turn", "central_plane", "central_plane_directional",
                "slow_coordinate_y0", "drift_phase_origin", "drift_phase_candidate",
                "target_k_phase_sample", "drift_coordinate_return", "drift_phase_return",
                "target_k", "return_positive_mirror_turn",
                "detector_plane", "detector", "splat", "splat",
            ])
            self.assertEqual({row["ion"] for row in rows}, {"45"})
            central = rows[3]
            self.assertEqual((central["direction_z"], central["z_mm"], central["t_us"]),
                             ("-1", "3.125", "7.125"))
            self.assertEqual((rows[4]["direction_y"], rows[4]["y_mm"]), ("1", "0"))
            self.assertEqual(rows[8]["phase_time_residual_us"], "0.125")
            self.assertEqual((rows[13]["direction_z"], rows[13]["z_mm"], rows[13]["t_us"]),
                             ("-1", "3", "9"))
            self.assertEqual((rows[-1]["code"], rows[-1]["termination_kind"], rows[-1]["physical_collision"]),
                             ("4", "programmatic_topology_rejection", "0"))
            self.assertEqual([central[key] for key in ("x_mm", "y_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")],
                             ["1", "2", "4", "5", "6"])
            # A real CSV writer failure must escape the actual producer, not become an empty PASS.
            events.unlink()
            events.mkdir()
            failed = subprocess.run([str(lua), str(script)], cwd=root, capture_output=True,
                                    text=True, encoding="utf-8", timeout=30)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("events.csv", failed.stderr)

    def test_p2_low_field_reference_event_preserves_phase_space(self):
        events = parse_events(
            "MRTOF_EVENT p2_low_field_reference ion=1 t_us=4.5 "
            "x_mm=0 y_mm=-0.4 z_mm=33 "
            "vx_mm_us=0 vy_mm_us=1.2 vz_mm_us=34.8\n"
        )
        self.assertEqual(events, [{
            "kind": "p2_low_field_reference",
            "ion": 1,
            "t_us": 4.5,
            "x_mm": 0,
            "y_mm": -0.4,
            "z_mm": 33,
            "vx_mm_us": 0,
            "vy_mm_us": 1.2,
            "vz_mm_us": 34.8,
        }])
        raw = parse_events(
            "MRTOF_EVENT p2_low_field_crossing ion=2 t_us=4.6 "
            "x_mm=0.1 y_mm=-0.3 z_mm=33 "
            "vx_mm_us=0.2 vy_mm_us=1.3 vz_mm_us=-34.7 "
            "inside_aperture=0 direction_ok=0\n"
        )[0]
        self.assertEqual(raw["inside_aperture"], 0)
        self.assertEqual(raw["direction_ok"], 0)
        self.assertEqual(raw["vz_mm_us"], -34.7)

    def test_p2_crossing_preserves_brackets_and_recomputes_velocity_and_angle(self):
        event = parse_events(
            "MRTOF_EVENT p2_low_field_crossing ion=1 t_us=18.2500625 "
            "x_mm=0 y_mm=-9.3 z_mm=33 vx_mm_us=0 "
            "vy_mm_us=1.400002 vz_mm_us=40.125001 inside_aperture=1 direction_ok=1 "
            "fraction=0.25 before_t_us=18.25 before_z_mm=32.984375 "
            "before_vy_mm_us=1.4 before_vz_mm_us=40.125 "
            "after_t_us=18.25025 after_z_mm=33.046875 "
            "after_vy_mm_us=1.400008 after_vz_mm_us=40.125004\n"
        )[0]
        fraction = ((event["z_mm"] - event["before_z_mm"])
                    / (event["after_z_mm"] - event["before_z_mm"]))
        self.assertEqual(fraction, event["fraction"])
        self.assertEqual(event["before_vy_mm_us"], 1.4)
        self.assertEqual(event["after_vz_mm_us"], 40.125004)
        reconstructed = {
            key: event[f"before_{key}"] + fraction
            * (event[f"after_{key}"] - event[f"before_{key}"])
            for key in ("t_us", "vy_mm_us", "vz_mm_us")
        }
        for key, value in reconstructed.items():
            self.assertAlmostEqual(value, event[key], places=11)
        self.assertAlmostEqual(
            math.degrees(math.atan2(reconstructed["vy_mm_us"], reconstructed["vz_mm_us"])),
            math.degrees(math.atan2(event["vy_mm_us"], event["vz_mm_us"])), places=11,
        )

    def test_prism_phase_space_uses_all_surface_arrivals_not_detector_survivors(self):
        def phase_event(
            kind: str, ion: int, time: float, x: float, y: float,
            vx: float, vy: float, vz: float, **extra: object,
        ) -> dict[str, object]:
            return {
                "kind": kind, "ion": ion, "t_us": time,
                "x_mm": x, "y_mm": y, "z_mm": 33.0,
                "vx_mm_us": vx, "vy_mm_us": vy, "vz_mm_us": vz,
                **extra,
            }

        events = [
            terminal(1, splat=1, x_mm=0.0, y_mm=-50.0, z_mm=97.0),
            terminal(2, splat=-1, x_mm=0.2, y_mm=-5.5, z_mm=-97.0),
            terminal(3, splat=2, x_mm=0.3, y_mm=100.0, z_mm=200.0),
            terminal(4, splat=3, x_mm=0.4, y_mm=150.0, z_mm=-250.0),
            phase_event("p2_low_field_crossing", 1, 1.0, -1.0, -2.0,
                        -1.0, 1.0, 10.0, inside_aperture=1, direction_ok=1),
            phase_event("p2_low_field_crossing", 2, 1.1, 0.0, 0.0,
                        0.0, 2.0, 10.0, inside_aperture=0, direction_ok=1),
            phase_event("p2_low_field_crossing", 3, 1.2, 1.0, 2.0,
                        1.0, 3.0, -10.0, inside_aperture=1, direction_ok=0),
            # The legacy event exists only for the accepted centre ray.  Its
            # presence must not hide the two rejected raw crossings above.
            phase_event("p2_low_field_reference", 1, 1.0, -1.0, -2.0,
                        -1.0, 1.0, 10.0),
        ]
        result = summarize_events(
            events, 25.5, 4, expected_particle_ids=(1, 2, 3, 4),
            mass_th=524.0, charge_e=1.0,
            source_transverse_reference={
                "center_particle_id": 1,
                "center_x_mm": 0.0, "center_vx_mm_per_us": 1.0,
                "mean_x_mm": 0.0, "mean_vx_mm_per_us": 1.0,
            },
        )
        diagnostic = result["prism_phase_space_diagnostic"]
        self.assertEqual(
            diagnostic["scope"],
            "all_source_particles_at_each_logged_surface__not_detector_survivors",
        )
        surface = diagnostic["surfaces"]["p2_fixed_observation_plane"]
        self.assertEqual(
            surface["observation_semantics"],
            "raw_plane_crossing_with_aperture_and_direction_flags",
        )
        self.assertEqual(surface["reached_particle_ids"], [1, 2, 3])
        self.assertEqual(surface["missing_particle_ids"], [4])
        self.assertEqual(surface["outside_declared_aperture_particle_ids"], [2])
        self.assertEqual(surface["failed_declared_direction_particle_ids"], [3])
        self.assertEqual(surface["wrong_axial_direction_particle_ids"], [3])
        self.assertEqual(surface["terminal_code_histogram_reached"], {
            "-1": 1, "1": 1, "2": 1,
        })
        self.assertEqual(surface["terminal_code_histogram_missing"], {"3": 1})
        self.assertEqual(
            surface["terminal_locations_reached"]["-1"]["location_event_count"], 1,
        )
        self.assertEqual(surface["terminal_locations_reached"]["-1"]["y"]["mean"], -5.5)
        self.assertEqual(
            surface["terminal_locations_missing"]["3"]["z"]["mean"], -250.0,
        )
        self.assertEqual(surface["slow_plane_angle"]["sample_count"], 3)
        self.assertEqual(surface["transverse_plane_angle"]["sample_count"], 3)
        components = surface["kinetic_energy_per_charge"]
        self.assertEqual(components["status"], "evaluated")
        self.assertEqual(components["Ex"]["sample_count"], 3)
        self.assertEqual(components["Ey"]["sample_count"], 3)
        self.assertEqual(components["Ez"]["sample_count"], 3)
        self.assertEqual(components["center_particle_id"], 1)
        self.assertGreater(components["center"]["Ez"], components["center"]["Ey"])
        target = components["fixed_observation_plane_target_diagnostic"]
        self.assertEqual(target["qualification"],
                         "diagnostic_only__low_field_plateau_not_formally_validated")
        self.assertEqual(
            target["axial_energy_acceptance"]["status"],
            "not_applicable__downstream_fields_intentionally_change_component_energies",
        )
        self.assertEqual(
            target["slow_energy_acceptance"]["status"],
            "not_applicable__downstream_fields_intentionally_change_component_energies",
        )
        self.assertIsNone(target["slow_energy_acceptance"]["absolute_tolerance_per_charge_v"])
        self.assertIsNone(target["axial_energy_acceptance"]["absolute_tolerance_per_charge_v"])
        for name in (
            "y_vs_slow_angle", "x_vs_transverse_angle",
            "slow_angle_vs_energy", "transverse_angle_vs_energy",
        ):
            with self.subTest(correlation=name):
                self.assertGreater(surface["correlations"][name], 0.9)
        self.assertEqual(result["detector_hit_count"], 0)

    def test_p2_energy_targets_and_downstream_drift_use_full_source_cohort(self):
        mass = 524.0
        component = lambda speed: 0.5 * mass * 1.66053906660e-27 * speed**2 * 1.0e6 / 1.602176634e-19
        events = [
            terminal(1, splat=1, x_mm=0.0, y_mm=1.0, z_mm=2.0),
            terminal(2, splat=-1, x_mm=3.0, y_mm=4.0, z_mm=5.0),
            terminal(3, splat=2, x_mm=6.0, y_mm=7.0, z_mm=8.0),
            {"kind": "accelerator_safe_exit", "ion": 1, "t_us": 0.5,
             "x_mm": 0.0, "y_mm": -53.0, "z_mm": -6.0,
             "vx_mm_us": 1.0, "vy_mm_us": 2.0, "vz_mm_us": -10.0,
             "from_instance": 3, "to_instance": 2},
            {"kind": "p2_low_field_crossing", "ion": 1, "t_us": 1.0,
             "x_mm": 0.0, "y_mm": 0.0, "z_mm": 33.0,
             "vx_mm_us": 1.0, "vy_mm_us": 2.0, "vz_mm_us": 10.0,
             "inside_aperture": 1, "direction_ok": 1},
            {"kind": "drift_phase_origin", "ion": 1, "t_us": 2.0,
             "x_mm": 0.0, "y_mm": 5.0, "z_mm": 280.0,
             "vx_mm_us": 0.0, "vy_mm_us": 1.0, "vz_mm_us": 0.0},
            {"kind": "central_plane_directional", "ion": 1, "n": 1, "direction_z": -1,
             "t_us": 3.0, "x_mm": 0.0, "y_mm": 6.0,
             "vx_mm_us": 0.0, "vy_mm_us": 1.0, "vz_mm_us": -10.0},
            {"kind": "slow_turn", "ion": 1, "n": 1, "t_us": 4.0,
             "x_mm": 0.0, "y_mm": 105.0, "z_mm": -280.0},
            {"kind": "target_k", "ion": 1, "k": 25.5, "t_us": 5.0,
             "x_mm": 0.0, "y_mm": 5.0, "z_mm": -280.0},
            {"kind": "drift_phase_origin", "ion": 2, "t_us": 2.1,
             "x_mm": 0.0, "y_mm": -2.0, "z_mm": 280.0,
             "vx_mm_us": 0.0, "vy_mm_us": 1.0, "vz_mm_us": 0.0},
            {"kind": "central_plane_directional", "ion": 2, "n": 1, "direction_z": -1,
             "t_us": 3.1, "x_mm": 0.0, "y_mm": -1.0,
             "vx_mm_us": 0.0, "vy_mm_us": 1.0, "vz_mm_us": -10.0},
            {"kind": "slow_turn", "ion": 2, "n": 1, "t_us": 4.1,
             "x_mm": 0.0, "y_mm": 98.0, "z_mm": -280.0},
        ]
        result = summarize_events(
            events, 25.5, 3, expected_particle_ids=(1, 2, 3),
            mass_th=mass, charge_e=1.0,
            theoretical_transverse_energy_per_charge_v=component(1.0),
            theoretical_axial_energy_per_charge_v=component(10.0),
            theoretical_release_slow_energy_per_charge_v=component(2.0),
            transverse_energy_tolerance_per_charge_v=0.05,
            slow_energy_tolerance_per_charge_v=0.05,
            axial_energy_tolerance_per_charge_v=0.05,
            source_transverse_reference={
                "center_particle_id": 1,
                "center_x_mm": 0.0, "center_vx_mm_per_us": 1.0,
                "mean_x_mm": 0.0, "mean_vx_mm_per_us": 1.0,
            },
        )
        diagnostic = result["prism_phase_space_diagnostic"]["surfaces"][
            "p2_fixed_observation_plane"
        ]["kinetic_energy_per_charge"]["fixed_observation_plane_target_diagnostic"]
        self.assertEqual(diagnostic["status"], "evaluated__diagnostic_only")
        self.assertAlmostEqual(diagnostic["measured_minus_theoretical_axial_energy_per_charge_v"], 0.0)
        self.assertAlmostEqual(diagnostic["measured_minus_theoretical_release_slow_energy_per_charge_v"], 0.0)
        self.assertEqual(
            diagnostic["slow_energy_acceptance"]["status"],
            "not_applicable__downstream_fields_intentionally_change_component_energies",
        )
        self.assertIsNone(diagnostic["slow_energy_acceptance"]["within_tolerance"])
        self.assertIsNone(diagnostic["axial_energy_acceptance"]["within_tolerance"])
        component_targets = result["prism_phase_space_diagnostic"]["surfaces"][
            "p2_fixed_observation_plane"
        ]["kinetic_energy_per_charge"]["component_target_diagnostic"]["components"]
        self.assertEqual(
            component_targets["Ex"]["acceptance"]["status"],
            "not_applicable__downstream_fields_intentionally_change_component_energies",
        )
        self.assertAlmostEqual(component_targets["Ey"]["measured_minus_theoretical_per_charge_v"], 0.0)
        self.assertAlmostEqual(component_targets["Ez"]["measured_minus_theoretical_per_charge_v"], 0.0)
        safe_exit = result["prism_phase_space_diagnostic"]["surfaces"][
            "accelerator_safe_exit"
        ]["kinetic_energy_per_charge"]["component_target_diagnostic"]
        self.assertEqual(safe_exit["comparison_scope"], "center_particle_only")
        for component_name in ("Ex", "Ey", "Ez"):
            acceptance = safe_exit["components"][component_name]["acceptance"]
            self.assertEqual(acceptance["status"], "evaluated__center_particle_only")
            self.assertTrue(acceptance["within_tolerance"])

        drift = result["downstream_drift_capability"]
        self.assertEqual(drift["scope"], "all_source_particles__not_detector_survivors")
        self.assertEqual(drift["first_main_drift"]["reached_particle_ids"], [1, 2])
        self.assertAlmostEqual(drift["first_main_drift"]["arrival_fraction"], 2 / 3)
        self.assertEqual(drift["target_k"]["reached_particle_ids"], [1])
        self.assertAlmostEqual(drift["target_k"]["fraction"], 1 / 3)
        self.assertEqual(drift["main_slow_turn"]["drift_length"]["mean"], 100.0)
        missing = drift["missing_first_main_drift_terminal_attribution"]
        self.assertEqual(missing["terminal_code_histogram"], {"2": 1})
        self.assertEqual(missing["particle_rows"][0]["z_mm"], 8.0)

    def test_safe_exit_signed_bias_uses_source_to_exit_delta(self):
        events = [
            terminal(1), terminal(2),
            {"kind": "accelerator_safe_exit", "ion": 1, "t_us": 0.5,
             "x_mm": 0.11, "y_mm": -53.0, "z_mm": -6.0,
             "vx_mm_us": 0.01005, "vy_mm_us": 2.0, "vz_mm_us": -10.0,
             "from_instance": 3, "to_instance": 2},
            {"kind": "accelerator_safe_exit", "ion": 2, "t_us": 0.6,
             "x_mm": 0.31, "y_mm": -53.0, "z_mm": -6.0,
             "vx_mm_us": 0.03005, "vy_mm_us": 2.0, "vz_mm_us": -10.0,
             "from_instance": 3, "to_instance": 2},
        ]
        result = summarize_events(
            events, 25.5, 2, expected_particle_ids=(1, 2), mass_th=524.0,
            charge_e=1.0,
            source_transverse_reference={
                "particle_count": 2, "center_particle_id": 1,
                "center_x_mm": 0.1, "center_vx_mm_per_us": 0.01,
                "mean_x_mm": 0.2, "mean_vx_mm_per_us": 0.02,
            },
            transverse_velocity_bias_tolerance_mm_per_us=0.0001,
        )
        bias = result["prism_phase_space_diagnostic"]["surfaces"][
            "accelerator_safe_exit"
        ]["signed_transverse_bias"]
        self.assertAlmostEqual(bias["center_delta_vx_mm_per_us"], 0.00005)
        self.assertAlmostEqual(bias["mean_delta_vx_mm_per_us"], 0.00005)
        self.assertAlmostEqual(bias["center_delta_x_mm"], 0.01)
        self.assertAlmostEqual(bias["mean_delta_x_mm"], 0.01)
        self.assertTrue(bias["passed"])

    def test_phase_space_center_requires_explicit_source_identity(self):
        events = [
            terminal(1), terminal(2),
            {"kind": "accelerator_safe_exit", "ion": 1, "t_us": 0.5,
             "x_mm": 0.1, "y_mm": -53.0, "z_mm": -6.0,
             "vx_mm_us": 1.0, "vy_mm_us": 2.0, "vz_mm_us": -10.0,
             "from_instance": 3, "to_instance": 2},
            {"kind": "accelerator_safe_exit", "ion": 2, "t_us": 0.6,
             "x_mm": 0.2, "y_mm": -53.0, "z_mm": -6.0,
             "vx_mm_us": 2.0, "vy_mm_us": 3.0, "vz_mm_us": -10.0,
             "from_instance": 3, "to_instance": 2},
        ]
        formal = summarize_events(
            events, 25.5, 2, expected_particle_ids=(1, 2), mass_th=524.0,
            charge_e=1.0,
            source_transverse_reference={
                "center_particle_id": None,
                "center_x_mm": None, "center_vx_mm_per_us": None,
                "mean_x_mm": 0.15, "mean_vx_mm_per_us": 1.5,
            },
        )["prism_phase_space_diagnostic"]["surfaces"]["accelerator_safe_exit"]
        self.assertIsNone(formal["center_state"])
        self.assertIsNone(formal["kinetic_energy_per_charge"]["center_particle_id"])
        self.assertIsNone(formal["kinetic_energy_per_charge"]["center"])
        self.assertEqual(
            formal["kinetic_energy_per_charge"]["component_target_diagnostic"][
                "comparison_scope"
            ],
            "unavailable__source_has_no_declared_center",
        )

        controlled = summarize_events(
            events, 25.5, 2, expected_particle_ids=(1, 2), mass_th=524.0,
            charge_e=1.0,
            source_transverse_reference={
                "center_particle_id": 2,
                "center_x_mm": 0.2, "center_vx_mm_per_us": 2.0,
                "mean_x_mm": 0.15, "mean_vx_mm_per_us": 1.5,
            },
        )["prism_phase_space_diagnostic"]["surfaces"]["accelerator_safe_exit"]
        self.assertEqual(controlled["center_state"]["ion"], 2)
        self.assertEqual(controlled["kinetic_energy_per_charge"]["center_particle_id"], 2)

    def test_prism_phase_space_pairs_p2_entry_and_exit_by_particle_id(self):
        def p2_event(kind: str, ion: int, time: float, vx: float, vy: float,
                     vz: float) -> dict[str, object]:
            return {
                "kind": kind, "ion": ion, "n": 2, "t_us": time,
                "x_mm": float(ion), "y_mm": 2.0 * ion, "z_mm": 33.0,
                "vx_mm_us": vx, "vy_mm_us": vy, "vz_mm_us": vz,
            }

        events = [
            terminal(1), terminal(2), terminal(3),
            p2_event("prism_entry", 1, 1.0, 0.0, 0.0, 10.0),
            p2_event("prism_pass", 1, 2.0, 1.0, 10.0, 10.0),
            p2_event("prism_entry", 2, 1.1, 0.0, 2.0, 10.0),
            p2_event("prism_pass", 3, 2.1, 0.0, 3.0, 10.0),
        ]
        result = summarize_events(
            events, 25.5, 3, expected_particle_ids=(1, 2, 3),
            mass_th=524.0, charge_e=1.0,
        )
        diagnostic = result["prism_phase_space_diagnostic"]
        self.assertEqual(
            diagnostic["surfaces"]["p2_entry"]["reached_particle_ids"], [1, 2],
        )
        self.assertEqual(
            diagnostic["surfaces"]["p2_exit"]["reached_particle_ids"], [1, 3],
        )
        for surface_name in ("p2_entry", "p2_exit"):
            components = diagnostic["surfaces"][surface_name]["kinetic_energy_per_charge"]
            self.assertEqual(components["status"], "evaluated")
            self.assertEqual(components["Ex"]["sample_count"], 2)
            self.assertEqual(components["Ey"]["sample_count"], 2)
            self.assertEqual(components["Ez"]["sample_count"], 2)
        paired = diagnostic["p2_entry_to_exit"]
        self.assertEqual(paired["common_particle_ids"], [1])
        self.assertAlmostEqual(paired["slow_angle_change"]["mean"], 45.0)
        self.assertAlmostEqual(
            paired["transverse_angle_change"]["mean"],
            math.degrees(math.atan2(1.0, 10.0)),
        )
        expected_energy_change = (
            0.5 * 524.0 * 1.66053906660e-27 * 101.0e6 / 1.602176634e-19
        )
        self.assertAlmostEqual(
            paired["kinetic_energy_change"]["mean"], expected_energy_change,
        )

    def test_paired_segment_angle_attribution_uses_same_particles_and_linear_residuals(self):
        def event(kind: str, ion: int, time: float, vx: float, vy: float,
                  vz: float, **extra: object) -> dict[str, object]:
            return {
                "kind": kind, "ion": ion, "t_us": time,
                "x_mm": float(ion), "y_mm": 2.0 * ion, "z_mm": 33.0,
                "vx_mm_us": vx, "vy_mm_us": vy, "vz_mm_us": vz,
                **extra,
            }

        events = [terminal(1), terminal(2), terminal(3)]
        for ion, scale in ((1, 1.0), (2, 2.0)):
            events.extend([
                event("accelerator_safe_exit", ion, 1.0, scale, scale, -10.0,
                      from_instance=7, to_instance=1),
                event("prism_entry", ion, 2.0, 2 * scale, 2 * scale, -10.0, n=1),
                event("prism_pass", ion, 3.0, 3 * scale, 3 * scale, -10.0, n=1),
                event("prism_entry", ion, 4.0, 4 * scale, 4 * scale, 10.0, n=2),
                event("prism_pass", ion, 5.0, 5 * scale, 5 * scale, 10.0, n=2),
            ])
        # Ion 3 reaches only P1 entry; the paired sets must expose its missing endpoints.
        events.append(event("prism_entry", 3, 2.2, 3.0, 3.0, -10.0, n=1))
        result = summarize_events(
            events, 25.5, 3, expected_particle_ids=(1, 2, 3),
            mass_th=524.0, charge_e=1.0,
        )
        paired = result["prism_phase_space_diagnostic"]["paired_angle_attribution"]
        direct = paired["accelerator_safe_exit_to_p1_exit"]
        self.assertEqual(direct["common_particle_ids"], [1, 2])
        self.assertIn("includes_intervening_drift_and_p1", direct["segment_semantics"])
        for surface_name in ("accelerator_safe_exit", "p1_exit", "p2_exit"):
            energy = result["prism_phase_space_diagnostic"]["surfaces"][surface_name][
                "kinetic_energy_per_charge"
            ]
            self.assertEqual(energy["Ex"]["sample_count"], 2)
            self.assertEqual(energy["Ey"]["sample_count"], 2)
            self.assertEqual(energy["Ez"]["sample_count"], 2)
            self.assertIn("component_target_diagnostic", energy)
        accelerator = paired["accelerator_safe_exit_to_p1_entry"]
        self.assertEqual(accelerator["common_particle_ids"], [1, 2])
        self.assertEqual(accelerator["missing_input_particle_ids"], [3])
        self.assertEqual(accelerator["missing_output_particle_ids"], [])
        self.assertEqual(accelerator["slow_plane"]["output_minus_input"]["sample_count"], 2)
        self.assertIsNotNone(accelerator["slow_plane"]["linear_output_vs_input"]["slope"])
        self.assertAlmostEqual(
            accelerator["slow_plane"]["linear_output_vs_input"]["residual"]["standard_deviation"],
            0.0, places=12,
        )
        self.assertIn("must_not_be_subtracted", accelerator["spread_semantics"])
        p1 = paired["p1_entry_to_p1_exit"]
        self.assertEqual(p1["common_particle_ids"], [1, 2])
        self.assertEqual(p1["missing_output_particle_ids"], [3])
        between = paired["p1_exit_to_p2_exit"]
        self.assertEqual(between["common_particle_ids"], [1, 2])
        self.assertIn("includes_intervening_transport_and_p2", between["segment_semantics"])
        self.assertEqual(paired["p2_entry_to_p2_exit"]["common_particle_ids"], [1, 2])

    def test_retired_patch_interface_event_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unknown_event_or_missing_fields"):
            parse_events(
                "MRTOF_EVENT patch_interface ion=1 name=obsolete region=obsolete "
                "face=z_max n=2 direction=-1 t_us=29 x_mm=0.1 y_mm=6 z_mm=102 "
                "vx_mm_us=0 vy_mm_us=1 vz_mm_us=-39\n"
            )

    def test_instance_transition_event_is_strict_and_numeric(self):
        line = (
            "MRTOF_EVENT instance_transition ion=1 t_us=29 instance=4 "
            "x_mm=0.1 y_mm=6 z_mm=0\n"
        )
        event = parse_events(line)[0]
        self.assertEqual(event["kind"], "instance_transition")
        self.assertEqual(event["instance"], 4)
        with self.assertRaisesRegex(ValueError, "invalid_instance_number"):
            parse_events(line.replace("instance=4", "instance=4.5"))

    def test_accelerator_pulse_off_event_preserves_instance_transition(self):
        line = (
            "MRTOF_EVENT accelerator_pulse_off ion=1 t_us=1.8675 "
            "from_instance=7 to_instance=1 x_mm=0 y_mm=-53 z_mm=-5.7\n"
        )
        event = parse_events(line)[0]
        self.assertEqual(event["from_instance"], 7)
        self.assertEqual(event["to_instance"], 1)
        with self.assertRaisesRegex(ValueError, "invalid_instance_number"):
            parse_events(line.replace("from_instance=7", "from_instance=3.5"))

    def test_accelerator_launch_vz_zero_is_diagnostic_not_nonmirror_reversal(self):
        line = (
            "MRTOF_EVENT accelerator_launch_vz_zero ion=2 "
            "direction_before=1 direction_after=-1 t_us=0.000062 "
            "x_mm=0 y_mm=-55.2 z_mm=36.8 "
            "vx_mm_us=0 vy_mm_us=1.35 vz_mm_us=0\n"
        )
        event = parse_events(line)[0]
        self.assertEqual(event["kind"], "accelerator_launch_vz_zero")
        self.assertEqual(event["direction_before"], 1)
        self.assertEqual(event["direction_after"], -1)
        result = summarize_events(
            [event, terminal(2)], 25.5, 1, expected_particle_ids=(2,),
        )
        self.assertNotIn("nonmirror_vz_reversal_observed", result["integrity_errors"])

    def assert_invalid(self, events, expected, splats, error):
        result = summarize_events(events, 25.5, splats, expected_particle_ids=expected)
        self.assertFalse(result["event_integrity_passed"])
        self.assertIn(error, result["integrity_errors"])
        for key in ("detection_rate", "target_k_fraction", "detector_tof_fwhm_us",
                    "mass_resolution_t_over_2fwhm", "target_k_handoff_histogram_half_height_bin_span_us"):
            self.assertIsNone(result[key], key)
        return result

    def test_complete_cohort_keeps_actual_losses_and_detector_metrics(self):
        events = ([terminal(i, splat=1) for i in range(1, 9)] + [terminal(9)]
                  + [event for ion in range(1, 9) for event in static_return_chain(ion)])
        result = summarize_events(events, 25.5, 9, expected_particle_ids=tuple(range(1, 10)),
                                  peak_analysis_contract=PEAK_CONTRACT, cohort_role="formal_volume", mass_th=524)
        self.assertTrue(result["all_losses_retained"])
        self.assertEqual(result["electrode_collision_count"], 1)
        self.assertEqual(result["detection_rate"], 8 / 9)
        self.assertGreater(result["mass_resolution_t_over_2fwhm"], 0)
        self.assertNotIn("target_k_handoff_tof_fwhm_us", result)
        self.assertEqual(result["target_k_handoff_histogram_half_height_bin_span_us"], 0.)
        self.assertEqual(result["target_k_handoff_histogram_analysis"]["sample_count"], 8)
        self.assertEqual(result["target_k_handoff_histogram_analysis"]["status"], "zero_variance")

    def test_volume_only_metrics_are_supplemental_to_all_particle_metrics(self):
        expected = tuple(range(1, 23))
        events = (
            [terminal(ion, splat=1) for ion in expected]
            + [event for ion in expected for event in static_return_chain(ion)]
        )
        result = summarize_events(
            events, 25.5, len(expected), expected_particle_ids=expected,
            volume_particle_id_min=14,
        )
        volume = result["volume_only"]
        self.assertEqual(result["detector_hit_count"], 22)
        self.assertEqual(volume["status"], "supplemental_not_formal_replacement")
        self.assertEqual(volume["particle_id_min"], 14)
        self.assertEqual(volume["expected_particle_count"], 9)
        self.assertEqual(volume["detector_hit_count"], 9)
        self.assertEqual(volume["detection_rate"], 1.0)
        self.assertIsNone(volume["detector_tof_fwhm_us"])
        self.assertIsNone(volume["mass_resolution_t_over_2fwhm"])

    def test_single_particle_topology_events_preserve_y0_and_full_period(self):
        events = [
            {"kind": "fast_turn", "ion": 1, "n": 1, "t_us": 1, "x_mm": 0, "y_mm": -1, "z_mm": -10, "vx_mm_us": 0, "vy_mm_us": -1, "vz_mm_us": 0},
            {"kind": "slow_turn", "ion": 1, "n": 1, "t_us": 2, "x_mm": 0, "y_mm": -100, "z_mm": 0},
            {"kind": "p1_plane", "ion": 1, "n": 1, "t_us": 2.5, "x_mm": 0, "y_mm": 10, "z_mm": -101, "vx_mm_us": 0, "vy_mm_us": -1, "vz_mm_us": -2},
            {"kind": "slow_coordinate_y0", "ion": 1, "n": 1, "direction_y": 1, "t_us": 3, "x_mm": 0, "y_mm": 0, "z_mm": 0, "vx_mm_us": 0, "vy_mm_us": 1, "vz_mm_us": -2},
            {"kind": "drift_phase_origin", "ion": 1, "t_us": 3.5, "x_mm": 0, "y_mm": 0, "z_mm": 0, "vx_mm_us": 0, "vy_mm_us": 1, "vz_mm_us": -2},
            {"kind": "drift_phase_candidate", "ion": 1, "k": 25.5, "t_us": 6.5, "x_mm": 0, "y_mm": 0, "z_mm": 0, "vx_mm_us": 0, "vy_mm_us": -1, "vz_mm_us": -2},
            {"kind": "target_k_phase_sample", "ion": 1, "k": 25.5, "t_us": 6.5, "x_mm": 0, "y_mm": 0, "z_mm": 0, "vx_mm_us": 0, "vy_mm_us": -1, "vz_mm_us": -2},
            {"kind": "drift_phase_return", "ion": 1, "k": 25.5, "t_us": 6.5, "x_mm": 0, "y_mm": 0, "z_mm": 0, "vx_mm_us": 0, "vy_mm_us": -1, "vz_mm_us": -2},
            {"kind": "slow_coordinate_y0", "ion": 1, "n": 2, "direction_y": -1, "t_us": 7, "x_mm": 0, "y_mm": 0, "z_mm": 0, "vx_mm_us": 0, "vy_mm_us": -1, "vz_mm_us": 2},
            {"kind": "drift_coordinate_return", "ion": 1, "k_before": 25, "fractional_k": 25.25, "phase_crossing_t_us": 6.5, "phase_crossing_y_mm": 0, "phase_time_residual_us": 0.5, "phase_period_us": 2.0, "t_us": 7, "x_mm": 0, "y_mm": 0, "z_mm": 0, "vx_mm_us": 0, "vy_mm_us": -1, "vz_mm_us": 2},
            {"kind": "central_plane_directional", "ion": 1, "n": 1, "direction_z": -1, "t_us": 4, "x_mm": 0, "y_mm": -2, "vx_mm_us": 0, "vy_mm_us": -1, "vz_mm_us": -2},
            {"kind": "central_plane_directional", "ion": 1, "n": 3, "direction_z": -1, "t_us": 6, "x_mm": 0, "y_mm": -2, "vx_mm_us": 0, "vy_mm_us": -1, "vz_mm_us": -2},
            terminal(1),
        ]
        result = summarize_events(
            events, 25.5, 1, expected_particle_ids=(1,), kinetic_energy_ev=4000.0, mass_th=524.0,
        )
        self.assertEqual(result["fast_z_turn_count"], 1)
        self.assertEqual(result["slow_y_turn_count"], 1)
        self.assertEqual(result["slow_coordinate_y0_inbound_crossing_count"], 1)
        self.assertEqual(result["slow_coordinate_y0_outbound_crossing_count"], 1)
        self.assertEqual(result["P1_plane_crossing_count"], 1)
        self.assertEqual(result["drift_phase_origin_count"], 1)
        self.assertEqual(result["drift_phase_return_count"], 1)
        self.assertEqual(result["drift_phase_candidate_count"], 1)
        self.assertEqual(result["target_k_phase_sample_count"], 1)
        self.assertEqual(result["target_k_phase_y_residuals_mm"], [0.0])
        self.assertEqual(result["drift_coordinate_return_count"], 1)
        self.assertEqual(result["drift_coordinate_return_diagnostics"][0]["k_before"], 25)
        self.assertEqual(result["drift_coordinate_return_diagnostics"][0]["fractional_k"], 25.25)
        self.assertEqual(result["same_direction_central_plane_periods_us"], [2.0])
        self.assertEqual(result["slow_drift_abs_lengths_from_y0_mm"], [100.0])
        self.assertEqual(len(result["effective_axial_width_W_mm"]), 1)
        self.assertGreater(result["effective_axial_width_W_median_mm"], 0.0)

    def test_prism_voltage_switch_event_is_strict_and_numeric(self):
        line = (
            "MRTOF_EVENT prism_voltage_switch ion=1 electrode=17 t_us=773.5 "
            "from_v=-179.1 to_v=0"
        )
        event = parse_events(line)[0]
        self.assertEqual(event["kind"], "prism_voltage_switch")
        self.assertEqual(event["electrode"], 17)
        self.assert_invalid(
            [event, terminal(1)], (1,), 1, "prism_voltage_switch_forbidden",
        )
        with self.assertRaisesRegex(ValueError, "invalid_event_counter"):
            parse_events(line.replace("electrode=17", "electrode=17.5"))

    def test_integer_target_is_rejected_for_opposite_mirror_return(self):
        with self.assertRaisesRegex(ValueError, "odd half-integer"):
            summarize_events([], 25, 0, expected_particle_ids=(1,))

    def test_return_p1_event_is_forbidden_after_positive_mirror_turn(self):
        event = {
            "kind": "return_p1_pass", "ion": 1, "t_us": 14,
            "x_mm": 0, "y_mm": 0, "z_mm": 0,
            "vx_mm_us": 0, "vy_mm_us": -1, "vz_mm_us": -1,
        }
        self.assert_invalid(
            [terminal(1, splat=1), *static_return_chain(1), event], (1,), 1,
            "return_p1_forbidden__p1_is_injection_only",
        )

    def test_detector_without_static_return_chain_fails_closed(self):
        self.assert_invalid(
            [terminal(1, splat=1), detector(1)], (1,), 1,
            "invalid_static_detector_event_chain",
        )

    def test_static_return_rejects_wrong_prism_direction_and_nonmirror_reversal(self):
        wrong_direction = static_return_chain(1)
        next(event for event in wrong_direction if event["kind"] == "return_p2_pass")["vz_mm_us"] = -1
        self.assert_invalid(
            [terminal(1, splat=1), *wrong_direction], (1,), 1,
            "invalid_static_detector_event_chain",
        )
        reversal = {
            "kind": "nonmirror_reversal", "ion": 1,
            "direction_before": 1, "direction_after": -1, "t_us": 10,
            "x_mm": 0, "y_mm": 0, "z_mm": 0,
            "vx_mm_us": 0, "vy_mm_us": -1, "vz_mm_us": 0,
        }
        self.assert_invalid(
            [terminal(1), reversal], (1,), 1, "nonmirror_vz_reversal_observed",
        )

    def test_detector_requires_complete_nonretracing_mirror_pair_evidence(self):
        chain = [event for event in static_return_chain(1)
                 if event["kind"] != "fast_turn"]
        self.assert_invalid(
            [terminal(1, splat=1), *chain], (1,), 1,
            "mirrored_nonretracing_branch_turn_evidence_incomplete",
        )

    def test_no_completion_or_source_never_infers_population_from_events(self):
        result = self.assert_invalid([terminal(1)], (1,), None, "missing_or_multiple_fly_completion")
        self.assertEqual(result["particle_terminal_count"], 1)
        result = self.assert_invalid([], None, None, "missing_frozen_particle_source")
        self.assertIsNone(result["expected_particle_count"])
        self.assertFalse(result["all_losses_retained"])

    def test_missing_identity_blocks_metrics_even_with_usable_peak(self):
        events = [terminal(i) for i in range(1, 9)] + [detector(i) for i in range(1, 9)]
        result = self.assert_invalid(events, tuple(range(1, 11)), 10, "missing_particle_terminal_events")
        self.assertEqual(result["missing_terminal_particle_ids"], [9, 10])
        self.assertEqual(result["detector_hit_count"], 8)
        self.assertEqual(len(result["detector_tof_us"]), 8)

    def test_duplicate_and_unknown_ids_cannot_replace_missing_particle(self):
        result = self.assert_invalid([terminal(1), terminal(1)], (1, 2), 2, "duplicate_particle_events")
        self.assertEqual(result["duplicate_event_particle_ids"]["terminal"], [1])
        self.assertEqual(result["unique_particle_terminal_count"], 1)
        result = self.assert_invalid([terminal(1), terminal(9)], (1, 2), 2, "unknown_particle_ids")
        self.assertEqual(result["unknown_particle_ids"], [9])
        for kind in ("detector", "target_k", "splat"):
            event = ({**detector(1), "kind": kind, **({"k": 25} if kind == "target_k" else {})}
                     if kind != "splat" else {"kind": kind, "ion": 1, "code": -1, "turns": 2, "t_us": 100})
            with self.subTest(kind=kind):
                self.assert_invalid([terminal(1), event, event], (1,), 1, "duplicate_particle_events")

    def test_splat_fallback_is_counted_once_and_conflicts_are_rejected(self):
        splat = {"kind": "splat", "ion": 1, "code": -1, "t_us": 100, "turns": 2}
        result = summarize_events([splat], 25.5, 1, expected_particle_ids=(1,))
        self.assertTrue(result["event_integrity_passed"])
        self.assertEqual(result["splat_code_missing_count"], 0)
        result = summarize_events([splat, terminal(1)], 25.5, 1, expected_particle_ids=(1,))
        self.assertEqual(result["particle_terminal_count"], 1)
        self.assertEqual(result["splat_fallback_event_count"], 0)
        self.assert_invalid([splat, terminal(1, splat=1)], (1,), 1, "splat_terminal_reason_conflict")

    def test_solver_count_must_equal_frozen_source_count(self):
        self.assert_invalid([terminal(1)], (1,), 2, "fly_splat_count_differs_from_source")
        result = summarize_events([terminal(1)], 25.5, 1, expected_particle_ids=(1,), completion_count=2)
        self.assertFalse(result["event_integrity_passed"])

    def test_strict_event_anchor_never_salvages_prefixed_or_malformed_events(self):
        line = ("MRTOF_EVENT terminal ion=1 splat=-1 t_us=100 turns=2 x_mm=0 y_mm=0 z_mm=0 "
                "vx_mm_us=0 vy_mm_us=0 vz_mm_us=0 central_crossings=2")
        self.assertEqual(parse_events("status," + line + "\n"), [])
        for malformed in (line + " broken", line + " ion=2", line.replace("turns=2", "turns="),
                          line.replace("t_us=100", "t_us=nan"), line.replace("ion=1", "ion=1.5")):
            with self.subTest(line=malformed), self.assertRaises(ValueError):
                parse_events(malformed)
        self.assertEqual(len(parse_events(line + "\n")), 1)
        with self.assertRaisesRegex(ValueError, "incomplete_log_event"):
            parse_events(line.rsplit(" ", 1)[0] + "\n")

    def test_all_four_sources_have_contract_derived_ids_counts_and_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = fixture_manifest(Path(directory))
            manifest = json.loads(path.read_text(encoding="utf-8"))
            for key in SOURCE_COUNT_KEYS:
                source = load_particle_source(path, key)
                record = manifest[key]
                self.assertEqual(list(source["expected_particle_ids"]), record["expected_particle_ids"])
                self.assertEqual(len(source["expected_particle_ids"]), record["particle_count"])
                self.assertEqual(source["target_k"], 25.5)
                self.assertEqual(source["provenance"]["fly2_sha256"], record["sha256"])

    def test_modified_source_contract_or_id_record_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = fixture_manifest(root)
            original = json.loads(path.read_text(encoding="utf-8"))
            for key, value in (("particle_count", 2), ("expected_particle_ids", [2]),
                               ("expected_particle_ids_sha256", "0" * 64),
                               ("particle_count_contract_key", "candidate_bunch_particle_count")):
                changed = copy.deepcopy(original)
                changed["center_fly2"][key] = value
                path.write_text(json.dumps(changed), encoding="utf-8")
                with self.subTest(key=key), self.assertRaises(ValueError):
                    load_particle_source(path, "center_fly2")
            path.write_text(json.dumps(original), encoding="utf-8")
            for filename in ("center_fly2.fly2", "simion_prototype_contract.json"):
                target = root / filename
                payload = target.read_bytes()
                target.write_bytes(payload + b" ")
                with self.subTest(filename=filename), self.assertRaises(ValueError):
                    load_particle_source(path, "center_fly2")
                target.write_bytes(payload)

    def test_recorded_schema3_manifest_keeps_mirror_diagnostic_out_of_full_center(self):
        with tempfile.TemporaryDirectory() as directory:
            path = recorded_schema3_fixture_manifest(Path(directory))
            diagnostic = load_particle_source(path, "mirror_internal_diagnostic_center_fly2")
            self.assertEqual(diagnostic["axial_kinetic_energy_ev"], 4000.0)
            self.assertEqual(diagnostic["provenance"]["source_key"], "mirror_internal_diagnostic_center_fly2")
            with self.assertRaisesRegex(ValueError, "full MR-TOF center remains unpublished"):
                load_particle_source(path, "full_mrtof_center_fly2")
            manifest = json.loads(path.read_text(encoding="utf-8"))
            manifest["mirror_internal_diagnostic_center_fly2"]["source_profile_id"] = "full_mrtof_center"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "does not bind its named source profile"):
                load_particle_source(path, "mirror_internal_diagnostic_center_fly2")

    def test_legacy_manifest_has_no_executable_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            path = fixture_manifest(Path(directory))
            manifest = json.loads(path.read_text(encoding="utf-8"))
            manifest["schema_version"] = 1
            path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_particle_source(path, "center_fly2")

    def test_cli_exit_code_tracks_integrity_and_selected_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = fixture_manifest(root)
            log = root / "stdout.log"
            output = root / "summary.json"
            event = ("MRTOF_EVENT terminal ion=1 splat=-1 t_us=100 turns=2 x_mm=0 y_mm=0 z_mm=0 "
                     "vx_mm_us=0 vy_mm_us=0 vz_mm_us=0 central_crossings=2\n")
            for suffix, expected_code in (("status,Fly completed. 1 splats, 1 seconds\n", 0),
                                          ("status,Fly completed.\n", 1), ("", 1)):
                log.write_text(event + suffix, encoding="utf-8")
                result = subprocess.run([sys.executable, "-m",
                    "msplatform.cli", "mr-recorded-event-report", "--log", str(log), "--output", str(output),
                    "--recorded-input-manifest", str(manifest), "--recorded-source-key", "center_fly2"],
                    cwd=root, capture_output=True, text=True,
                    timeout=30, check=False)
                self.assertEqual(result.returncode, expected_code, result.stderr)
                self.assertIn("=PASS" if expected_code == 0 else "=FAIL", result.stdout)
                summary = json.loads(output.read_text(encoding="utf-8"))
                self.assertEqual(summary["event_integrity_passed"], expected_code == 0)
            log.write_text(event + "status,Fly completed. 1 splats\n" * 2, encoding="utf-8")
            summary = write_recorded_event_report(log, output, input_manifest=manifest, source_key="center_fly2")
            self.assertFalse(summary["event_integrity_passed"])
            self.assertEqual(summary["fly_completion_count"], 2)
            original = output.read_bytes()
            retired = subprocess.run(
                [sys.executable, "-m", "msplatform.backends.simion.mr_event_analysis",
                 str(log), str(output), "--input-manifest", str(manifest), "--source-key", "center_fly2"],
                cwd=root, capture_output=True, text=True, timeout=30, check=False,
            )
            self.assertNotEqual(retired.returncode, 0)
            self.assertIn("No module named msplatform.backends.simion.mr_event_analysis", retired.stderr)
            self.assertEqual(output.read_bytes(), original)

    def test_recorded_report_cli_rejects_input_aliases_and_preserves_original_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = fixture_manifest(root)
            log = root / "stdout.log"
            log.write_text(
                "MRTOF_EVENT terminal ion=1 splat=-1 t_us=100 turns=2 x_mm=0 y_mm=0 z_mm=0 "
                "vx_mm_us=0 vy_mm_us=0 vz_mm_us=0 central_crossings=2\n"
                "status,Fly completed. 1 splats, 1 seconds\n", encoding="utf-8",
            )
            sources = (log, manifest, root / "simion_prototype_contract.json", root / "center_fly2.fly2")
            originals = {path: path.read_bytes() for path in sources}
            hard_link = root / "log-link.json"
            hard_link.hardlink_to(log)
            aliases = (*sources, root / ".." / root.name / log.name, hard_link)
            if sys.platform == "win32":
                aliases = (*aliases, root / log.name.upper())
            command = [sys.executable, "-m", "msplatform.cli", "mr-recorded-event-report", "--log", str(log),
                       "--recorded-input-manifest", str(manifest), "--recorded-source-key", "center_fly2"]
            for output in (root / "report.json", *aliases):
                with self.subTest(output=output):
                    result = subprocess.run([*command, "--output", str(output)], cwd=root, capture_output=True,
                                            text=True, timeout=30, check=False)
                    if output == root / "report.json":
                        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                        self.assertTrue(json.loads(output.read_text(encoding="utf-8"))["event_integrity_passed"])
                    else:
                        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)
                        self.assertIn("report output aliases a recorded input", result.stdout)
                    self.assertEqual({path: path.read_bytes() for path in sources}, originals)
                    self.assertTrue(hard_link.samefile(log))

    def test_recorded_report_cannot_overwrite_explicit_event_csv(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = fixture_manifest(root)
            log, events = root / "stdout.log", root / "events.csv"
            log.write_text("status,Fly completed. 1 splats, 1 seconds\n", encoding="utf-8")
            events.write_text(
                "kind,ion,splat,t_us,turns,x_mm,y_mm,z_mm,vx_mm_us,vy_mm_us,vz_mm_us,central_crossings\n"
                "terminal,1,-1,100,2,0,0,0,0,0,0,2\n", encoding="utf-8",
            )
            original = events.read_bytes()
            source = {"input_manifest": manifest, "source_key": "center_fly2",
                      "scientific_event_output": {"events_path": str(events)}}
            summary = write_recorded_event_report(log, root / "report.json", **source)
            self.assertTrue(summary["event_integrity_passed"])
            with self.assertRaisesRegex(ValueError, "report output aliases a recorded input"):
                write_recorded_event_report(log, events, **source)
            self.assertEqual(events.read_bytes(), original)

    def test_terminal_instance_and_voltage_are_optional_backward_compatible_fields(self):
        legacy = ("MRTOF_EVENT terminal ion=1 splat=-1 t_us=100 x_mm=0 y_mm=0 z_mm=0 "
                  "vx_mm_us=0 vy_mm_us=0 vz_mm_us=0 turns=2 central_crossings=2")
        current = legacy.replace("splat=-1", "splat=-1 instance=2 volts=0")
        self.assertNotIn("instance", parse_events(legacy)[0])
        self.assertEqual(parse_events(current)[0]["instance"], 2)
        self.assertEqual(parse_events(current)[0]["volts"], 0)

    def test_geometric_exit_event_parses_as_a_complete_velocity_state(self):
        event = parse_events(
            "MRTOF_EVENT accelerator_geometric_exit ion=7 localization=linear_bracket "
            "t_us=1.25 x_mm=0.1 y_mm=-55 z_mm=0 "
            "vx_mm_us=0.2 vy_mm_us=1.3 vz_mm_us=-34.7\n"
        )[0]
        self.assertEqual(event["kind"], "accelerator_geometric_exit")
        self.assertEqual(event["ion"], 7)
        self.assertEqual(event["vz_mm_us"], -34.7)

    def test_collision_geometry_names_shared_id_and_refuses_ambiguous_overlap(self):
        geometry = {
            "mesh_mm_per_gu": 0.25,
            "mirror_electrodes": [], "mirror_slot": [-1, -1, -1, 1, 1, 1],
            "mirror_inner_shield_slot": [-1, -1, -1, 1, 1, 1],
            "mirror_ground_shields": [{"box": [-5, 20, -10, 5, 30, -9]}],
            "mirror_e_closures": [],
            "stripe_electrodes": [{
                "id": 12, "x": [-2, 2],
                "polygon_yz_mm": [[-1, -10], [1, -10], [1, -9], [-1, -9]],
                "terminal_polygon_yz_mm": [[40, 40], [41, 40], [41, 41], [40, 41]],
            }],
            "stripe_slot": [-1, 50, 50, 1, 51, 51],
            "central_ground_electrodes": [{
                "x": [-2, 2],
                "polygon_yz_mm": [[-1, -10], [1, -10], [1, -9], [-1, -9]],
            }],
            "central_ground_slots": [],
            "prism_electrodes": [],
            "prism_ground_shields": [{
                "id": 20, "x": [-5, 5],
                "outer_polygon_yz_mm": [[-10, -10], [-3, -10], [-3, 10], [-10, 10]],
                "body_sections": [{
                    "x": [-5, 5],
                    "polygon_yz_mm": [[-10, -10], [-3, -10], [-3, 10], [-10, 10]],
                }],
                "rectangular_slots_mm": [],
                "prism_clearance_polygon_yz_mm": [[-9, 0], [-8, -1], [-8, 1]],
                "cross_aperture": {},
            }],
        }
        events = [
            {"kind": "accelerator_safe_exit", "ion": 1, "t_us": 1},
            {"kind": "terminal", "ion": 1, "splat": -1, "t_us": 2,
             "x_mm": 0, "y_mm": -5, "z_mm": -10},
            {"kind": "terminal", "ion": 2, "splat": -1, "t_us": 3,
             "x_mm": 3, "y_mm": 25, "z_mm": -9.5},
            {"kind": "terminal", "ion": 3, "splat": -1, "t_us": 4,
             "x_mm": 0, "y_mm": 0, "z_mm": -9.5},
        ]
        result = collision_diagnostics(events, geometry)
        self.assertEqual(result["collision_component_histogram"], {
            "mirror_inner_ground_shields": 1,
            "p2_central_prism_ground_shield": 1,
            "unclassified": 1,
        })
        self.assertEqual(result["electrode_id_histogram"], {"15": 1, "20": 1})
        self.assertEqual(result["dominant_collision_component"], "p2_central_prism_ground_shield")
        first = result["collision_particles"][0]
        self.assertEqual(first["component"], "p2_central_prism_ground_shield")
        self.assertEqual(first["last_completed_stage"], "accelerator_safe_exit")
        ambiguous = result["collision_particles"][2]
        self.assertEqual(ambiguous["component"], "unclassified")
        self.assertEqual({item["component"] for item in ambiguous["candidate_components"]}, {
            "central_ion_foil_2_ground", "stripe_set_1",
        })


    def test_ip_contacts_respect_normalized_csg_and_preserve_early_detector_loss(self):
        def box(low, high):
            return dict(shape="box", min_mm=low, max_mm=high)
        hole = box([-.4, -59, 6.2], [.4, -51, 7.9])
        geometry = dict(mesh_mm_per_gu=.25, ion_processor_electrodes=[
            dict(name="lp_pull", electrode_id=5, solids=[box([-1, -94.5, 7.3], [1, -34, 7.8])], cutouts=[hole]),
            dict(name="lp_side_upper", electrode_id=7, solids=[box([2, -94.5, 8.8], [2.5, -34, 9.4])], cutouts=[]),
            dict(name="lp_commonmode_shield", electrode_id=14,
                 solids=[box([-3.5, -94.5, 6.3], [3.5, -34, 6.8])], cutouts=[hole]),
            dict(name="rod", electrode_id=1,
                 solids=[dict(shape="cylinder3d", endpoints_mm=[[20, 0, 0], [20, 5, 0]], radius_mm=1)], cutouts=[]),
        ], detector=dict(id=25, box=[-25, -87, 95, 25, -37, 97]), prism_ground_shields=[
            dict(id=20, x=[-12, 12], body_sections=[dict(x=[-12, 12], polygon_yz_mm=[
                [-3, -97], [-32, -97], [-32, 97], [-3, 97], [-3, 21], [3, 21], [3, -21], [-3, -21]])],
                prism_clearance_polygon_yz_mm=[[0, 0], [-26, -26], [-26, 26]],
                rectangular_slots_mm=[[-2, -28, -97, 2, -4, 97], [-2, -32, -40, 2, 3, 40]])])
        points = {38: [-.399999995755, -54.0359636339, 7.60239017994],
                  75: [1.99999999652, -58.2956459256, 9.17533951664],
                  91: [.378585637199, -61.0689806762, 6.29999999628],
                  19: [.819742095072, -57.8713608767, 97.000000037],
                  65: [-1.68013344731, -55.5252684328, 97.0000000064],
                  101: [0, -55, 7.55], 102: [20, 2, .9], 103: [20, 6, 0],
                  11: [-.0117201483797, -2.27132965096, -96.0000001415]}
        events = [dict(kind="terminal", ion=ion, splat=-1, t_us=100, turns=48,
                       central_crossings=48, **dict(zip(("x_mm", "y_mm", "z_mm"), point)))
                  for ion, point in points.items()]
        original = copy.deepcopy(events)
        particles = {v["ion"]: v for v in collision_diagnostics(events, geometry)["collision_particles"]}
        for ion, name in ((38, "lp_pull"), (75, "lp_side_upper"), (91, "lp_commonmode_shield"), (102, "rod")):
            self.assertEqual(particles[ion]["component"], "ion_processor_" + name)
        for ion in (19, 65):
            self.assertEqual(particles[ion]["component"], "detector")
            self.assertIsNone(particles[ion]["last_completed_stage"])
        for ion in (11, 101, 103):
            self.assertEqual(particles[ion]["component"], "unclassified")
        self.assertEqual(events, original)  # A physical detector contact does not create a detected event.


if __name__ == "__main__":
    unittest.main()

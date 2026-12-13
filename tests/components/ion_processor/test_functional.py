"""Solver-free contracts for preparation and synthetic event normalization.

Synthetic events exercise validation and acceptance arithmetic; they are not
particle simulations or evidence for the device's physical performance.
"""

from __future__ import annotations
from msplatform.components.ion_processor import population_analysis
from msplatform.components.ion_processor import observation_contracts
from tests.components.ion_processor.test_support.manifest_fixture import publish_fixture_manifest
from msplatform.components.ion_processor.native_geometry import native_projection
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.applications.ion_processor import _native_stage_resource
from msplatform.applications import ip_population_analysis as ip_analysis
from msplatform.results.ip_particle_state import particle_state_path, read_particle_state
from msplatform.inputs.ip_native_inputs import validate_native_config
from msplatform.applications import ip_field_adoption as field_reference

import msplatform.execution.manifest_publication as _canonical_manifest_publication
import msplatform.execution.manifest_verification as _canonical_manifest_verification
from msplatform.adapters.simion.native_completion import retention_api as _manifest_retention_api

import copy
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.adapters.simion.collision_hs1 import adapt_hs1_for_repeat_fly
from msplatform.contracts.particle_count_policy import POLICY_PATH
from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.execution.inputs import enumerate_python_sources, python_import_roots
from msplatform.io.release_state_table import read_release_state_table
from msplatform.particle_release.release import generate_release_states, validate_materialized_release
from msplatform.applications import ip_native_preparation as functional
from msplatform.components.ion_processor.timing import derive_native_timing


PROJECT = Path(__file__).resolve().parents[3] / "src/msplatform/components/ion_processor"
HS1_SOURCE_FIXTURE = """-- Inert source-shape fixture; not the official collision algorithm.
local HS1 = {segment={}}
adjustable _gas_mass_amu = 4
adjustable _temperature_k = 273
adjustable _pressure_pa = 0.53
adjustable _sigma_m2 = 2.27e-18
adjustable _mean_free_path_mm = -1
adjustable _steps_per_MFP = 20
adjustable _random_seed = 1
adjustable _mark_collisions = 1
adjustable _trace_level = 0
local max_timestep
local is_initialized = false
local ke_averages = {}
local last_collision_times = {}
local trace_count = 0
local function unchanged_collision_body(vx, vy, vz)
    -- Sentinel arithmetic is deliberately nonphysical and must stay unchanged.
    return vx + vy * vz
end
HS1.fixture_body = unchanged_collision_body
return HS1
"""


def load_config() -> dict:
    """Load the same current scientific inputs as the public prepare boundary."""
    config = {name: functional.read_json(PROJECT / "config" / f"{name}.json")
              for name in ("baseline", "gas_environment", "numerics", "source", "acceptance", "native_operating_point")}
    config["source_profile"] = "functional"
    config["native_timing"] = derive_native_timing(config["baseline"])
    return config


def event_fixture(config: dict) -> list[dict]:
    """Construct explicit synthetic event rows with exact shared source states."""
    b = config["baseline"]
    g, s = b["geometry"], b["schedule"]
    rows = []
    for state in generate_release_states(config["source"]):
        initial = dict(particle_id=state["particle_id"], event="source", reason="none",
                       t_us=0, x_mm=state["x_mm"], y_mm=state["y_mm"], z_mm=state["z_mm"],
                       vx_mm_us=state["vx_m_s"] / 1000, vy_mm_us=state["vy_m_s"] / 1000,
                       vz_mm_us=state["vz_m_s"] / 1000)
        rows.append(initial)
        for name, time, x in (
            ("hp_enter", 100, g["guide_length_mm"]),
            ("capture", s["capture_end_us"], g["hp_center_mm"]),
            ("transfer", s["transfer_end_us"], g["lp_center_mm"]),
            ("pre_extraction", config["native_timing"]["primary_quench_us"], g["lp_center_mm"]),
        ):
            rows.append({**initial, "event": name, "t_us": time, "x_mm": x,
                         "y_mm": 0, "z_mm": 0, "vx_mm_us": 0,
                         "vy_mm_us": 0, "vz_mm_us": 0})
        # Construct an explicit 4000 eV fixture independent of source spread;
        # this prescribed state is never presented as solver dynamics.
        speed = math.sqrt(2*4000*1.602176634e-19/(state["mass_amu"]*1.66053906660e-27))/1000
        exit_row = {**initial, "event": "extraction_exit", "reason": "acceptance_surface",
                    "t_us": s["extraction_start_us"] + 1, "x_mm": g["lp_center_mm"],
                    "y_mm": g["extraction_end_y_mm"], "z_mm": 0,
                    "vx_mm_us": 0, "vy_mm_us": speed, "vz_mm_us": 0}
        rows.extend([exit_row, {**exit_row, "event": "terminal"}])
    return rows


class FunctionalContractTests(unittest.TestCase):
    def test_current_author_inputs_require_explicit_shield_aperture(self) -> None:
        config = load_config()
        del config["baseline"]["native_geometry"]["shield_extraction_slit_width_mm"]
        with self.assertRaisesRegex(ValueError, "explicit shield extraction aperture"):
            validate_native_config(config)

    """Exercise current configuration, frozen projections, and full source IDs."""

    def setUp(self) -> None:
        self.config = {**load_config(), "particle_state_format": "ip_event_parquet_v1"}
        self.temporary = tempfile.TemporaryDirectory(prefix="ion_processor_contract_test_")
        self.addCleanup(self.temporary.cleanup)
        self.run = Path(self.temporary.name) / "run"
        for name in ("inputs", "simion", "results"):
            (self.run / name).mkdir(parents=True, exist_ok=True)

    def write_events(self, rows: list[dict], *, malformed=False) -> Path:
        from msplatform.io.ip_native_events import FORMAT, SCHEMA, VALUES, publish_native_events
        from msplatform.io.manifest_records import file_record
        from msplatform.io.scientific_parquet import publish_rows
        from msplatform.results.ip_continuation import IP_POPULATION_EVENT_INPUT

        model = self.run / "inputs/resolved_model.json"
        functional.write_json(model, self.config)
        work = Path(tempfile.mkdtemp(prefix="stopped-native-", dir=self.run.parent)).resolve()
        target = work / "native_events.parquet"
        typed = ({**row, **{key: float(row[key]) for key in VALUES}} for row in rows)
        if malformed:
            # One intentionally forged codec payload exercises the analyzer refusal.
            publish_rows(target, SCHEMA, typed)
        else:
            publish_native_events(target, typed)
        functional.write_json(work / IP_POPULATION_EVENT_INPUT, {
            "schema_version": 1, "role": "ion_processor_population_event_input",
            "run": str(self.run.resolve()), "resolved_model": file_record(model, "required_evidence"),
            "batches": [{**file_record(target, "required_evidence"), "format": FORMAT}],
        })
        self.event_work = work
        return target

    def analyze_fixture(self):
        return ip_analysis.analyze(self.run, native_work=self.event_work)

    def private_analysis_arguments(self):
        from msplatform.io.manifest_records import file_record

        inventory = self.run / "inputs/analysis_code_inventory.json"
        if not inventory.is_file():
            functional.write_json(inventory, {"code_root": str((self.run / "inputs/code").resolve())})
        return ["--run", str(self.run), "--native-event-work", str(self.event_work),
                "--analysis-code-inventory", str(inventory),
                "--analysis-code-sha256", file_record(inventory)["sha256"]]

    def test_validate_current_config(self) -> None:
        validate_native_config(self.config)

    def test_authored_zero_pressure_reaches_selected_hs1_without_collision_draws(self) -> None:
        """Software witness on real prepared gas and selected HS1, not a SIMION Fly."""
        selected = os.environ.get("MASS_SPECTROMETRY_INSTALLED_IP_HS1_SOURCE")
        if "MASS_SPECTROMETRY_INSTALLED_IP_HS1_SOURCE" in os.environ:
            self.assertTrue(selected, "Explicit HS1 source is empty")
            hs1_source = Path(selected)
            self.assertTrue(hs1_source.is_file(), f"Explicit HS1 source unavailable: {hs1_source}")
        else:
            hs1_source = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "SIMION-2020/examples/collision_hs1/collision_hs1.lua"
            if not hs1_source.is_file():
                self.skipTest("G11 selected HS1 software tier unavailable: no implicit installed source")
        selected_lua = os.environ.get("SIMION_LUA_EXE")
        if "SIMION_LUA_EXE" in os.environ:
            self.assertTrue(selected_lua, "Explicit standalone Lua is empty")
            self.assertTrue(Path(selected_lua).is_file(), f"Explicit standalone Lua unavailable: {selected_lua}")
            executable = selected_lua
        else:
            executable = shutil.which("lua") or shutil.which("lua5.1")
            if executable is None:
                self.skipTest("G11 selected HS1 software tier unavailable: no standalone Lua")
        raw = hs1_source.read_bytes()
        original_text = hs1_source.read_text(encoding="utf-8")
        project, vendor = self.make_prepare_fixture()
        environment_path = project / "config/gas_environment.json"
        environment = functional.read_json(environment_path)
        environment["regions"][0]["pressure_pa"] = 0
        environment["regions"][1]["pressure_pa"] = 0
        functional.write_json(environment_path, environment)
        vendor_copy = vendor / "examples/collision_hs1/collision_hs1.lua"
        vendor_copy.write_bytes(raw)
        functional.prepare(self.run, project, vendor)
        resolved = functional.read_json(self.run / "inputs/resolved_model.json")
        self.assertEqual(resolved["baseline"]["gas"]["hp_pressure_pa"], 0)
        self.assertEqual(resolved["baseline"]["gas"]["lp_pressure_pa"], 0)
        self.assertEqual((self.run / "inputs/collision_hs1_original.lua").read_bytes(), raw)
        adapted = (self.run / "simion/collision_hs1.lua").read_text(encoding="utf-8")
        self.assertEqual(adapted, adapt_hs1_for_repeat_fly(original_text))
        adapter = functional.read_json(self.run / "inputs/collision_adapter.json")
        import hashlib
        self.assertEqual(adapter["original_sha256"].lower(), hashlib.sha256(raw).hexdigest())
        self.assertEqual(adapter["adapted_sha256"].lower(), hashlib.sha256((self.run / "simion/collision_hs1.lua").read_bytes()).hexdigest())
        self.assertFalse(adapter["algorithm_changed"])
        # Stock Lua does not know SIMION's declaration keyword. Remove only that
        # prefix from each declaration in a disposable copy of the frozen source.
        executable_source, declarations = re.subn(r"(?m)^adjustable (?=_[A-Za-z0-9_]+\s*=)", "", adapted)
        self.assertEqual(declarations, 13, "Selected HS1 declaration shape changed")
        executable_path = self.run / "standalone_hs1_syntax.lua"
        executable_path.write_text(executable_source, encoding="utf-8", newline="\n")
        harness = self.run / "zero_pressure_witness.lua"
        harness.write_text(r'''simion={workbench_program=function() end}; segment={}
local seeded,draws=0,0
seed=function(value) seeded=seeded+1 end
rand=function() draws=draws+1; return 0.5 end
abs,sqrt,exp,ln=math.abs,math.sqrt,math.exp,math.log
local hs=assert(loadfile(arg[1]))()
local field=assert(loadfile(arg[2]))()
local binding=assert(loadfile(arg[3]))()
local x,y,z=0,0,0
local frame=arg[4]
local sample=binding.bind(hs,field,function() return x,y,z end,frame)
ion_px_gu,ion_py_gu,ion_pz_gu=0,0,0
ion_vx_mm,ion_vy_mm,ion_vz_mm=1,2,3
ion_time_step=0.01
hs.segment.initialize()
assert(seeded==1 and draws==0,'unexpected HS1 initialization RNG')
for _,point in ipairs({{tonumber(arg[5]),0,0},{tonumber(arg[6]),0,0}}) do
  x,y,z=point[1],point[2],point[3]
  local state=sample()
  assert(state.status=='vacuum' and state.pressure_pa==0,'authored region is not vacuum')
  assert(hs.pressure()==0 and hs.temperature()==tonumber(arg[8]),'gas callback differs')
  local vx,vy,vz=hs.velocity(); assert(vx==0 and vy==0 and vz==0,'gas velocity differs')
  hs.segment.other_actions(); hs.segment.tstep_adjust()
  assert(ion_vx_mm==1 and ion_vy_mm==2 and ion_vz_mm==3 and ion_time_step==0.01,'zero-pressure changed state')
  assert(seeded==1 and draws==0,'zero-pressure consumed collision RNG')
end
x=tonumber(arg[7]); y,z=0,0
local ok,err=pcall(hs.segment.other_actions)
assert(not ok and tostring(err):match('gas field coverage lost'),'unknown coverage accepted')
assert(seeded==1 and draws==0,'unknown coverage consumed collision RNG')
print('IP_ZERO_HS1_SOFTWARE_WITNESS=PASS')
''', encoding="utf-8", newline="\n")
        geometry = resolved["baseline"]["geometry"]
        result = subprocess.run([str(executable), str(harness), str(executable_path),
            str(self.run / "simion/gas_field.lua"), str(self.run / "simion/collision_hs1_gas.lua"),
            resolved["gas_runtime"]["query_frame_id"], str(geometry["hp_center_mm"]),
            str(geometry["lp_center_mm"]), str(resolved["native_projection"]["maximum_mm"][0] + 1),
            str(resolved["baseline"]["gas"]["temperature_k"])],
            cwd=self.run, capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("IP_ZERO_HS1_SOFTWARE_WITNESS=PASS", result.stdout)

    def test_native_timing_aligns_both_switches_and_preserves_lift_end(self) -> None:
        baseline = copy.deepcopy(self.config["baseline"])
        baseline["electric"]["rf_quench_alignment"] = "next_cosine_zero"
        timing = derive_native_timing(baseline)
        self.assertAlmostEqual(timing["primary_quench_us"], 7500 + .25/3.7, places=9)
        self.assertAlmostEqual(timing["pulse_start_us"], 7500 + .75/3.7, places=9)
        self.assertGreater(timing["primary_quench_us"], baseline["schedule"]["lift_end_us"])
        self.assertEqual(timing["pulse_start_us"], timing["side_quench_us"])
        for phase in (0, .7, -.9):
            b = copy.deepcopy(baseline)
            b["clock"]["rf_phase_rad"] = phase
            for frequency in (3.7e6, 2.1e6):
                b["electric"]["rf_frequency_hz"] = frequency
                result = derive_native_timing(b)
                for key in ("primary_quench_us", "side_quench_us"):
                    angle = 2*math.pi*frequency*1e-6*result[key]+phase
                    self.assertLess(abs(math.cos(angle)), 1e-9)

    def test_native_timing_zero_roundoff_and_invalid_resolved_times(self) -> None:
        b = copy.deepcopy(self.config["baseline"])
        b["electric"]["rf_quench_alignment"] = "next_cosine_zero"
        zero = derive_native_timing(b)["primary_quench_us"]
        b["schedule"]["extraction_start_us"] = zero
        self.assertEqual(derive_native_timing(b)["primary_quench_us"], zero)
        for offset in (-1e-6, 1e-6):
            b["schedule"]["extraction_start_us"] = zero + offset
            result = derive_native_timing(b)
            self.assertGreaterEqual(result["primary_quench_us"], zero + offset)
            self.assertAlmostEqual(result["primary_quench_us"], zero if offset < 0 else zero+.5/3.7)
        b["electric"]["rf_quench_delay_cycles"] = .3
        with self.assertRaisesRegex(ValueError, "half-cycles"):
            derive_native_timing(b)
        b = copy.deepcopy(self.config["baseline"])
        b["schedule"]["terminal_us"] = zero + .01
        with self.assertRaisesRegex(ValueError, "precede terminal"):
            derive_native_timing(b)
        self.config["native_timing"]["primary_quench_us"] += .01
        with self.assertRaisesRegex(ValueError, "native timing differs"):
            validate_native_config(self.config)

    def test_requested_time_policy_keeps_authored_clock_and_arbitrary_positive_delay(self) -> None:
        b = copy.deepcopy(self.config["baseline"])
        b["electric"]["rf_quench_alignment"] = "requested_time"
        b["electric"]["rf_quench_delay_cycles"] = .3
        b["clock"]["rf_phase_rad"] = .7
        result = derive_native_timing(b)
        self.assertEqual(result["policy"], "requested_instrument_time_v1")
        self.assertEqual(result["primary_quench_us"], b["schedule"]["extraction_start_us"])
        self.assertEqual(result["alignment_roundoff_us"], 0)
        self.assertAlmostEqual(result["pulse_start_us"], result["primary_quench_us"]+.3/3.7)
        for invalid in ("unknown", False, 1, [], {}):
            c = copy.deepcopy(self.config)
            c["baseline"]["electric"]["rf_quench_alignment"] = invalid
            with self.assertRaisesRegex(ValueError, "rf_quench_alignment"):
                validate_native_config(c)

    def test_functional_profile_rejects_small_cohort(self) -> None:
        self.config["source"]["particle_count"] = 10
        with self.assertRaisesRegex(ValueError, "standard particle count"):
            validate_native_config(self.config)
        self.write_events(event_fixture(self.config))
        with self.assertRaisesRegex(ValueError, "standard particle count"):
            self.analyze_fixture()

    def test_exploration_is_exact_common_source_prefix(self) -> None:
        exploration = functional.read_json(PROJECT / "config/source_exploration.json")
        self.assertEqual(self.config["source"]["particle_count"], 100)
        self.assertEqual(exploration["particle_count"], 10)
        self.assertEqual(exploration["mother_particle_count"], 100)
        normalized = {**exploration, "particle_count": self.config["source"]["particle_count"]}
        self.assertEqual(normalized, self.config["source"])
        self.assertEqual(generate_release_states(exploration),
                         generate_release_states(self.config["source"])[:10])

    def test_exploration_analysis_never_claims_functional_pass(self) -> None:
        self.config["source"] = functional.read_json(PROJECT / "config/source_exploration.json")
        self.config["source_profile"] = "exploration"
        validate_native_config(self.config)
        rows = event_fixture(self.config)
        self.write_events(rows)
        result = self.analyze_fixture()
        self.assertEqual(result["functional_status"], "exploration_pass")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["source_profile"], "exploration")
        self.assertFalse(result["functional_baseline_eligible"])
        self.assertEqual(result["actual_particle_count"], 10)
        for row in rows:
            if row["event"] in {"extraction_exit", "terminal"}:
                row["vy_mm_us"] *= 0.9
        self.write_events(rows)
        result = self.analyze_fixture()
        self.assertEqual(result["functional_status"], "exploration_incomplete")
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["checks"]["extraction_energy"])

    def test_hs1_adapter_preserves_original_body_and_adds_only_lifetime_hook(self) -> None:
        original = HS1_SOURCE_FIXTURE
        adapted = adapt_hs1_for_repeat_fly(original)
        before_return, after_return = original.split("return HS1")
        marker = "-- Project lifecycle adapter: no change to collision equations or sampling."
        self.assertTrue(adapted.startswith(before_return + marker))
        self.assertTrue(adapted.endswith("return HS1" + after_return))
        # The complete input prefix includes every original declaration and body;
        # exact string equality prevents changing equations or sampling code.
        self.assertEqual(adapted.split(marker, 1)[0], before_return)
        self.assertEqual(adapted.count("function HS1.reset_run_state()"), 1)
        for statement in ("is_initialized = false", "max_timestep = nil", "ke_averages = {}",
                          "last_collision_times = {}", "trace_count = 0"):
            self.assertIn(statement, adapted[len(before_return):])

    def test_hs1_bound_getter_is_read_only_and_in_original_module_scope(self) -> None:
        adapted = adapt_hs1_for_repeat_fly(HS1_SOURCE_FIXTURE)
        self.assertEqual(adapted.count("function HS1.bound_parameters()"), 1)
        getter = adapted.split("function HS1.bound_parameters()", 1)[1].split("\nend", 1)[0]
        expected = {
            "gas_mass_amu": "_gas_mass_amu", "temperature_k": "_temperature_k",
            "pressure_pa": "_pressure_pa", "sigma_m2": "_sigma_m2",
            "mean_free_path_mm": "_mean_free_path_mm", "steps_per_mfp": "_steps_per_MFP",
            "random_seed": "_random_seed", "mark_collisions": "_mark_collisions",
            "trace_level": "_trace_level",
        }
        assignments = dict(re.findall(r"(?m)^        (\w+) = (\w+),$", getter))
        self.assertEqual(assignments, expected)
        self.assertEqual(getter.strip().splitlines()[0], "return {")
        self.assertEqual(len(getter.strip().splitlines()), len(expected) + 2)
        # The getter is inserted before the original module return, after all
        # adjustable declarations. These source-shape checks do not claim native
        # SIMION binding proof; the separate actual getter audit owns that claim.
        for name in expected.values():
            self.assertLess(adapted.index("adjustable " + name), adapted.index("function HS1.bound_parameters()"))
        self.assertLess(adapted.index("function HS1.bound_parameters()"), adapted.rindex("return HS1"))

    def test_hs1_bound_getter_rejects_missing_or_pre_adapted_source(self) -> None:
        for name in ("_gas_mass_amu", "_temperature_k", "_pressure_pa", "_sigma_m2",
                     "_mean_free_path_mm", "_steps_per_MFP", "_random_seed", "_mark_collisions", "_trace_level"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "bound parameter declaration missing"):
                adapt_hs1_for_repeat_fly(HS1_SOURCE_FIXTURE.replace("adjustable " + name, "local " + name))
        with self.assertRaisesRegex(ValueError, "already contains"):
            adapt_hs1_for_repeat_fly(adapt_hs1_for_repeat_fly(HS1_SOURCE_FIXTURE))

    def test_hs1_adapter_rejects_unsupported_source_structures(self) -> None:
        declarations = ("local max_timestep", "local is_initialized", "local ke_averages",
                        "local last_collision_times", "local trace_count")
        for declaration in declarations:
            with self.subTest(missing=declaration):
                with self.assertRaisesRegex(ValueError, "missing"):
                    adapt_hs1_for_repeat_fly(HS1_SOURCE_FIXTURE.replace(declaration, "local changed", 1))
        for returns in ("", "return HS1\nreturn HS1"):
            with self.subTest(returns=returns):
                with self.assertRaisesRegex(ValueError, "return structure"):
                    adapt_hs1_for_repeat_fly(HS1_SOURCE_FIXTURE.replace("return HS1", returns))

    def test_validate_rejects_invalid_scientific_inputs(self) -> None:
        mutations = [
            ("RNG policy", lambda c: c["numerics"].update(collision_rng_policy="shared")),
            ("boolean seed", lambda c: c["numerics"].update(seed=True)),
            ("zero seed", lambda c: c["numerics"].update(seed=0)),
            ("overflow global seed", lambda c: c["numerics"].update(seed=2**31-2)),
            ("unordered clock", lambda c: c["baseline"]["schedule"].update(transfer_end_us=100)),
            ("source frame", lambda c: c["source"].update(frame_id="another_frame")),
            ("birth clock", lambda c: c["source"].update(common_time_of_birth_s=1)),
            ("epoch", lambda c: c["baseline"]["clock"].update(epoch_us=1)),
            ("NaN", lambda c: c["baseline"]["electric"].update(lift_v=float("nan"))),
            ("missing geometry", lambda c: c["baseline"]["geometry"].pop("r0_mm")),
            ("unknown physics", lambda c: c["baseline"]["electric"].update(secret_voltage=1)),
            ("insufficient RF resolution", lambda c: c["numerics"].update(dt_us=1)),
            ("inverted acceptance range", lambda c: c["acceptance"].update(minimum_extraction_mean_energy_ev=9000)),
            ("native voltage NaN", lambda c: c["native_operating_point"].update(lift_v=float("nan"))),
            ("native geometry missing", lambda c: c["baseline"]["native_geometry"].pop("guide_rod_radius_mm")),
        ]
        for label, mutate in mutations:
            with self.subTest(label=label):
                config = copy.deepcopy(self.config)
                mutate(config)
                with self.assertRaises((ValueError, AssertionError, KeyError)):
                    validate_native_config(config)

    def make_prepare_fixture(self) -> tuple[Path, Path]:
        """Create inert source-copy inputs, without executing vendor code."""
        repo = Path(self.temporary.name) / "fixture_repo"
        project = repo / "src/msplatform/components" / functional.PROJECT
        (project / "config").mkdir(parents=True)
        (project / "simion").mkdir()
        policy = repo / "src/msplatform/contracts" / POLICY_PATH.name
        policy.parent.mkdir(parents=True)
        shutil.copyfile(POLICY_PATH, policy)
        repository = PROJECT.parents[3]
        scientific_sources = enumerate_python_sources(
            repository, package_roots=("src/msplatform",), provider_root="src/msplatform",
            resource_suffixes=(".schema.json",))
        scientific_sources.extend(enumerate_python_sources(
            repository, module_paths=(*functional.FROZEN_SCIENTIFIC_BRIDGE_MODULES, *functional.FROZEN_RUNTIME_MODULES)))
        for relative in scientific_sources:
            target = repo / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(repository / relative, target)
        host_policy = repo / "src/msplatform/execution/resources/host_resource_policy.json"
        host_policy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PROJECT.parents[3] / "src/msplatform/execution/resources/host_resource_policy.json", host_policy)
        for relative in ("src/msplatform/execution/resources/artifact_retention.json",):
            target = repo / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(PROJECT.parents[3] / relative, target)
        for name in ("baseline", "gas_environment", "numerics", "source", "acceptance", "native_operating_point"):
            value = self.config[name]
            functional.write_json(project / "config" / f"{name}.json", value)
        for name in ("diagnostics", "field_diagnostics"):
            functional.write_json(project / "config" / f"{name}.json",
                                  functional.read_json(PROJECT / "config" / f"{name}.json"))
        shutil.copyfile(PROJECT / "config/source_parameter_sources.json", project / "config/source_parameter_sources.json")
        functional.write_json(project / "config/source_exploration.json",
                              functional.read_json(PROJECT / "config/source_exploration.json"))
        for name in ("runtime.lua", "build_workbench.lua", "probe_native_field.lua", "extraction_force_audit.lua"):
            target = repo / "src/msplatform/adapters/simion/resources" / ("ip_" + name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(native_resource_path("ip_" + name), target)
        vendor = Path(self.temporary.name) / "vendor_copy_fixture"
        fixture_paths = [repo / "src/msplatform/adapters/simion/resources/rf_drive.lua",
                         repo / "src/msplatform/adapters/simion/resources/voltage_waveforms.lua",
                         repo / "src/msplatform/adapters/simion/resources/native_drive.lua",
                         repo / "src/msplatform/adapters/simion/resources/scientific_event_csv.lua",
                         repo / "src/msplatform/adapters/simion/resources/collision_hs1_gas.lua",
                         repo / "src/msplatform/execution/resources/native_run_path.lua",
                         repo / "src/msplatform/adapters/simion/resources/1_instance_seed.iob",
                         repo / "src/msplatform/adapters/simion/resources/iob_seed_placeholder_01.pa0",
                         vendor / "examples/collision_hs1/collision_hs1.lua"]
        for path in fixture_paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("inert copy fixture\n", encoding="utf-8")
        shutil.copyfile(repository / "src/msplatform/execution/resources/native_run_path.lua",
                        repo / "src/msplatform/execution/resources/native_run_path.lua")
        (vendor / "examples/collision_hs1/collision_hs1.lua").write_text(HS1_SOURCE_FIXTURE, encoding="utf-8")
        functional.write_json(self.run / "run_config.json", {"schema_version": 1})
        return project, vendor

    def test_preparation_private_worker_is_current_and_old_prepare_route_is_absent(self) -> None:
        refused = subprocess.run([sys.executable, "-B", "-m",
            "msplatform.workflows.ion_processor.functional", "prepare", "--run", str(self.run)],
            cwd=PROJECT.parents[3], capture_output=True, text=True, timeout=30)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("ModuleNotFoundError", refused.stderr)
        project = Path(self.temporary.name) / "explicit-project"
        vendor = Path(self.temporary.name) / "inert-vendor"
        with patch.object(functional, "prepare") as prepare:
            functional.main(["--run", str(self.run), "--simion-dir", str(vendor),
                             "--project-root", str(project), "--source-profile", "exploration"])
            prepare.assert_called_once_with(self.run, project, vendor, None, "exploration", None)
        resource = _native_stage_resource().read_text(encoding="utf-8")
        self.assertIn("@('-m','msplatform.applications.ip_native_preparation','--run'", resource)
        self.assertNotIn("'msplatform.workflows.ion_processor.functional','prepare'", resource)

    def test_external_candidate_configuration_uses_explicit_voltage_geometry_and_frame(self) -> None:
        project, vendor = self.make_prepare_fixture()
        candidate = Path(self.temporary.name) / "candidate_inputs"
        shutil.copytree(project / "config", candidate)
        baseline = functional.read_json(candidate / "baseline.json")
        baseline["geometry"]["lp_length_mm"] = 61.5
        baseline["electric"]["lift_v"] = 4480.043790844389
        functional.write_json(candidate / "baseline.json", baseline)
        point = functional.read_json(candidate / "native_operating_point.json")
        point["lift_v"] = baseline["electric"]["lift_v"]
        functional.write_json(candidate / "native_operating_point.json", point)
        shutil.copyfile(PROJECT / "config/coordinate_transform.json", candidate / "coordinate_transform.json")
        original = (project / "config/baseline.json").read_bytes()
        functional.prepare(self.run, project, vendor, configuration_directory=candidate)
        frozen = functional.read_json(self.run / "inputs/resolved_model.json")
        self.assertEqual(frozen["baseline"]["geometry"]["lp_length_mm"], 61.5)
        self.assertEqual(frozen["native_operating_point"]["lift_v"], 4480.043790844389)
        self.assertEqual((project / "config/baseline.json").read_bytes(), original)
        self.assertEqual(functional.read_json(self.run / "run_config.json")["parameters"]["configuration_directory"], str(candidate.resolve()))

    def test_external_baseline_selection_freezes_and_preserves_selected_csg(self) -> None:
        project, vendor = self.make_prepare_fixture()
        candidate = Path(self.temporary.name) / 'selected_inputs'
        shutil.copytree(project / 'config', candidate)
        shutil.copyfile(PROJECT / 'config/coordinate_transform.json', candidate / 'coordinate_transform.json')
        baseline = functional.read_json(candidate / 'baseline.json')
        numerics = functional.read_json(candidate / 'numerics.json')
        legacy = native_projection(baseline, numerics)
        choice = {'native_grid_mm': .1, 'native_aux_segments': 60}
        baseline['physical_design_selection'] = choice
        numerics['native_grid_mm'] = .2
        functional.write_json(candidate / 'baseline.json', baseline)
        functional.write_json(candidate / 'numerics.json', numerics)
        baseline_bytes = (candidate / 'baseline.json').read_bytes()
        source_bytes = (candidate / 'source.json').read_bytes()
        functional.prepare(self.run, project, vendor, configuration_directory=candidate)
        resolved = functional.read_json(self.run / 'inputs/resolved_model.json')
        self.assertEqual({k: v for k, v in resolved['baseline'].items() if k != 'gas'}, baseline)
        self.assertEqual(resolved['physical_design_selection']['selection'], choice)
        self.assertEqual(resolved['native_projection']['electrodes'], legacy['electrodes'])
        self.assertNotEqual(resolved['native_projection']['shape_gu'], legacy['shape_gu'])
        self.assertEqual((self.run / 'inputs/baseline.json').read_bytes(), baseline_bytes)
        self.assertEqual((self.run / 'inputs/source.json').read_bytes(), source_bytes)
        self.assertEqual((candidate / 'baseline.json').read_bytes(), baseline_bytes)
        self.assertEqual((candidate / 'source.json').read_bytes(), source_bytes)

    def test_selected_baseline_must_match_explicit_authority_before_writes(self) -> None:
        project, vendor = self.make_prepare_fixture()
        config = copy.deepcopy(self.config)
        config['baseline']['physical_design_selection'] = {'native_grid_mm': .1, 'native_aux_segments': 60}
        authorities = {name: project / 'config' / (name + '.json') for name in
                       ('baseline', 'gas_environment', 'numerics', 'source', 'acceptance', 'native_operating_point')}
        output = Path(self.temporary.name) / 'mismatched_authority'
        output.mkdir()
        with self.assertRaisesRegex(ValueError, 'authority differs'):
            functional.materialize_inputs(output, config, configuration_files=authorities,
                hs1_source=vendor / 'examples/collision_hs1/collision_hs1.lua')
        self.assertEqual(list(output.iterdir()), [])

    def test_bad_external_baseline_selection_fails_before_materialization(self) -> None:
        project, vendor = self.make_prepare_fixture()
        candidate = Path(self.temporary.name) / 'bad_selected_inputs'
        shutil.copytree(project / 'config', candidate)
        shutil.copyfile(PROJECT / 'config/coordinate_transform.json', candidate / 'coordinate_transform.json')
        baseline = functional.read_json(candidate / 'baseline.json')
        baseline['physical_design_selection'] = {'native_grid_mm': .1, 'native_aux_segments': 61}
        functional.write_json(candidate / 'baseline.json', baseline)
        with self.assertRaisesRegex(ValueError, 'match'):
            functional.prepare(self.run, project, vendor, configuration_directory=candidate)
        self.assertFalse((self.run / 'inputs/resolved_model.json').exists())
        self.assertFalse((self.run / 'simion/processor.gem').exists())

    def test_external_configuration_does_not_fall_back_to_project_transform(self) -> None:
        project, vendor = self.make_prepare_fixture()
        with self.assertRaisesRegex(ValueError, "explicit coordinate"):
            functional.prepare(self.run, project, vendor, configuration_directory=project / "config")

    def test_loaded_source_aliases_freeze_once_without_test_dependencies(self) -> None:
        _, vendor = self.make_prepare_fixture()
        with patch.dict(sys.modules, dict(
                ip_functional_alias= functional,
                ip_test_alias=sys.modules[__name__])):
            # Prove prepare admits the helper before its loaded-source snapshot,
            # even when another test has not already imported the analysis.
            for name in ("population_moments", "plane_crossings", "particle_census",
                         "beam_focus_diagnostics", "figure_export"):
                sys.modules.pop("msplatform.io.figure_export" if name == "figure_export" else
                                f"msplatform.analysis.{name}" if name in {"population_moments", "plane_crossings", "beam_focus_diagnostics"}
                                else f"common.analysis.{name}", None)
            functional.prepare(self.run, PROJECT, vendor)
        code = self.run / 'inputs/code'
        frozen = code / 'src/msplatform/applications/ip_native_preparation.py'
        self.assertEqual(frozen.read_bytes(), Path(functional.__file__).read_bytes())
        self.assertTrue((code / 'src/msplatform/adapters/simion/collision_hs1.py').is_file())
        self.assertFalse((code / 'src/msplatform/components/ion_processor/tests/test_functional.py').exists())
        self.assertEqual((code / 'src/msplatform/contracts/rigid_transform.py').read_bytes(),
                         (PROJECT.parents[3] / 'src/msplatform/contracts/rigid_transform.py').read_bytes())
        population_program = (
            "import json, pathlib, sys; "
            "sys.path[:0]=[str(pathlib.Path(sys.argv[1])/'src'),sys.argv[1]]; "
            "from msplatform.analysis import population_moments as m; "
            "assert pathlib.Path(m.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve()); "
            "print(json.dumps(m.population_pair_moments([0., 2.], [3., 1.])))"
        )
        figure_program = """
import json, pathlib, sys
sys.path[:0]=[str(pathlib.Path(sys.argv[1])/'src'),sys.argv[1]]
from msplatform.io import figure_export as export
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
assert pathlib.Path(export.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve())
figure=Figure(figsize=(2.,1.)); FigureCanvasAgg(figure)
figure.subplots().plot([0,1],[0,1])
records=export.export_figures({pathlib.Path(sys.argv[2])/'frozen':figure},
                            formats=('png','svg'),dpi=80.,facecolor='white')
assert all(pathlib.Path(row['path']).stat().st_size==row['bytes']>0 for row in records)
assert all(row['savefig_dpi']==80. and row['size_inches']==[2.,1.] for row in records)
print(json.dumps([row['format'] for row in records]))
"""
        figure_output = Path(self.temporary.name)/'frozen figures'
        figure_output.mkdir()
        beam_program = """
import json, math, pathlib, sys
sys.path[:0]=[str(pathlib.Path(sys.argv[1])/'src'),sys.argv[1]]
from msplatform.analysis import beam_focus_diagnostics as beam
assert pathlib.Path(beam.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve())
rows = [dict(particle_id=pid, plane_z_mm=0., status='alive', t_us=time,
             x_mm=x, y_mm=0., z_mm=0., vx_mm_us=0., vy_mm_us=0., vz_mm_us=-1.)
        for pid, time, x in ((7, 1., 0.), (19, 3., 2.))]
case = dict(label='frozen', sources={7: {}, 19: {}}, exits={7: {}, 19: {}},
            particle_weights={7: 1., 19: 3.}, states=rows)
prepared = beam.prepare_focus_diagnostics([case], [0.], [7, 19])
row = next(r for r in prepared['plane_statistics'] if r['cohort']=='common_extracted_ids')
assert math.isclose(row['sigma_x_mm'], math.sqrt(.75))
assert row['mean_x_mm']==1.5 and row['weight_sum']==4.
assert row['available_ids']==[7,19]
print(json.dumps(dict(version=prepared['schema_version'], effective=row['effective_sample_count'])))
"""
        census_program = """
import json, pathlib, sys
root = pathlib.Path(sys.argv[1]).resolve()
sys.path[:0] = [str(root / 'src'), str(root)]
from msplatform.execution.inputs import python_import_roots
sys.path[:0] = python_import_roots(root)
from msplatform.analysis import particle_census as c
from msplatform.analysis.ip_diagnostics import census
assert pathlib.Path(c.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve())
row = dict(t_us=0., kinetic_energy_ev=0., x_mm=0., y_mm=0., z_mm=0.,
           vx_mm_us=0., vy_mm_us=0., vz_mm_us=0.)
data = dict(config=dict(baseline=dict(geometry={})), sources={7: row},
            terminals={}, tracks={7: [row]}, times={7: [0.]}, census_weights=None)
counts, rows = census(data, 1.)
assert rows[0]["reason"] == "missing_bracket"
core_origins = [pathlib.Path(module.__file__).resolve()
                for name, module in tuple(sys.modules.items())
                if (name == 'msplatform' or name.startswith('msplatform.'))
                and getattr(module, '__file__', None)]
assert core_origins and all(origin.is_relative_to(root / 'src') for origin in core_origins), core_origins
print(json.dumps(dict(unknown=counts["unknown"], alive=counts["alive"],
                     count=counts["source_count"], version=counts["census_schema_version"])))
"""
        crossing_program = """
import json, pathlib, sys
root = pathlib.Path(sys.argv[1]).resolve()
sys.path[:0] = [str(root / 'src'), str(root)]
from msplatform.execution.inputs import python_import_roots
sys.path[:0] = python_import_roots(root)
from msplatform.analysis import plane_crossings as c
from msplatform.contracts.rigid_transform import PhaseSpaceState, PlaneSurface
assert pathlib.Path(c.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve())
samples = [c.CrossingSample(7, 2, PhaseSpaceState('f', (0., 0., 2.), (0., 0., -1000.), 10.)),
           c.CrossingSample(7, 'exit', PhaseSpaceState('f', (0., 0., 0.), (0., 0., -1000.), 10.5))]
rows = list(c.iter_bounded_plane_crossings(samples, particle_ids=[7],
    planes={'middle': PlaneSurface('f', (0., 0., 1.), (0., 0., -1.))},
    minimum_time_us=10., maximum_gap_us=.5, gap_tolerance_us=1e-12))
assert len(rows) == 1
core_origins = [pathlib.Path(module.__file__).resolve()
                for name, module in tuple(sys.modules.items())
                if (name == 'msplatform' or name.startswith('msplatform.'))
                and getattr(module, '__file__', None)]
assert core_origins and all(origin.is_relative_to(root / 'src') for origin in core_origins), core_origins
print(json.dumps(dict(alpha=rows[0].interpolation_alpha, lower=rows[0].lower_anchor,
                     upper=rows[0].upper_anchor, version=rows[0].schema_version)))
"""
        # Delete population last: the beam probe must first exercise that dependency.
        cases = (
            ('figure_export', figure_program, ['png', 'svg'], [str(figure_output)]),
            ('beam_focus_diagnostics', beam_program, dict(version=2, effective=1.6), []),
            ('particle_census', census_program, dict(unknown=1, alive=0, count=1, version=1), []),
            ('plane_crossings', crossing_program, dict(alpha=.5, lower=2, upper='exit', version=1), []),
            ('population_moments', population_program,
             dict(variance_first=1., variance_second=1., covariance=-1., correlation=-1.), []),
        )
        for name, program, expected, extra_args in cases:
            with self.subTest(module=name):
                relative = ('src/msplatform/io/figure_export.py' if name == 'figure_export'
                            else f'src/msplatform/analysis/{name}.py')
                helper = code / relative
                self.assertEqual(helper.read_bytes(), (PROJECT.parents[3] / relative).read_bytes())
                # -I excludes cwd/PYTHONPATH, but installed editable hooks can remain.
                # Core consumers above also verify every loaded core origin in this snapshot.
                command = [sys.executable, '-B', '-I', '-c', program, str(code), *extra_args]
                detached = subprocess.run(command, cwd=self.temporary.name, capture_output=True, text=True,
                                          encoding='utf-8', timeout=60, check=True)
                self.assertEqual(json.loads(detached.stdout), expected)
                helper.unlink()
                refused = subprocess.run(command, cwd=self.temporary.name, capture_output=True, text=True,
                                         encoding='utf-8', timeout=60)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn(name, refused.stderr)

    def _read_prepared_release(self, run: Path):
        table = run / "inputs/release.parquet"
        receipt = validate_materialized_release(run / "inputs/release_receipt.json")
        self.assertEqual(Path(receipt["source_spec"]["path"]), (run / "inputs/source.json").resolve())
        self.assertEqual(Path(receipt["state_table"]["path"]), table.resolve())
        self.assertFalse((run / "inputs/release.csv").exists())
        return read_release_state_table(table), receipt

    def test_prepare_preserves_source_identity_in_fly2_projection(self) -> None:
        """Synthetic source files test copying only; no vendor code is executed."""
        project, vendor = self.make_prepare_fixture()
        functional.prepare(self.run, project, vendor)
        audit=functional.read_json(self.run/"inputs/resolved_model.json")["extraction_force_audit"]
        self.assertEqual(audit["schema_version"],1)
        self.assertEqual(audit["role"],"native_extraction_force_audit")
        self.assertEqual(audit["field_basis_count"],15)
        self.assertEqual(audit["start_reference"],"native_timing.primary_quench_us")
        self.assertEqual(audit["step_state_scope"],"actual_pre_and_post_HS1")
        self.assertEqual(audit["integration"],"Hermite_composite_Simpson_5_vs_3")
        self.assertEqual((self.run/"simion/extraction_force_audit.lua").read_bytes(),
                         (native_resource_path("ip_extraction_force_audit.lua")).read_bytes())
        self.assertEqual(functional.read_json(self.run/"inputs/source_parameter_sources.json"),
                         functional.read_json(PROJECT/"config/source_parameter_sources.json"))
        self.assertEqual(functional.read_json(self.run/"inputs/native_timing.json"),
                         functional.read_json(self.run/"inputs/resolved_model.json")["native_timing"])
        fly2 = (self.run / "simion/processor.fly2").read_text(encoding="utf-8")
        positions = re.findall(r"position = vector\(([^)]+)\)", fly2)
        directions = re.findall(r"direction = vector\(([^)]+)\)", fly2)
        energies = [float(value) for value in re.findall(r"ke = ([^,]+),", fly2)]
        states = generate_release_states(self.config["source"])
        self.assertEqual(len(positions), len(states))
        self.assertEqual(len(directions), len(states))
        self.assertEqual(len(energies), len(states))
        for state, position, direction, energy in zip(states, positions, directions, energies):
            for value, name in zip(map(float, position.split(",")), ("x_mm", "y_mm", "z_mm")):
                self.assertAlmostEqual(value, state[name], places=12)
            for value, name in zip(map(float, direction.split(",")), ("vx_m_s", "vy_m_s", "vz_m_s")):
                self.assertAlmostEqual(value, state[name], places=9)
            expected_energy=kinetic_energy_ev(state["mass_amu"],*(state[key] for key in ("vx_m_s","vy_m_s","vz_m_s")))
            self.assertAlmostEqual(energy, expected_energy, places=10)
        released, receipt = self._read_prepared_release(self.run)
        self.assertEqual(released, states)
        self.assertEqual(receipt["particle_count"], len(states))
        config = json.loads((self.run / "run_config.json").read_text(encoding="utf-8"))
        self.assertEqual(config["parameters"]["actual_particle_count"], len(states))
        self.assertEqual(config["parameters"]["workflow"], "native_electrode_functional")
        self.assertTrue((self.run / "simion/processor.gem").is_file())
        self.assertEqual((self.run / "inputs/collision_hs1_original.lua").read_text(encoding="utf-8"),
                         HS1_SOURCE_FIXTURE)
        self.assertEqual((self.run / "simion/collision_hs1.lua").read_text(encoding="utf-8"),
                         adapt_hs1_for_repeat_fly(HS1_SOURCE_FIXTURE))
        adapter = functional.read_json(self.run / "inputs/collision_adapter.json")
        self.assertFalse(adapter["algorithm_changed"])
        self.assertEqual(adapter["role"], "hs1_repeat_fly_lifecycle_adapter")
        self.assertEqual(adapter["adapter_hooks"], ["reset_run_state", "bound_parameters"])
        self.assertTrue(adapter["bound_parameters_read_only"])

    def test_project_frame_preparation_rotates_source_without_resampling(self) -> None:
        project, vendor = self.make_prepare_fixture()
        contract = functional.read_json(PROJECT / "config/coordinate_transform.json")
        functional.write_json(project / "config/coordinate_transform.json", contract)
        functional.prepare(self.run, project, vendor)
        resolved = functional.read_json(self.run / "inputs/resolved_model.json")
        self.assertEqual(resolved["coordinate_transform"], contract)
        fly2 = (self.run / "simion/processor.fly2").read_text(encoding="utf-8")
        positions = re.findall(r"position = vector\(([^)]+)\)", fly2)
        directions = re.findall(r"direction = vector\(([^)]+)\)", fly2)
        for state, position, direction in zip(generate_release_states(self.config["source"]), positions, directions):
            actual_p = tuple(map(float, position.split(",")))
            actual_v = tuple(map(float, direction.split(",")))
            expected_p = (-state["z_mm"], state["x_mm"], 9.8-state["y_mm"])
            expected_v = (-state["vz_m_s"], state["vx_m_s"], -state["vy_m_s"])
            for actual, expected in zip((*actual_p, *actual_v), (*expected_p, *expected_v)):
                self.assertAlmostEqual(actual, expected, places=9)
            self.assertAlmostEqual(sum(v*v for v in actual_v), sum(state[k]**2 for k in ("vx_m_s", "vy_m_s", "vz_m_s")), places=7)
        companion = (self.run / "simion/source_states.lua").read_text(encoding="utf-8")
        self.assertIn('x=1', companion.replace(' ', ''))
        self.assertEqual(functional.read_json(self.run / "inputs/source.json"), self.config["source"])

    def test_rotated_analysis_uses_world_canonical_and_local_occupation(self) -> None:
        rows = event_fixture(self.config)
        self.config["coordinate_transform"] = functional.read_json(PROJECT / "config/coordinate_transform.json")
        for row in rows:
            if row["event"] == "pre_extraction":
                row["x_mm"] += 0.5 if row["particle_id"] % 2 else -0.5
            x, y, z = (row[k] for k in ("x_mm", "y_mm", "z_mm"))
            vx, vy, vz = (row[k] for k in ("vx_mm_us", "vy_mm_us", "vz_mm_us"))
            row.update(x_mm=-z, y_mm=x, z_mm=9.8-y, vx_mm_us=-vz, vy_mm_us=vx, vz_mm_us=-vy)
        self.write_events(rows)
        result = self.analyze_fixture()
        self.assertEqual(result["functional_status"], "functional_pass")
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["checks"]["lp_occupation"])
        self.assertEqual(result["frame_id"], self.config["coordinate_transform"]["to_frame_id"])
        self.assertEqual(result["metrics"]["pre_extraction"]["slow_sigma_y_mm"], 0.5)
        canonical = read_particle_state(particle_state_path(self.run))
        source = canonical[0]
        self.assertAlmostEqual(float(source["transverse_y_mm"]), 1)
        self.assertGreater(float(source["velocity_y_m_s"]), 0)
        self.assertAlmostEqual(float(source["radial_position_mm"]), math.hypot(float(source["transverse_x_mm"]), 1))
        self.assertAlmostEqual(float(source["divergence_angle_deg"]), 90)
        self.assertIn("not a world-origin cylinder", result["canonical_column_semantics"]["max_rod_radius_mm"])
        self.assertEqual(result["native_acceptance_domain"]["boundary_radius_mm"], self.config["baseline"]["geometry"]["boundary_radius_mm"])
        exit_row = next(r for r in canonical if r["event"] == "extraction_exit")
        self.assertAlmostEqual(float(exit_row["axial_z_mm"]), 0)
        self.assertLess(float(exit_row["velocity_axial_m_s"]), 0)
        self.assertAlmostEqual(float(exit_row["radial_position_mm"]), self.config["baseline"]["geometry"]["lp_center_mm"])
        self.assertAlmostEqual(float(exit_row["divergence_angle_deg"]), 0)
        self.assertGreater(float(exit_row["radial_position_mm"]), float(exit_row["max_rod_radius_mm"]))
        # A false world-Z-based occupancy would reject every capture at z~9.8.
        for row in rows:
            if row["event"] == "capture":
                row["y_mm"] = 170
        self.write_events(rows)
        self.assertFalse(self.analyze_fixture()["checks"]["capture_fraction"])

    def test_frozen_closure_performs_actual_prepare_without_active_source_fallback(self) -> None:
        _, vendor = self.make_prepare_fixture()
        functional.prepare(self.run, PROJECT, vendor)
        closure = self.run / "inputs/code"
        self.assertFalse((closure / "src/msplatform/components/rf_multipole").exists())
        detached = Path(self.temporary.name)/"detached"
        for name in ("inputs","simion","results"):(detached/name).mkdir(parents=True)
        functional.write_json(detached/"run_config.json", {"schema_version":1})
        from msplatform.io.manifest_records import freeze_file
        freeze_file(PROJECT/"config/runtime_profiles.json",detached/"inputs/runtime_profiles.json")
        code = """from pathlib import Path
import sys
from msplatform.applications import ip_native_preparation as functional
from msplatform.adapters.simion import workbench_seed
closure,run,vendor=map(Path,sys.argv[1:4])
Path(functional.__file__).resolve().relative_to(closure.resolve())
assert Path(workbench_seed.__file__).resolve() == (closure/'src/msplatform/adapters/simion/workbench_seed.py').resolve()
project=closure/'src/msplatform/components/ion_processor'
functional.prepare(run,project,vendor)
assert (run/'simion/native_run_path.lua').is_file()
assert (run/'simion/iob_seed/1_instance_seed.iob').is_file()
assert (run/'simion/iob_seed/iob_seed_placeholder_01.pa0').is_file()
assert not (run/'simion/processor.iob').exists()
# Existing inert template fixture tests metadata/copy wiring only, never vendor IOB validity.
from msplatform.execution.partitioning import plan_single_wave_batches
from msplatform.applications import ip_batch_materialization
assert Path(ip_batch_materialization.__file__).resolve() == (closure/'src/msplatform/applications/ip_batch_materialization.py').resolve()
import shutil
shutil.copyfile(run/'simion/runtime.lua',run/'simion/processor.lua')
plan=plan_single_wave_batches(100,2)
plan_path=run/'inputs/test_batch_plan.json'
functional.write_json(plan_path,plan)
for batch in plan['batches']:
    folder=run/('simion_batch_%04d'%batch['index']);folder.mkdir()
    (folder/'processor.iob').write_bytes(b'INERT_ONLY_NOT_NATIVE_IOB')
result=ip_batch_materialization.materialize_batches(run,plan_path)
for batch in plan['batches']:
    target=run/('simion_batch_%04d'%batch['index'])/'scientific_event_csv.lua'
    assert target.read_bytes()==(run/'simion/scientific_event_csv.lua').read_bytes()
print('FROZEN_ACTUAL_PREPARE=PASS NATIVE=0 TASKS=2 IOB=INERT_TEST_FIXTURE')
"""
        result=subprocess.run([sys.executable,'-B','-s','-c',code,str(closure),str(detached),str(vendor)],cwd=detached,
            env={**os.environ,'PYTHONPATH':os.pathsep.join(python_import_roots(closure)),'PYTHONNOUSERSITE':'1'},capture_output=True,text=True,encoding='utf-8',timeout=45)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('FROZEN_ACTUAL_PREPARE=PASS',result.stdout)
        frozen_seed_owner = closure/'src/msplatform/adapters/simion/workbench_seed.py'
        live_seed_owner = PROJECT.parents[3]/'src/msplatform/adapters/simion/workbench_seed.py'
        self.assertTrue(live_seed_owner.is_file())
        self.assertEqual(frozen_seed_owner.read_bytes(), live_seed_owner.read_bytes())
        original_seed_owner = frozen_seed_owner.read_bytes()
        try:
            frozen_seed_owner.unlink()
            blocked=subprocess.run([sys.executable,'-B','-s','-c',code,str(closure),str(detached),str(vendor)],cwd=detached,
                env={**os.environ,'PYTHONPATH':os.pathsep.join([*python_import_roots(closure),str(PROJECT.parents[3]/'src')]),'PYTHONNOUSERSITE':'1'},
                capture_output=True,text=True,encoding='utf-8',timeout=45)
            self.assertNotEqual(blocked.returncode,0,blocked.stdout+blocked.stderr)
            self.assertIn('workbench_seed',blocked.stderr)
            self.assertIn('ModuleNotFoundError',blocked.stderr)
            self.assertTrue(live_seed_owner.is_file())
        finally:
            frozen_seed_owner.write_bytes(original_seed_owner)
        self.assertEqual((self.run/'simion/processor.gem').read_bytes(),(detached/'simion/processor.gem').read_bytes())
        live_rows, live_receipt = self._read_prepared_release(self.run)
        detached_rows, detached_receipt = self._read_prepared_release(detached)
        self.assertEqual(live_rows, detached_rows)
        for key in ("state_identity", "release_spec_sha256"):
            self.assertEqual(live_receipt[key], detached_receipt[key])
        self.assertEqual((self.run / "inputs/release.parquet").read_bytes(),
                         (detached / "inputs/release.parquet").read_bytes())

    def test_actual_prepared_closure_uses_ip_reader_and_rejects_live_fallback(self) -> None:
        # Exercise the same PowerShell root context and population analysis worker as the
        # prepared IP owner, with inert fixtures and no native flight.
        import shutil
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 is required for the prepared owner boundary")
        _, vendor = self.make_prepare_fixture()
        functional.prepare(self.run, PROJECT, vendor)
        closure = self.run / "inputs/code"
        frozen = closure / "src/msplatform/results/ip_continuation.py"
        live = PROJECT.parents[3] / "src/msplatform/results/ip_continuation.py"
        support = PROJECT.parents[3] / "src/msplatform/execution/resources/run_artifact_support.ps1"
        self.assertTrue(frozen.is_file())
        self.assertTrue(live.is_file())
        self.assertTrue(support.is_file())
        self.assertEqual(frozen.read_bytes(), live.read_bytes())
        driver = Path(self.temporary.name) / "run_frozen_analyzer.ps1"
        driver.write_text(r'''param($Support, $Closure, $Python, $Run, $NativeWork, $Inventory, $Digest)
. $Support
Invoke-RunToolRootContext -RepoRoot $Closure -Operation {
    & $Python -B -s -v -m msplatform.applications.ip_population_analysis --run $Run --native-event-work $NativeWork --analysis-code-inventory $Inventory --analysis-code-sha256 $Digest
    if ($LASTEXITCODE -ne 0) { throw "Prepared Python boundary failed: $LASTEXITCODE" }
}
''', encoding="utf-8")
        from msplatform.io.manifest_records import file_record

        missing_work = Path(self.temporary.name) / "no-native-observations"
        missing_work.mkdir()

        def run_analyzer(selected_run: Path | None = None, selected_work: Path | None = None) -> subprocess.CompletedProcess[str]:
            selected_run = selected_run or self.run
            inventory = selected_run / "inputs/analysis_code_inventory.json"
            return subprocess.run([pwsh, "-NoProfile", "-File", str(driver), str(support),
                                   str(closure), sys.executable, str(selected_run), str(selected_work or missing_work),
                                   str(inventory), file_record(inventory)["sha256"]],
                                  cwd=self.run, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=60)
        # A real prepared run has no sampled-trajectory merge receipt before native work.
        events = self.run / "results/batch_merge_receipt.json"
        self.assertFalse(events.exists())
        present = run_analyzer()
        self.assertNotEqual(present.returncode, 0, present.stdout + present.stderr)
        self.assertIn("FileNotFoundError", present.stderr)
        self.assertIn(str(events.resolve()).replace("\\", "/").lower(),
                      present.stderr.replace("\\\\", "/").replace("\\", "/").lower())
        # Python's verbose importer reports the source file actually executed;
        # tolerate its repr escaping of Windows separators.
        self.assertIn(str(frozen.resolve()).replace("\\", "/").lower(),
                      present.stderr.replace("\\\\", "/").replace("\\", "/").lower())
        # A separate synthetic cohort binds a current private event receipt. Its
        # analyzer still runs from the preceding real frozen code closure.
        prepared_run = self.run
        legacy = Path(self.temporary.name) / "legacy_synthetic_run"
        for folder in ("inputs", "simion", "results"):
            (legacy / folder).mkdir(parents=True)
        try:
            self.run = legacy
            self.write_events(event_fixture(self.config))
            self.private_analysis_arguments()
        finally:
            self.run = prepared_run
        success = run_analyzer(legacy, self.event_work)
        self.assertEqual(success.returncode, 0, success.stdout + success.stderr)
        self.assertEqual(json.loads((legacy / "summary.json").read_text(encoding="utf-8"))["functional_status"], "functional_pass")
        self.assertTrue((legacy / "results/particle_state.parquet").is_file())
        self.assertIn(str(frozen.resolve()).replace("\\", "/").lower(),
                      success.stderr.replace("\\\\", "/").replace("\\", "/").lower())
        selected_analysis = closure / "src/msplatform/applications/ip_population_analysis.py"
        self.assertIn(str(selected_analysis.resolve()).replace("\\", "/").lower(),
                      success.stderr.replace("\\\\", "/").replace("\\", "/").lower())
        frozen.unlink()
        missing = run_analyzer()
        self.assertNotEqual(missing.returncode, 0, missing.stdout + missing.stderr)
        self.assertIn("msplatform.results.ip_continuation", missing.stderr)
        self.assertIn("ModuleNotFoundError", missing.stderr)
        self.assertNotIn("FileNotFoundError", missing.stderr)
        self.assertTrue(live.is_file())
        frozen.write_bytes(live.read_bytes())
        frozen_analysis = closure / "src/msplatform/applications/ip_population_analysis.py"
        live_analysis = PROJECT.parents[3] / "src/msplatform/applications/ip_population_analysis.py"
        self.assertTrue(live_analysis.is_file())
        self.assertEqual(frozen_analysis.read_bytes(), live_analysis.read_bytes())
        self.assertIn(str(frozen_analysis.resolve()).replace("\\", "/").lower(),
                      present.stderr.replace("\\\\", "/").replace("\\", "/").lower())
        frozen_analysis.unlink()
        missing_analysis = run_analyzer()
        self.assertNotEqual(missing_analysis.returncode, 0, missing_analysis.stdout + missing_analysis.stderr)
        self.assertIn("msplatform.applications.ip_population_analysis", missing_analysis.stderr)
        self.assertIn("No module named msplatform.applications.ip_population_analysis", missing_analysis.stderr)
        self.assertNotIn("FileNotFoundError", missing_analysis.stderr)
        self.assertTrue(live_analysis.is_file())

    def test_frozen_closure_loads_particle_count_policy_in_independent_python(self) -> None:
        # Use the real loaded repository closure but inert vendor input. A fresh
        # interpreter cannot benefit from this unittest process's import cache.
        _, vendor = self.make_prepare_fixture()
        functional.prepare(self.run, PROJECT, vendor)
        closure = self.run / "inputs/code"
        frozen_policy = closure / "src/msplatform/contracts" / POLICY_PATH.name
        self.assertEqual(frozen_policy.read_bytes(), POLICY_PATH.read_bytes())
        code = ("from msplatform.contracts import particle_count_policy as p; "
                "print(p.POLICY_PATH.resolve()); "
                "assert p.validate_standard_particle_count(100) == 100; "
                "from msplatform.io.manifest_records import freeze_file; "
                "from pathlib import Path; "
                "assert Path(p.__file__).resolve().is_relative_to(Path('inputs/code/src').resolve()); "
                "frozen = freeze_file(p.POLICY_PATH, Path('isolated_policy.json')); "
                "assert frozen['source_path'] == str(p.POLICY_PATH.resolve()); "
                "from msplatform.execution import resource_profile; from msplatform.execution import partitioning; from msplatform.execution import simion_dispatch;assert Path(partitioning.__file__).resolve().is_relative_to(Path('inputs/code/src').resolve());"
                "assert resource_profile.PROFILE_ROLE == 'simion_resource_profile'; "
                "from msplatform.adapters.simion import native_completion; "
                "completion = native_completion.require_one_fly_completion(['status,Fly completed. 10 splats, 2.19 seconds']); "
                "assert completion.splats == 10 and completion.elapsed_seconds == 2.19; "
                "print('FROZEN_POLICY_PASS')")
        env = {**os.environ, "PYTHONPATH": os.pathsep.join(python_import_roots(closure)), "PYTHONDONTWRITEBYTECODE": "1"}
        result = subprocess.run([sys.executable, "-B", "-c", code], cwd=self.run,
                                env=env, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(str(frozen_policy.resolve()), result.stdout)
        self.assertIn("FROZEN_POLICY_PASS", result.stdout)
        config = functional.read_json(self.run / "run_config.json")
        self.assertIn(str(frozen_policy), config["inputs"].values())
        self.assertIn(str(closure / "src/msplatform/adapters/simion/native_completion.py"), config["inputs"].values())
        resolved = functional.read_json(self.run / "inputs/resolved_model.json")
        self.assertEqual(resolved["numerical_boundaries"], {
            "schema_version": 2, "role": "native_numerical_observation_boundaries",
            "upstream_exit_x_mm": -1.9, "downstream_exit_x_mm": 211.25,
            "classification": "numerical_observation_not_metal"})
        self.assertEqual(resolved["native_projection"], native_projection(
            self.config["baseline"], self.config["numerics"]))

    def downstream_fixture(self) -> list[dict]:
        """Use synthetic states to test a local numerical exit, never a metal hit."""
        projection = native_projection(self.config["baseline"], self.config["numerics"])
        self.config["native_projection"] = projection
        self.config["numerical_boundaries"] = observation_contracts.derive_numerical_boundaries(projection)
        transfer = self.config["baseline"]["schedule"]["transfer_end_us"]
        rows = [row for row in event_fixture(self.config)
                if row["particle_id"] != 1 or row["t_us"] <= transfer]
        rows.append(dict(particle_id=1, event="terminal", reason="downstream_domain_exit",
                         t_us=transfer+100, x_mm=211.25, y_mm=0, z_mm=0,
                         vx_mm_us=1, vy_mm_us=0, vz_mm_us=0))
        return rows

    def test_downstream_exit_validates_local_plane_with_world_coordinates(self) -> None:
        rows = self.downstream_fixture()
        self.config["coordinate_transform"] = functional.read_json(PROJECT / "config/coordinate_transform.json")
        for row in rows:
            x, y, z = (row[k] for k in ("x_mm", "y_mm", "z_mm"))
            vx, vy, vz = (row[k] for k in ("vx_mm_us", "vy_mm_us", "vz_mm_us"))
            row.update(x_mm=-z, y_mm=x, z_mm=9.8-y, vx_mm_us=-vz, vy_mm_us=vx, vz_mm_us=-vy)
        self.write_events(rows)
        result = self.analyze_fixture()
        self.assertEqual(result["terminal_reasons"]["downstream_domain_exit"], 1)
        self.assertEqual(result["identity_validation"]["status"], "PASS")
        from msplatform.contracts.particle_events import SECTION_TERMINAL_REASONS
        self.assertNotIn("downstream_domain_exit", SECTION_TERMINAL_REASONS)

    def test_downstream_exit_rejects_false_plane_direction_and_missing_authority(self) -> None:
        for mutation in ("position", "velocity", "missing", "unbound", "event"):
            with self.subTest(mutation=mutation):
                rows = self.downstream_fixture()
                if mutation == "position":
                    rows[-1]["x_mm"] += 0.01
                elif mutation == "velocity":
                    rows[-1]["vx_mm_us"] = -1
                elif mutation == "missing":
                    self.config.pop("numerical_boundaries")
                elif mutation == "unbound":
                    self.config["numerical_boundaries"]["downstream_exit_x_mm"] += 0.01
                else:
                    rows[-1]["event"] = "transfer"
                    rows[-1]["t_us"] = self.config["baseline"]["schedule"]["transfer_end_us"]
                self.write_events(rows)
                with self.assertRaisesRegex(ValueError, "downstream"):
                    self.analyze_fixture()

    def test_downstream_derivation_rejects_lens_outside_domain(self) -> None:
        projection = native_projection(self.config["baseline"], self.config["numerics"])
        projection["maximum_mm"][0] = 210.5
        with self.assertRaisesRegex(ValueError, "after lens and inside PA"):
            observation_contracts.derive_numerical_boundaries(projection)

    def test_observation_schema_requires_active_upstream_but_preserves_explicit_recorded_contract(self) -> None:
        projection = native_projection(self.config["baseline"], self.config["numerics"])
        boundaries = observation_contracts.derive_numerical_boundaries(projection)
        self.assertEqual(boundaries["upstream_exit_x_mm"], projection["origin_mm"][0]+projection["grid_mm"])
        observation_contracts.validate_numerical_boundaries(boundaries, projection)
        legacy = {key: boundaries[key] for key in ("downstream_exit_x_mm", "classification")}
        with self.assertRaisesRegex(ValueError, "derived authority"):
            observation_contracts.validate_numerical_boundaries(legacy, projection)
        observation_contracts.validate_numerical_boundaries(legacy, projection, recorded=True)
        for malformed in ({**legacy,"downstream_exit_x_mm":0}, {**legacy,"schema_version":1},
                          {**boundaries,"upstream_exit_x_mm":projection["origin_mm"][0]}):
            with self.subTest(malformed=malformed), self.assertRaisesRegex(ValueError,"derived authority"):
                observation_contracts.validate_numerical_boundaries(malformed, projection, recorded=True)

    def test_prepare_refuses_birth_on_internal_upstream_observation(self) -> None:
        project, vendor = self.make_prepare_fixture()
        source = functional.read_json(project / "config/source.json")
        source["geometry"]["center_mm"][0] = -1.9
        functional.write_json(project / "config/source.json", source)
        with self.assertRaisesRegex(ValueError, "strictly inside the upstream"):
            functional.prepare(self.run, project, vendor)

    def test_upstream_exit_validates_derived_inside_plane_and_negative_direction(self) -> None:
        for mutation in (None, "position", "velocity", "missing", "event"):
            with self.subTest(mutation=mutation):
                rows = self.downstream_fixture()
                rows[-1].update(reason="backward_escape", x_mm=self.config["numerical_boundaries"]["upstream_exit_x_mm"], vx_mm_us=-1)
                if mutation=="position": rows[-1]["x_mm"]-=0.01
                elif mutation=="velocity": rows[-1]["vx_mm_us"]=1
                elif mutation=="missing": self.config.pop("numerical_boundaries")
                elif mutation=="event":
                    rows[-1]["event"]="transfer"
                    rows[-1]["t_us"]=self.config["baseline"]["schedule"]["transfer_end_us"]
                self.write_events(rows)
                if mutation is None:
                    self.assertEqual(self.analyze_fixture()["terminal_reasons"]["backward_escape"],1)
                else:
                    with self.assertRaisesRegex(ValueError,"upstream"):
                        self.analyze_fixture()

    def test_prepare_exploration_freezes_selected_profile_and_source(self) -> None:
        project, vendor = self.make_prepare_fixture()
        functional.prepare(self.run, project, vendor, source_profile="exploration")
        schema = Path("src/msplatform/contracts/schemas/simion_batch_continuation.schema.json")
        self.assertEqual((self.run / "inputs/code" / schema).read_bytes(),
                         (PROJECT.parents[3] / schema).read_bytes())
        resolved = functional.read_json(self.run / "inputs/resolved_model.json")
        config = functional.read_json(self.run / "run_config.json")
        expected = functional.read_json(PROJECT / "config/source_exploration.json")
        self.assertEqual(resolved["source_profile"], "exploration")
        self.assertEqual(resolved["source_authority_file"], "source_exploration.json")
        self.assertEqual(resolved["source"], expected)
        self.assertEqual(functional.read_json(self.run / "inputs/source.json"), expected)
        self.assertEqual(config["parameters"]["source_profile"], "exploration")
        self.assertEqual(config["parameters"]["actual_particle_count"], 10)
        self.assertEqual(config["parameters"]["source_authority_file"], "source_exploration.json")

    def test_recorded_analysis_private_entry_preserves_output_and_old_route_refuses(self) -> None:
        from contextlib import redirect_stdout
        import io
        raw_path = self.write_events(event_fixture(self.config))
        raw = raw_path.read_bytes()
        output = io.StringIO()
        with redirect_stdout(output):
            ip_analysis.main(self.private_analysis_arguments())
        measured = json.loads(output.getvalue())
        self.assertEqual(measured, functional.read_json(self.run / "summary.json"))
        self.assertEqual(measured["functional_status"], "functional_pass")
        self.assertEqual(raw_path.read_bytes(), raw)
        self.assertTrue(particle_state_path(self.run).is_file())
        refused = subprocess.run([sys.executable, "-B", "-m",
            "msplatform.workflows.ion_processor.functional", "analyze", "--run", str(self.run)],
            cwd=PROJECT.parents[3], capture_output=True, text=True, timeout=30)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("ModuleNotFoundError", refused.stderr)
        resource = _native_stage_resource().read_text(encoding="utf-8")
        self.assertIn("msplatform.applications.ip_population_analysis", resource)
        self.assertIn("--native-event-work", resource)
        self.assertNotIn("-m msplatform.workflows.ion_processor.functional analyze", resource)

    def test_recorded_analysis_private_entry_preserves_measured_failure(self) -> None:
        from contextlib import redirect_stdout
        import io
        rows = [r for r in event_fixture(self.config) if r["event"] != "extraction_exit"]
        rows = [dict(r, reason="timeout", t_us=self.config["baseline"]["schedule"]["terminal_us"],
                     vx_mm_us=0, vy_mm_us=0, vz_mm_us=0) if r["event"] == "terminal" else r for r in rows]
        raw_path = self.write_events(rows)
        raw = raw_path.read_bytes()
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaises(SystemExit) as failed:
            ip_analysis.main(self.private_analysis_arguments())
        self.assertEqual(failed.exception.code, 2)
        measured = json.loads(output.getvalue())
        self.assertEqual(measured, functional.read_json(self.run / "summary.json"))
        self.assertEqual(measured["status"], "failed")
        self.assertEqual(measured["extraction_fraction"], 0)
        self.assertEqual(measured["terminal_reasons"]["timeout"], self.config["source"]["particle_count"])
        self.assertEqual(raw_path.read_bytes(), raw)
        self.assertTrue(particle_state_path(self.run).is_file())

    def test_active_analysis_refuses_unbound_csv_even_when_present(self) -> None:
        self.write_events(event_fixture(self.config))
        (self.run / "simion/events.csv").write_bytes(b"retired implicit source\n")
        with self.assertRaisesRegex(ValueError, "current private event input"):
            ip_analysis.analyze(self.run)
        self.assertFalse((self.run / "results/particle_state.parquet").exists())

    def test_analyze_accepts_complete_synthetic_cohort(self) -> None:
        self.write_events(event_fixture(self.config))
        result = self.analyze_fixture()
        self.assertEqual(result["identity_validation"]["status"], "PASS")
        self.assertEqual(result["actual_particle_count"], self.config["source"]["particle_count"])
        self.assertEqual(result["capture_fraction"], 1)
        self.assertEqual(result["extraction_fraction"], 1)
        self.assertEqual(result["functional_status"], "functional_pass")
        self.assertEqual(result["status"], "success")
        self.assertAlmostEqual(result["metrics"]["extraction_exit"]["mean_kinetic_energy_ev"],
                               4000, places=8)

    def test_analyze_preserves_timeout_unknown_and_observed_escape_separately(self) -> None:
        rows = event_fixture(self.config)
        replacements = {1: "timeout", 2: "solver_stop", 3: "unknown", 4: "radial_escape"}
        selected = []
        for row in rows:
            particle = row["particle_id"]
            if particle in replacements and row["event"] == "extraction_exit":
                continue
            if particle == 4 and row["event"] not in {"source", "terminal"}:
                continue
            if particle in replacements and row["event"] == "terminal":
                row = {**row, "reason": replacements[particle],
                       "t_us": 20 if particle == 4 else self.config["baseline"]["schedule"]["terminal_us"],
                       "y_mm": self.config["baseline"]["geometry"]["boundary_radius_mm"] + 1 if particle == 4 else 0,
                       "z_mm": 0, "vx_mm_us": 0, "vy_mm_us": 0, "vz_mm_us": 0}
            selected.append(row)
        self.write_events(selected)
        result = self.analyze_fixture()
        canonical = read_particle_state(particle_state_path(self.run))
        terminal = {int(row["particle_id"]): row for row in canonical if row["event"] == "terminal"}
        self.assertEqual([terminal[i]["status"] for i in range(1, 6)],
                         ["timeout", "unknown", "unknown", "lost", "transmitted"])
        self.assertEqual([terminal[i]["terminal_reason"] for i in range(1, 5)],
                         ["timeout", "solver_stop", "unknown", "radial_escape"])
        self.assertEqual(len(terminal), self.config["source"]["particle_count"])
        self.assertTrue(all(row["status"] == "alive" for row in canonical if row["event"] == "source"))
        self.assertEqual(result["actual_particle_count"], 100)
        self.assertEqual(result["capture_fraction"], .99)
        self.assertEqual(result["extraction_fraction"], .96)
        self.assertEqual(result["terminal_reasons"]["solver_stop"], 1)

    def test_analyze_rejects_missing_terminal(self) -> None:
        rows = event_fixture(self.config)
        rows.pop()
        self.write_events(rows)
        with self.assertRaisesRegex(AssertionError, "lacks source or terminal"):
            self.analyze_fixture()

    def test_analyze_rejects_duplicate_particle_event(self) -> None:
        rows = event_fixture(self.config)
        rows.append(copy.deepcopy(rows[-1]))
        self.write_events(rows)
        with self.assertRaisesRegex(AssertionError, "duplicate event"):
            self.analyze_fixture()

    def test_analyze_rejects_changed_source_identity(self) -> None:
        rows = event_fixture(self.config)
        rows[0]["x_mm"] += 0.01
        self.write_events(rows)
        with self.assertRaisesRegex(AssertionError, "source axial_z_mm"):
            self.analyze_fixture()

    def test_analyze_rejects_foreign_particle_id(self) -> None:
        rows = event_fixture(self.config)
        for row in rows:
            if row["particle_id"] == 1:
                row["particle_id"] = 999999
        self.write_events(rows)
        with self.assertRaisesRegex(AssertionError, "particle IDs"):
            self.analyze_fixture()

    def test_analyze_rejects_event_outside_stage_clock(self) -> None:
        rows = event_fixture(self.config)
        next(row for row in rows if row["event"] == "capture")["t_us"] = 0
        self.write_events(rows)
        with self.assertRaises((ValueError, AssertionError)):
            self.analyze_fixture()

    def test_analyze_rejects_exit_off_acceptance_plane(self) -> None:
        rows = event_fixture(self.config)
        next(row for row in rows if row["event"] == "extraction_exit")["y_mm"] = 0
        self.write_events(rows)
        with self.assertRaises((ValueError, AssertionError)):
            self.analyze_fixture()

    def test_analyze_rejects_nonfinite_raw_state(self) -> None:
        rows = event_fixture(self.config)
        next(row for row in rows if row["event"] == "capture")["x_mm"] = float("nan")
        self.write_events(rows, malformed=True)
        with self.assertRaises((ValueError, AssertionError)):
            self.analyze_fixture()


class NativeFieldReferenceTests(unittest.TestCase):
    def make_family_fixture(self, root: Path, status: str = "success", *, parent_directory: Path | None = None) -> tuple:
        parent = parent_directory or root / "20261029_120000__test__simion__field-owner-fixture"
        child = root / "20261029_120001__test__simion__field-consumer-fixture"
        model = {"native_projection": {"electrode_ids": list(range(1, 16))},
                 "numerics": {"refine_convergence_v": 1e-5}}
        for run in (parent, child):
            for directory in ("inputs", "simion", "logs"):
                (run / directory).mkdir(parents=True, exist_ok=True)
            (run / "simion/processor.gem").write_text("inert geometry fixture\n", encoding="utf-8")
        functional.write_json(parent / "inputs/resolved_model.json", model)
        functional.write_json(parent / "inputs/numerics.json", model["numerics"])
        (parent / "logs/refine.log").write_text("Fast adjust Refining completed\n", encoding="utf-8")
        family = [parent / "simion" / ("processor.pa" + suffix)
                  for suffix in ["#", *map(str, range(16)), "-surf"]]
        for path in family:
            path.write_bytes(b"inert native payload fixture")
        functional.write_json(parent / "run_config.json", dict(run_id=parent.name, project=functional.PROJECT,
            mode="native_electrode_functional", inputs={str(index): str(parent / relative) for index, relative in
            enumerate(("inputs/resolved_model.json", "inputs/numerics.json", "simion/processor.gem"))}))
        _canonical_manifest_publication.publish_run_manifest(parent / "run_config.json", status,
            output_paths=[*family, parent / "logs/refine.log"], retention_api=_manifest_retention_api)
        return parent, child, model, family

    def test_source_projection_and_child_publication_reference_owner_without_payload_rereads(self) -> None:
        from msplatform.io import manifest_records
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            parent, child, model, family = self.make_family_fixture(root)
            actual_hash = manifest_records.file_sha256
            actual_verifier = field_reference.verify_run_manifest

            def no_payload_hash(path: Path) -> str:
                self.assertNotIn(Path(path).resolve(), family, "PA identity was read outside its immutable owner guard")
                return actual_hash(path)

            def projected_verifier(manifest_path: Path, **options: object) -> dict:
                selected_paths = [path for _, path in options["consumed_inputs"]]
                selected_paths.extend(options["consumed_outputs"])
                self.assertFalse(any(Path(path).resolve() in family for path in selected_paths),
                                 "projection reselected the guarded payload")
                self.assertEqual(manifest_path, parent / "run_manifest.json")
                self.assertEqual(options["consumer_projection_id"], "ion_processor_native_field_v1")
                self.assertIs(actual_verifier, _canonical_manifest_verification.verify_run_manifest)
                self.assertEqual(Path(actual_verifier.__code__.co_filename).resolve(),
                                 Path(_canonical_manifest_verification.__file__).resolve())
                return actual_verifier(manifest_path, **options)

            with patch.object(field_reference, "file_sha256", side_effect=no_payload_hash), \
                 patch.object(field_reference, "verify_run_manifest", side_effect=projected_verifier), \
                 patch.object(manifest_records, "file_sha256", side_effect=no_payload_hash):
                external = field_reference.bind_native_field(child, copy.deepcopy(model), parent)
                self.assertEqual(set(external), {"native_field_manifest", "native_field_consumption"})
                consumption = json.loads((child / "inputs/native_field_consumption.json").read_text())
                self.assertEqual(len(consumption["family_records"]), len(family))
                self.assertEqual(consumption["payload_validation"], "launcher_immutable_source_guard_required_before_native_use")
                functional.write_json(child / "run_config.json", dict(run_id=child.name, project=functional.PROJECT,
                    mode="native_electrode_functional", inputs=external))
                manifest = publish_fixture_manifest(child, "success")
                self.assertFalse({Path(record["path"]).resolve() for record in manifest["inputs"].values()} & set(family))
                with patch.object(sys, "argv", ["verify_run_manifest", str(child / "run_manifest.json"),
                        "--require-status", "success", "--require-project", functional.PROJECT]):
                    _canonical_manifest_verification.main(retention_api=_manifest_retention_api)
            (parent / ".run_terminal_publication.json").write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "run terminal publication is incomplete; replay its journal"):
                field_reference.bind_native_field(child, copy.deepcopy(model), parent)


if __name__ == "__main__":
    unittest.main()

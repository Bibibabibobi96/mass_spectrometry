from __future__ import annotations
import copy
from importlib.util import find_spec
import csv
import json
import tempfile
from pathlib import Path
import unittest
from msplatform.contracts.machine_contracts import ContractError
from msplatform.components.rf_multipole.event_table import PARTICLE_STATE_COLUMNS
from msplatform.components.rf_multipole.assembly_interface import build_assembly_interface
from msplatform.applications.rf_observations import prepare_exit_observation_inputs, validate_exit_observations
from tests.components.rf_multipole_ion_optics.domain.test_compile_design_request import design_request
from msplatform.components.rf_multipole.design_request_files import compile_design_request
from msplatform.adapters.simion.rf_geometry import physical_electrode_view
from msplatform.backends.simion.rf_assembly_interface import build_component_geometry_interface


class MultipoleComponentPortTests(unittest.TestCase):
    def test_retired_observation_module_is_absent(self):
        self.assertIsNone(find_spec("msplatform.backends.simion.rf_observations"))

    def resolved(self, shell=False):
        request = design_request("octupole")
        if shell:
            request["geometry_mm"]["enclosure"] = dict(
                model="cylindrical_grounded_shell",
                inner_radius_mm=20.0,
                wall_thickness_mm=1.0,
                z_min_mm=2.0,
                z_max_mm=89.0,
                endcaps=dict(exit=dict(aperture_radius_mm=3.5, thickness_mm=0.5)),
            )
            request["static_electrodes_V"] = dict(role="grounded_shell_static_electrodes", ground_V=0.0)
        return compile_design_request(request, expected_identity=request["identity"])

    def test_bare_and_shell_publish_actual_surfaces_and_electrodes(self):
        for shell in (False, True):
            resolved = self.resolved(shell)
            port = build_assembly_interface(resolved, geometry_profile_id="current")
            self.assertEqual(port["ports"]["mechanical_exit"]["center_mm"], [0.0, 0.0, 89.0 if shell else 85.0])
            self.assertEqual(
                port["component_electrodes"],
                [dict(electrode_group_id="rod_group_1", role="rod"),
                 dict(electrode_group_id="rod_group_2", role="rod")]
                + ([dict(electrode_group_id="grounded_shell", role="shell")] if shell else []),
            )
            self.assertEqual(port["schema_version"], 3)
            legacy = build_component_geometry_interface(resolved, geometry_profile_id="current")
            self.assertEqual(legacy["ports"], port["ports"])
            self.assertEqual(legacy["schema_version"], 1)
            self.assertEqual(legacy["component_electrodes"], [
                dict(component_electrode_id=row["native_electrode_id"], role=row["scientific_id"])
                for row in physical_electrode_view(resolved)])
            self.assertEqual(
                port["ports"]["mechanical_exit"]["cross_section"]["shape"], "circle" if shell else "open_rod_envelope"
            )

    def test_clock_guard_and_no_artificial_bare_aperture(self):
        from msplatform.io.clock_authority import validate_clock_authority

        for shell in (False, True):
            with tempfile.TemporaryDirectory() as directory:
                run = Path(directory)
                (run / "inputs").mkdir()
                plan = prepare_exit_observation_inputs(
                    run, self.resolved(shell), design_profile_id="current", cell_z_mm=0.3
                )
                self.assertEqual(plan["aperture_radius_mm"], 3.5 if shell else None)
                self.assertEqual(plan["mechanical_exit_z_mm"], 89.0 if shell else 85.0)
                self.assertAlmostEqual(plan["numerical_guard_z_mm"], 89.3 if shell else 87.3)
                self.assertEqual(
                    validate_clock_authority(run / "inputs/clock_authority.json", run)["clock_epoch_id"],
                    "instrument_clock_epoch_v1",
                )
                self.assertEqual(
                    json.loads((run / "inputs/instrument_epoch.json").read_text()), dict(instrument_time_us=0.0)
                )
                with self.assertRaisesRegex(ContractError, "overwrite"):
                    prepare_exit_observation_inputs(
                        run, self.resolved(shell), design_profile_id="current", cell_z_mm=0.3
                    )

    def test_stale_identity_is_rejected(self):
        resolved = copy.deepcopy(self.resolved())
        resolved["geometry_mm"]["observations"]["handoff_plane_z_mm"] += 0.1
        with self.assertRaisesRegex(ContractError, "hash is stale"):
            build_assembly_interface(resolved, geometry_profile_id="current")

    def test_all_non_exit_terminals_remain_a_complete_negative_census(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, state = root/"source.csv", root/"state.csv"
            source.write_text("particle_id,birth_time_s\n31,0\n7,0\n")
            rows = []
            for pid, reason in ((7, "timeout"), (31, "unknown")):
                row = {key: 0. for key in PARTICLE_STATE_COLUMNS}
                row.update(particle_id=pid, event="terminal", status="lost", terminal_reason=reason,
                           time_us=2., elapsed_time_us=2.)
                rows.append(row)
            with state.open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=PARTICLE_STATE_COLUMNS)
                writer.writeheader()
                writer.writerows(rows)
            result = validate_exit_observations(state, source, dict(mechanical_exit_z_mm=85., aperture_radius_mm=None))
            self.assertEqual(result["mother_particle_ids"], [7, 31])
            self.assertEqual(result["exit_count"], 0)
            self.assertEqual(result["non_exit_particle_ids"], [7, 31])
            self.assertEqual(result["terminal_reasons"], {"7": "timeout", "31": "unknown"})

    def test_exit_observations_require_complete_mother_and_actual_plane(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.csv"
            state = root / "states.csv"
            source.write_text("particle_id,birth_time_s\n1,0.000001\n2,0.000002\n")

            def event(particle, kind, time, axial):
                row = {key: 0.0 for key in PARTICLE_STATE_COLUMNS}
                row.update(
                    particle_id=particle,
                    event=kind,
                    status="transmitted" if kind == "mechanical_exit" else "lost",
                    terminal_reason="none" if kind == "mechanical_exit" else "unknown",
                    time_us=time,
                    elapsed_time_us=time - particle,
                    axial_z_mm=axial,
                    velocity_axial_m_s=1000.0,
                )
                return row

            rows = [
                event(1, "mechanical_exit_step_before", 4.5, 88.5),
                event(1, "mechanical_exit_step_after", 5.5, 89.5),
                event(1, "mechanical_exit", 5.0, 89.0),
                event(1, "terminal", 6.0, 89.3),
                event(2, "terminal", 4.0, 20.0),
            ]

            def write():
                with state.open("w", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=PARTICLE_STATE_COLUMNS)
                    writer.writeheader()
                    writer.writerows(rows)

            write()
            plan = dict(mechanical_exit_z_mm=89.0, aperture_radius_mm=1.0)
            result = validate_exit_observations(state, source, plan)
            original_source = source.read_text()
            source.write_text(original_source + "1,0.000001\n")
            with self.assertRaisesRegex(ContractError, "unique original mother"):
                validate_exit_observations(state, source, plan)
            source.write_text(original_source)
            self.assertEqual(
                (result["mother_count"], result["exit_particle_ids"], result["non_exit_particle_ids"]), (2, [1], [2])
            )
            for row in rows:
                row["transverse_x_mm"] = 9.0
            write()
            with self.assertRaisesRegex(ContractError, "physical bore"):
                validate_exit_observations(state, source, plan)
            bare_plan = dict(plan, aperture_radius_mm=None)
            self.assertEqual(validate_exit_observations(state, source, bare_plan), result)
            for row in rows:
                row["transverse_x_mm"] = 0.0
            write()
            from msplatform.adapters.simion.particle_batch_io import merge_rebased_particle_csvs

            batches = []
            for particle in (1, 2):
                batch = root / f"batch_{particle}.csv"
                with batch.open("w", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=PARTICLE_STATE_COLUMNS)
                    writer.writeheader()
                    writer.writerows(dict(row, particle_id=1) for row in rows if row["particle_id"] == particle)
                batches.append((batch, particle - 1))
            merged = root / "merged.csv"
            merge_rebased_particle_csvs(batches, merged)
            self.assertEqual(validate_exit_observations(merged, source, plan), result)
            rows.pop()
            write()
            with self.assertRaisesRegex(ContractError, "complete mother"):
                validate_exit_observations(state, source, plan)
            rows.append(event(2, "terminal", 4.0, 20.0))
            rows[2]["axial_z_mm"] = 86.0
            write()
            with self.assertRaisesRegex(ContractError, "real plane"):
                validate_exit_observations(state, source, plan)
            rows[2]["axial_z_mm"] = 89.0
            rows[2]["velocity_axial_m_s"] = 500.0
            write()
            with self.assertRaisesRegex(ContractError, "native bracket interpolation"):
                validate_exit_observations(state, source, plan)
            rows[2]["velocity_axial_m_s"] = 1000.0
            rows.pop(0)
            write()
            with self.assertRaisesRegex(ContractError, "actual native step bracket"):
                validate_exit_observations(state, source, plan)


if __name__ == "__main__":
    unittest.main()

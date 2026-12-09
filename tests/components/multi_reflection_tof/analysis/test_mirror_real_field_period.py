from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from msplatform.components.multi_reflection_tof.mirror_period_comparison import (
    analyze_native_l1_events,
    build_native_l1_probe_contract,
    build_period_probe_contract,
    compare_native_l1_scales,
    compare_period_events,
    fixed_grid_point_qualification,
    load_exact_k_point,
)


from msplatform.adapters.simion.mirror_period_observations import read_native_l1_events, read_period_events


class MirrorRealFieldPeriodTest(unittest.TestCase):
    def test_native_l1_uses_frozen_probes_and_shared_return_reducer(self) -> None:
        source = dict(path='source.json', exists=True, bytes=1, sha256='A' * 64)
        period = build_period_probe_contract(energy_centers_ev=[100., 200., 300.], derivative_step_ev=1.,
            nominal_energy_ev=200., particle_mass_th=2., particle_charge_e=1., probe_y_mm=280.,
            mirror_voltages_v=[0., -1., -2., 3., 4.], theory_periods_us=[10.] * 9,
            theory_normalized_period_slopes_per_v=[0.] * 3, source_records={'model': source},
            source_particle_id=1, time_of_birth_us=0.)
        for energy in (100., 200., 300.):
            probe = build_native_l1_probe_contract(period, period_probe_sha256='B' * 64,
                position_probe_mm=.1, angle_probe_rad=.01, energy_center_ev=energy)
            self.assertEqual(len(probe['particles']), 10)
            self.assertEqual({row['energy_ev'] for row in probe['particles']}, {energy})
            self.assertEqual({row['direction_z'] for row in probe['particles']}, {-1, 1})
        profile = dict(probe_convergence_scale_factors=[1., 2., 4.], position_probe_mm=.1,
            angle_probe_rad=.01, maximum_adjacent_gamma_change_degrees=.001,
            maximum_adjacent_relative_Tbar_change=.01, target_gamma_degrees=90.,
            maximum_gamma_target_residual_degrees=.01)
        observations = []
        for index, scale in enumerate(profile['probe_convergence_scale_factors']):
            probe = build_native_l1_probe_contract(period, period_probe_sha256='B' * 64,
                position_probe_mm=.1 * scale, angle_probe_rad=.01 * scale)
            events = {}
            for particle in probe['particles']:
                direction = particle['direction_z']
                kind = particle['probe_kind']
                first_x = particle['initial_alpha_rad']
                first_alpha = -particle['initial_x_mm']
                for phase, turns in (('first_return', 1), ('full_return', 2)):
                    vz = direction * (-1 if turns == 1 else 1)
                    events[particle['particle_id'], phase] = dict(particle_id=particle['particle_id'], phase=phase,
                        turns=turns, energy_ev=200., time_us=float(turns), x_mm=first_x, y_mm=281.,
                        vx_mm_us=first_alpha, vy_mm_us=0., vz_mm_us=vz, reference_energy_ev=200.25,
                        launch_energy_ev=200.25, nominal_readback_delta_ev=.25, relativity=0)
            sha = str(index + 1) * 64
            analysis = analyze_native_l1_events(probe, events, native_probe_sha256=sha)
            self.assertEqual(analysis['directions']['-1']['gamma_degrees'], 90.)
            self.assertEqual(analysis['directions']['1']['particles']['center']['first_return']['y_mm'], 281.)
            self.assertIn('not_candidate', analysis['qualification'])
            observations.append(dict(probe=probe, probe_sha256=sha, analysis=analysis))
        compared = compare_native_l1_scales(profile, observations,
            native_profile={'tbar_relative_change_absolute_floor_us_per_mm2': 1e-6})
        self.assertEqual(compared['probe_convergence']['status'], 'pass')
        import copy
        bad = copy.deepcopy(observations)
        bad[-1]['analysis']['directions']['1']['gamma_degrees'] += .1
        self.assertEqual(compare_native_l1_scales(profile, bad,
            native_profile={'tbar_relative_change_absolute_floor_us_per_mm2': 1e-6})['probe_convergence']['status'], 'fail')
        bad = copy.deepcopy(observations)
        bad[-1]['probe_sha256'] = 'F' * 64
        with self.assertRaisesRegex(ValueError, 'identity'):
            compare_native_l1_scales(profile, bad, native_profile={'tbar_relative_change_absolute_floor_us_per_mm2': 1e-6})
        for mutate in ('energy', 'missing', 'probe'):
            changed_events, changed_probe = copy.deepcopy(events), copy.deepcopy(probe)
            if mutate == 'energy': changed_events[1, 'first_return']['launch_energy_ev'] = 201.
            if mutate == 'missing': del changed_events[1, 'first_return']
            if mutate == 'probe': changed_probe['particles'][0]['initial_x_mm'] = 99.
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                analyze_native_l1_events(changed_probe, changed_events, native_probe_sha256='3' * 64)

    def test_loads_explicit_selection_from_multiple_exact_k_roots(self) -> None:
        point = {"mirror_voltages_v": [0.0, -1.0, -2.0, 3.0, 4.0]}
        l0 = {"electrode_voltages_v": point["mirror_voltages_v"]}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            summary = root / "summary.json"
            summary.write_text(json.dumps({
                "selected_root_index": 1,
                "selected_operating_point": point,
                "roots": [
                    {"point": {"mirror_voltages_v": [0.0] * 5}},
                    {"point": point, "refined_mirror_receipt": {"l0_receipt": l0}},
                ],
            }), encoding="utf-8")
            (root / "run_manifest.json").write_text(json.dumps({
                "project": "multi_reflection_tof",
                "status": "success",
                "outputs": [{"path": str(summary)}],
            }), encoding="utf-8")

            loaded = load_exact_k_point(root)

        self.assertEqual(loaded["point"], point)
        self.assertEqual(loaded["l0"], l0)

    def test_strict_frozen_manifest_rejects_duplicate_identity_without_writes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "run_manifest.json"
            original = b'{"project":"wrong","project":"multi_reflection_tof","status":"success"}'
            manifest.write_bytes(original)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                load_exact_k_point(root)
            self.assertEqual(manifest.read_bytes(), original)
            self.assertEqual(list(root.iterdir()), [manifest])

    def test_retired_native_entry_cannot_execute(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            process = subprocess.run(
                [sys.executable, "-m", "msplatform.workflows.mr_design.mirror_real_field_period", "--help"],
                cwd=directory, timeout=30, capture_output=True, text=True, check=False,
            )
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("No module named", process.stderr)

    def _contract(self) -> dict:
        particles = []
        energies = [99.0, 100.0, 101.0, 199.0, 200.0, 201.0, 299.0, 300.0, 301.0]
        for index, energy in enumerate(energies, 1):
            particles.append({
                "particle_id": index,
                "target_energy_ev": energy,
                "theory_period_us": 10.0,
                "position_project_mm": [0.0, 280.0, 0.0],
                "direction_project": [0.0, 0.0, 1.0],
            })
        return {
            "particles": particles,
            "energy_centers_ev": [100.0, 200.0, 300.0],
            "derivative_step_ev": 1.0,
            "probe_y_mm": 280.0,
            "theory_normalized_period_slopes_per_v": [0.0, 0.0, 0.0],
        }

    def test_reduces_three_local_slopes(self) -> None:
        contract = self._contract()
        lines = []
        for item in contract["particles"]:
            energy = item["target_energy_ev"]
            period = 10.0 + 0.001 * energy
            lines.append(
                f"MRTOF_MIRROR_PERIOD ion={item['particle_id']} target_energy_ev={energy} "
                f"period_us={period} turns=2 x_mm=0 y_mm=280 z_mm=0 "
                "vx_mm_us=0 vy_mm_us=0 vz_mm_us=1"
            )
        lines.append("status,Fly'm complete. Splats: 9")
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "flight.log"
            log.write_text("\n".join(lines), encoding="utf-8")
            result = compare_period_events(contract, read_period_events(log, particle_count=len(contract["particles"])))
        self.assertEqual(len(result["simion_normalized_period_slopes_per_v"]), 3)
        self.assertGreater(result["simion_normalized_period_slopes_per_v"][0], 0.0)

    def test_accepts_simion_2020_native_completion_line(self) -> None:
        contract = self._contract()
        lines = []
        for item in contract["particles"]:
            lines.append(
                f"MRTOF_MIRROR_PERIOD ion={item['particle_id']} "
                f"target_energy_ev={item['target_energy_ev']} period_us=10 turns=2 "
                "x_mm=0 y_mm=280 z_mm=0 vx_mm_us=0 vy_mm_us=0 vz_mm_us=1"
            )
        lines.append("status,Fly completed. 9 splats, 38.26 seconds")
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "flight.log"
            log.write_text("\n".join(lines), encoding="utf-8")
            result = compare_period_events(contract, read_period_events(log, particle_count=len(contract["particles"])))
        self.assertEqual(len(result["particles"]), 9)

    def test_rejects_missing_particle(self) -> None:
        contract = self._contract()
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "flight.log"
            log.write_text("status,Fly'm complete. Splats: 9\n", encoding="utf-8")
            with self.assertRaises(Exception):
                compare_period_events(contract, read_period_events(log, particle_count=len(contract["particles"])))

    def test_duplicate_native_events_are_rejected(self) -> None:
        line = ("MRTOF_MIRROR_PERIOD ion=1 target_energy_ev=99 period_us=10 turns=2 "
                "x_mm=0 y_mm=280 z_mm=0 vx_mm_us=0 vy_mm_us=0 vz_mm_us=1")
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "flight.log"
            original = f"{line}\n{line}\nstatus,Fly completed. 9 splats\n".encode()
            log.write_bytes(original)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                read_period_events(log, particle_count=9)
            self.assertEqual(log.read_bytes(), original)

    def test_strict_period_requires_independent_energy_and_complete_stopped_cohort(self) -> None:
        line = ("MRTOF_MIRROR_PERIOD ion=1 target_energy_ev=100 period_us=10 turns=2 "
                "x_mm=0 y_mm=280 z_mm=0 vx_mm_us=0 vy_mm_us=0 vz_mm_us=1 "
                "reference_energy_ev=100 launch_energy_ev=100 nominal_readback_delta_ev=0 relativity=0")
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'flight.log'
            log.write_text(line + '\nFly completed. 1 splats\n', encoding='utf-8')
            event = read_period_events(log, particle_count=1, require_energy_reference=True)[1]
            self.assertEqual(event['launch_energy_ev'], 100.)
            for bad in (line.replace('launch_energy_ev=100', 'launch_energy_ev=101'),
                        line.replace('launch_energy_ev=100 ', ''),
                        line + '\nMRTOF_MIRROR_PERIOD_TERMINAL ion=1'):
                log.write_text(bad + '\nFly completed. 1 splats\n', encoding='utf-8')
                with self.assertRaises(ValueError):
                    read_period_events(log, particle_count=1, require_energy_reference=True)
            log.write_text('Fly completed. 1 splats\n', encoding='utf-8')
            with self.assertRaises(ValueError):
                read_period_events(log, particle_count=1, require_energy_reference=True)

    def test_native_l1_retains_y_and_rejects_bad_or_incomplete_observation(self) -> None:
        particles = [dict(particle_id=i, direction_z=1 if i <= 5 else -1,
                          probe_kind='center', energy_ev=100.) for i in range(1, 11)]
        contract = dict(particles=particles, probe_y_mm=280.)
        lines = []
        for row in particles:
            for phase, turns in (('first_return', 1), ('full_return', 2)):
                vz = row['direction_z'] * (-1 if turns == 1 else 1)
                lines.append(f"MRTOF_NATIVE_L1 ion={row['particle_id']} phase={phase} "
                             f"direction_z={row['direction_z']} probe_kind=center energy_ev=100 "
                             f"time_us={turns} turns={turns} x_mm=0 y_mm=281 vx_mm_us=0 "
                             f"vy_mm_us=0 vz_mm_us={vz} reference_energy_ev=100 launch_energy_ev=100 "
                             "nominal_readback_delta_ev=0 relativity=0")
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'flight.log'
            def read(rows, completion='Fly completed. 10 splats'):
                log.write_text('\n'.join([*rows, completion, '']), encoding='utf-8')
                return read_native_l1_events(log, contract=contract)
            events = read(lines)
            self.assertEqual(len(events), 20)
            self.assertEqual(events[1, 'first_return']['y_mm'], 281.)
            for bad, completion in ((lines[:-1], 'Fly completed. 10 splats'),
                                    (lines + [lines[0]], 'Fly completed. 10 splats'),
                                    ([lines[0].replace('launch_energy_ev=100', 'launch_energy_ev=101'), *lines[1:]], 'Fly completed. 10 splats'),
                                    ([lines[0].replace('launch_energy_ev=100 ', ''), *lines[1:]], 'Fly completed. 10 splats'),
                                    (lines, 'MRTOF_NATIVE_L1_TERMINAL ion=1\nFly completed. 10 splats')):
                with self.subTest(case=completion, count=len(bad)):
                    with self.assertRaises(ValueError):
                        read(bad, completion)

    def test_fixed_grid_point_qualification_is_not_collapsed_to_secant_diagnostic(self) -> None:
        qualification = "secant_model_proposal_fixed_grid_validation_only__not_accepted"
        self.assertEqual(
            fixed_grid_point_qualification({"qualification": qualification}),
            qualification,
        )

    def test_unknown_fixed_grid_point_qualification_fails_closed(self) -> None:
        with self.assertRaisesRegex(Exception, "qualification"):
            fixed_grid_point_qualification({"qualification": "candidate"})


if __name__ == "__main__":
    unittest.main()

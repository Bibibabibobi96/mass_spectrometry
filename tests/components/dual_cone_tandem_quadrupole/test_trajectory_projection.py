"""Dual-cone Program terminal codes in the actual trajectory projection."""
from __future__ import annotations
import csv
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import os
from unittest import mock
from types import SimpleNamespace
from msplatform.applications import dual_cone_trajectory_projection as projection
from msplatform.cli import main
from msplatform.adapters.simion.dual_cone_trajectory import read_terminal_rows
from msplatform.analysis.dual_cone_trajectory import classify_terminal_rows


def write_rows(path, fields, rows):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


class TrajectoryProjectionTests(unittest.TestCase):
    def test_current_store_plot_reads_only_sealed_typed_records(self):
        import json
        from importlib.resources import files

        from msplatform.adapters.simion.dual_cone_geometry import device_placement
        from msplatform.applications.dual_cone_native import adapt_dual_cone_results
        from msplatform.contracts.particle_physics import CONSTANTS
        from msplatform.contracts.species import validate_species
        from msplatform.compute.trajectory_analysis import project_dual_cone_trajectory
        from msplatform.io.manifest_records import file_record
        from msplatform.results.particle_data import write_particle_data
        from msplatform.storage import ArtifactStore
        from tests.contracts.test_dual_cone_particle_data import _terminal_callback

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root / "store")
            package = files("msplatform.components.dual_cone_tandem_quadrupole").joinpath("config")

            def seal(label, *, model="dual_cone_sds_gas_assisted_transport", pure_control=False, version=1):
                run_id = "20261202_120002__test__python__" + label
                with store.inplace_asset("native_stage", label, run_id=run_id) as (_, asset, _, finished):
                    run = asset / "runs" / run_id
                    inputs = run / "transport" / "input"
                    inputs.mkdir(parents=True)
                    frozen = {}
                    for key in ("resolved_geometry", "simion_solver_numerics"):
                        filename = key + ".json"
                        path = inputs / filename
                        path.write_bytes(package.joinpath(filename).read_bytes())
                        frozen[key] = file_record(path)
                    geometry, numerics = (json.loads((inputs / (key + ".json")).read_bytes()) for key in frozen)
                    pose = device_placement(geometry, numerics)
                    pose_path = inputs / "placement.json"
                    pose_path.write_text(json.dumps(pose.to_contract()), encoding="utf-8")
                    receipt = run / "transport" / "preparation_receipt.json"
                    preparation = dict(schema_version=version, role="dual_cone_simion_preparation_receipt",
                        project_id="dual_cone_tandem_quadrupole", mode="gas_assisted_transport",
                        trajectory_authority="simion", collision_model="simion_official_collision_sds",
                        inputs={key: {**record, "frozen_path": record["path"]} for key, record in frozen.items()})
                    if pure_control:
                        preparation.update(schema_version=2, role="sds_input_preparation_receipt",
                                           physical_model="prescribed_uniform_rear_sds")
                        del preparation["mode"]
                    receipt.write_text(json.dumps(preparation), encoding="utf-8")
                    species = validate_species(dict(species_id="ion", species_kind="ion",
                        mass_kg=500*CONSTANTS["atomic_mass_constant_kg"], charge_state=1,
                        charge_c=CONSTANTS["elementary_charge_c"]))
                    source, terminal, samples, evidence = [], [], [], []
                    for pid, code, z in ((7, 1, 3.0), (93, 2, 4.0), (240, 0, 5.0), (900, 0, 6.0)):
                        coords = dict(x_mm=25.5, y_mm=25.5, z_mm=z,
                            vx_mm_per_us=0.1, vy_mm_per_us=0.2, vz_mm_per_us=0.3)
                        source.append(dict(particle_id=pid, birth_time_s=0.0, mass_amu=500., charge_state=1, **coords))
                        terminal.append(dict(ion_number=pid, time_us=2.0, splat=code, **coords))
                        if pid != 900:
                            samples.append(dict(ion_number=pid, time_us=1.0, **coords))
                        evidence.append(dict(particle_id=pid, raw=dict(status="recorded_v1", records=[
                            _terminal_callback("initialize", 0.0, 0.0, coords),
                            _terminal_callback("terminate", 2.0, 0.0, coords)])))
                    packet = adapt_dual_cone_results(source, terminal, samples,
                        dict(status="recorded_v1", particle_evidence=evidence), species=species, backend_version="inert")
                    data = run / "results" / "particle_data"
                    data.mkdir(parents=True)
                    write_particle_data(data, packet, metadata=dict(schema_version=2, initial_state_basis="native_birth_verified",
                        frame_id=pose.to_frame_id, clock={"clock_epoch_id": "test"}, species=[species]))
                    product = {"preparation_receipt": file_record(receipt), "placement": file_record(pose_path),
                               **{"particle_data_" + path.name.replace(".", "_"): file_record(path) for path in data.iterdir()}}
                    manifest = run / "run_manifest.json"
                    manifest.write_text(json.dumps(dict(schema_version=2, role="simulation_run_manifest", run_id=run_id,
                        status="success", inputs=frozen, outputs=list(product.values()),
                        products={"trajectory": dict(schema_version=2, kind="trajectory_result", status="complete",
                            metadata=dict(model=model, particle_tracer="simion", placement=pose.to_contract(),
                                frame_id=pose.to_frame_id, mother_count=4, execution_count=4), data=product)})),
                        encoding="utf-8")
                    finished()
                    return manifest, data / "terminal_states.parquet"

            manifest, terminals = seal("dual-cone")
            image = root / "typed.png"
            before = {path: path.read_bytes() for path in manifest.parent.rglob("*") if path.is_file()}
            original_render = projection._render_projection
            def check_render(output, geometry, tracks, groups, missing, **kwargs):
                self.assertEqual(set(tracks), {7, 93, 240})
                self.assertEqual(groups, dict(arrived={7}, timeout={93}, unknown={240}, coverage_loss=set()))
                self.assertEqual(missing, 1)
                return original_render(output, geometry, tracks, groups, missing, **kwargs)
            with mock.patch.object(projection, "_render_projection", side_effect=check_render) as render:
                self.assertEqual(main(["dual-cone-trajectory-projection","--source-manifest",str(manifest),
                    "--artifact-root",str(store.root),"--output",str(image)]),0)
                render.assert_called_once()
            self.assertTrue(image.is_file())
            self.assertEqual({path: path.read_bytes() for path in before}, before)
            rejected = root / "rejected.png"
            wrong, _ = seal("not-dual-cone", model="not_a_dual_cone")
            with self.assertRaisesRegex(ValueError, "current dual-cone SIMION trajectory"):
                project_dual_cone_trajectory(manifest_path=wrong, artifact_root=store.root, output=rejected)
            for label, options in (("pure-control-as-trajectory", {"pure_control": True}), ("bool-version", {"version": True})):
                wrong_preparation, _ = seal(label, **options)
                with self.assertRaisesRegex(ValueError, "requires the current frozen dual-cone preparation"):
                    project_dual_cone_trajectory(manifest_path=wrong_preparation, artifact_root=store.root, output=rejected)
            with self.assertRaisesRegex(ValueError, "without historical inputs"):
                project_dual_cone_trajectory(manifest_path=manifest, artifact_root=store.root, output=rejected,
                    trajectory=root / "legacy.csv")
            raw = terminals.read_bytes()
            terminals.write_bytes(raw + b"tamper")
            try:
                with self.assertRaisesRegex(ValueError, "published asset is incomplete or modified"):
                    project_dual_cone_trajectory(manifest_path=manifest, artifact_root=store.root, output=rejected)
            finally:
                terminals.write_bytes(raw)
            self.assertFalse(rejected.exists())

    def test_downstream_title_uses_resolved_plate_faces(self):
        from importlib.resources import files

        from matplotlib.figure import Figure
        from msplatform.components.dual_cone_tandem_quadrupole.geometry import load_baseline, resolve_geometry

        config = files("msplatform.components.dual_cone_tandem_quadrupole").joinpath("config/baseline.json")

        def capture_title(figure, *_args, **_kwargs):
            titles.append(figure.axes[1].get_title())

        with tempfile.TemporaryDirectory() as directory, mock.patch.object(Figure, "savefig", capture_title):
            titles = []
            baseline = load_baseline(config)
            for thickness in (0.50, 0.75):
                baseline["geometry_mm"]["downstream_aperture_plate"]["thickness_mm"] = thickness
                projection._render_projection(Path(directory) / "projection.png", resolve_geometry(baseline),
                    {}, dict(arrived=set(), unknown=set(), timeout=set(), coverage_loss=set()), 0, source_records=())
            self.assertEqual(titles, [
                "Downstream detail: rod end 108 mm, aperture plate 110.22–110.72 mm",
                "Downstream detail: rod end 108 mm, aperture plate 110.22–110.97 mm",
            ])

    def test_portable_read_rejects_source_change_before_output(self):
        import matplotlib.axes
        from msplatform.io import manifest_records
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            trajectory, final, image = root/'trajectory.csv', root/'final.csv', root/'projection.png'
            write_rows(trajectory, ('ion_number','x_mm','y_mm','z_mm'), [
                dict(ion_number=1, x_mm=25.5, y_mm=25.5, z_mm=3)])
            write_rows(final, ('ion_number','splat'), [dict(ion_number=1, splat=1)])
            args = ['dual-cone-trajectory-projection','--historical-translation-only','--trajectory',str(trajectory),
                    '--final-state',str(final),'--output',str(image)]
            original = matplotlib.axes.Axes.add_collection
            changed = []
            def mutate(axis, collection, *values, **kwargs):
                if not changed:
                    trajectory.write_bytes(trajectory.read_bytes() + b'\n')
                    changed.append(True)
                return original(axis, collection, *values, **kwargs)
            with mock.patch.object(manifest_records, 'os', SimpleNamespace(name='posix')), \
                    mock.patch.object(matplotlib.axes.Axes, 'add_collection', mutate), \
                    self.assertRaises((ValueError, AssertionError)):
                main(args)
            self.assertTrue(changed)
            self.assertFalse(image.exists())
            with mock.patch.object(manifest_records, 'os', SimpleNamespace(name='posix')):
                self.assertEqual(main(args), 0)
            self.assertTrue(image.is_file())

    def test_output_cannot_replace_any_input(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = {name: root / (name + '.png') for name in
                     ('trajectory', 'final-state', 'placement', 'geometry', 'numerics')}
            for path in paths.values():
                path.write_bytes(b'original')
            for name, output in paths.items():
                from msplatform.compute.trajectory_analysis import project_dual_cone_trajectory
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'must not overwrite'):
                    project_dual_cone_trajectory(trajectory=paths['trajectory'], final_state=paths['final-state'],
                        placement=paths['placement'], geometry=paths['geometry'], numerics=paths['numerics'], output=output)
                self.assertEqual(output.read_bytes(), b'original')

    def test_reader_preserves_terminal_codes_and_missing_records(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'final.csv'
            write_rows(path, ('ion_number', 'splat'), [
                dict(ion_number=i, splat=code) for i, code in ((1,1),(2,0),(3,2),(4,3),(9,1))])
            groups, unsampled = classify_terminal_rows(read_terminal_rows(path), {1,2,3,4,5})
            self.assertEqual(groups, dict(arrived={1}, unknown={2,5}, timeout={3}, coverage_loss={4}))
            self.assertEqual(unsampled, 1)
            self.assertEqual(set.union(*groups.values()), {1,2,3,4,5})
            for rows in ([dict(ion_number=1, splat=0), dict(ion_number=1, splat=1)],
                         [dict(ion_number=1, splat=4)]):
                write_rows(path, ('ion_number', 'splat'), rows)
                with self.assertRaises(ValueError):
                    classify_terminal_rows(read_terminal_rows(path), {1})

    def test_actual_plot_and_cli_do_not_label_unknown_as_physical_loss(self):
        import matplotlib.axes
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            trajectory, final, image = root/'trajectory.csv', root/'final.csv', root/'projection.png'
            write_rows(trajectory, ('ion_number','x_mm','y_mm','z_mm'), [
                dict(ion_number=i, x_mm=25.5, y_mm=25.5, z_mm=2+i) for i in (1,2,3,4,5)])
            write_rows(final, ('ion_number','splat'), [
                dict(ion_number=i, splat=code) for i,code in ((1,1),(2,0),(3,2),(4,3),(9,1))])
            args = ['plot_simion_trajectory_projection.py', '--historical-translation-only',
                '--trajectory', str(trajectory), '--final-state', str(final), '--output', str(image)]
            titles, collections, blocked_writes = [], [], []
            old_title, old_add = matplotlib.axes.Axes.set_title, matplotlib.axes.Axes.add_collection
            def capture_title(axis, label, *values, **kwargs):
                titles.append(label)
                return old_title(axis, label, *values, **kwargs)
            def capture_collection(axis, collection, *values, **kwargs):
                if not blocked_writes:
                    for source in (trajectory, final):
                        try:
                            with source.open('ab'):
                                pass
                        except PermissionError:
                            blocked_writes.append(source)
                collections.append((collection.get_label(), len(collection.get_segments())))
                return old_add(axis, collection, *values, **kwargs)
            before = (trajectory.read_bytes(), final.read_bytes())
            with mock.patch.object(sys, 'argv', args), mock.patch.object(matplotlib.axes.Axes, 'set_title', capture_title), \
                 mock.patch.object(matplotlib.axes.Axes, 'add_collection', capture_collection):
                self.assertEqual(main(['dual-cone-trajectory-projection', *args[1:]]), 0)
            self.assertEqual(collections[:4], [('terminal plane',1), ('unknown or missing final state',2),
                ('time limit',1), ('gas-support loss',1)])
            self.assertEqual(blocked_writes, [trajectory, final] if os.name == "nt" else [])
            self.assertIn('terminal rows without tracks=1', titles[0])
            self.assertIn('physical wall loss is not separately identified', titles[0])
            self.assertEqual((trajectory.read_bytes(), final.read_bytes()), before)
            cli = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-m',
                'msplatform', 'dual-cone-trajectory-projection', *args[1:]],
                cwd=root, timeout=30, capture_output=True, text=True, encoding='utf-8', check=False)
            self.assertEqual(cli.returncode, 0, cli.stdout + cli.stderr)
            self.assertIn('SIMION_TRAJECTORY_PROJECTION=PASS', cli.stdout)
            self.assertTrue(image.is_file())
            self.assertEqual((trajectory.read_bytes(), final.read_bytes()), before)


if __name__ == '__main__':
    unittest.main()

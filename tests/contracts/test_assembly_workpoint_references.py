"""Frozen Assembly workpoints admit small manifests, never native payloads."""
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.inputs.native_trace_assets import (freeze_field_source,
    validate_assembly_workpoints, assembly_workpoints_identity)


def manifests(root):
    result = {}
    for role in ('background', 'oa', 'tof'):
        technical = 'background' if role == 'background' else 'local'
        result[role] = {}
        for member in ('geometry', 'fields'):
            if member == 'geometry':
                keys = ['compiled_' + technical, technical + '_field.pa#',
                        technical + '_projected_nodes.parquet', technical + '_surface.parquet', technical + '_surface_state.json']
                metadata = dict(backend='simion', geometry_materialized=True,
                    raw_purpose='field_constraints_not_collision' if role == 'background' else 'exact_local_field_geometry')
            else:
                keys = ['workpoints', 'off', 'on']
                metadata = dict(backend='simion', scope='assembly_' + technical,
                    field_status='refined_without_cold_audit', collision_installation='forbidden', field_identity_sha256='A'*64)
            records = {key: dict(path='unread/' + key, exists=True, bytes=1, sha256='B'*64) for key in keys}
            product = dict(schema_version=1, kind='geometry_artifact' if member == 'geometry' else 'field_bundle',
                           status='complete', metadata=metadata, data=records)
            doc = dict(schema_version=2, role='simulation_run_manifest', status='success', lifecycle_state='terminal',
                       inputs={}, outputs=list(records.values()), products={member: product})
            path = root / (role + '-' + member + '.json')
            payload = json.dumps(doc).encode(); path.write_bytes(payload)
            result[role][member] = dict(path=path.name, sha256=hashlib.sha256(payload).hexdigest(), product_id=member)
    return result


class AssemblyWorkpointSnapshots(unittest.TestCase):
    def test_roundtrip_reads_only_six_manifests_and_path_free_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); refs = manifests(root)
            original = Path.read_bytes; seen = []
            def read(path):
                seen.append(path)
                return original(path)
            with patch.object(Path, 'read_bytes', read):
                frozen = freeze_field_source(dict(kind='simion_native', assembly_workpoints=refs), root/'author.json')['assembly_workpoints']
                self.assertEqual(len(seen), 6)
                validate_assembly_workpoints(frozen)
                self.assertEqual(len(seen), 6)
            changed = copy.deepcopy(frozen)
            for row in changed.values():
                for reference in row.values():
                    reference['reference']['manifest']['path'] = str(root/'relocated.json')
            self.assertEqual(assembly_workpoints_identity(frozen), assembly_workpoints_identity(changed))
            changed['oa']['fields']['snapshot']['sha256'] = 'C'*64
            with self.assertRaises(ValueError):
                validate_assembly_workpoints(changed)

    def test_rejects_bad_hash_scope_purpose_missing_unbound_and_failed(self):
        mutations = [lambda d: d.update(status='failed'), lambda d: d.update(lifecycle_state='provisional'),
                     lambda d: d['products']['fields']['metadata'].update(scope='assembly_background'),
                     lambda d: d['products']['fields']['data'].pop('on'), lambda d: d.update(outputs=[])]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for mutate in mutations:
                refs = manifests(root); path = root/refs['oa']['fields']['path']
                doc = json.loads(path.read_bytes()); mutate(doc); payload = json.dumps(doc).encode(); path.write_bytes(payload)
                refs['oa']['fields']['sha256'] = hashlib.sha256(payload).hexdigest()
                with self.assertRaises(ValueError):
                    freeze_field_source(dict(kind='simion_native', assembly_workpoints=refs), root/'author.json')
            refs = manifests(root); refs['background']['geometry']['sha256'] = '0'*64
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                freeze_field_source(dict(kind='simion_native', assembly_workpoints=refs), root/'author.json')
            refs = manifests(root); refs['oa']['geometry'] = refs['background']['geometry']
            with self.assertRaisesRegex(ValueError, 'purpose'):
                freeze_field_source(dict(kind='simion_native', assembly_workpoints=refs), root/'author.json')

    def test_retired_csv_product_keys_do_not_supply_typed_geometry(self):
        for key in ('background_projected_nodes', 'background_surface'):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                refs = manifests(root)
                path = root / refs['background']['geometry']['path']
                doc = json.loads(path.read_bytes())
                records = doc['products']['geometry']['data']
                record = records.pop(key + '.parquet')
                record['path'] = 'unread/' + key + '.csv'
                records[key + '.csv'] = record
                payload = json.dumps(doc).encode()
                path.write_bytes(payload)
                refs['background']['geometry']['sha256'] = hashlib.sha256(payload).hexdigest()
                with self.assertRaisesRegex(ValueError, 'missing required product entries'):
                    freeze_field_source(dict(kind='simion_native', assembly_workpoints=refs), root/'author.json')

    def test_generated_source_unchanged(self):
        self.assertEqual(freeze_field_source({'kind': 'simion_native'}, Path('author.json')), {'kind': 'simion_native'})

    def test_contract_rejects_incompatible_technical_choices(self):
        from msplatform.inputs.native_trace_contract import _options
        from msplatform.inputs.tracing_author import read_trace_author
        example = Path(__file__).resolve().parents[2]/'src/msplatform/examples/oa_split_tof_native_small_v1.json'
        raw = read_trace_author(example).to_dict()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            frozen = freeze_field_source(dict(kind='simion_native', assembly_workpoints=manifests(root)), root/'author.json')
            raw.update(field_source=frozen, physical_input={'placeholder': 'only options admission is tested'})
            raw['numerics']['geometry']['representation'] = 'assembly_background'
            _options(raw, resolved=True)
            for key, value in [('particle_tracer', 'comsol'), ('field_assembly_strategy', 'sampled_joint_field'),
                               ('gas_environment', {'status': 'sds', 'path': 'gas.json', 'sha256': 'A'*64})]:
                changed = copy.deepcopy(raw); changed[key] = value
                with self.assertRaises(ValueError):
                    _options(changed, resolved=True)
            changed = copy.deepcopy(raw); changed.pop('physical_input')
            with self.assertRaises(ValueError):
                _options(changed, resolved=True)

    def test_background_only_and_exact_pairs_are_admitted_but_orphan_local_is_not(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            available = manifests(root)
            for roles in (('background',), ('background', 'oa'), ('background', 'tof')):
                frozen = freeze_field_source(dict(kind='simion_native', assembly_workpoints={
                    role: available[role] for role in roles}), root / 'author.json')['assembly_workpoints']
                self.assertEqual(set(assembly_workpoints_identity(frozen)), set(roles))
            for bad in ({}, {'oa': available['oa']}, {'background': {'geometry': available['background']['geometry']}}):
                with self.assertRaises(ValueError):
                    freeze_field_source(dict(kind='simion_native', assembly_workpoints=bad), root / 'author.json')

    def test_partial_dispatch_only_generates_tof_after_real_workpoint_validation(self):
        from contextlib import ExitStack
        from types import SimpleNamespace
        from msplatform.applications import assembly_fields, native_tracing, simion_operations
        from msplatform.io.file_identity import canonical_json_sha256
        from msplatform.io.manifest_records import file_record

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            geom, field, compiled = {}, {}, {}
            groups = {'oa': {'plate': dict(kind='pulse', off_voltage_v=1, on_voltage_v=2)}}
            inputs = dict(drive={'groups': groups}, physical_input={'sha256': 'A' * 64},
                          numerics={'fields': {'background_refine_convergence_v': .01,
                                              'local_refine_convergence_v': .02}, 'tracing': {'simion': {}}})
            for name in ('instrument_clock_authority_v1.json', 'instrument_epoch_v1.json'):
                (root / name).write_text('{}', encoding='utf-8')
            parent, points = None, None

            def artifact(role, member, metadata, files):
                manifest = {'path': str(root / f'{role}-{member}.json'), 'sha256': canonical_json_sha256([role, member])}
                directory = root / f'{role}-{member}'
                directory.mkdir()
                paths = {name: directory / name for name in files}
                for name, value in files.items():
                    paths[name].write_text(json.dumps(value), encoding='utf-8')
                records = {name: file_record(path) for name, path in paths.items()}
                return SimpleNamespace(reference={'manifest': manifest, 'product_id': member},
                                       metadata=metadata, data_path=paths.__getitem__, data_records=records)

            for role in ('background', 'oa', 'tof'):
                local = role != 'background'
                kind = 'local' if local else role
                order = [{'instance_id': 'oa', 'electrode_group_id': 'plate', 'native_id': 1}]
                origin = [0, 0, 0] if not local else [1, 1, 1]
                compiled[role] = {'role': role, 'rendered': {'domain': {'minimum_mm': origin}, 'electrode_mapping': order}}
                geom[role] = geometry = artifact(role, 'geometry', {'raw_purpose': (
                    'exact_local_field_geometry' if local else 'field_constraints_not_collision')},
                    {'compiled_' + kind: compiled[role], kind + '_field.pa#': 'raw',
                     kind + '_projected_nodes.parquet': 'mask', kind + '_surface.parquet': 'witness',
                     kind + '_surface_state.json': 'surface'})
                if not local:
                    parent = dict(physical_sha256='A' * 64, compiled_geometry_sha256=canonical_json_sha256(compiled[role]),
                                  geometry_manifest_sha256=geometry.reference['manifest']['sha256'])
                identity = dict(source_identity=parent, origin_mm=origin,
                    refine_convergence_v=.02 if local else .01,
                    boundary_policy='same_condition_parent_dirichlet' if local else 'native_zero_neumann',
                    native_voltages_v={'off': [1], 'on': [2]},
                    sources={'raw_geometry': geometry.data_records[kind + '_field.pa#'],
                             'projection_mask': geometry.data_records[kind + '_projected_nodes.parquet']})
                if local:
                    identity.update(parent_source_identity=parent, parent_workpoints=points, parent_origin_mm=[0, 0, 0])
                field[role] = art = artifact(role, 'fields',
                    {'scope': 'assembly_' + kind, 'field_identity_sha256': canonical_json_sha256(identity)},
                    {'workpoints': {}, 'off': 'off', 'on': 'on'})
                own_points = {name: {'record': art.data_records[name]} for name in ('off', 'on')}
                report = dict(status='success', identity=identity, identity_sha256=canonical_json_sha256(identity))
                report['local_operating_workpoints' if local else 'field_only_workpoints'] = [
                    {'workpoint': name, **record} for name, record in own_points.items()]
                art.data_path('workpoints').write_text(json.dumps(report), encoding='utf-8')
                if not local:
                    points = own_points

            calls = []
            explicit = {art.reference['manifest']['path']: art for art in (*geom.values(), *field.values())}
            def resolve(reference, **_kwargs):
                return explicit[reference['manifest']['path']]

            def solve(geometry, *, instance_id, background, **_kwargs):
                self.assertIs(geometry, geom['tof'])
                self.assertIs(background, field['background'])
                calls.append(('solve', instance_id))
                return field['tof']

            def build(spec, **_kwargs):
                calls.append(('build', spec['role']))
                return geom[spec['role']]

            carrier = object()

            def trace(_request, _particles, *, geometry_sources, field_sources, carriers, **_kwargs):
                self.assertIs(carriers, carrier)
                self.assertEqual(geometry_sources, geom)
                self.assertEqual(field_sources, field)
                calls.append(('trace', 'all'))
                return 'trajectory'

            def run(roles):
                inputs['field_source'] = {'assembly_workpoints': {
                    role: {'geometry': {'reference': geom[role].reference}, 'fields': {'reference': field[role].reference}}
                    for role in roles}}
                return native_tracing._run_simion_assembly_pulse_stages(
                    inputs, None, (), context=SimpleNamespace(tools={'simion': root/'simion.exe'}), invoke=lambda action: action(),
                    stage_cache=lambda _name, _key, _kind, produce, reference=None: (produce(), {}),
                    implementation={}, resources=root)

            with ExitStack() as stack:
                for module, name, side_effect in [
                    (native_tracing.native_trace_request, 'NativeTraceRequest', lambda source: source),
                    (assembly_fields, 'compile_simion_pulse_assembly', lambda _request: (compiled, {'oa': 'oa', 'tof': 'tof'})),
                    (native_tracing, '_flight_request', lambda *args: ({}, {})),
                    (native_tracing, 'particle_document', lambda _: {}),
                    (native_tracing, '_trace_cache_key', lambda **_: 'trace'),
                    (simion_operations, 'build_geometry', build),
                    (simion_operations, 'solve_assembly_local', solve),
                    (simion_operations, 'solve_assembly_background', lambda *args, **kwargs: self.fail('background solved')),
                    (simion_operations, 'prepare_assembly_collision_carriers', lambda **_: carrier),
                    (simion_operations, 'trace_assembly_pulse', trace),
                ]:
                    stack.enter_context(patch.object(module, name, side_effect=side_effect))
                stack.enter_context(patch('msplatform.results.artifacts.open_artifact', side_effect=resolve))
                stack.enter_context(patch('msplatform.applications.simion_tracing_execution.assembly_collision_carrier_identity',
                                          return_value={'identity': 'collision-fixture'}))
                self.assertEqual(run(('background', 'oa'))[0], 'trajectory')
                self.assertEqual(calls, [('build', 'tof'), ('solve', 'tof'), ('trace', 'all')])
                calls.clear()
                self.assertEqual(run(('background', 'oa', 'tof'))[0], 'trajectory')
                self.assertEqual(calls, [('trace', 'all')])

                # Only a complete, unchanged family is reusable with different births.
                inputs['release'] = {'particle_count': 4}
                inputs['physical_input']['sha256'] = 'D' * 64
                calls.clear()
                self.assertEqual(run(('background', 'oa', 'tof'))[0], 'trajectory')
                self.assertEqual(calls, [('trace', 'all')])
                self.assertEqual(parent['physical_sha256'], 'A' * 64)
                calls.clear()
                with self.assertRaisesRegex(ValueError, 'original frozen physical source'):
                    run(('background', 'oa'))
                self.assertEqual(calls, [])

                for target, key, alternate in (
                    (groups['oa']['plate'], 'on_voltage_v', 3),
                    (compiled['oa']['rendered']['domain'], 'minimum_mm', [2, 1, 1]),
                ):
                    saved = target[key]
                    target[key] = alternate
                    with self.assertRaisesRegex(ValueError, 'frozen Assembly geometry and workpoints'):
                        run(('background', 'oa', 'tof'))
                    target[key] = saved
                    self.assertEqual(calls, [])

                def set_parent_workpoints(value):
                    item = field['oa']
                    path = item.data_path('workpoints')
                    report = json.loads(path.read_bytes())
                    report['identity']['parent_workpoints'] = value
                    report['identity_sha256'] = item.metadata['field_identity_sha256'] = canonical_json_sha256(report['identity'])
                    path.write_text(json.dumps(report), encoding='utf-8')
                    item.data_records['workpoints'] = file_record(path)

                set_parent_workpoints({'off': {'record': field['tof'].data_records['off']}})
                with self.assertRaisesRegex(ValueError, 'selected background workpoints'):
                    run(('background', 'oa', 'tof'))
                set_parent_workpoints(points)
                self.assertEqual(calls, [])
                inputs['physical_input']['sha256'] = 'A' * 64
                for role, field_name, expected in (
                    ('background', 'source_identity', 'original frozen physical source'),
                    ('oa', 'parent_workpoints', 'selected background workpoints'),
                ):
                    calls.clear()
                    report_path = field[role].data_path('workpoints')
                    report = json.loads(report_path.read_text(encoding='utf-8'))
                    report['identity'][field_name] = {}
                    report['identity_sha256'] = field[role].metadata['field_identity_sha256'] = canonical_json_sha256(report['identity'])
                    report_path.write_text(json.dumps(report), encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, expected):
                        run(('background', 'oa'))
                    self.assertEqual(calls, [])
                    if role == 'background':
                        report['identity'][field_name] = parent
                        report['identity_sha256'] = field[role].metadata['field_identity_sha256'] = canonical_json_sha256(report['identity'])
                        report_path.write_text(json.dumps(report), encoding='utf-8')


    @unittest.skipUnless(os.name == "nt", "Windows immutable file sharing is required")
    def test_assembly_trace_consumes_only_its_live_store_admission(self):
        import sys
        from contextlib import ExitStack
        from types import SimpleNamespace

        from msplatform.applications import simion_operations
        from msplatform.execution.manifest_publication import build_run_manifest
        from msplatform.execution.owner import managed_native_store
        from msplatform.io.manifest_records import file_record
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            store = ArtifactStore(root / 'store')
            (root / 'artifacts').mkdir()
            roles = ('background', 'oa', 'tof')
            kinds = {**{f'geometry_{role}': 'geometry_artifact' for role in roles},
                     **{f'fields_{role}': 'field_bundle' for role in roles},
                     'collision_carriers': 'geometry_artifact', 'pilot': 'trajectory_result'}
            with store.inplace_asset('native_stage', 'pulse-sources') as (_, asset, _, seal):
                run = asset / 'runs/20261210_010203__test__python__trace-source'
                run.mkdir(parents=True)
                config = run / 'run_config.json'
                config.write_text(json.dumps(dict(schema_version=1, run_id=run.name, project='fixture',
                                                  mode='software', inputs={})), encoding='utf-8')
                members = {key: run / f'{key}.dat' for key in kinds}
                for path in members.values():
                    path.write_bytes(b'original')
                manifest = build_run_manifest(config, 'success', output_paths=list(members.values()))
                manifest['products'] = {key: dict(schema_version=1, kind=kind, status='complete', metadata={},
                    data={'data': next(row for row in manifest['outputs'] if Path(row['path']) == members[key])})
                    for key, kind in kinds.items()}
                path = run / 'run_manifest.json'
                path.write_text(json.dumps(manifest), encoding='utf-8')
                seal()
            refs = {name: {'manifest': file_record(path), 'product_id': name} for name in kinds}
            clock = file_record(config)
            kwargs = dict(geometry_sources={role: refs[f'geometry_{role}'] for role in roles},
                field_sources={role: refs[f'fields_{role}'] for role in roles},
                carriers=refs['collision_carriers'], selected_pilot=refs['pilot'], propagation={}, observations={},
                clock_records=dict(clock_authority=clock, instrument_epoch=clock),
                context=SimpleNamespace(workspace=root, tools={'simion': Path(sys.executable)}))
            request = SimpleNamespace(to_dict=lambda: {'physical_input': {'sha256': 'fixture'}})
            seen = []
            class ReachedScientificAdmission(Exception):
                pass

            def inspect_held(_inputs, _compiled, geometry, fields):
                items = [*geometry.values(), *fields.values()]
                self.assertEqual([item.product_id for item in items], list(kinds)[:6])
                for item in items:
                    payload = item.data_locations['data']
                    self.assertEqual(payload.read_bytes(), b'original')
                    with self.assertRaises(PermissionError):
                        payload.unlink()
                seen.append(True)
                raise ReachedScientificAdmission

            open_artifact = simion_operations.artifact_reader.open_artifact

            def guard_open(*args, **kwargs):
                self.assertEqual(sys._getframe(1).f_code.co_name, 'guard_native_source',
                                 'eager duplicate artifact open')
                return open_artifact(*args, **kwargs)

            with (
                ExitStack() as held,
                managed_native_store(store, task_key='fixture', lifetime=held, account=lambda path: None),
                patch('msplatform.applications.assembly_fields._request_assembly',
                      return_value=SimpleNamespace(composition_plan={})),
                patch('msplatform.applications.assembly_fields.compile_simion_pulse_assembly', return_value=({}, {})),
                patch('msplatform.execution.stage_policy.read_stage_policy',
                      return_value=({'limits': {'transient_run_directory_bytes': 4096}}, {})),
                patch('msplatform.adapters.simion.model_execution.validate_model_clock'),
                patch.object(simion_operations, 'drive_with_frozen_clock', return_value={}),
                patch.object(simion_operations, 'validate_assembly_workpoint_sources', side_effect=inspect_held),
                patch.object(simion_operations.artifact_reader, 'open_artifact', guard_open),
                patch('msplatform.execution.owner.run_managed_stage') as dispatch,
            ):
                with self.assertRaises(ReachedScientificAdmission):
                    simion_operations.trace_assembly_pulse(request, (), **kwargs)
                bad = dict(kwargs, carriers=refs['fields_tof'])
                with self.assertRaisesRegex(ValueError, 'wrong kind'):
                    simion_operations.trace_assembly_pulse(request, (), **bad)
                with self.assertRaisesRegex(ValueError, 'must use the parent Store'):
                    simion_operations.trace_assembly_pulse(
                        request, (), **kwargs, artifact_store=ArtifactStore(root / 'other'))
                members['fields_tof'].write_bytes(b'modified')  # same length; guards from the prior call have closed
                with self.assertRaisesRegex(ValueError, 'published asset is incomplete or modified'):
                    simion_operations.trace_assembly_pulse(request, (), **kwargs)
                dispatch.assert_not_called()
            self.assertEqual(seen, [True])

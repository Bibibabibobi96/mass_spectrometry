"""Published source/engineering/lease guards for fields, without any native process."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.contracts.test_simion_model_execution import model_plan
from tests.contracts.test_support.split_rf_fixture import model_split_facts
from msplatform.applications.assembly_fields import execute_fields
from msplatform.applications.field_admission import load_field_model
from msplatform.adapters.simion.prepared_model import model_geometry
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.io.manifest_records import freeze_file
from msplatform.io.manifest_records import file_record
from msplatform.execution.terminal_publication import publish_terminal_state


def _never_materialize(*args, **kwargs):
    raise AssertionError('preflight must not materialize or launch a process')


def published_model(root, mutation):
    model, assets, seed, _plan = model_plan(root)
    if mutation == 'clock_identity':
        document = model.document
        drive = copy.deepcopy(document['drive'])
        drive['clock']['clock_epoch_id'] += '_other'
        model = compile_admitted_prepared_model(model_geometry(model), document['components_resolved'],
            drive=drive, physics=document['physics'], split_facts=model_split_facts(model))
    producer = root/'producer'
    producer.mkdir()
    records, names = {}, {}
    target = producer/'compiled_model.json'
    target.write_text(json.dumps(model.document), encoding='utf-8')
    records['compiled_model'] = file_record(target, 'required_evidence')
    for domain, value in assets.items():
        keys = {}
        for label, record in [('raw_geometry', value['raw_record']),
                              *[('fractional_surface', row) for row in value['surface_records']]]:
            target = producer/Path(record['path']).name
            freeze_file(Path(record['path']), target)
            key = domain+'_'+label
            records[key] = file_record(target, 'solver_native_binary')
            keys[label] = key
        names[domain] = keys
    for key, source, target in (
            ('clock_authority', root/'clock-source/clock_authority.json', producer/'clock_authority.json'),
            ('instrument_epoch', root/'clock-source/inputs/instrument_epoch.json', producer/'inputs/instrument_epoch.json'),
            ('structural_seed', Path(seed['path']), producer/'seed.iob')):
        target.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(source, target)
        records[key] = file_record(target, 'required_evidence')
    if mutation == 'missing': names.pop('parent')
    elif mutation == 'alias': names['parent']['raw_geometry'] = names['reflectron']['raw_geometry']
    elif mutation == 'unknown': names['parent']['raw_geometry'] = 'not_a_bound_data_record'
    metadata = dict(backend='simion', drive_configured=True, geometry_materialized=True,
        field_status='not_solved', source_status='not_requested', native_assets=names,
        fixture='INERT_SOFTWARE_NOT_NATIVE_QUALIFICATION')
    manifest = dict(schema_version=2, role='simulation_run_manifest', run_id='inert-field-model', project='software_fixture',
        mode='inert_model_data', status='success', inputs={}, outputs=list(records.values()),
        products={'model':dict(schema_version=1, kind='prepared_model', status='complete', metadata=metadata, data=records)})
    publish_terminal_state(producer, {'status':'success'}, manifest)
    reference = dict(manifest=file_record(producer/'run_manifest.json', 'required_evidence'), product_id='model')
    if mutation == 'tamper': Path(records['parent_raw_geometry']['path']).write_bytes(b'TAMPERED')
    return reference, model


class FieldSourceGuardTests(unittest.TestCase):
    def test_guarded_field_relocation_only_ignores_declared_file_location(self):
        from msplatform.applications.field_admission import same_guarded_field_inputs

        record = dict(path='old/geometry.json', bytes=30, exists=True, sha256='A'*64)
        original = dict(geometry=record, pitch_mm=0.1)
        moved = dict(original, geometry=dict(record, path='new/geometry.json'))
        def matches(current):
            return same_guarded_field_inputs(original, current, relocated_records=('geometry',))
        self.assertTrue(matches(moved))
        self.assertFalse(matches(dict(moved, pitch_mm=0.2)))
        self.assertFalse(matches(dict(moved, geometry=dict(record, sha256='B'*64))))
        with self.assertRaises(ValueError):
            matches(dict(moved, geometry={'path': record['path']}))

    def test_complete_published_model_rejects_missing_alias_unknown_clock_and_tamper(self):
        with tempfile.TemporaryDirectory() as directory:
            for mutation in ('valid','missing','alias','unknown','clock_identity','tamper'):
                root = Path(directory)/mutation
                root.mkdir()
                reference, model = published_model(root, mutation)
                # Fixture geometry may initialize scientific libraries; admission itself starts no process.
                with self.subTest(mutation=mutation), patch('subprocess.Popen', side_effect=AssertionError('no native or helper process')):
                    if mutation == 'valid':
                        self.assertEqual(load_field_model(reference).model.document, model.document)
                    else:
                        with self.assertRaises((ValueError, KeyError, AssertionError)):
                            load_field_model(reference)

    def test_standalone_sample_reuse_requires_solved_inputs_and_independent_sampling(self):
        from msplatform.adapters.simion.refine_numerics import field_solve_order
        from msplatform.adapters.simion.field_binding import require_same_standalone_sampled_field
        from msplatform.applications.field_admission import require_sampled_field_coverage

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            gem_file = root / 'inert.gem'
            gem = 'pa_define(4,4,4,planar,x,electrostatic,,1,1,1,surface=fractional)\ne(12) { box3d(0,0,0,1,1,1) }\n'
            gem_file.write_bytes(gem.replace('\n', '\r\n').encode())
            authority = {'conductors': [{'id': 1, 'voltage_v': 12.}], 'boundary': {'voltage_v': 0.}}
            geometry = {'frame_id': 'frame', 'dimensions_mm': [4., 4., 4.]}
            level = {'gem': gem, 'box_mm': [0., 0., 0., 4., 4., 4.], 'pitch_mm': [1., 1., 1.],
                     'convergence_v': 1e-5, 'resource_limits': {'wall_clock_seconds': 20}}
            manifest = root / 'run_manifest.json'
            options = {'convergence': 1e-5}
            expected = dict(candidate_authority=authority, resolved_geometry=geometry, levels={'volume': level},
                            execution_order=['volume'], refine_options=options)
            original = dict(frozen_input=authority, resolved_geometry=geometry, volume_plan={
                **{key: value for key, value in level.items() if key != 'gem'},
                'resource_limits': {'wall_clock_seconds': 40}, 'frozen_input': 'original/archive/volts.json'})
            opened = []

            def require(model, frozen=original, *, refine=options, paths=None, seen_parent=None):
                paths = {'volume': 'model/inert.gem'} if paths is None else paths

                def hold_output(relative):
                    opened.append(relative)
                    self.assertIn(relative, paths.values())
                    return gem_file

                def exact_parent(path):
                    self.assertIsNotNone(seen_parent)
                    seen_parent.append(path)

                return require_same_standalone_sampled_field(model, paths, producer_manifest=manifest,
                    refine_options=refine, read_input=frozen.__getitem__, hold_output=hold_output,
                    require_parent_pa=exact_parent, project_authority=dict)

            self.assertEqual(require(expected), authority)
            with self.assertRaisesRegex(ValueError, 'actual Refine options differ'):
                require(expected, refine={'convergence': 1e-4})

            child = dict(level, parent_label='volume')
            refined = dict(expected, levels={'volume': level, 'child': child}, execution_order=['volume', 'child'])
            parent_pa = root / 'model/inert.pa'  # deliberately no PA bytes
            child_source = dict(original['volume_plan'], parent_label='volume',
                                parent_manifest=str(manifest), parent_pa=str(parent_pa))
            routed = dict(original, child_plan=child_source)
            paths = {'volume': 'model/inert.gem', 'child': 'model/child.gem'}
            seen = []
            self.assertEqual(require(refined, routed, paths=paths, seen_parent=seen), authority)
            self.assertEqual(seen, [parent_pa])
            self.assertFalse(parent_pa.exists())
            # Exceed the Python recursion limit and branch at an interior node.
            chain = dict(refined['levels'])
            plans, members = dict(routed), dict(paths)
            parents = [parent_pa]
            previous = 'child'
            for index in range(1100):
                name = f'fine_{index}'
                chain[name] = dict(level, parent_label=previous)
                parents.append((root / members[previous]).with_suffix('.pa'))
                plans[name + '_plan'] = dict(child_source, parent_label=previous, parent_pa=str(parents[-1]))
                members[name] = f'model/{name}.gem'
                previous = name
            chain['branch'] = chain['fine_500']
            plans['branch_plan'] = plans['fine_500_plan']
            members['branch'] = 'model/branch.gem'
            order = field_solve_order(chain, root='volume')
            forest = dict(chain, independent=level, nested=dict(child, parent_label='independent'))
            self.assertEqual(field_solve_order(forest)[:4], ['volume', 'independent', 'child', 'nested'])
            with self.assertRaisesRegex(ValueError, 'independent root'):
                field_solve_order(forest, root='volume')
            self.assertEqual(order.index('branch'), order.index('fine_500') + 1)
            self.assertEqual(field_solve_order({'volume': level}, root='volume'), ['volume'])
            with self.assertRaisesRegex(ValueError, 'cycle'):
                field_solve_order(dict(chain, child=dict(child, parent_label=previous)), root='volume')
            with self.assertRaisesRegex(ValueError, 'Missing'):
                field_solve_order(dict(chain, child=dict(child, parent_label='unknown')), root='volume')
            deep = dict(expected, levels=chain, execution_order=order)
            seen = []
            self.assertEqual(require(deep, plans, paths=members, seen_parent=seen), authority)
            self.assertEqual(seen, parents)
            for key, change, error in (
                ('branch_plan', dict(parent_pa=str(parent_pa)), 'canonical earlier level'),
                ('fine_500_plan', dict(convergence_v=1e-3), 'grid or Refine'),
                ('fine_500_plan', dict(boundary_mode='grounded_enclosure'), 'grid or Refine'),
            ):
                with self.subTest(key=key, change=change), self.assertRaisesRegex(ValueError, error):
                    require(deep, {**plans, key: dict(plans[key], **change)}, paths=members, seen_parent=[])
            with self.assertRaisesRegex(ValueError, 'distinct relative'):
                require(refined, routed, paths=dict(paths, child=paths['volume']), seen_parent=[])
            with self.assertRaisesRegex(ValueError, 'earlier uncropped'):
                require(dict(refined, execution_order=['child', 'volume']), routed, paths=paths, seen_parent=[])
            for key, path in (('parent_pa', root / 'model/other.pa'),
                              ('parent_manifest', root / 'other/run_manifest.json')):
                wrong = dict(routed, child_plan=dict(child_source, **{key: str(path)}))
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'canonical earlier level'):
                    require(refined, wrong, paths=paths, seen_parent=[])

            for change, error in (
                (dict(frozen_input=dict(authority, conductors=[{'id': 1, 'voltage_v': 13.}])), 'voltage or boundary'),
                (dict(resolved_geometry=dict(geometry, frame_id='other')), 'physical geometry'),
                (dict(volume_plan=dict(original['volume_plan'], box_mm=[1., 0., 0., 5., 4., 4.])), 'grid or Refine'),
                (dict(volume_plan=dict(original['volume_plan'], convergence_v=1e-4)), 'grid or Refine'),
                (dict(volume_plan=dict(original['volume_plan'], undecoded_solver_switch=True)), 'grid or Refine'),
            ):
                with self.subTest(error=error, change=change), self.assertRaisesRegex(ValueError, error):
                    require(expected, dict(original, **change))
            gem_file.write_text(gem.replace('e(12)', 'e(13)'), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'native geometry differs'):
                require(expected)
            for unclosed in ('include(quad_include.gem)', '# dofile("part.gem")', 'locate($(origin),0,0)'):
                with self.subTest(unclosed=unclosed), self.assertRaisesRegex(ValueError, 'external geometry'):
                    injected = gem + unclosed + '\n'
                    gem_file.write_text(injected, encoding='utf-8')
                    (root / 'quad_include.gem').write_text('e(13) { box3d(0,0,0,1,1,1) }', encoding='utf-8')
                    count = len(opened)
                    try:
                        require(dict(expected, levels={'volume': dict(level, gem=injected)}))
                    finally:
                        self.assertEqual(len(opened), count)

            actual_request, expected_request = root / 'source.json', root / 'consumer.json'
            actual_request.write_text('{}', encoding='utf-8')
            expected_request.write_text('{}', encoding='utf-8')
            source, consumer = file_record(actual_request), file_record(expected_request)
            contract = dict(role='inert_volume_samples', schema_version=1,
                            region='volume', x_grid=dict(start_mm=0., step_mm=1., count=4))
            units = {'position': 'mm', 'potential': 'V'}
            produced = dict(contract, source_request=source)
            requested = dict(contract, source_request=consumer)
            def admit(value, declared_units=units):
                return require_sampled_field_coverage(produced, value, producer_request=source,
                    consumer_request=consumer, units=declared_units, expected_units=units)

            admit(requested)
            with self.assertRaisesRegex(ValueError, 'different sampling source'):
                admit(dict(requested, source_request=source))
            for params in ((dict(requested, region='slice'), units), (requested, dict(units, position='m'))):
                with self.assertRaisesRegex(ValueError, 'sampling contract differs'):
                    admit(*params)

    def test_reserve_and_io_preflight_refuse_before_artifact_or_process_and_zero_is_legal(self):
        arguments = dict(model_reference={}, numerics={}, materialize_geometry=_never_materialize,
                         materializer_record=file_record(Path(__file__), 'required_evidence'))
        with patch('subprocess.Popen', side_effect=AssertionError('must not start any process')):
            for reserve in (None, True, -1, 1.5, '0'):
                with self.subTest(reserve=reserve), self.assertRaisesRegex(ValueError, 'reserved_run_payload_bytes'):
                    execute_fields(object(), limits={'reserved_run_payload_bytes':reserve}, **arguments)
            with self.assertRaisesRegex(TypeError, 'asynchronous'):
                execute_fields(object(), limits={'reserved_run_payload_bytes':0}, allow_asynchronous_io='false', **arguments)
            with self.assertRaisesRegex(ValueError, 'artifact reference'):
                execute_fields(object(), limits={'reserved_run_payload_bytes':0}, **arguments)

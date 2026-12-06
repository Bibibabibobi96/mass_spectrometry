"""Actual common replay evidence, with deliberately small inert native leaves."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from msplatform.execution.recovery import WholeUnitReplayUnit, build_whole_unit_replay_plan
from msplatform.io.manifest_records import file_record
from msplatform.io.rf_transport_observations import TRANSPORT_TABLE_FORMAT
from msplatform.results.rf_numerical_convergence import load_pa_core_inventory
from msplatform.results.rf_prepared_field_lineage import attest_prelaunch_reused_pa_family, attest_prepared_pa_family


PROJECT = 'rf_multipole_ion_optics'
MODE = 'transport_interface_readiness'
CASE = 'interface_readiness'


def publish(root, identifier, wave, batches, *, status='success', replay=None, legacy=False,
            state_format=TRANSPORT_TABLE_FORMAT, summary_count=None, borrowed=None, bad_projection=False):
    run = root / identifier
    run.mkdir()
    (run / 'results').mkdir()
    outputs = []
    inputs = {}

    def record(path, document):
        path.write_text(json.dumps(document, allow_nan=False), encoding='utf-8')
        return file_record(path, 'required_evidence')

    config = record(run / 'run_config.json', {'run_id': identifier})
    inputs['simion_execution_batch_plan'] = record(run / 'plan.json', {
        'batch_count': 2, 'particle_count': 4, 'batches': [
            {'index': 1, 'particle_id_min': 1, 'particle_id_max': 2},
            {'index': 2, 'particle_id_min': 3, 'particle_id_max': 4},
        ],
    })
    if replay:
        parent, plan = replay
        inputs['continuation_predecessor_manifest'] = parent
        inputs['continuation_plan'] = record(run / 'replay.json', plan)
    inventory = None
    if wave:
        names = ['quad_monolithic.pa' + suffix for suffix in ('#', '0', '1', '-surf')]
        inventory = {}
        for name in names:
            path = run / name
            path.write_text(wave if name.endswith('pa1') else name, encoding='utf-8')
            row = file_record(path, 'solver_native_binary')
            outputs.append(row)
            inventory[name] = {key: row[key] for key in ('sha256', 'bytes')}
        checkpoint = record(run / 'results' / 'simion_field_checkpoint.json', {
            'role': 'multipole_simion_field_checkpoint', 'status': 'prepared',
            'producer_run_directory': str(run), 'controller_path': str(run / 'quad_monolithic.pa0'),
            'payload_paths': [str(run / name) for name in names], 'field_identity': {'response_ids': [1]},
        })
        outputs.append(checkpoint)
    if borrowed is not None:
        source_record, field_proof = borrowed
        checkpoint = next(entry for entry in field_proof['outputs']
                          if Path(entry['path']).name == 'simion_field_checkpoint.json')
        source_documents = json.loads(Path(field_proof['inputs']['simion_fly_pa_binding']['path']).read_bytes())
        inventory = source_documents['inventory']
        inputs['simion_field_checkpoint'] = checkpoint
        inputs['simion_field_producer_manifest'] = source_record
    else:
        source_record = None
    if inventory is not None:
        compact = {key: checkpoint[key] for key in ('path', 'bytes', 'sha256')}
        if bad_projection:
            compact['sha256'] = 'D' * 64
        inputs['simion_fly_pa_binding'] = record(run / 'binding.json', {
            'schema_version': 1, 'role': 'rf_prepared_fly_pa_binding', 'run_id': run.name,
            'checkpoint': compact,
            'source_manifest': {key: source_record[key] for key in ('path', 'bytes', 'sha256')} if source_record else None,
            'inventory': inventory,
        })
    units = []
    for batch in batches:
        path = run / 'results' / f'sample{batch}.json'
        receipt = run / 'results' / f'simion_batch_completion__{CASE}__batch_{batch:02}.json'
        outputs.append(record(path, {'inert_only': batch}))
        outputs.append(record(receipt, {
            'schema_version': 1 if legacy else 2, 'role': 'multipole_simion_completed_batch', 'case': CASE,
            'batch_index': batch, 'particle_id_min': 2 * batch - 1, 'particle_id_max': 2 * batch,
            'state_format': state_format,
            'particle_count': 2, 'outputs': [path.relative_to(run).as_posix()],
            'field_binding_sha256': inputs['simion_fly_pa_binding']['sha256'],
        }))
        units.append(WholeUnitReplayUnit(f'{CASE}.batch_{batch:02}', (path, receipt), True))
    if status == 'success':
        count = (sum(unit['action'] == 'reuse' for unit in replay[1]['units']) if replay else 0)
        outputs.append(record(run / 'summary.json', {
            'schema_version': 2, 'role': 'rf_quadrupole_transport_summary', 'mode': MODE,
            'status': 'success', 'reused_fly_batches': count if summary_count is None else summary_count,
            'field_pa_core_inventory': inventory if not count else None,
        }))
    manifest = record(run / 'run_manifest.json', {'role': 'simulation_run_manifest', 'project': PROJECT,
        'mode': MODE, 'status': status, 'run_id': identifier, 'run_config': config, 'inputs': inputs, 'outputs': outputs})
    return manifest, units


def converge(reference):
    path = Path(reference['path'])
    return load_pa_core_inventory(json.loads(path.read_bytes()), manifest_path=path)


def admit(reference):
    return attest_prepared_pa_family(reference, project=PROJECT, mode=MODE, case=CASE)


class PreparedFieldLineageTests(unittest.TestCase):
    def test_compact_checkpoint_and_origin_are_bound_to_actual_owner_bytes(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            source, _ = publish(root, 'field', 'field A', [1, 2])
            borrowed = (source, json.loads(Path(source['path']).read_bytes()))
            output, _ = publish(root, 'fresh_fly', None, [1, 2], borrowed=borrowed)
            self.assertEqual(admit(output)['inventory'], admit(source)['inventory'])
            mismatch, _ = publish(root, 'false', None, [1, 2], borrowed=borrowed, bad_projection=True)
            with self.assertRaisesRegex(ValueError, 'checkpoint is not bound'):
                admit(mismatch)

    def test_partial_resume_same_field_and_mixed_field(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            old, units = publish(root, 'prior', 'field A', [1], status='failed')
            plan = build_whole_unit_replay_plan(predecessor_run_dir=root / 'prior', output_dir=root / 'plan', units=[
                units[0], WholeUnitReplayUnit(f'{CASE}.batch_02', (Path('unused'),), False),
            ])
            same, _ = publish(root, 'same', 'field A', [2], replay=(old, plan))
            mixed, _ = publish(root, 'mixed', 'changed response member', [2], replay=(old, plan))
            proof = admit(same)
            self.assertEqual([x['producer_run_id'] for x in proof['unit_origins']], ['prior', 'same'])
            self.assertEqual(proof['reused_fly_batches'], 1)
            self.assertEqual(converge(same), proof['inventory'])
            with self.assertRaisesRegex(ValueError, 'mixed field'):
                converge(mixed)
            with self.assertRaisesRegex(ValueError, 'mixed field'):
                admit(mixed)
            receipt = units[0].terminal_outputs[1]
            receipt.write_text('{}', encoding='utf-8')
            with self.assertRaisesRegex(AssertionError, 'receipt.*byte count changed'):
                admit(same)

    def test_all_reused_does_not_need_a_local_pa_or_worker_record(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            original, units = publish(root, 'original', 'field A', [1, 2])
            plan = build_whole_unit_replay_plan(predecessor_run_dir=root / 'original', output_dir=root / 'plan', units=units)
            successor, _ = publish(root, 'all-reused', None, [], replay=(original, plan))
            self.assertFalse(list((root / 'all-reused').glob('*.pa*')))
            self.assertEqual(admit(original)['inventory'], admit(successor)['inventory'])
            self.assertEqual([x['producer_run_id'] for x in admit(successor)['unit_origins']], ['original'] * 2)
            self.assertEqual(converge(successor), converge(original))
            self.assertEqual(admit(successor)['reused_fly_batches'], 2)

    def test_legacy_reused_receipt_cannot_attest_past_fly(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            original, units = publish(root, 'old', 'field A', [1, 2], legacy=True)
            plan = build_whole_unit_replay_plan(predecessor_run_dir=root / 'old', output_dir=root / 'plan', units=units)
            successor, _ = publish(root, 'all-reused', None, [], replay=(original, plan))
            with self.assertRaisesRegex(ValueError, 'lacks current field-attested receipt'):
                admit(successor)

    def test_summary_cannot_relabel_the_verified_reuse_count(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            old, units = publish(root, 'prior', 'field A', [1, 2])
            plan = build_whole_unit_replay_plan(predecessor_run_dir=root / 'prior', output_dir=root / 'plan', units=units)
            for count in (0, 1, 3):
                with self.subTest(count=count):
                    successor, _ = publish(root, f'wrong-{count}', None, [], replay=(old, plan), summary_count=count)
                    with self.assertRaisesRegex(ValueError, 'count differs'):
                        converge(successor)

    def test_typed_version_alone_cannot_relabel_a_retired_state_format(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            old, units = publish(root, 'prior', 'field A', [1, 2], state_format='rf_transport_csv_v1')
            plan = build_whole_unit_replay_plan(predecessor_run_dir=root / 'prior', output_dir=root / 'plan', units=units)
            successor, _ = publish(root, 'all-reused', None, [], replay=(old, plan))
            with self.assertRaisesRegex(ValueError, 'lacks current field-attested receipt'):
                converge(successor)

    def test_portable_summary_needs_its_exact_original_manifest_and_bytes(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            old, units = publish(root, 'prior', 'field A', [1, 2])
            plan = build_whole_unit_replay_plan(predecessor_run_dir=root / 'prior', output_dir=root / 'plan', units=units)
            original, _ = publish(root, 'all-reused', None, [], replay=(old, plan))
            artifact = root / 'portable'
            artifact.mkdir()
            summary = artifact / 'summary.json'
            summary.write_bytes((root / 'all-reused' / summary.name).read_bytes())
            source_identity = artifact / 'source_run_identity.json'
            source_identity.write_text(json.dumps({'source_manifest': {
                key: original[key] for key in ('sha256', 'bytes')}}), encoding='utf-8')
            portable = {'project': PROJECT, 'mode': MODE, 'outputs': [file_record(summary)],
                        'portable_closure': {'source_run_identity': file_record(source_identity)}}
            with self.assertRaisesRegex(ValueError, 'requires the original resumed manifest'):
                load_pa_core_inventory(portable)
            with self.assertRaisesRegex(ValueError, 'differs from the portable source-run identity'):
                load_pa_core_inventory(portable, original_manifest=old)
            self.assertEqual(load_pa_core_inventory(portable, original_manifest=original), converge(original))
            changed = json.loads(summary.read_bytes())
            changed['reused_fly_batches'] += 1
            summary.write_text(json.dumps(changed), encoding='utf-8')
            portable['outputs'] = [file_record(summary)]
            with self.assertRaisesRegex(ValueError, 'summary differs from its original Fly owner'):
                load_pa_core_inventory(portable, original_manifest=original)

    def test_prelaunch_only_proves_guarded_reused_units_in_partition_order(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            predecessor, units = publish(root, 'prior', 'field A', [1, 2])
            partition = json.loads((root / 'prior' / 'plan.json').read_bytes())
            expected = admit(predecessor)['inventory']
            for indices in ((1,), (2,), (1, 2), ()):
                with self.subTest(indices=indices):
                    replay = build_whole_unit_replay_plan(
                        predecessor_run_dir=root / 'prior', output_dir=root / 'prelaunch-plan',
                        units=[WholeUnitReplayUnit(unit.key, unit.terminal_outputs, i in indices)
                               for i, unit in enumerate(units, 1)],
                    )
                    proof = attest_prelaunch_reused_pa_family(predecessor, partition=partition, replay=replay,
                        project=PROJECT, mode=MODE, case=CASE)
                    self.assertEqual(proof['inventory'], expected if indices else None)
                    self.assertEqual(proof['reused_fly_batches'], len(indices))
                    self.assertEqual([x['key'] for x in proof['unit_origins']],
                                     [f'{CASE}.batch_{i:02}' for i in indices])
                    self.assertEqual([x['producer_run_id'] for x in proof['unit_origins']], ['prior'] * len(indices))
            self.assertEqual(sorted(p.name for p in root.iterdir()), ['prelaunch-plan', 'prior'])

    def test_prelaunch_rejects_unbound_replay_and_refuses_mixed_or_legacy_fields(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            old, units = publish(root, 'prior', 'field A', [1], status='failed')
            old_plan = build_whole_unit_replay_plan(predecessor_run_dir=root / 'prior', output_dir=root / 'plan',
                units=[units[0], WholeUnitReplayUnit(f'{CASE}.batch_02', (Path('unused'),), False)])
            mixed, new_units = publish(root, 'mixed', 'changed response member', [2], replay=(old, old_plan))
            partition = json.loads((root / 'mixed' / 'plan.json').read_bytes())
            replay = build_whole_unit_replay_plan(predecessor_run_dir=root / 'mixed', output_dir=root / 'mixed-plan',
                units=[WholeUnitReplayUnit(f'{CASE}.batch_01', (Path('unused'),), False), new_units[0]])
            replay['units'][0] = old_plan['units'][0]
            replay.update(reusable_unit_count=2, replay_unit_count=0)
            with self.assertRaisesRegex(ValueError, 'mixed field'):
                attest_prelaunch_reused_pa_family(mixed, partition=partition, replay=replay,
                    project=PROJECT, mode=MODE, case=CASE)
            with self.assertRaisesRegex(ValueError, 'predecessor identity differs'):
                attest_prelaunch_reused_pa_family(old, partition=partition, replay=replay,
                    project=PROJECT, mode=MODE, case=CASE)
            corrupted_partition = dict(partition, particle_count=30)
            with self.assertRaisesRegex(ValueError, 'partition differs'):
                attest_prelaunch_reused_pa_family(mixed, partition=corrupted_partition, replay=replay,
                    project=PROJECT, mode=MODE, case=CASE)
            without_binding, _ = publish(root, 'outside', 'field A', [1, 2])
            outside_outputs = json.loads(Path(without_binding['path']).read_bytes())['outputs']
            unrelated = [entry for entry in outside_outputs if Path(entry['path']).name in {
                'sample1.json', f'simion_batch_completion__{CASE}__batch_01.json'}]
            detached = dict(replay, units=[dict(replay['units'][0], terminal_outputs=unrelated), replay['units'][1]])
            with self.assertRaisesRegex(ValueError, 'outside protected lineage'):
                attest_prelaunch_reused_pa_family(mixed, partition=partition, replay=detached,
                    project=PROJECT, mode=MODE, case=CASE)
            reversed_order = dict(replay, units=list(reversed(replay['units'])))
            with self.assertRaisesRegex(ValueError, 'does not cover the successor partition'):
                attest_prelaunch_reused_pa_family(mixed, partition=partition, replay=reversed_order,
                    project=PROJECT, mode=MODE, case=CASE)
            legacy, old_units = publish(root, 'legacy', 'field A', [1, 2], legacy=True)
            unbound = build_whole_unit_replay_plan(predecessor_run_dir=root / 'legacy', output_dir=root / 'legacy-plan',
                units=old_units)
            with self.assertRaisesRegex(ValueError, 'lacks current field-attested receipt'):
                attest_prelaunch_reused_pa_family(legacy, partition=partition, replay=unbound,
                    project=PROJECT, mode=MODE, case=CASE)

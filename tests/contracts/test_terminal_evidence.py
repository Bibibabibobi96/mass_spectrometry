"""Fact-only terminal wire and reconciliation tests."""
import copy
import json
import tempfile
from pathlib import Path
import unittest

from msplatform.adapters.simion.terminal_recording import (
    collect_terminal_evidence, parse_terminal_wire,
)
from msplatform.applications.simion_tracing_execution import attach_terminal_evidence
from msplatform.results.terminal_facts import reconcile_terminal_evidence


def row(event='terminate', seq=4, **changes):
    value = dict(schema_version=1, particle_id=7, ion=1, native_run='unit', ion_run=1,
        capture_sequence=seq, event=event, raw_birth_us=0., raw_tof_us=1., raw_step_us=.01,
        source_origin_us=4., pipeline_clock_us=5., instrument_time_us=5., instance=2,
        x_mm=1., y_mm=2., z_mm=3., vx_mm_per_us=4., vy_mm_per_us=5., vz_mm_per_us=6.,
        splat=None, grouped=0)
    value.update(changes)
    return value


def wire(value):
    return 'SIMION_TERMINAL_V1: '+json.dumps(value, allow_nan=False)


class TerminalEvidenceTests(unittest.TestCase):
    def test_current_technical_and_fact_owners_retire_old_module(self):
        import importlib.util
        from msplatform.adapters.simion.terminal_recording import append_terminal_recorder
        from msplatform.adapters.simion import terminal_recording
        from msplatform.contracts.particle_events import validate_terminal_snapshot
        self.assertFalse(hasattr(terminal_recording, 'attach_terminal_evidence'))
        self.assertEqual(validate_terminal_snapshot.__module__, 'msplatform.contracts.particle_events')
        self.assertIsNone(importlib.util.find_spec('msplatform.backends'))
        self.assertEqual(append_terminal_recorder.__module__, 'msplatform.adapters.simion.terminal_recording')
        self.assertEqual(reconcile_terminal_evidence.__module__, 'msplatform.results.terminal_facts')

    def test_unordered_transport_uses_capture_order_and_isolates_ions(self):
        records=[row('initialize',1),row('other_actions_before',2),row('other_actions_after',3),row()]
        other=row('initialize',1,particle_id=91,ion=2)
        got=parse_terminal_wire([wire(records[3]),wire(other),wire(records[1]),wire(records[0]),wire(records[2])],native_run='unit',ion=1,particle_id=7)
        self.assertEqual([r['event'] for r in got['records']], [r['event'] for r in records])
        self.assertEqual(got['status'],'recorded_v1')
        self.assertEqual(parse_terminal_wire(['legacy text'],native_run='unit',ion=1,particle_id=7)['status'],'legacy_absent')

    def test_wire_refuses_bad_identity_order_duplicate_and_nonfinite(self):
        start=row('initialize',1); end=row(); before=row('other_actions_before',2); after=row('other_actions_after',3)
        cases=[[start,dict(end,particle_id=8)],[start,dict(end,native_run='other')],
               [start,dict(end,capture_sequence=1)],
               [start,dict(after,capture_sequence=2),dict(before,capture_sequence=3),end],
               [start,dict(end,x_mm=float('nan'))]]
        for records in cases:
            with self.subTest(records=records),self.assertRaises(ValueError):
                parse_terminal_wire(['SIMION_TERMINAL_V1: '+json.dumps(r) for r in records],native_run='unit',ion=1,particle_id=7)
        self.assertFalse(parse_terminal_wire([wire(start),wire(before),wire(end)],native_run='unit',ion=1,particle_id=7)['callback_pair_complete'])
        with self.assertRaises(ValueError):
            parse_terminal_wire(['SIMION_TERMINAL_V1: {"schema_version":1,"schema_version":1}'],native_run='unit',ion=1,particle_id=7)

    def test_relationships_remain_separate_from_unknown_cause(self):
        terminal=row()
        for time,expected in ((4.9,'before'),(5.,'equal'),(5.1,'after')):
            pre=row('other_actions_before',2,instrument_time_us=time,splat=-1)
            result=reconcile_terminal_evidence(terminal,pre)
            self.assertEqual(result['pre_action_time_relation'],expected)
            self.assertEqual(result['pre_action_6d'],'equal')
            self.assertEqual(result['physical_cause'],'unknown')
            self.assertEqual(result['facts']['pre_action'],pre)
        missing=reconcile_terminal_evidence(terminal)
        self.assertEqual(missing['pre_action_time_relation'],'absent')
        self.assertIsNone(missing['program_changed_stop'])
        self.assertTrue(missing['terminal_6d_complete'])
        partial=reconcile_terminal_evidence({'particle_id':7,'x_mm':1.})
        self.assertFalse(partial['terminal_6d_complete'])
        self.assertFalse(any(partial['raw_clock_available'].values()))
        self.assertEqual(partial['physical_cause'],'unknown')

    def test_collection_preserves_native_start_terminal_6d_without_rec_projection(self):
        from msplatform.adapters.simion import terminal_recording
        from msplatform.io.manifest_records import file_record, verify_record
        from msplatform.results.simion_trajectory import canonical_simion_collection, require_current_simion_collection
        from msplatform.results.terminal_facts import compact_terminal_report

        # The unit index, not dictionary insertion order or path suffix, owns
        # the publication order. Reused stdout stays under its explicit holder.
        ids = [7, 91]
        original_rows = [[row('initialize', 1, raw_tof_us=0., raw_step_us=None, x_mm=-1.125,
                              native_run=unit, particle_id=pid),
                          row(raw_tof_us=1.25, raw_step_us=None, x_mm=-0.875,
                              native_run=unit, particle_id=pid)]
                         for pid, unit in zip(ids, ('unit_a', 'unit_b'), strict=True)]
        mother = dict(mother_particle_ids=ids, mother_records=[{'particle_id': pid} for pid in ids],
                      mother_fates={}, clock_authority_sha256='0' * 64, clock_records={})
        original = dict(native_terminals=[r[-1] for r in original_rows], original_mother=mother, census=dict(unknown_is_loss=False))
        for reuse in (set(), {'unit_b'}, {'unit_a', 'unit_b'}):
            with self.subTest(reused=reuse), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                paths, units, log_records = [], [], {}
                for callbacks in original_rows:
                    unit = callbacks[0]['native_run']
                    path = root / ('reused' if unit in reuse else 'logs') / unit / 'stdout.log'
                    path.parent.mkdir(parents=True)
                    path.write_text('\n'.join(wire(r) for r in callbacks), encoding='utf-8')
                    paths.append(path)
                    stdout = file_record(path, 'required_evidence')
                    log_records['native_stdout__'+unit] = stdout
                    units.append(dict(complete=True, expected_particle_ids=[callbacks[0]['particle_id']], stdout_record=stdout,
                                      build_metadata={'terminal_evidence': {'schema_version': 1, 'native_run': unit}}))
                index_path = root / 'tracing_units.json'
                index = dict(schema_version=2, role='simion_tracing_units', units=units)
                index_path.write_text(json.dumps(index), encoding='utf-8')
                records = dict(reversed(list(log_records.items())))
                records['tracing_units'] = file_record(index_path, 'required_evidence')
                collection = attach_terminal_evidence(copy.deepcopy(original), paths, units)
                slim = compact_terminal_report(canonical_simion_collection(collection, mother), records)
                published = json.loads(json.dumps(slim, allow_nan=False))
                require_current_simion_collection(published)
                evidence = published['terminal_evidence']
                self.assertEqual(evidence['schema_version'], 2)
                self.assertEqual(evidence['source_stdout_data_keys'], list(log_records))
                self.assertEqual([x['particle_id'] for x in evidence['particle_evidence']], ids)
                for compact, full in zip(evidence['particle_evidence'], collection['terminal_evidence']['particle_evidence'], strict=True):
                    self.assertNotIn('raw', compact)
                    self.assertEqual(compact['callback_pair_complete'], full['raw']['callback_pair_complete'])
                    self.assertEqual(compact['reconciliation'], {k: v for k, v in full['reconciliation'].items() if k != 'facts'})
                self.assertEqual(published['native_terminals'], original['native_terminals'])
                self.assertEqual(published['census'], original['census'])
                self.assertFalse(hasattr(terminal_recording, 'render_terminal_6d_rec'))
                index_authority = records[evidence['source_index']]
                verify_record('terminal unit index', index_authority)
                cold_units = json.loads(Path(index_authority['path']).read_text())['units']
                cold_paths, bindings = [], []
                for key, unit in zip(evidence['source_stdout_data_keys'], cold_units, strict=True):
                    record = records[key]
                    self.assertEqual(record, unit['stdout_record'])
                    verify_record('raw original callback unit', record)
                    cold_paths.append(record['path'])
                    bindings.append(dict(native_run=unit['build_metadata']['terminal_evidence']['native_run'],
                                         expected_particle_ids=unit['expected_particle_ids']))
                cold = collect_terminal_evidence(cold_paths, bindings, require_v1=True)
                self.assertEqual([row['records'] for row in cold.values()], original_rows)

                with self.assertRaisesRegex(ValueError, 'unique completed source'):
                    compact_terminal_report(collection, {key: value for key, value in records.items()
                                                         if key != evidence['source_stdout_data_keys'][0]})
                paths[0].write_text('tampered callback', encoding='utf-8')
                with self.assertRaisesRegex(AssertionError, 'terminal callback source'):
                    compact_terminal_report(collection, records)

    def test_own_stop_and_legacy_observations_do_not_replace_terminal(self):
        end=row();pre=row('other_actions_before',2,splat=0,x_mm=9.);post=row('other_actions_after',3,splat=1,x_mm=8.)
        request={'particle_id':7,'ion':1,'native_run':'unit','x_mm':99.}
        result=reconcile_terminal_evidence(end,pre,post,request=request)
        self.assertTrue(result['program_changed_stop'])
        self.assertEqual(result['pre_action_6d'],'different')
        self.assertEqual(result['facts']['terminal']['x_mm'],1.)
        self.assertEqual(result['facts']['request']['x_mm'],99.)
        self.assertEqual(result['physical_cause'],'unknown')
        pre['splat']=-1
        self.assertFalse(reconcile_terminal_evidence(end,pre,post)['program_changed_stop'])
        pre['splat']=0;post['splat']=-1
        self.assertTrue(reconcile_terminal_evidence(end,pre,post)['program_changed_stop'])

    def test_collection_requires_new_wire_and_keeps_classification_independent(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'native.log'
            initial=row('initialize',1,raw_step_us=None)
            terminal=row(raw_step_us=None)
            pre=row('other_actions_before',2,instrument_time_us=5.01,splat=-1)
            after=row('other_actions_after',3,instrument_time_us=5.01,splat=-1)
            path.write_text('\n'.join(wire(r) for r in (initial,pre,after,terminal)),encoding='utf8')
            batch=dict(expected_particle_ids=[7],build_metadata=dict(terminal_evidence=dict(schema_version=1,native_run='unit')))
            result=dict(native_terminals=[terminal],census=dict(unknown_is_loss=False))
            actual=attach_terminal_evidence(copy.deepcopy(result),[path],[batch])
            self.assertEqual(actual['census'],result['census'])
            evidence=actual['terminal_evidence']['particle_evidence'][0]['reconciliation']
            self.assertEqual(evidence['pre_action_time_relation'],'after')
            self.assertEqual(evidence['physical_cause'],'unknown')
            self.assertTrue(evidence['terminal_6d_complete'])
            bad=copy.deepcopy(result);bad['native_terminals'][0]['x_mm']=9.
            with self.assertRaisesRegex(ValueError,'wire/native state differs'):
                attach_terminal_evidence(bad,[path],[batch])
            path.write_text('legacy only',encoding='utf8')
            with self.assertRaisesRegex(ValueError,'required terminal v1'):
                attach_terminal_evidence(result,[path],[batch])
            legacy=attach_terminal_evidence(result,[path],[dict(expected_particle_ids=[7])])
            self.assertEqual(legacy['terminal_evidence']['status'],'legacy_absent')

    def test_native_preaction_splat_supplies_reason_code_and_terminal_location(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'native.log'
            initial = row('initialize', 1, raw_step_us=None)
            terminal = row(raw_step_us=None)
            pre = row('other_actions_before', 2, splat=-3)
            after = row('other_actions_after', 3, splat=-3)
            path.write_text('\n'.join(wire(r) for r in (initial, pre, after, terminal)), encoding='utf8')
            batch = dict(expected_particle_ids=[7], build_metadata=dict(
                terminal_evidence=dict(schema_version=1, native_run='unit')))
            outcome = dict(particle_id=7, category='unknown_native_terminal',
                           terminal_splat=None, terminal_splat_availability='not_read')
            result = dict(native_terminals=[terminal], census=dict(terminal_taxonomy=dict(
                particle_outcomes=[outcome], classification_is_mutually_exclusive_and_exhaustive=True)))
            actual = attach_terminal_evidence(result, [path], [batch])
            outcome = actual['census']['terminal_taxonomy']['particle_outcomes'][0]
            self.assertEqual(outcome['category'], 'native_splat_observed')
            self.assertEqual(outcome['termination_reason'], 'native_splat_before_program_action')
            self.assertEqual(outcome['native_splat_code'], -3)
            self.assertEqual(outcome['native_splat_code_source'], 'retained_other_actions_pair')
            self.assertIsNone(outcome['terminal_splat'])
            self.assertEqual(outcome['terminal_splat_availability'], 'not_readable_at_terminate')
            self.assertEqual(outcome['terminal_position_mm'], {'x': 1., 'y': 2., 'z': 3.})
            self.assertEqual(outcome['terminal_velocity_mm_per_us'], {'x': 4., 'y': 5., 'z': 6.})
            self.assertEqual(outcome['physical_cause'], 'not_resolved_from_splat_code_alone')
            self.assertEqual(actual['census']['terminal_taxonomy']['category_counts'],
                             {'native_splat_observed': 1})
            self.assertTrue(actual['terminal_evidence']['classification_changed'])
            reconciliation = actual['terminal_evidence']['particle_evidence'][0]['reconciliation']
            self.assertEqual(reconciliation['physical_cause'], 'unknown')

    def test_batch_run_identity_raw_birth_and_partial_steps(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'native.log'
            initial = row('initialize', 1, raw_birth_us=3., raw_tof_us=0., raw_step_us=None)
            terminal = row('terminate', 4, raw_birth_us=3., raw_step_us=None)
            path.write_text('\n'.join([wire(terminal), wire(initial)]), encoding='utf8')
            batch = dict(native_run='unit', expected_particle_ids=[7, 91])
            result = collect_terminal_evidence([path], [batch])
            self.assertEqual(result[7]['status'], 'recorded_v1')
            self.assertEqual(result[91]['status'], 'legacy_absent')
            with self.assertRaisesRegex(ValueError, 'required terminal v1'):
                collect_terminal_evidence([path], [batch], require_v1=True)
            self.assertEqual(result[7]['records'][0]['raw_tof_us'], 0.)
            self.assertEqual(result[7]['records'][0]['raw_birth_us'], 3.)
            for altered in (dict(terminal, ion_run=2), dict(terminal, ion_run=0),
                            dict(terminal, native_run='wrong'), dict(terminal, ion=2)):
                path.write_text('\n'.join([wire(initial), wire(altered)]), encoding='utf8')
                with self.subTest(altered=altered), self.assertRaises(ValueError):
                    collect_terminal_evidence([path], [batch])
            other = row('initialize', 1, ion=2, particle_id=7)
            path.write_text('\n'.join([wire(initial), wire(other), wire(terminal)]), encoding='utf8')
            with self.assertRaises(ValueError):
                collect_terminal_evidence([path], [batch])
            with self.assertRaises(ValueError):
                reconcile_terminal_evidence(terminal, row('other_actions_before', 2, ion_run=2))

    def test_explicit_internal_callbacks_leave_legacy_binding_unchanged(self):
        from msplatform.adapters.simion.terminal_recording import append_terminal_recorder

        callbacks = dict(particle_id='original_particle_id', source_origin_us='source_birth',
                         pipeline_clock_us='elapsed_clock', instrument_time_us='elapsed_clock')
        actual = append_terminal_recorder('PROGRAM', recorder_source='return {}', native_run='dual', callbacks=callbacks)
        self.assertIn('particle_id=original_particle_id', actual)
        self.assertIn('source_origin_us=source_birth', actual)
        legacy = append_terminal_recorder('PROGRAM', recorder_source='return {}', native_run='single')
        self.assertIn('particle_id=single_flight_canonical_particle_id', legacy)
        for broken in ({}, dict(callbacks, particle_id=''), dict(callbacks, extra='value')):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                append_terminal_recorder('', recorder_source='', native_run='dual', callbacks=broken)

    def test_retained_sfi_and_ip_mr_examples_remain_unknown(self):
        for terminal_time, callback_time in ((4.106731510075654, 4.106731511075654),
                                              (5.20681410792426, 5.2148420942233935)):
            end = row(instrument_time_us=terminal_time)
            pre = row('other_actions_before', 2, instrument_time_us=callback_time, splat=-1)
            result = reconcile_terminal_evidence(end, pre)
            self.assertEqual(result['pre_action_time_relation'], 'after')
            self.assertEqual(result['physical_cause'], 'unknown')
            self.assertIsNone(result['native_splat_after'])

    def test_identity_sequence_and_finiteness_refused(self):
        end=row()
        for bad in (row('other_actions_before',2,particle_id=8),row('other_actions_before',2,native_run='other'),row('other_actions_before',4),row('other_actions_before',2,x_mm=float('inf'))):
            with self.subTest(bad=bad),self.assertRaises(ValueError):reconcile_terminal_evidence(end,bad)
        original=copy.deepcopy(end);reconcile_terminal_evidence(end);self.assertEqual(end,original)


if __name__ == '__main__':
    unittest.main()

"""Application admission precedes SIMION geometry translation."""
import ast
import copy
from hashlib import sha256
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from msplatform.applications.capability_planning import compile_admitted_simion_geometry
from msplatform.contracts.machine_contracts import ContractError
from msplatform import assembly, components, examples
from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts

# Frozen backend geometry bytes for the same assembly on either host. Raw
# provider floats are verified against the local authority, not another libm.
NEUTRAL_GEM_HASHES = {
    'neutral_world_collision': {'world': '896b01e748c2171cc01e1b4358c2413ca51bc8fa37cac1737e8c47ec24f9ff29'},
    'neutral_multi_domain_collision': {
        'left': '48b0888de00ee2491f911a0bc220197c9a0c1ba6262811f505d5a62b88b27355',
        'right': 'd7708c89cc385505706feab041f88dd86814ec01b19915c16d0148126357c540',
    },
}


def current_design():
    case = examples.load_example_document("rf_split_oatof_native_small_v1")
    parts = {name: components.resolve_component(request) for name, request in case["component_requests"].items()}
    return assembly.assemble(case["composition"], parts), case["numerics"]["geometry"]


def current_neutral_design():
    case = examples.load_example_document("rf_split_oatof_native_small_v1")
    multipole = components.resolve_component(case["component_requests"]["multipole"])
    composition = {**case["composition"], "assembly_definition_id": "neutral_collision_admission",
                   "assembly_frame_id": "world", "instances": [], "connections": [], "containments": []}
    for name, x in (("left", 0), ("right", 200)):
        transform = dict(schema_version=1, role="rigid_transform", from_frame_id="multipole.cartesian.z_axis.v1",
                         to_frame_id="world", rotation=[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                         translation_mm=[x, 0, 0])
        composition["instances"].append(dict(instance_id=name, component_id="rf_multipole_ion_optics",
                                             transform=transform))
    return assembly.assemble(composition, {"left": multipole, "right": multipole})


def current_neutral_numerics():
    from tests.contracts.test_neutral_multi_domain import declaration

    design = current_neutral_design()
    multi = declaration(design)
    world_min = multi['domains'][0]['domain']['minimum_mm']
    world_max = multi['domains'][-1]['domain']['maximum_mm']
    metal = []
    for domain in multi['domains']:
        offset = [value-origin for value, origin in zip(domain['domain']['minimum_mm'], world_min, strict=True)]
        metal.extend(dict(row, gu=[gu+delta for gu, delta in zip(row['gu'], offset, strict=True)])
                     for row in domain['metal_witnesses'])
    world = dict(representation='neutral_world_collision',
                 domain=dict(frame_id='world', minimum_mm=world_min, maximum_mm=world_max),
                 pitch_mm=1, boundary='native_zero_neumann', metal_witnesses=metal, void_witnesses=[[0, 0, 0]])
    return design, world, multi

class SimionGeometryAdmissionTests(unittest.TestCase):
    def test_translation_keeps_accepted_snapshot_and_gem(self):
        from msplatform.adapters.simion.geometry_compiler import compile_assembly_geometry
        design, numerics = current_design()
        facts = admit_split_geometry_facts(design)
        before = copy.deepcopy((design.composition_plan, design.components_resolved, numerics))
        expected = compile_assembly_geometry(design, numerics=numerics, split_facts=facts)
        actual = compile_admitted_simion_geometry(design, numerics=numerics, split_facts=facts)
        self.assertEqual(actual, expected)
        self.assertEqual((design.composition_plan, design.components_resolved, numerics), before)

    def test_wrong_type_and_historical_plan_rejected_before_adapter(self):
        from msplatform.assembly.model import Assembly
        with patch('msplatform.adapters.simion.geometry_compiler.compile_assembly_geometry') as compile_native:
            with self.assertRaisesRegex(ContractError, 'explicitly assembled design'):
                compile_admitted_simion_geometry({}, numerics={})
            design, _ = current_design()
            old = design.composition_plan
            name = old['scope']['instance_ids'][0]
            old['components'][name]['component_id'] = 'single_reflection_oa_tof_mass_analyzer'
            with patch.object(Assembly, 'composition_plan', new_callable=unittest.mock.PropertyMock, return_value=old):
                with self.assertRaisesRegex(ContractError, 'historical read-only'):
                    compile_admitted_simion_geometry(design, numerics={})
            compile_native.assert_not_called()

    def test_changed_pose_rejected_by_assembly_owner(self):
        from msplatform.assembly.model import Assembly
        design, _ = current_design()
        plan = design.composition_plan
        plan['composition']['instances'][0]['transform']['translation_mm'][0] += 1.0
        with self.assertRaises(ContractError):
            Assembly(plan, design.components)

    def test_adapter_import_does_not_depend_on_assembly(self):
        from msplatform.adapters.simion import geometry_compiler
        tree = ast.parse(Path(geometry_compiler.__file__).read_text(encoding='utf-8'))
        self.assertFalse(any(isinstance(node, ast.ImportFrom) and (node.module or '').startswith('msplatform.assembly') for node in ast.walk(tree)))
        code = '''import builtins, importlib
old=builtins.__import__
def denied(name,*args,**kwargs):
 if name == 'msplatform.assembly' or name.startswith('msplatform.assembly.'): raise ModuleNotFoundError('assembly blocked',name=name)
 return old(name,*args,**kwargs)
builtins.__import__=denied
module=importlib.import_module('msplatform.adapters.simion.geometry_compiler')
print(module.__file__)
'''
        root = Path(__file__).resolve().parents[2]
        result = subprocess.run([sys.executable, '-c', code], cwd=root, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(Path(result.stdout.strip()).resolve(), root / 'src/msplatform/adapters/simion/geometry_compiler.py')

    def test_real_neutral_authoring_projects_members_before_the_adapter(self):
        from msplatform.adapters.simion import generic_geometry, geometry_compiler
        from msplatform.assembly import resolve_assembly as geometry_owner
        from msplatform.io.file_identity import canonical_json_sha256

        self.assertFalse(hasattr(generic_geometry, 'compile_generic_collision_geometry'))
        self.assertFalse(hasattr(generic_geometry, 'compile_generic_multi_domain_geometry'))
        self.assertFalse(hasattr(generic_geometry, 'assembly_geometry_members'))
        design, world, multi = current_neutral_numerics()
        for name, numerics in (('world', world), ('multi', multi)):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, 'requires explicit admitted physical facts'):
                    geometry_compiler.compile_assembly_geometry(design, numerics=numerics)
                frozen = copy.deepcopy((design.composition_plan, design.components_resolved,
                                        design.components_source, numerics))
                render_name = '_compile_generic_from_members' if name == 'world' else '_compile_multi_from_members'
                render = getattr(generic_geometry, render_name)

                def render_admitted(*args, **kwargs):
                    project.assert_called_once_with(args[0])
                    with patch.object(geometry_owner, 'assembly_geometry_members',
                                      side_effect=AssertionError('renderer must not re-enter provider projection')):
                        return render(*args, **kwargs)

                with (patch.object(geometry_owner, 'assembly_geometry_members',
                                   wraps=geometry_owner.assembly_geometry_members) as project,
                      patch.object(generic_geometry, render_name, side_effect=render_admitted) as translated):
                    actual = compile_admitted_simion_geometry(design, numerics=numerics)
                translated.assert_called_once()
                geometry = actual.frontend_geometry
                self.assertEqual({key: sha256(value.encode('utf-8')).hexdigest()
                                  for key, value in actual.frontend_gems.items()},
                                 NEUTRAL_GEM_HASHES[numerics['representation']])
                self.assertEqual(geometry['source_snapshot'], dict(composition_plan=frozen[0],
                    components_resolved=frozen[1], components_source=frozen[2]))
                self.assertEqual(actual.provider_content_identities, {
                    key: {'content_sha256': canonical_json_sha256(dict(
                        source=frozen[2][key], resolved=value,
                        interface=frozen[0]['components'][key])).lower()}
                    for key, value in frozen[1].items()})
                domains = geometry.get('domains', {'world': geometry})
                expected_domains = {entry['domain_id']: entry for entry in numerics['domains']} if name == 'multi' else {'world': numerics}
                self.assertEqual(set(domains), set(expected_domains))
                for key, domain in domains.items():
                    expected = expected_domains[key]
                    self.assertEqual(domain['domain'], expected['domain'])
                    self.assertEqual(domain['metal_witnesses'], expected['metal_witnesses'])
                    self.assertEqual(domain['void_witnesses'], expected['void_witnesses'])
                self.assertEqual((design.composition_plan, design.components_resolved,
                                  design.components_source, numerics), frozen)
                if name == 'world':
                    self.assertEqual(len(actual.frontend_geometry['members']), 64)
                    cold_validate = generic_geometry.validate_published_neutral_geometry
                else:
                    self.assertEqual(sum(len(domain['members']) for domain in actual.frontend_geometry['domains'].values()), 64)
                    cold_validate = generic_geometry.validate_published_multi_domain_geometry
                from msplatform.applications.simion_operations import _seal_neutral_geometry_for_publication

                sealed = _seal_neutral_geometry_for_publication(actual)
                with patch.object(geometry_owner, 'assembly_geometry_members',
                                  side_effect=AssertionError('cold checking must not reopen providers')):
                    from msplatform.adapters.simion.geometry_plan import plan_geometry_build
                    from msplatform.adapters.simion.resources import STRUCTURAL_SEEDS
                    from msplatform.applications.simion_operations import admit_published_neutral_layout
                    from msplatform.capabilities import capabilities

                    canonical = admit_published_neutral_layout(sealed)
                    with patch('msplatform.assembly.resolve_assembly.compile_assembly_layout',
                               side_effect=AssertionError('technical cold reader must not compile Assembly')):
                        cold_validate(sealed, canonical_neutral_layout=canonical)
                    with self.assertRaisesRegex(ValueError, 'requires its admitted canonical plan'):
                        cold_validate(sealed, canonical_neutral_layout=None)
                    mismatch = copy.deepcopy(canonical)
                    mismatch['scope']['instance_ids'].reverse()
                    with self.assertRaisesRegex(ValueError, 'differs from its admitted canonical plan'):
                        cold_validate(sealed, canonical_neutral_layout=mismatch)
                    root = Path.cwd() / 'neutral-cold-plan'
                    n_slots = 1 if name == 'world' else 2
                    bytes_, sha = STRUCTURAL_SEEDS[n_slots]
                    plan_args = dict(compiled=sealed, run_directory=root, native_path_resource=root / 'native.lua',
                                     seed_record=dict(path=str(root / 'seed.iob'), bytes=bytes_, sha256=sha))
                    plan = plan_geometry_build(**plan_args, canonical_neutral_layout=canonical)
                    self.assertEqual(len(plan.operations), 3 if name == 'world' else 4)
                    self.assertEqual(plan.operations[-1]['operation_id'], 'verify_geometry')
                    query = dict(schema_version=1, operation='build_geometry', arguments=plan_args)
                    self.assertEqual(capabilities(query)['contract_status'], 'accepted')
                    forged = copy.deepcopy(sealed)
                    forged.frontend_geometry['source_snapshot']['composition_plan']['scope']['instance_ids'].pop()
                    forged_args = dict(plan_args, compiled=forged)
                    self.assertEqual(capabilities(dict(query, arguments=forged_args))['contract_status'], 'rejected')
                    injected = dict(plan_args, canonical_neutral_layout=canonical)
                    self.assertEqual(capabilities(dict(query, arguments=injected))['contract_status'], 'rejected')

    def test_public_raw_build_capability_admits_members_before_technical_plan(self):
        from msplatform.adapters.simion import geometry_plan
        from msplatform.adapters.simion.resources import STRUCTURAL_SEEDS
        from msplatform.assembly import resolve_assembly as geometry_owner
        from msplatform.capabilities import capabilities

        design, world, multi = current_neutral_numerics()
        root = Path.cwd() / 'neutral-raw-capability'
        for slots, request in ((1, world), (2, multi)):
            with self.subTest(role=request['representation']):
                compiled = compile_admitted_simion_geometry(design, numerics=request)
                supplied = dict(compiled=compiled, run_directory=root, native_path_resource=root/'native.lua',
                    seed_record=dict(zip(('bytes','sha256'), STRUCTURAL_SEEDS[slots]), path=str(root/'seed.iob')))
                snapshot = compiled.frontend_geometry['source_snapshot']
                members = geometry_owner.assembly_geometry_members(snapshot)
                baseline = geometry_plan.plan_geometry_build(**supplied,
                    canonical_neutral_layout=snapshot['composition_plan'], admitted_neutral_members=members)
                with self.assertRaisesRegex(ValueError, 'requires its admitted canonical plan and members'):
                    geometry_plan.plan_geometry_build(**supplied)
                query = dict(schema_version=1, operation='build_geometry', arguments=supplied)
                returned = []
                original = geometry_plan.plan_geometry_build

                def observed(*args, **kwargs):
                    self.assertEqual(kwargs['admitted_neutral_members'], members)
                    self.assertEqual(kwargs['canonical_neutral_layout'], snapshot['composition_plan'])
                    with patch.object(geometry_owner, 'assembly_geometry_members',
                                      side_effect=AssertionError('raw technical planner must not project providers')):
                        result = original(*args, **kwargs)
                    returned.append(result)
                    return result

                with (patch.object(geometry_plan, 'plan_geometry_build', side_effect=observed),
                      patch('msplatform.execution.owner.run_managed_stage',
                            side_effect=AssertionError('capability may only plan'))):
                    report = capabilities(query)
                    self.assertEqual(report['contract_status'], 'accepted')
                    self.assertEqual(report['execution_readiness'], 'not_assessed')
                    self.assertEqual(report['native_qualification'], 'not_granted')
                    self.assertEqual(returned, [baseline])
                    self.assertNotIn('producer_validated_members', compiled.frontend_geometry)

                    bad_gem, bad_plan, bad_source = (copy.deepcopy(compiled) for _ in range(3))
                    bad_gem.frontend_gems[next(iter(bad_gem.frontend_gems))] += '-- changed GEM'
                    bad_plan.frontend_geometry['source_snapshot']['composition_plan']['scope']['instance_ids'].pop()
                    bad_source.frontend_geometry['source_snapshot']['components_source'].pop('left')
                    for invalid, reason in ((bad_gem, 'canonical source'), (bad_plan, 'canonical parent layout'),
                                            (bad_source, 'source/resolved coverage')):
                        reply = capabilities(dict(query, arguments=dict(supplied, compiled=invalid)))
                        self.assertEqual(reply['contract_status'], 'rejected')
                        self.assertIn(reason, reply['reason']['message'])
                    for field in ('canonical_neutral_layout', 'admitted_neutral_members'):
                        injected = capabilities(dict(query, arguments=dict(supplied, **{field: ()})))
                        self.assertEqual(injected['contract_status'], 'rejected')
                        self.assertIn('unexpected keyword argument', injected['reason']['message'])
                    with self.assertRaisesRegex(ValueError, 'admitted canonical plan'):
                        original(**supplied, admitted_neutral_members=members)
                    with self.assertRaises(ValueError):
                        original(**supplied, admitted_neutral_members=members[:-1],
                                 canonical_neutral_layout=snapshot['composition_plan'])
                    self.assertEqual(returned, [baseline])

    def test_public_build_seals_both_neutral_shapes_before_owner(self):
        import json
        import tempfile
        from dataclasses import asdict
        from types import SimpleNamespace
        from msplatform.adapters.simion import geometry_plan
        from msplatform.applications.simion_operations import build_geometry
        from msplatform.assembly import resolve_assembly as geometry_members

        plan = geometry_plan.plan_geometry_build

        def plan_sealed(compiled, **kwargs):
            self.assertIn('producer_validated_members', compiled.frontend_geometry)
            with patch.object(geometry_members, 'assembly_geometry_members',
                              side_effect=AssertionError('sealed technical planner must not project providers')):
                return plan(compiled, **kwargs)

        design, world, multi = current_neutral_numerics()
        limits = dict(wall_clock_seconds=120, transient_run_directory_bytes=1048576,
                      process_tree_working_set_bytes=1048576, minimum_system_available_memory_bytes=1048576,
                      compact_final_retained_bytes=1048576, automatic_retry_count=0)
        policy = dict(schema_version=1, role='execution_stage_policy', stages={'build_geometry': dict(
            limits=limits, artifact_retention={'policy_version':1, 'class':'solver_review', 'reason':'inert test'})})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'stage.json'
            path.write_text(json.dumps(policy), encoding='utf-8')
            context = SimpleNamespace(tools={'simion': Path(sys.executable)}, stage_policy_path=path,
                                      environment=None, execution_root=Path(directory)/'execution')
            for numerics, expected_ids in (
                (world, ('geometry_world', 'build_geometry', 'verify_geometry')),
                (multi, ('geometry_domain_01', 'geometry_domain_02', 'build_geometry', 'verify_geometry')),
            ):
                with self.subTest(role=numerics['representation']):
                    compiled = compile_admitted_simion_geometry(design, numerics=numerics)
                    with (patch.object(geometry_plan, 'plan_geometry_build', side_effect=plan_sealed) as planner,
                          patch('msplatform.execution.owner.run_managed_stage',
                                side_effect=RuntimeError('reached native owner; not executed')) as owner):
                        with self.assertRaisesRegex(RuntimeError, 'reached native owner'):
                            build_geometry(compiled, context=context, artifact_store=object())
                        owner.assert_called_once()
                        planner.assert_called_once()
                        kwargs = owner.call_args.kwargs
                        self.assertEqual(kwargs['expected_operation_ids'], expected_ids)
                        sealed = kwargs['action'].keywords['compiled']
                        proof = sealed.frontend_geometry['producer_validated_members']
                        self.assertEqual(proof['schema_version'], 1)
                        self.assertEqual(len(proof['members']), 64)
                        self.assertEqual(kwargs['payload']['compiled_geometry'], asdict(sealed))
                        plain = asdict(sealed)
                        plain['frontend_geometry'].pop('producer_validated_members')
                        self.assertEqual(plain, asdict(compiled))
                        owner.reset_mock()
                        bad_gem, bad_source = copy.deepcopy(compiled), copy.deepcopy(compiled)
                        bad_gem.frontend_gems[next(iter(bad_gem.frontend_gems))] += '-- changed GEM'
                        bad_source.frontend_geometry['source_snapshot']['components_source'].pop('left')
                        for invalid, error in ((sealed, 'caller-supplied'), (bad_gem, 'canonical source'),
                                               (bad_source, 'source/resolved coverage')):
                            with self.assertRaisesRegex(ValueError, error):
                                build_geometry(invalid, context=context, artifact_store=object())
                        # A changed second projection cannot become the frozen publication payload.
                        snapshot = compiled.frontend_geometry['source_snapshot']
                        actual = geometry_members.assembly_geometry_members(snapshot)
                        with patch.object(geometry_members, 'assembly_geometry_members',
                                          side_effect=(actual, actual[:-1])):
                            with self.assertRaises(ValueError):
                                build_geometry(compiled, context=context, artifact_store=object())
                        owner.assert_not_called()

    def test_neutral_authoring_refuses_bad_geometry_before_renderer(self):
        from msplatform.adapters.simion import generic_geometry
        from msplatform.assembly.model import Assembly
        from tests.contracts.test_neutral_multi_domain import declaration

        design = current_neutral_design()
        request = declaration(design)
        stale = design.composition_plan
        wrong_pose = design.composition_plan
        source = design.components_source
        stale['scope']['instance_ids'].pop()
        wrong_pose['composition']['instances'][1]['transform']['from_frame_id'] = 'unbound_local'
        source.pop('right')
        with patch.object(generic_geometry, '_compile_multi_from_members') as render:
            with patch.object(Assembly, 'composition_plan', new_callable=unittest.mock.PropertyMock, return_value=stale):
                with self.assertRaisesRegex(ValueError, 'canonical parent layout'):
                    compile_admitted_simion_geometry(design, numerics=request)
            with patch.object(Assembly, 'composition_plan', new_callable=unittest.mock.PropertyMock, return_value=wrong_pose):
                with self.assertRaisesRegex(ValueError, 'frame'):
                    compile_admitted_simion_geometry(design, numerics=request)
            with patch.object(Assembly, 'components_source', new_callable=unittest.mock.PropertyMock, return_value=source):
                with self.assertRaisesRegex(ValueError, 'source/resolved coverage'):
                    compile_admitted_simion_geometry(design, numerics=request)
            render.assert_not_called()

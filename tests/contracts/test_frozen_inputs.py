"""Raw-byte freezing and failure boundaries, without solver payloads."""
from pathlib import Path
import json
import shutil
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.execution.inputs import enumerate_python_sources, python_import_roots
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.retention import file_record


class FrozenInputTests(unittest.TestCase):

    def test_closed_frozen_package_rejects_stale_bytecode_before_normal_import(self):
        import py_compile
        from msplatform.execution.inputs import freeze_python_package, guard_frozen_python_package

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            authored = root / "authored"
            authored.mkdir()
            source = authored / "renderer.py"
            source.write_bytes(b"def render(): return 'older'\n")
            frozen = root / "frozen"
            module = frozen / "renderer.py"
            package = freeze_python_package(authored, frozen, relative_paths=["renderer.py"])
            initial = module.stat()
            py_compile.compile(str(module), doraise=True)
            source.write_bytes(b"def render(): return 'newer'\n")
            authored_stat = source.stat()
            os.utime(source, ns=(authored_stat.st_atime_ns, initial.st_mtime_ns))
            # Refreeze the source name without touching the old timestamp .pyc.
            package = freeze_python_package(authored, frozen, relative_paths=["renderer.py"])
            self.assertEqual(module.stat().st_mtime_ns, initial.st_mtime_ns)
            self.assertEqual(module.stat().st_size, initial.st_size)
            with self.assertRaisesRegex(ValueError, "untracked file"):
                with guard_frozen_python_package(package):
                    self.fail("stale bytecode reached the standard import")
            shutil.rmtree(frozen / "__pycache__")
            script = ("import sys; sys.path.insert(0,sys.argv[1]); "
                      "import renderer; print(renderer.__file__); print(renderer.render())")
            with guard_frozen_python_package(package) as (roots, records):
                self.assertEqual(records[0]["sha256"], file_record(module)["sha256"])
                result = subprocess.run([sys.executable, "-I", "-B", "-c", script, roots[0]],
                                        cwd=root, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                path, value = result.stdout.splitlines()
                self.assertEqual(Path(path).resolve(), module)
                self.assertEqual(value, "newer")
            self.assertFalse((frozen / "__pycache__").exists())

    def test_real_particle_physics_declares_frozen_data_for_isolated_consumer(self):
        from msplatform.execution.inputs import freeze_python_package
        from msplatform.io.manifest_records import verify_record
        repository = Path(__file__).resolve().parents[2]
        module = "src/msplatform/contracts/particle_physics.py"
        expected = {"src/msplatform/physics/data/reference.json", "src/msplatform/physics/data/electron.json"}
        selected = enumerate_python_sources(repository, module_paths=[module], provider_root="src/msplatform",
                                            resource_suffixes=[".schema.json"])
        self.assertTrue(expected <= set(selected))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            frozen = root / "frozen"
            package = freeze_python_package(repository, frozen, relative_paths=selected)
            self.assertTrue(expected <= {row["relative_path"] for row in package["files"]})
            code = ("import pathlib,sys;root=pathlib.Path(sys.argv[1]).resolve();sys.path.insert(0,str(root/'src'));"
                    "import msplatform.contracts.particle_physics as p;"
                    "assert pathlib.Path(p.__file__).resolve().is_relative_to(root);"
                    "assert p.ELECTRON_CONSTANTS['mass_kg']>0 and p.AMU_KG>0;print('FROZEN_PHYSICS=PASS')")
            result = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(frozen)], cwd=root,
                                    env={k: v for k, v in os.environ.items() if k.upper() not in {"PYTHONPATH", "PYTHONHOME"}},
                                    capture_output=True, text=True, check=False, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("FROZEN_PHYSICS=PASS", result.stdout)
            target = frozen / "src/msplatform/physics/data/electron.json"
            record = file_record(target)
            target.write_bytes(target.read_bytes() + b" ")
            with self.assertRaises((ValueError, AssertionError)):
                verify_record("frozen electron dataset", record)
            author = root / "author"
            for relative in selected:
                dest = author / relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(repository / relative, dest)
            (author / "src/msplatform/physics/data/electron.json").unlink()
            with self.assertRaisesRegex(ValueError, "declared frozen package resource is missing"):
                enumerate_python_sources(author, module_paths=[module], provider_root="src/msplatform")

    def test_explicit_owned_staging_overwrite_and_original_default(self):
        import stat
        with tempfile.TemporaryDirectory() as directory:
            source, target = (Path(directory) / name for name in ('source', 'target'))
            source.write_bytes(b'original\r\nraw')
            target.write_bytes(b'old')
            target.chmod(target.stat().st_mode & ~stat.S_IWRITE)
            try:
                with self.assertRaises(FileExistsError):
                    freeze_file(source, target)
                self.assertEqual(target.read_bytes(), b'old')
                actual = freeze_file(source, target, overwrite_existing=True)
                self.assertEqual(target.read_bytes(), source.read_bytes())
                self.assertEqual(actual['sha256'], file_record(source)['sha256'])
                with self.assertRaises(FileNotFoundError):
                    freeze_file(source.with_name('missing'), target, overwrite_existing=True)
                self.assertEqual(target.read_bytes(), source.read_bytes())
            finally:
                target.chmod(target.stat().st_mode | stat.S_IWRITE)

    def test_single_package_aggregate_preserves_order_identity_and_rejects_source_change(self):
        from msplatform.execution.inputs import freeze_python_package
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, copied = root / 'source', root / 'copied'
            source.mkdir()
            (source / 'first.py').write_bytes(b'first = 1\r\n')
            (source / 'second.py').write_bytes(b'second = 2\n')
            actual = freeze_python_package(source, copied, relative_paths=['second.py', 'first.py'])
            self.assertEqual(actual['schema_version'], 1)
            self.assertEqual(actual['code_root'], str(copied))
            self.assertEqual([row['relative_path'] for row in actual['files']], ['second.py', 'first.py'])
            self.assertEqual(actual['package_roots'], [str(copied)])
            self.assertEqual(actual['files'][0]['sha256'], file_record(source / 'second.py')['sha256'].upper())
            self.assertEqual((copied / 'first.py').read_bytes(), (source / 'first.py').read_bytes())
            with self.assertRaisesRegex(ValueError, 'duplicated'):
                freeze_python_package(source, copied, relative_paths=['first.py', 'FIRST.py'])
            with self.assertRaisesRegex(ValueError, 'not relative'):
                freeze_python_package(source, copied, relative_paths=['../escape.py'])
            original_copy = __import__('shutil').copyfile
            def change_after_copy(incoming, outgoing):
                result = original_copy(incoming, outgoing)
                incoming.write_bytes(b'second = 3\n')
                return result
            with patch('msplatform.io.manifest_records.shutil.copyfile', side_effect=change_after_copy):
                with self.assertRaisesRegex(AssertionError, 'SHA-256 changed'):
                    freeze_python_package(source, root / 'changed', relative_paths=['second.py'])

    def test_freezes_original_bytes_and_returns_destination_identity(self) -> None:
        from msplatform.execution import inputs as execution_inputs

        self.assertFalse(hasattr(execution_inputs, "freeze_file"))
        with tempfile.TemporaryDirectory() as directory:
            source, target = (Path(directory)/name for name in ("source.json", "copy.json"))
            source.write_bytes(b'{"line":"raw"}\r\n')
            expected = file_record(source)
            frozen = freeze_file(source, target)
            self.assertEqual(target.read_bytes(), source.read_bytes())
            self.assertEqual(frozen, {**expected, "path": str(target.resolve()),
                                     "source_path": str(source.resolve())})
            with self.assertRaises(FileExistsError):
                freeze_file(source, target)
            self.assertEqual(target.read_bytes(), source.read_bytes())

    def test_missing_source_leaves_no_destination(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source, target = (Path(directory)/name for name in ("missing", "copy"))
            with self.assertRaises(FileNotFoundError):
                freeze_file(source, target)
            self.assertFalse(target.exists())

    def test_rejects_changed_bytes_during_copy(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source, target = (Path(directory)/name for name in ("source", "copy"))
            source.write_bytes(b"original")

            def changing_copy(incoming: Path, outgoing: Path) -> None:
                incoming.write_bytes(b"modified")
                outgoing.write_bytes(incoming.read_bytes())

            with patch("msplatform.io.manifest_records.shutil.copyfile", side_effect=changing_copy):
                with self.assertRaisesRegex(AssertionError, "frozen input SHA-256 changed"):
                    freeze_file(source, target)


    def test_large_input_requires_explicit_classifier_at_both_identity_boundaries(self):
        from msplatform.io.manifest_records import freeze_file as installed_freeze_file
        with tempfile.TemporaryDirectory() as directory:
            source, target = (Path(directory)/name for name in ("inert.bin", "copy.bin"))
            source.write_bytes(b"INERT_NOT_NATIVE!" * (1024 * 1024))
            if os.name == "nt":
                with self.assertRaisesRegex(ValueError, "explicit retention classifier"):
                    installed_freeze_file(source, target)
                self.assertFalse(target.exists())
            if os.name == "nt":
                classifier = lambda path, **kwargs: "required_evidence"
                with patch("msplatform.io.manifest_records.file_record", wraps=__import__(
                        "msplatform.io.manifest_records", fromlist=["file_record"]).file_record) as recorded:
                    frozen = freeze_file(source, target, retention_classifier=classifier)
                self.assertIs(recorded.call_args.kwargs["retention_classifier"], classifier)
                self.assertEqual(source.read_bytes(), target.read_bytes())
                self.assertNotIn("retention_role", frozen)
                with self.assertRaises(FileExistsError):
                    freeze_file(source, target, retention_classifier=classifier)
                target.unlink()
                def corrupt_copy(incoming, outgoing):
                    outgoing.write_bytes(b"X" + incoming.read_bytes()[1:])
                with patch("msplatform.io.manifest_records.shutil.copyfile", side_effect=corrupt_copy):
                    with self.assertRaisesRegex(AssertionError, "SHA-256 changed"):
                        freeze_file(source, target, retention_classifier=classifier)
                role_target = source.with_name("role-copy.bin")
                frozen = freeze_file(source, role_target, retention_role="solver_native_binary")
                self.assertEqual(frozen["retention_role"], "solver_native_binary")
                self.assertEqual(role_target.read_bytes(), source.read_bytes())

class PythonPackageSelectionTests(unittest.TestCase):
    def test_probe_invocation_executes_same_frozen_module_with_isolation(self):
        from msplatform.execution.inputs import freeze_python_package

        pwsh = shutil.which('pwsh')
        if pwsh is None:
            self.skipTest('PowerShell 7 is required')
        repo = Path(__file__).resolve().parents[2]
        helper = repo / 'src/msplatform/execution/resources/frozen_python_package.ps1'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            author = root / 'author live'
            frozen = root / 'frozen code'
            cwd = root / 'work 空 白'
            cwd.mkdir()
            module = author / 'fixturepkg/entry.py'
            module.parent.mkdir(parents=True)
            module.write_text(
                'import json,os,pathlib,sys\n'
                'if os.environ.get("FROZEN_TEST_TAMPER"):\n'
                '    pathlib.Path(__file__).with_name("companion.py").write_text("tampered",encoding="utf-8")\n'
                'pathlib.Path(sys.argv[1]).write_text("executed",encoding="utf-8")\n'
                'print(json.dumps({"arguments":sys.argv[1:],"cwd":os.getcwd(),'
                '"origin":str(pathlib.Path(__file__).resolve()),'
                '"isolated":sys.flags.isolated,"utf8":sys.flags.utf8_mode},ensure_ascii=False))\n',
                encoding='utf-8')
            companion = author / 'fixturepkg/companion.py'
            companion.write_text('ORIGINAL = True\n', encoding='utf-8')
            original = module.read_bytes()
            long_module = '冻结闭包_' * 12 + '末项'
            module_file = f'fixturepkg/{long_module}.py'
            (author / module_file).write_text('raise RuntimeError("origin probe must not run the module")')
            (author / 'live_only_fixture.py').write_text('VALUE = "live"')
            package = freeze_python_package(author, frozen,
                relative_paths=['fixturepkg/entry.py', 'fixturepkg/companion.py', module_file])
            required = ['fixturepkg.entry'] + [f'fixturepkg.{long_module}'] * 600
            self.assertGreater(len(subprocess.list2cmdline(required)), 32767)
            marker = root / 'executed marker.txt'
            arguments = [str(marker), 'Unicode 测试', 'two spaces and \"quotes\"', 'trailing space ']
            config = root / 'request.json'
            request = {'package': package, 'arguments': arguments, 'author': str(author),
                       'cwd': str(cwd), 'required': required}
            config.write_text(json.dumps(request, ensure_ascii=False), encoding='utf-8')
            script = root / 'probe.ps1'
            script.write_text("""param([string]$Helper,[string]$Config,[string]$Mode)
$ErrorActionPreference='Stop'
. $Helper
$c=Get-Content -LiteralPath $Config -Raw -Encoding utf8 | ConvertFrom-Json
if($Mode -eq 'assert') { Assert-FrozenPythonPackage -Package $c.package; exit 0 }
$options=@{Python=$env:FROZEN_TEST_PYTHON;Package=$c.package;Module='fixturepkg.entry';
 Arguments=@($c.arguments);ForbiddenRoots=@($c.author);WorkingDirectory=$c.cwd}
if($Mode -eq 'probe') { $options.ProbeOnly=$true; $options.RequiredModuleNames=@($c.required) }
Invoke-IsolatedFrozenPythonModule @options | ConvertTo-Json -Depth 30 -Compress
""", encoding='utf-8')
            environment = {**os.environ, 'FROZEN_TEST_PYTHON': sys.executable, 'PYTHONPATH': str(author)}
            def invoke(mode, extra_environment=None):
                selected_environment = environment if extra_environment is None else {
                    **environment, **extra_environment}
                completed = subprocess.run([pwsh, '-NoProfile', '-File', str(script), str(helper), str(config), mode],
                    cwd=root, env=selected_environment, timeout=30, capture_output=True)
                def decode(stream):
                    if stream is None:
                        return None
                    try:
                        return stream.decode('utf-8')
                    except UnicodeDecodeError:
                        return stream.decode('mbcs')
                streams = [decode(completed.stdout), decode(completed.stderr)]
                return subprocess.CompletedProcess(completed.args, completed.returncode, *streams)
            probe = invoke('probe')
            self.assertEqual(probe.returncode, 0, probe.stdout + probe.stderr)
            result = json.loads(probe.stdout)
            self.assertFalse(result['module_invoked'])
            self.assertTrue(result['python_no_user_site'])
            self.assertEqual([record['name'] for record in result['frozen_modules']], required)
            self.assertEqual(Path(result['frozen_modules'][-1]['origin']).resolve(), (frozen / module_file).resolve())
            for name, reason in [('json', 'required module escaped frozen roots'),
                                 ('live_only_fixture', 'required frozen module has no file origin')]:
                with self.subTest(required=name):
                    config.write_text(json.dumps({**request, 'required': [name]}), encoding='utf-8')
                    refused = invoke('probe')
                    self.assertNotEqual(refused.returncode, 0)
                    self.assertIn(reason, refused.stderr)
            self.assertFalse(marker.exists())
            invocation = result['invocation']
            self.assertEqual(Path(invocation['file_path']).resolve(), Path(sys.executable).resolve())
            self.assertEqual(Path(invocation['working_directory']).resolve(), cwd.resolve())
            self.assertEqual(invocation['arguments'][:5], ['-I', '-X', 'utf8', '-B', '-c'])
            actual = subprocess.run([invocation['file_path'], *invocation['arguments']],
                cwd=invocation['working_directory'], env=environment, timeout=30,
                capture_output=True, text=True, encoding='utf-8', errors='replace')
            self.assertEqual(actual.returncode, 0, actual.stdout + actual.stderr)
            witness = json.loads(actual.stdout)
            self.assertEqual(witness['arguments'], arguments)
            self.assertEqual(Path(witness['cwd']).resolve(), cwd.resolve())
            self.assertEqual(Path(witness['origin']).resolve(), (frozen / 'fixturepkg/entry.py').resolve())
            self.assertEqual((witness['isolated'], witness['utf8']), (1, 1))
            self.assertTrue(marker.is_file())
            marker.unlink()
            normal = invoke('normal')
            self.assertEqual(normal.returncode, 0, normal.stdout + normal.stderr)
            normal_result = json.loads(normal.stdout)
            self.assertTrue(normal_result['module_invoked'])
            self.assertEqual(json.loads(normal_result['module_stdout']), witness)
            self.assertTrue(marker.is_file())
            frozen_module = frozen / 'fixturepkg/entry.py'
            frozen_module.unlink()
            denied = subprocess.run([invocation['file_path'], *invocation['arguments']],
                cwd=invocation['working_directory'], env=environment, timeout=30,
                capture_output=True, text=True, encoding='utf-8', errors='replace')
            self.assertNotEqual(denied.returncode, 0)
            self.assertIn('entry module escaped frozen roots', denied.stderr)
            self.assertEqual(module.read_bytes(), original)
            frozen_module.write_bytes(original)
            frozen_module.write_bytes(bytes([original[0] ^ 1]) + original[1:])
            rejected = invoke('probe')
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn('Frozen Python dependency hash differs', rejected.stderr)
            self.assertEqual(module.read_bytes(), original)
            frozen_module.write_bytes(original)
            frozen_companion = frozen / 'fixturepkg/companion.py'
            original_companion = companion.read_bytes()
            self.assertEqual(frozen_companion.read_bytes(), original_companion)
            tampered = invoke('normal', {'FROZEN_TEST_TAMPER': '1'})
            self.assertNotEqual(tampered.returncode, 0, tampered.stdout + tampered.stderr)
            self.assertIn('Frozen Python dependency hash differs', tampered.stderr)
            self.assertIn('companion.py', tampered.stderr)
            self.assertEqual(module.read_bytes(), original)
            frozen_companion.write_bytes(original_companion)
            extra = frozen / 'fixturepkg/untracked_duplicate.py'
            extra.write_bytes(original_companion)
            rejected_extra = invoke('assert')
            self.assertNotEqual(rejected_extra.returncode, 0)
            self.assertIn('untracked file', rejected_extra.stderr)
            extra.unlink()

    def test_import_root_bootstrap_does_not_import_scientific_or_lifecycle_packages(self):
        root = Path(__file__).resolve().parents[2]
        code = ('import sys;from pathlib import Path;root=Path(sys.argv[1]);sys.path[:0]=[str(root/"src"),str(root)];'
                'from msplatform.execution.inputs import python_import_roots;'
                'import msplatform.execution.inputs as selector;'
                'assert Path(selector.__file__).resolve().is_relative_to(root/"src");'
                'assert "msplatform.execution.owner" not in sys.modules;'
                'assert "tools.repository.write_run_manifest" not in sys.modules;'
                'assert python_import_roots(Path(sys.argv[1]))[0]==str(Path(sys.argv[1])/"src")')
        result = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(root)], cwd=root,
                                capture_output=True, text=True, check=False, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_src_package_resources_are_explicit_and_imports_stay_in_the_frozen_tree(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            author, frozen = root / 'author', root / 'frozen'
            files = {'src/msplatform/__init__.py': '',
                     'src/msplatform/entry.py': 'from pathlib import Path\nVALUE=Path(__file__).with_name("schema.schema.json").read_text()\n',
                     'src/msplatform/schema.schema.json': '{"fixture":42}',
                     'src/msplatform/unrequested.json': '{}',
                     'src/msplatform/tests/forbidden.schema.json': '{}'}
            for relative, content in files.items():
                target = author / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding='utf-8')
            selection = dict(package_roots=['src/msplatform'], provider_root='src/msplatform')
            plain = enumerate_python_sources(author, **selection)
            self.assertFalse(any(name.endswith('.json') for name in plain))
            selected = enumerate_python_sources(author, **selection, resource_suffixes=['.schema.json'])
            self.assertEqual(set(selected) - set(plain), {'src/msplatform/schema.schema.json'})
            for relative in selected:
                destination = frozen / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                freeze_file(author / relative, destination)
            author.rename(root / 'author-unavailable')
            roots = python_import_roots(frozen)
            self.assertEqual(roots, [str(frozen / 'src'), str(frozen)])
            code = ('import json,pathlib,sys;sys.path[:0]=json.loads(sys.argv[1]);'
                    'import msplatform.entry as entry;assert entry.VALUE==\'{"fixture":42}\';'
                    'assert pathlib.Path(entry.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[2]));'
                    'print("FROZEN_SRC_RESOURCE=PASS")')
            import json
            result = subprocess.run([sys.executable, '-I', '-B', '-c', code, json.dumps(roots), str(frozen)],
                                    cwd=root, capture_output=True, text=True, check=False, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            (frozen / 'src/msplatform/schema.schema.json').unlink()
            result = subprocess.run([sys.executable, '-I', '-B', '-c', code, json.dumps(roots), str(frozen)],
                                    cwd=root, capture_output=True, text=True, check=False, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('FileNotFoundError', result.stderr)

    def test_resource_only_selection_is_legal_unless_production_python_is_required(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "provider/pkg"
            package.mkdir(parents=True)
            (root / "provider/__init__.py").write_bytes(b"PARENT = True\n")
            (package / "model.schema.json").write_bytes(b'{"fixture":42}\n')
            selection = dict(package_roots=["provider/pkg"], provider_root="provider",
                             resource_suffixes=[".schema.json", ".py"])
            self.assertEqual(enumerate_python_sources(root, **selection),
                             ["provider/__init__.py", "provider/pkg/model.schema.json"])
            for name in (None, "test_only.py", "only_test.py"):
                with self.subTest(name=name):
                    if name is not None:
                        (package / name).write_bytes(b"TEST = True\n")
                    with self.assertRaisesRegex(ValueError, "no production sources"):
                        enumerate_python_sources(root, **selection, require_python_source=True)
                    if name is not None:
                        (package / name).unlink()
            (package / "nested").mkdir()
            (package / "nested/code.py").write_bytes(b"SOURCE = True\n")
            visited = []
            original_iterdir = Path.iterdir
            def counted_iterdir(path):
                visited.append(path)
                return original_iterdir(path)
            with patch.object(Path, "iterdir", counted_iterdir):
                actual = enumerate_python_sources(root, **selection, require_python_source=True)
            self.assertEqual(actual, ["provider/__init__.py", "provider/pkg/model.schema.json",
                                      "provider/pkg/nested/code.py"])
            self.assertEqual(visited, [package, package / "nested"])
            with self.assertRaisesRegex(ValueError, "explicit boolean"):
                enumerate_python_sources(root, **selection, require_python_source=1)

    def test_resource_suffixes_reject_unknown_or_ambiguous_requests(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'pkg').mkdir()
            (root / 'pkg/entry.py').write_text('', encoding='utf-8')
            for suffixes in ('json', ['json'], ['.'], ['../json'], ['.json', '.json'], [True]):
                with self.subTest(suffixes=suffixes), self.assertRaises(ValueError):
                    enumerate_python_sources(root, package_roots=['pkg'], resource_suffixes=suffixes)
            self.assertEqual(python_import_roots(root), [str(root)])
            (root / 'src').write_text('not a directory', encoding='utf-8')
            with self.assertRaises(ValueError):
                python_import_roots(root)

    def test_package_enumerates_new_modules_and_initializers_but_not_payloads(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            names = ["provider/__init__.py", "provider/pkg/__init__.py", "provider/pkg/entry.py",
                     "provider/pkg/new_module.py", "provider/pkg/nested/module.py",
                     "provider/pkg/tests/test_entry.py", "provider/pkg/test_support/helper.py",
                     "provider/pkg/assets/not_source.py", "provider/pkg/history/old.py",
                     "provider/pkg/generated/out.py", "provider/pkg/test_shape.py", "provider/pkg/shape_test.py",
                     "provider/pkg/__pycache__/entry.py", "provider/pkg/native.pa0", "provider/pkg/schema.json"]
            for name in names:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("never imported", encoding="utf-8")
            actual = enumerate_python_sources(root, package_roots=["provider/pkg"], provider_root="provider")
            self.assertEqual(actual, sorted(names[:5]))

    def test_namespace_and_explicit_modules_share_parent_initializer_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "provider/namespace").mkdir(parents=True)
            for name in ["__init__.py", "namespace/a.py", "namespace/b.py"]:
                (root / "provider" / name).write_text("VALUE = 1", encoding="utf-8")
            self.assertEqual(enumerate_python_sources(root, module_paths=["provider/namespace/b.py",
                "provider/namespace/a.py"], provider_root="provider"),
                ["provider/__init__.py", "provider/namespace/a.py", "provider/namespace/b.py"])

    def test_invalid_or_overlapping_author_selections_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "provider/pkg/sub").mkdir(parents=True)
            (root / "provider/pkg/entry.py").write_text("VALUE = 1", encoding="utf-8")
            (root / "provider/pkg/sub/module.py").write_text("VALUE = 2", encoding="utf-8")
            cases = [dict(), dict(package_roots=["provider/missing"]),
                     dict(package_roots=["provider/pkg", "provider/pkg"]),
                     dict(package_roots=["provider/pkg", "provider/pkg/sub"]),
                     dict(package_roots=["provider/pkg"], module_paths=["provider/pkg/entry.py"]),
                     dict(module_paths=["provider/pkg/entry.py", "provider/pkg/entry.py"]),
                     dict(package_roots=[str(root / "provider/pkg")]),
                     dict(package_roots=["provider/../provider/pkg"]),
                     dict(package_roots=["provider/pkg/tests"]),
                     dict(package_roots="provider/pkg")]
            for arguments in cases:
                with self.subTest(arguments=arguments), self.assertRaises((ValueError, FileNotFoundError)):
                    enumerate_python_sources(root, **arguments)

    def test_provider_does_not_silently_omit_existing_external_ancestor_initializer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "provider/pkg").mkdir(parents=True)
            (root / "provider/__init__.py").write_text("VALUE = 1", encoding="utf-8")
            (root / "provider/pkg/entry.py").write_text("VALUE = 2", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "escapes its declared provider"):
                enumerate_python_sources(root, package_roots=["provider/pkg"], provider_root="provider/pkg")

    def test_real_frozen_import_runs_new_package_module_after_author_is_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            author, frozen = root / "author", root / "frozen"
            (author / "provider/pkg").mkdir(parents=True)
            (author / "provider/pkg/entry.py").write_text("from .new_module import VALUE\nassert VALUE == 42\n", encoding="utf-8")
            # Adding this imported module requires no change to the package declaration.
            (author / "provider/pkg/new_module.py").write_text("VALUE = 42\n", encoding="utf-8")
            paths = enumerate_python_sources(author, package_roots=["provider/pkg"], provider_root="provider")
            for relative in paths:
                destination = frozen / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                freeze_file(author / relative, destination)
            author.rename(root / "author-unavailable")
            code = "import pathlib,sys;sys.path.insert(0,sys.argv[1]);import provider.pkg.entry as entry;assert pathlib.Path(entry.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve());print('FROZEN_NEW_MODULE=PASS')"
            result = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(frozen)],
                                    cwd=root, capture_output=True, text=True, check=False, timeout=None)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("FROZEN_NEW_MODULE=PASS", result.stdout)

    def test_directory_link_cannot_escape_source_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            provider, external = root / "author/provider", root / "external"
            provider.mkdir(parents=True)
            external.mkdir()
            (external / "hidden.py").write_text("not imported", encoding="utf-8")
            if os.name == "nt":
                linked = subprocess.run(["cmd.exe", "/c", "mklink", "/J", str(provider / "linked"),
                                         str(external)], cwd=root, capture_output=True, check=False, timeout=None)
                diagnostic = (linked.stdout + b'\n' + linked.stderr).decode('mbcs', errors='replace')
                self.assertEqual(linked.returncode, 0, diagnostic)
            else:
                (provider / "linked").symlink_to(external, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "escapes its declared provider"):
                enumerate_python_sources(root / "author", package_roots=["provider"])


if __name__ == "__main__":
    unittest.main()

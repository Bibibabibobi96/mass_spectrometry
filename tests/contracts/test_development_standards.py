import ast
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tools.repository import verify_development_standards as standards


class MatlabBuildOnlyContractTests(unittest.TestCase):
    example_path = standards.REPO_ROOT / "tools/repository" / "example.m"

    def test_unmarked_matlab_may_create_a_study(self):
        source = "model.study.create('std1');"
        self.assertEqual(standards.check_matlab_source(self.example_path, source), [])

    def test_marked_matlab_rejects_solver_operations(self):
        source = "\n".join(
            (
                "% REPOSITORY_CONTRACT: MATLAB_BUILD_ONLY",
                "model.study.create('std1');",
                "mphsave(model, outputPath);",
            )
        )
        errors = standards.check_matlab_source(self.example_path, source)
        self.assertEqual(len(errors), 2)
        self.assertTrue(all("MATLAB_BUILD_ONLY" in error for error in errors))

    def test_marked_matlab_allows_geometry_run(self):
        source = "\n".join(
            (
                "% REPOSITORY_CONTRACT: MATLAB_BUILD_ONLY",
                "geom.feature.create('vac', 'Cylinder');",
                "geom.run;",
                "mphgeominfo(model, 'geom1');",
            )
        )
        self.assertEqual(standards.check_matlab_source(self.example_path, source), [])

    def test_marked_matlab_ignores_forbidden_words_in_comments(self):
        source = "\n".join(
            (
                "% REPOSITORY_CONTRACT: MATLAB_BUILD_ONLY",
                "% Never call model.study.create or mphsave from this task.",
                "geom.run;",
            )
        )
        self.assertEqual(standards.check_matlab_source(self.example_path, source), [])


class PowerShellRuntimeContractTests(unittest.TestCase):
    example_path = standards.REPO_ROOT / "tools/repository" / "example.py"

    def check(self, source: str) -> list[str]:
        return standards.check_legacy_powershell_launchers(
            self.example_path, ast.parse(source)
        )

    def test_rejects_legacy_powershell_command_argv(self):
        errors = self.check(
            'subprocess.run(["powershell", "-File", "task.ps1"], cwd=root, timeout=30)'
        )
        self.assertEqual(len(errors), 1)
        self.assertIn("legacy PowerShell", errors[0])

    def test_rejects_powershell_exe_command_preview(self):
        errors = self.check('argv = ["powershell.exe", "-NoProfile", "-File", task]')
        self.assertEqual(len(errors), 1)
        self.assertIn("legacy PowerShell", errors[0])

    def test_allows_pwsh_and_explanatory_text(self):
        source = '''
"""Explain why Windows PowerShell 5.1 is unsupported."""
command = ["pwsh.exe", "-NoProfile", "-File", task]
'''
        self.assertEqual(self.check(source), [])


class DevelopmentStandardsCoverageTests(unittest.TestCase):
    def test_src_sources_fail_full_and_changed_checks(self):
        self.assertIn(standards.REPO_ROOT / "src", standards.SOURCE_ROOTS)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_root = root / "src"
            package = source_root / "msplatform"
            package.mkdir(parents=True)
            subject = package / "subject.py"
            subject.write_text("def sample(values=[]):\n    return values\n", encoding="utf-8")
            with patch.object(standards, "REPO_ROOT", root), patch.object(
                standards, "SOURCE_ROOTS", (source_root,)
            ):
                self.assertEqual(standards.active_files(".py"), [subject])
                for arguments in ([], ["--path", "src/msplatform/subject.py"]):
                    with self.subTest(arguments=arguments), redirect_stdout(io.StringIO()) as output:
                        self.assertEqual(standards.main(arguments), 1)
                        self.assertIn("mutable default argument", output.getvalue())

    def test_default_and_complexity_review_do_not_run_consumer_audit(self):
        for arguments in ([], ["--show-review"]):
            with self.subTest(arguments=arguments), patch.object(
                standards, "check_python", return_value=([], [])
            ), patch.object(standards, "check_powershell", return_value=[]), patch.object(
                standards, "check_matlab", return_value=[]
            ), patch.object(standards, "audit_consumers") as audit, redirect_stdout(io.StringIO()) as output:
                self.assertEqual(standards.main(arguments), 0)
                audit.assert_not_called()
                self.assertIn("CONSUMER_AUDIT=NOT_REQUESTED", output.getvalue())
                self.assertNotIn("PRIVATE_NO_CALLS=0", output.getvalue())

    def test_explicit_consumer_audit_reuses_hard_check_parse(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            common = root / "tools/repository"
            common.mkdir(parents=True)
            (common / "subject.py").write_text("def _unused():\n    return 1\n", encoding="utf-8")
            with patch.object(standards, "REPO_ROOT", root), patch.object(
                standards, "SOURCE_ROOTS", (common,)
            ), patch.object(standards.ast, "parse", wraps=ast.parse) as parse, redirect_stdout(io.StringIO()) as output:
                self.assertEqual(standards.main(["--audit-consumers"]), 0)
                self.assertEqual(parse.call_count, 1)
                self.assertIn("CONSUMER_AUDIT=STATIC_MODULE_REFERENCES", output.getvalue())
                self.assertIn("PRIVATE_NO_CALLS=1", output.getvalue())

    def test_current_python_and_powershell_sources_are_scanned(self):
        integration_root = standards.REPO_ROOT / "tests/assembly"
        repository_root = standards.REPO_ROOT / "tools/repository"
        python_paths = standards.active_files(".py")
        powershell_paths = standards.active_files(".ps1")
        self.assertTrue(any(path.is_relative_to(integration_root) for path in python_paths))
        self.assertTrue(any(path.is_relative_to(repository_root) for path in powershell_paths))

    def test_repository_entrypoints_do_not_repair_import_paths_at_runtime(self):
        for relative_path in (
            "src/msplatform/components/apertured_tube_electron_impact_ion_source/resolve_contract.py",
            "tools/repository/refresh_repository_bindings.py",
        ):
            source = (standards.REPO_ROOT / relative_path).read_text(encoding="utf-8")
            tree = ast.parse(source)
            self.assertEqual(
                [
                    node
                    for node in ast.walk(tree)
                    if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Attribute)
                    and isinstance(node.func.value.value, ast.Name)
                    and node.func.value.value.id == "sys"
                    and node.func.value.attr == "path"
                ],
                [],
                relative_path,
            )


class LightweightGateIntegrationTests(unittest.TestCase):
    repo_root = standards.REPO_ROOT

    def test_hygiene_ignores_local_layout_but_rejects_tracked_solver_payload(self):
        with tempfile.TemporaryDirectory() as temporary:
            checkout = Path(temporary) / "checkout"
            common = checkout / "tools/repository"
            common.mkdir(parents=True)
            script = common / "verify_repository_hygiene.ps1"
            shutil.copy2(self.repo_root / "tools/repository/verify_repository_hygiene.ps1", script)
            subprocess.run(["git", "init", "--quiet", str(checkout)], cwd=checkout,
                           check=True, capture_output=True, timeout=10)
            subprocess.run(["git", "config", "--local", "core.quotePath", "true"], cwd=checkout,
                           check=True, capture_output=True, timeout=10)
            for name in ("scratch", "unregistered-output", ".tools"):
                (checkout / name).mkdir()
            (checkout / "debug.log").write_text("local debugging", encoding="utf-8")
            def verify():
                return subprocess.run(["pwsh", "-NoProfile", "-File", str(script)], cwd=checkout,
                                      capture_output=True, timeout=30)
            accepted = verify()
            self.assertEqual(accepted.returncode, 0, accepted.stdout + accepted.stderr)
            seed = checkout / "src/msplatform/adapters/simion/resources/iob_seed_placeholder_01.pa0"
            seed.parent.mkdir(parents=True)
            shutil.copyfile(self.repo_root / seed.relative_to(checkout), seed)
            subprocess.run(["git", "add", seed.relative_to(checkout).as_posix()], cwd=checkout,
                           check=True, capture_output=True, timeout=10)
            accepted_seed = verify()
            self.assertEqual(accepted_seed.returncode, 0, accepted_seed.stdout + accepted_seed.stderr)
            original_seed = seed.read_bytes()
            seed.write_bytes(original_seed + b"tampered")
            rejected_seed = verify()
            self.assertNotEqual(rejected_seed.returncode, 0)
            self.assertIn(b"registered structural template identity differs", rejected_seed.stderr)
            seed.write_bytes(original_seed)
            retired = seed.parent / "iob_instance_seeds/iob_seed_placeholder_02.pa0"
            retired.parent.mkdir()
            retired.write_bytes(original_seed)
            subprocess.run(["git", "add", retired.relative_to(checkout).as_posix()], cwd=checkout,
                           check=True, capture_output=True, timeout=10)
            rejected_duplicate = verify()
            self.assertNotEqual(rejected_duplicate.returncode, 0)
            self.assertIn(retired.relative_to(checkout).as_posix().encode("ascii"), rejected_duplicate.stderr)
            subprocess.run(["git", "rm", "-f", retired.relative_to(checkout).as_posix()], cwd=checkout,
                           check=True, capture_output=True, timeout=10)
            for relative in ("field.pa0", "\u7535\u573a.pa0", "artifacts/\u7ed3\u679c.bin"):
                with self.subTest(path=relative):
                    payload = checkout / relative
                    payload.parent.mkdir(parents=True, exist_ok=True)
                    payload.write_bytes(b"small generated fixture")
                    subprocess.run(["git", "add", "--", relative], cwd=checkout, check=True,
                                   capture_output=True, timeout=10)
                    rejected = verify()
                    self.assertNotEqual(rejected.returncode, 0)
                    self.assertIn(b"generated/binary artifact is tracked by Git:", rejected.stderr)
                    subprocess.run(["git", "rm", "-f", "--", relative], cwd=checkout,
                                   check=True, capture_output=True, timeout=10)


class ChangedDevelopmentStandardsTests(unittest.TestCase):
    def test_file_local_checks_only_expand_when_rules_change(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            common = root / "tools/repository"
            common.mkdir(parents=True)
            good = common / "good.py"
            good.write_text("def sample(values=None):\n    return values\n", encoding="utf-8")
            (common / "bad.py").write_text("def sample(values=[]):\n    return values\n", encoding="utf-8")
            with patch.object(standards, "REPO_ROOT", root), patch.object(standards, "SOURCE_ROOTS", (common,)):
                for paths, accepted, reason in ((None, False, "full_worktree_default"),
                                                (["tools/repository/good.py"], True, "explicit_changed_paths"),
                                                (["README.md"], True, "explicit_changed_paths"),
                                                (["tools/repository/bad.py"], False, "explicit_changed_paths"),
                                                (["tools/repository/deleted.py"], True, "explicit_changed_paths"),
                                                (["config/unknown.json"], True, "explicit_changed_paths"),
                                                (["docs/DEVELOPMENT_STANDARDS.md"], False, "rules_changed")):
                    with self.subTest(paths=paths), redirect_stdout(io.StringIO()) as output:
                        arguments = [] if paths is None else [item for path in paths for item in ("--path", path)]
                        self.assertEqual(standards.main(arguments) == 0, accepted)
                        self.assertIn("REASON=" + reason, output.getvalue())

    def test_utf8_path_file_preserves_names_and_rejects_invalid_payloads(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            common = root / "tools/repository"
            common.mkdir(parents=True)
            (common / "name with spaces.py").write_text("from math import *\n", encoding="utf-8")
            path_file = root / "paths.json"
            with patch.object(standards, "REPO_ROOT", root), patch.object(standards, "SOURCE_ROOTS", (common,)):
                for value, message in ((["tools/repository/name with spaces.py"], "wildcard import"),
                                       ({"paths": []}, "JSON array"), ([5], "nonempty strings"),
                                       (["../outside.py"], "escapes the repository")):
                    path_file.write_text(json.dumps(value), encoding="utf-8")
                    with self.subTest(value=value), redirect_stdout(io.StringIO()) as output:
                        self.assertEqual(standards.main(["--changed-paths-file", str(path_file)]), 1)
                        self.assertIn(message, output.getvalue())
                path_file.write_text("[]", encoding="utf-8")
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(standards.main(["--changed-paths-file", str(path_file)]), 0)
                    self.assertIn("DEVELOPMENT_SCOPE=CHANGED", output.getvalue())

    def test_audits_and_staged_selection_cannot_be_narrowed_by_explicit_paths(self):
        for arguments in (("--audit-consumers", "--path", "tools/repository/example.py"),
                          ("--staged", "--path", "tools/repository/example.py"), ("--staged", "--audit-consumers")):
            with self.subTest(arguments=arguments), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                standards.main(list(arguments))
            self.assertEqual(caught.exception.code, 2)


class StagedDevelopmentStandardsTests(unittest.TestCase):
    def git(self, root: Path, *arguments: str) -> subprocess.CompletedProcess:
        environment = dict(os.environ)
        environment["PATH"] = str(Path(sys.executable).parent) + os.pathsep + environment.get("PATH", "")
        return subprocess.run(
            ["git", *arguments], cwd=root, timeout=30, capture_output=True,
            text=True, encoding="utf-8", env=environment,
        )

    def prepare(self, root: Path) -> Path:
        common = root / "tools/repository"
        common.mkdir(parents=True)
        hooks = root / ".githooks"
        hooks.mkdir()
        checker = common / "verify_development_standards.py"
        shutil.copyfile(standards.REPO_ROOT / "tools/repository/verify_development_standards.py", checker)
        shutil.copyfile(standards.REPO_ROOT / ".githooks/pre-commit", hooks / "pre-commit")
        (hooks / "pre-commit").chmod(0o755)
        self.assertEqual(self.git(root, "init", "--quiet").returncode, 0)
        self.assertEqual(self.git(root, "config", "core.autocrlf", "false").returncode, 0)
        self.assertEqual(self.git(root, "config", "core.hooksPath", ".githooks").returncode, 0)
        self.assertEqual(self.git(root, "add", "--", "tools/repository", ".githooks").returncode, 0)
        return checker

    def run_hook(self, root: Path) -> subprocess.CompletedProcess:
        # A disposable repository commit exercises Git's actual hook path,
        # including Git versions predating the standalone `git hook` command.
        return self.git(root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                        "commit", "--quiet", "-m", "Check staged development standards")

    def test_actual_hook_checks_index_not_worktree_in_both_directions(self):
        good = "def sample(values=None):\n    return values\n"
        bad = "def sample(values=[]):\n    return values\n"
        for staged, worktree, accepted in ((bad, good, False), (good, bad, True)):
            with self.subTest(accepted=accepted), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.prepare(root)
                subject = root / "tools/repository" / "subject with spaces.py"
                subject.write_text(staged, encoding="utf-8", newline="\n")
                self.assertEqual(self.git(root, "add", "--", str(subject)).returncode, 0)
                subject.write_text(worktree, encoding="utf-8", newline="\n")
                completed = self.run_hook(root)
                output = completed.stdout + completed.stderr
                self.assertEqual(completed.returncode == 0, accepted, output)
                self.assertIn("CONSUMER_AUDIT=NOT_REQUESTED", output)
                self.assertEqual("mutable default argument" in output, not accepted)

    def test_actual_hook_checks_src_index_after_initial_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.prepare(root)
            first = self.run_hook(root)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            subject = root / "src/msplatform/subject.py"
            subject.parent.mkdir(parents=True)
            subject.write_text("def sample(values=[]):\n    return values\n", encoding="utf-8", newline="\n")
            self.assertEqual(self.git(root, "add", "--", "src").returncode, 0)
            subject.write_text("def sample(values=None):\n    return values\n", encoding="utf-8", newline="\n")
            self.assertIn("values=[]", standards.staged_sources(root)[subject])
            rejected = self.run_hook(root)
            output = rejected.stdout + rejected.stderr
            self.assertNotEqual(rejected.returncode, 0, output)
            self.assertIn("DEVELOPMENT_SCOPE=CHANGED", output)
            self.assertIn("src/msplatform/subject.py", output)
            self.assertIn("mutable default argument", output)


    def test_actual_hook_scopes_later_source_and_documentation_commits_to_index(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.prepare(root)
            subject = root / "tools/repository/subject with spaces.py"
            subject.write_text("def sample(values=None):\n    return values\n", encoding="utf-8", newline="\n")
            self.assertEqual(self.git(root, "add", "--", "tools/repository").returncode, 0)
            first = self.run_hook(root)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            self.assertIn("DEVELOPMENT_SCOPE=FULL REASON=rules_changed", first.stdout + first.stderr)
            subject.write_text("def sample(values=[]):\n    return values\n", encoding="utf-8", newline="\n")
            self.assertEqual(self.git(root, "add", "--", str(subject)).returncode, 0)
            subject.write_text("# Unstaged repair\ndef sample(values=None):\n    return values\n", encoding="utf-8", newline="\n")
            rejected = self.run_hook(root)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("DEVELOPMENT_SCOPE=CHANGED", rejected.stdout + rejected.stderr)
            self.assertIn("mutable default argument", rejected.stdout + rejected.stderr)
            self.assertEqual(self.git(root, "add", "--", str(subject)).returncode, 0)
            subject.unlink()  # The staged source still exists and must be checked.
            accepted = self.run_hook(root)
            self.assertEqual(accepted.returncode, 0, accepted.stdout + accepted.stderr)
            self.assertIn("SOURCE=INDEX", accepted.stdout + accepted.stderr)
            (root / "README.md").write_text("documentation only\n", encoding="utf-8", newline="\n")
            self.assertEqual(self.git(root, "add", "--", "README.md").returncode, 0)
            documentation = self.run_hook(root)
            self.assertEqual(documentation.returncode, 0, documentation.stdout + documentation.stderr)
            self.assertIn("DEVELOPMENT_SCOPE=CHANGED", documentation.stdout + documentation.stderr)

    def test_actual_hook_does_not_broaden_staged_source_rename_and_deletion(self):
        for operation in ("rename", "delete"):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.prepare(root)
                subject = root / "tools/repository/subject.py"
                subject.write_text("def sample(values=None):\n    return values\n", encoding="utf-8", newline="\n")
                self.assertEqual(self.git(root, "add", "--", "tools/repository").returncode, 0)
                first = self.run_hook(root)
                self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
                if operation == "rename":
                    changed = self.git(root, "mv", "--", "tools/repository/subject.py", "tools/repository/subject.md")
                else:
                    changed = self.git(root, "rm", "--", "tools/repository/subject.py")
                self.assertEqual(changed.returncode, 0, changed.stderr)
                completed = self.run_hook(root)
                self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                self.assertIn("DEVELOPMENT_SCOPE=CHANGED REASON=explicit_changed_paths", completed.stdout + completed.stderr)

    def test_explicit_index_snapshot_reads_only_selected_blobs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.prepare(root)
            subject = root / "tools/repository/subject.py"
            source = "def sample(values=None):\n    return values\n"
            subject.write_text(source, encoding="utf-8", newline="\n")
            self.assertEqual(self.git(root, "add", "--", str(subject)).returncode, 0)
            subject.write_text("unstaged invalid source", encoding="utf-8")
            with patch.object(standards.subprocess, "run", wraps=subprocess.run) as run:
                sources = standards.staged_sources(root, {subject})
            self.assertEqual(sources, {subject: source})
            batches = [call for call in run.call_args_list if call.args[0][1:] == ["cat-file", "--batch"]]
            self.assertEqual(len(batches), 1)
            self.assertEqual(batches[0].kwargs["input"].count(b"\n"), 1)

    def test_hook_executes_staged_checker_when_worktree_checker_is_invalid(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            checker = self.prepare(root)
            checker.write_text("raise RuntimeError('unstaged checker must not execute')\n", encoding="utf-8")
            completed = self.run_hook(root)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            self.assertIn("DEVELOPMENT_STANDARDS=PASS", completed.stdout + completed.stderr)

    def test_unstaged_checker_repair_cannot_hide_a_staged_rule_violation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            checker = self.prepare(root)
            source = checker.read_text(encoding="utf-8")
            checker.write_text(source + "\ndef accidental(values=[]):\n    return values\n", encoding="utf-8", newline="\n")
            self.assertEqual(self.git(root, "add", "--", "tools/repository/verify_development_standards.py").returncode, 0)
            checker.write_text(source, encoding="utf-8", newline="\n")
            completed = self.run_hook(root)
            output = completed.stdout + completed.stderr
            self.assertNotEqual(completed.returncode, 0, output)
            self.assertIn("mutable default argument in accidental", output)

    def test_unmerged_index_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.prepare(root)
            blob = self.git(root, "rev-parse", ":tools/repository/verify_development_standards.py").stdout.strip()
            indexed = subprocess.run(
                ["git", "update-index", "--index-info"], cwd=root, timeout=30, check=True,
                input=f"100644 {blob} 1\ttools/repository/conflicted.py\n100644 {blob} 2\ttools/repository/conflicted.py\n".encode("ascii"),
                capture_output=True,
            )
            self.assertEqual(indexed.returncode, 0)
            with self.assertRaisesRegex(ValueError, "unmerged index"):
                standards.staged_sources(root)

    def test_index_snapshot_checks_powershell_matlab_and_excludes_deleted_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.prepare(root)
            (root / "tools/repository/bad.ps1").write_text("Write-Output 'missing policy'\n", encoding="utf-8", newline="\n")
            (root / "tools/repository/bad.m").write_text("% REPOSITORY_CONTRACT: MATLAB_BUILD_ONLY\nmodel.study.create('s');\n", encoding="utf-8", newline="\n")
            deleted = root / "tools/repository/deleted.py"
            deleted.write_text("def example(values=[]):\n    return values\n", encoding="utf-8", newline="\n")
            self.assertEqual(self.git(root, "add", "--", "tools/repository").returncode, 0)
            self.assertEqual(self.git(root, "rm", "--cached", "--", "tools/repository/deleted.py").returncode, 0)
            completed = self.run_hook(root)
            output = completed.stdout + completed.stderr
            self.assertNotEqual(completed.returncode, 0, output)
            self.assertIn("PowerShell omits", output)
            self.assertIn("MATLAB_BUILD_ONLY creates a study", output)
            self.assertNotIn("deleted.py", output)


class ConsumerAuditTests(unittest.TestCase):
    def write(self, root: Path, relative: str, source: str) -> None:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")

    def test_src_namespace_and_relative_imports_reach_installed_module(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write(root, "tools/repository/gate_catalog.json", '''{"routes":[
                {"command":{"runner":"python","arguments":["-m","msplatform.entry"]}}
            ]}''')
            self.write(root, "src/msplatform/__init__.py", "")
            self.write(root, "src/msplatform/entry.py", "from .kernel import _work\n_work()")
            self.write(root, "src/msplatform/kernel.py", "def _work():\n    return 1")
            for relative, expected in (("src/msplatform/__init__.py", "msplatform"),
                                       ("src/msplatform/kernel.py", "msplatform.kernel"),
                                       ("tools/repository/entry.py", "tools.repository.entry"),
                                       ("src/msplatform/components/example/entry.py", "msplatform.components.example.entry")):
                self.assertEqual(standards._python_module(root / relative, root), expected)
            result = standards.audit_consumers(root)
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0]["path"], "src/msplatform/kernel.py")
            self.assertEqual(result[0]["category"], "formal_reachable")
            self.assertEqual(result[0]["consumer_modules"], "msplatform.entry")

    def test_four_categories_preserve_cli_callbacks_and_test_only_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write(root, "tools/repository/subject.py", "\n".join(
                f"def {name}():\n    return 1" for name in
                ("_formal", "_only_test", "_cli", "_dead", "_callback")))
            self.write(root, "src/msplatform/components/example/config/execution_profiles.json",
                       '{"profiles":[{"steps":[{"entrypoint":"entry.py"}]}]}')
            self.write(root, "src/msplatform/components/example/entry.py",
                       "from tools.repository.subject import _formal as run\nrun()")
            self.write(root, "tests/contracts/test_subject.py",
                       "from tools.repository.subject import _only_test\n_only_test()")
            self.write(root, "tools/repository/independent_cli.py",
                       "from tools.repository.subject import _cli\nif __name__ == '__main__':\n    _cli()")
            self.write(root, "src/msplatform/components/example/callbacks.json", '{"callback":"_callback"}')
            result = {row["symbol"]: row for row in standards.audit_consumers(root)}
            parsed = {path: ast.parse(path.read_text(encoding="utf-8")) for path in root.rglob("*.py")}
            self.assertEqual(result, {row["symbol"]: row for row in standards.audit_consumers(root, parsed=parsed)})
            self.assertEqual(result["_formal"]["category"], "formal_reachable")
            self.assertEqual(result["_only_test"]["category"], "test_only_reachable")
            self.assertEqual(result["_cli"]["category"], "cli_callback_uncertain")
            self.assertEqual(result["_callback"]["category"], "cli_callback_uncertain")
            self.assertEqual(result["_dead"]["category"], "private_no_calls")
            self.assertIn("manual_confirmation", result["_dead"]["reason"])
            self.assertEqual(result["_formal"]["consumer_modules"], "msplatform.components.example.entry")

    def test_relative_lazy_imports_and_cycles_reach_declared_module(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write(root, "src/msplatform/components/example/config/execution_profiles.json",
                       '{"profiles":[{"entrypoint":"analysis/entry.py"}]}')
            self.write(root, "src/msplatform/components/example/analysis/entry.py", """
def run():
    from . import helpers as dependency
    return dependency._helper()
run()
""")
            self.write(root, "src/msplatform/components/example/analysis/helpers.py", """
from . import entry
def _helper():
    return 1
""")
            result = standards.audit_consumers(root)
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0]["category"], "formal_reachable")

    def test_literal_powershell_module_and_qualified_import(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write(root, "src/msplatform/components/example/config/execution_profiles.json",
                       '{"profiles":[{"entrypoint":"run.ps1"}]}')
            self.write(root, "src/msplatform/components/example/run.ps1", "& $python -m msplatform.components.example.entry")
            self.write(root, "src/msplatform/components/example/entry.py", "import tools.repository.subject as api\napi._work()")
            self.write(root, "tools/repository/subject.py", "def _work():\n    return 1")
            self.assertEqual(standards.audit_consumers(root)[0]["category"], "formal_reachable")

    def test_decorators_reflection_and_cross_language_names_are_uncertain(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write(root, "tools/repository/decorated.py", "@staticmethod\ndef _registered():\n    return 1")
            self.write(root, "tools/repository/reflected.py", "def _reflect():\n    return 1\nregistry=globals()")
            self.write(root, "tools/repository/external.py", "def _callback():\n    return 1")
            self.write(root, "src/msplatform/components/example/callback.lua", "callback = '_callback'")
            self.assertTrue(all(row["category"] == "cli_callback_uncertain"
                                for row in standards.audit_consumers(root)))

    def test_gate_catalog_production_command_is_root_but_unittest_is_not(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write(root, "tools/repository/gate_catalog.json", '''{"routes":[
                {"command":{"runner":"python","arguments":["tools/repository/entry.py"]}},
                {"command":{"runner":"python","arguments":["-m","unittest","tests.contracts.test_case"]}},
                {"repository_gate_command":{"runner":"python","arguments":["tools/repository/entry.py"]}}
            ]}''')
            self.write(root, "tools/repository/entry.py", "from tools.repository.subject import _production\n_production()")
            self.write(root, "tests/contracts/test_case.py", "from tools.repository.subject import _tested\n_tested()")
            self.write(root, "tools/repository/subject.py", "def _production():\n    pass\ndef _tested():\n    pass")
            result = {row["symbol"]: row for row in standards.audit_consumers(root)}
            self.assertEqual(result["_production"]["category"], "formal_reachable")
            self.assertEqual(result["_tested"]["category"], "test_only_reachable")

    def test_same_import_alias_in_multiple_scopes_cannot_hide_a_consumer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write(root, "src/msplatform/components/example/config/execution_profiles.json",
                       '{"profiles":[{"entrypoint":"entry.py"}]}')
            self.write(root, "src/msplatform/components/example/entry.py", """
import tools.repository.first as dependency
dependency._first()
def other():
    import tools.repository.second as dependency
    return dependency._second()
""")
            self.write(root, "tools/repository/first.py", "def _first():\n    return 1")
            self.write(root, "tools/repository/second.py", "def _second():\n    return 2")
            result = standards.audit_consumers(root)
            self.assertEqual(len(result), 2)
            self.assertTrue(all(row["category"] == "formal_reachable" for row in result))

    def test_history_syntax_errors_and_public_functions_are_not_dead_candidates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.write(root, "tools/repository/history/old.py", "def _archived():\n    pass")
            self.write(root, "tools/repository/broken.py", "def :")
            self.write(root, "tools/repository/public.py", "def public_api():\n    pass")
            self.assertEqual(standards.audit_consumers(root), [])


if __name__ == "__main__":
    unittest.main()

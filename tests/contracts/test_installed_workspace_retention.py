"""Test-only installed workspace lifetime; no package builds or solver processes."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tests.contracts import test_installed_scientific_core as installed


class InstalledWorkspaceRetentionTests(unittest.TestCase):
    def test_success_removes_only_completed_owned_workspace(self):
        with tempfile.TemporaryDirectory() as parent:
            owned=Path(parent)/'owned';owned.mkdir();(owned/'installed-helper').write_text('fixture',encoding='utf8')
            with patch.object(installed.tempfile,'mkdtemp',return_value=str(owned)):
                with installed.retained_installed_workspace() as path:
                    self.assertEqual(path,owned)
                    self.assertTrue((path/'installed-helper').is_file())
            self.assertFalse(owned.exists())

    def test_failure_and_timeout_keep_tree_and_original_exception(self):
        for error in (RuntimeError('unknown writer fixture'), subprocess.TimeoutExpired(['inert-child'], 1)):
            with self.subTest(error=type(error).__name__), tempfile.TemporaryDirectory() as parent:
                owned=Path(parent)/'owned';owned.mkdir();sentinel=owned/'installed-helper';sentinel.write_text('fixture',encoding='utf8')
                with patch.object(installed.tempfile,'mkdtemp',return_value=str(owned)), patch.object(installed.shutil,'rmtree',wraps=installed.shutil.rmtree) as remove:
                    with self.assertRaises(type(error)) as caught:
                        with installed.retained_installed_workspace(): raise error
                    self.assertIs(caught.exception,error)
                    remove.assert_not_called()
                self.assertEqual(sentinel.read_text(encoding='utf8'),'fixture')

    def test_installed_source_snapshot_retains_index_and_exact_copy_bytes(self):
        with tempfile.TemporaryDirectory() as parent:
            root=Path(parent)
            checkout=root/'checkout'; checkout.mkdir()
            snapshot=root/'source-offline'; snapshot.mkdir()

            def git(*args):
                subprocess.run(['git', *args], cwd=checkout, capture_output=True, check=True, timeout=30)

            git('init','--quiet')
            source=checkout/'member'
            source.write_bytes(b'baseline\n')
            git('add','--','member')
            git('-c','user.name=Synthetic fixture','-c','user.email=fixture@example.invalid',
                '-c','commit.gpgsign=false','-c','core.hooksPath=never-a-hooks-directory',
                'commit','--quiet','-m','synthetic baseline')
            source.write_bytes(b'initial!\n')
            (snapshot/'member').write_bytes(source.read_bytes())
            before=installed._checkout_state(checkout)
            inventory={'member':installed._source_digest(snapshot/'member')}
            installed._verify_source_snapshot(self,checkout,snapshot,before,inventory)

            # The dirty path, index and byte count stay the same; a hash must catch it.
            source.write_bytes(b'changed!\n')
            self.assertEqual(installed._checkout_state(checkout),before)
            with self.assertRaisesRegex(AssertionError,'member'):
                installed._verify_source_snapshot(self,checkout,snapshot,before,inventory)
            source.write_bytes(b'initial!\n')
            (snapshot/'member').write_bytes(b'changed!\n')
            with self.assertRaisesRegex(AssertionError,'member'):
                installed._verify_source_snapshot(self,checkout,snapshot,before,inventory)
            (snapshot/'member').write_bytes(b'initial!\n')
            git('add','--','member')
            with self.assertRaises(AssertionError):
                installed._verify_source_snapshot(self,checkout,snapshot,before,inventory)

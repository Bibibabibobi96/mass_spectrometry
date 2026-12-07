from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_support.standalone_lua import standalone_lua

ROOT = Path(__file__).resolve().parents[4]
LUA = standalone_lua()


class SimionTransportCallbackTests(unittest.TestCase):
    @unittest.skipUnless(LUA, 'standalone Lua unavailable; no PA/Fly validation')
    def test_actual_brackets_terminal_and_repeated_run(self) -> None:
        with tempfile.TemporaryDirectory() as output:
            result = subprocess.run(
                [str(LUA), str(Path(__file__).with_suffix('.lua')),
                 str(ROOT / 'src/msplatform/adapters/simion/resources/simion_transport.lua'),
                 str(ROOT / 'src/msplatform/adapters/simion/resources/rf_drive.lua'), output],
                cwd=ROOT, capture_output=True, text=True, encoding='utf-8',
                errors='replace', check=False, timeout=20,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('SIMION_TRANSPORT_CALLBACK_TEST=PASS', result.stdout)


if __name__ == '__main__':
    unittest.main()

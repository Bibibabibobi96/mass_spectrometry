from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from tools.repository import verify_repository_text_bytes as text_gate


class RepositoryTextBytesTests(unittest.TestCase):
    def test_effective_git_attributes_detect_crlf_and_honor_binary_exception(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(
                ["git", "init", "-q"], cwd=root, check=True, timeout=30
            )
            (root / ".gitattributes").write_bytes(
                b"*.json text eol=lf\nfixtures/*.json -text -eol\n"
            )
            (root / "clean.json").write_bytes(b"{}\n")
            (root / "bad.json").write_bytes(b"{}\r\n")
            (root / "fixtures").mkdir()
            (root / "fixtures" / "frozen.json").write_bytes(b"{}\r\n")
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "add",
                    ".gitattributes",
                    "clean.json",
                    "bad.json",
                    "fixtures/frozen.json",
                ],
                cwd=root,
                check=True,
                timeout=30,
            )
            changed = root / "changed.json"
            changed.write_text(json.dumps(["clean.json", "fixtures/frozen.json", "retired.json"]), encoding="utf-8")
            narrowed = ["text_gate", "--repo-root", str(root), "--changed-paths-file", str(changed)]
            with patch("sys.argv", narrowed), redirect_stdout(StringIO()):
                with patch.object(Path, "read_bytes", autospec=True, side_effect=Path.read_bytes) as reads:
                    text_gate.main()
                    self.assertEqual([call.args[0] for call in reads.call_args_list], [root / "clean.json"])
                (root / "new.json").write_bytes(b"{}\r\n")
                changed.write_text('["new.json"]', encoding="utf-8")
                with self.assertRaisesRegex(SystemExit, "new.json"):
                    text_gate.main()
            with patch("sys.argv", ["text_gate", "--repo-root", str(root)]):
                with patch.object(text_gate, "_git", wraps=text_gate._git) as git_calls:
                    with self.assertRaisesRegex(SystemExit, "bad.json"):
                        text_gate.main()
                    self.assertEqual(git_calls.call_count, 2)
                (root / "bad.json").write_bytes(b"{}\n")
                output = StringIO()
                with patch.object(text_gate, "_git", wraps=text_gate._git) as git_calls:
                    with redirect_stdout(output):
                        text_gate.main()
                    self.assertEqual(git_calls.call_count, 2)
                self.assertEqual(output.getvalue(), "REPOSITORY_TEXT_BYTES=PASS FILES=2\n")


if __name__ == "__main__":
    unittest.main()

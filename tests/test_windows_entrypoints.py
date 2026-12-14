from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt", "Windows launcher entrypoints")
class WindowsLaunchEntrypointTests(unittest.TestCase):
    def test_batch_uses_project_python_and_preserves_cli_failure(self):
        batch = (ROOT / "run.bat").read_text(encoding="utf-8").lower()
        self.assertIn(r".venv\scripts\python.exe", batch)
        self.assertIn("uv run python multi.py", batch)
        self.assertNotIn("uv run multi.py", batch.replace('"uv run" treats', ""))
        completed = subprocess.run(
            ["cmd.exe", "/d", "/c", str(ROOT / "run.bat"), "--config"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(completed.returncode, 2, completed.stderr)
        self.assertIn("--config requires a path", completed.stdout)

    def test_hidden_vbs_routes_through_batch_and_captures_errors(self):
        text = (ROOT / "multi_run.vbs").read_text(encoding="utf-8").lower()
        self.assertIn('fso.buildpath(projectdir, "run.bat")', text)
        self.assertIn('"launcher-startup.log"', text)
        self.assertNotIn("uv run multi.py", text)
        self.assertIn("shell.run command, 0, false", text)


if __name__ == "__main__":
    unittest.main()

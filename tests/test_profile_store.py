from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import yaml

from lib.profile_store import save_launch_profile


SOURCE = """# keep comment
global:
  log_dir: ./logs
apps:
  - id: lantern
    name: Lantern
    command: uv run server.py
    args: []
    multi_run: true

  - id: next
    name: Next
    command: python other.py
    args: []
"""


class ProfileStoreTests(unittest.TestCase):
    def test_add_two_profiles_and_preserve_unrelated_yaml(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "setting.yaml"
            path.write_text(SOURCE, encoding="utf-8")
            a, first = save_launch_profile(
                path, "lantern", args="--port 8001", auto_run=True,
            )
            b, both = save_launch_profile(
                path, "lantern", args="--port 8002", auto_run=True,
            )
            text = path.read_text(encoding="utf-8")
            data = yaml.safe_load(text)
            self.assertEqual(a["id"], "port-8001")
            self.assertEqual(b["id"], "port-8002")
            self.assertEqual(len(both), 2)
            self.assertEqual(data["apps"][0]["profiles"], both)
            self.assertEqual(data["apps"][1]["command"], "python other.py")
            self.assertIn("# keep comment", text)
            self.assertEqual(len(list((Path(temp) / ".runtime" / "config-backups").glob("*.yaml"))), 2)

    def test_edit_one_profile_without_affecting_other(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "setting.yaml"
            path.write_text(SOURCE, encoding="utf-8")
            save_launch_profile(path, "lantern", args="--port 8001", auto_run=True)
            save_launch_profile(path, "lantern", args="--port 8002", auto_run=True)
            updated, profiles = save_launch_profile(
                path, "lantern", args="--port 8123", auto_run=False, profile_id="port-8001"
            )
            self.assertEqual(updated["id"], "port-8001")
            self.assertEqual(updated["args"], ["--port 8123"])
            self.assertEqual(profiles[1]["args"], ["--port 8002"])
            self.assertTrue(profiles[1]["auto_run"])

    def test_single_run_auto_profile_moves_to_new_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "setting.yaml"
            path.write_text(SOURCE.replace("multi_run: true", "multi_run: false"), encoding="utf-8")
            save_launch_profile(path, "lantern", args="--port 8001", auto_run=True)
            updated, profiles = save_launch_profile(
                path, "lantern", args="--port 8002", auto_run=True
            )
            self.assertEqual(updated["id"], "port-8002")
            self.assertFalse(profiles[0]["auto_run"])
            self.assertTrue(profiles[1]["auto_run"])
            self.assertEqual(
                yaml.safe_load(path.read_text(encoding="utf-8"))["apps"][0]["profiles"],
                profiles,
            )


if __name__ == "__main__":
    unittest.main()

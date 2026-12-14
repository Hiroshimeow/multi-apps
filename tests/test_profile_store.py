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
                path, "lantern", args="--port 8001", auto_start=True,
            )
            b, both = save_launch_profile(
                path, "lantern", args="--port 8002", auto_start=True,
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
            save_launch_profile(path, "lantern", args="--port 8001", auto_start=True)
            save_launch_profile(path, "lantern", args="--port 8002", auto_start=True)
            updated, profiles = save_launch_profile(
                path, "lantern", args="--port 8123", auto_start=False, profile_id="port-8001"
            )
            self.assertEqual(updated["id"], "port-8001")
            self.assertEqual(updated["args"], ["--port 8123"])
            self.assertEqual(profiles[1]["args"], ["--port 8002"])
            self.assertTrue(profiles[1]["auto_start"])

    def test_save_preserves_child_override_and_missing_default(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "setting.yaml"
            path.write_text(
                "apps:\n  - id: lantern\n    name: Lantern\n"
                "    command: python main.py\n    auto_start: true\n"
                "    multi_run: true\n    profiles:\n"
                "      - id: old\n        args: [--port 8001]\n        auto_start: false\n"
                "      - id: inherited\n        args: [--port 8002]\n",
                encoding="utf-8",
            )
            updated, profiles = save_launch_profile(
                path, "lantern", args="--port 8003",
                auto_start=True,
            )
            self.assertTrue(updated["auto_start"])
            self.assertEqual(profiles[0]["auto_start"], False)
            self.assertNotIn("auto_start", profiles[1])
            after = yaml.safe_load(path.read_text(encoding="utf-8"))["apps"][0]
            self.assertTrue(after["auto_start"])
            self.assertEqual(after["profiles"], profiles)
            self.assertEqual(
                len(list((Path(temp) / ".runtime/config-backups").glob("*.yaml"))),
                1,
            )

    def test_fifth_new_profile_evicts_oldest_without_touching_other_apps(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "setting.yaml"
            path.write_text(SOURCE, encoding="utf-8")
            for port in (8001, 8002, 8003, 8004):
                save_launch_profile(
                    path, "lantern", args=f"--port {port}", auto_start=True
                )
            saved, profiles = save_launch_profile(
                path, "lantern", args="--port 8005", auto_start=False
            )
            self.assertEqual(saved["id"], "port-8005")
            self.assertEqual(
                [p["id"] for p in profiles],
                ["port-8002", "port-8003", "port-8004", "port-8005"],
            )
            self.assertFalse(profiles[-1]["auto_start"])
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            self.assertEqual(raw["apps"][0]["profiles"], profiles)
            self.assertEqual(raw["apps"][1]["command"], "python other.py")

            # Running the same args again reuses its profile, not an extra slot.
            reused, unchanged_count = save_launch_profile(
                path, "lantern", args="--port 8005", auto_start=False
            )
            self.assertEqual(reused["id"], "port-8005")
            self.assertEqual(len(unchanged_count), 4)
            self.assertEqual(unchanged_count[0]["id"], "port-8002")

            # Editing a saved selection changes it in place, without eviction.
            updated, edited = save_launch_profile(
                path, "lantern", args="--port 8303",
                auto_start=True, profile_id="port-8003",
            )
            self.assertEqual(updated["id"], "port-8003")
            self.assertEqual(edited[1]["args"], ["--port 8303"])
            self.assertEqual(len(edited), 4)
            self.assertEqual(edited[0]["id"], "port-8002")

    def test_old_yaml_with_six_profiles_is_reduced_to_latest_four_on_write(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "setting.yaml"
            data = yaml.safe_load(SOURCE)
            data["apps"][0]["profiles"] = [
                {"id": f"p-{i}", "args": [f"--port {i}"]}
                for i in range(1, 7)
            ]
            path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
            _, profiles = save_launch_profile(
                path, "lantern", args="--port 7000", auto_start=True,
            )
            self.assertEqual([p["id"] for p in profiles], [
                "p-4", "p-5", "p-6", "port-7000"
            ])
            self.assertEqual(len(profiles), 4)

    def test_edit_inherited_profile_preserves_missing_auto_start(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "setting.yaml"
            data = yaml.safe_load(SOURCE)
            data["apps"][0]["auto_start"] = True
            data["apps"][0]["profiles"] = [
                {"id": "inherited", "args": ["--port 9999"]},
                {"id": "disabled", "args": ["--port 9998"], "auto_start": False},
            ]
            path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
            updated, profiles = save_launch_profile(
                path, "lantern", args="--port 9999 --root C:/tools",
                auto_start=None, profile_id="inherited",
            )
            self.assertNotIn("auto_start", updated)
            self.assertFalse(profiles[1]["auto_start"])
            self.assertEqual(updated["args"], ["--port 9999 --root C:/tools"])

    def test_single_run_auto_profile_moves_to_new_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "setting.yaml"
            path.write_text(SOURCE.replace("multi_run: true", "multi_run: false"), encoding="utf-8")
            save_launch_profile(path, "lantern", args="--port 8001", auto_start=True)
            updated, profiles = save_launch_profile(
                path, "lantern", args="--port 8002", auto_start=True
            )
            self.assertEqual(updated["id"], "port-8002")
            self.assertFalse(profiles[0]["auto_start"])
            self.assertTrue(profiles[1]["auto_start"])
            self.assertEqual(
                yaml.safe_load(path.read_text(encoding="utf-8"))["apps"][0]["profiles"],
                profiles,
            )


if __name__ == "__main__":
    unittest.main()

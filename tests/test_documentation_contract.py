import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
SAMPLE = ROOT / "setting.yaml.sample"


class PublicDocumentationContractTests(unittest.TestCase):
    def test_readme_documents_transient_ui_terminal_background_stop_and_pins(self):
        text = README.read_text(encoding="utf-8")
        for required in (
            "Open Config",
            "nhấp trái tên app",
            "Run with terminal",
            "Open terminal here",
            "outside click",
            "background command worker",
            "không block GUI thread",
            "popup độc lập",
            "không thay đổi geometry của tray panel",
            "latest-wins",
            "## Inline live logs",
            "**PIN**",
            "**UNPIN**",
            "không chồng lên nhau",
            "có thể move và resize tự do",
            "không tự động reset geometry",
            "geometry chỉ tồn tại trong phiên launcher hiện tại",
            "sát mép phải của usable screen",
            "[alpha,beta,!drop-me]",
            "Live paused while scrolled",
            ".runtime/ui-log-preferences.json",
            "10–5000",
            "100 dòng",
        ):
            with self.subTest(required=required):
                self.assertIn(required, text)

        for removed in (
            "## App tools",
            "`tools`",
            "Menu mở rộng lên trên",
        ):
            with self.subTest(removed=removed):
                self.assertNotIn(removed, text)

    def test_sample_declares_only_supported_app_fields(self):
        payload = yaml.safe_load(SAMPLE.read_text(encoding="utf-8"))
        apps = payload["apps"]
        required_fields = {
            "id",
            "name",
            "path",
            "command",
            "args",
            "enabled",
            "auto_start",
            "multi_run",
            "args_edit",
            "close_timeout",
            "os",
        }
        # The public sample intentionally grows as supported use cases expand.
        # Validate schema/unique IDs, not an obsolete fixed example count.
        self.assertGreaterEqual(len(apps), 10)
        self.assertEqual(len({app["id"] for app in apps}), len(apps))
        for app in apps:
            with self.subTest(app=app["id"]):
                self.assertEqual(required_fields - set(app), set())
                self.assertNotIn("tools", app)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from lib.ui.combined_logs import read_combined_log, read_log_source
from lib.ui.log_reader import BoundedLogReader, LogSnapshotState
from lib.ui.run_metadata import configured_port, runtime_metadata


class CombinedLogsTests(unittest.TestCase):
    def test_single_snapshot_reads_both_streams_and_tags_origin(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "out.log"
            err = Path(temp) / "err.log"
            out.write_text("server ready\n", encoding="utf-8")
            err.write_text("bind warning\n", encoding="utf-8")
            result = read_log_source(
                BoundedLogReader(), (str(out), str(err)),
                max_lines=20, max_bytes=2048,
            )
            self.assertEqual(result.state, LogSnapshotState.READY)
            self.assertIn("[OUT] server ready", result.lines)
            self.assertIn("[ERR] bind warning", result.lines)

    def test_missing_second_stream_still_shows_first(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "out.log"
            out.write_text("ready\n", encoding="utf-8")
            result = read_combined_log(
                BoundedLogReader(), (str(out), str(Path(temp) / "no.log")),
                max_lines=20, max_bytes=2048,
            )
            self.assertEqual(result.state, LogSnapshotState.READY)
            self.assertEqual(result.lines, ("[OUT] ready",))

    def test_port_metadata_is_configured_not_inferred_from_pid(self):
        manager = SimpleNamespace(
            app_config={"command": "uv run server.py", "args": []},
            instance_status={
                "command": "uv run server.py",
                "args": ["--host 127.0.0.1", "--port 8002"],
                "pid": 3124,
                "run_id": "run-2",
            },
        )
        value = runtime_metadata(manager)
        self.assertEqual(value["port"], "8002")
        self.assertEqual(value["pid"], "3124")
        self.assertEqual(value["args"], "--host 127.0.0.1 --port 8002")
        self.assertEqual(configured_port("server.py --port=65536", []), "-")
        self.assertEqual(configured_port("server.py --port 1234", []), "1234")


if __name__ == "__main__":
    unittest.main()

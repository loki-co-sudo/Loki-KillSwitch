import json
import tempfile
import unittest
from pathlib import Path

from loki_killswitch.event_export import EventExporter, build_event_exporter


class EventExporterTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.output_path = Path(self._tmp.name) / "events.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def test_export_writes_json_line_with_expected_fields(self):
        exporter = EventExporter(output_path=self.output_path, min_severity="low")
        exporter.export("lockdown_applied", "critical", {"vpn_state": "down"})

        lines = self.output_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record["event_type"], "lockdown_applied")
        self.assertEqual(record["severity"], "critical")
        self.assertEqual(record["details"], {"vpn_state": "down"})
        self.assertIn("timestamp", record)

    def test_events_below_min_severity_are_dropped(self):
        exporter = EventExporter(output_path=self.output_path, min_severity="critical")
        exporter.export("lockdown_released", "low", {})
        self.assertFalse(self.output_path.exists())

    def test_multiple_exports_append_multiple_lines(self):
        exporter = EventExporter(output_path=self.output_path, min_severity="low")
        exporter.export("lockdown_applied", "critical", {})
        exporter.export("lockdown_released", "low", {})
        lines = self.output_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)

    def test_write_failure_does_not_raise(self):
        # 存在しえないパス(親がファイル)を指定して書き込み失敗を誘発する。
        bad_parent = Path(self._tmp.name) / "not-a-directory"
        bad_parent.write_text("x")
        exporter = EventExporter(output_path=bad_parent / "events.jsonl", min_severity="low")
        exporter.export("lockdown_applied", "critical", {})  # 例外を投げないことを確認する


class BuildEventExporterTest(unittest.TestCase):
    def test_returns_none_when_disabled_by_default(self):
        self.assertIsNone(build_event_exporter({}))

    def test_returns_none_when_explicitly_disabled(self):
        config = {"event_export": {"enabled": False}}
        self.assertIsNone(build_event_exporter(config))

    def test_returns_exporter_when_enabled(self):
        config = {
            "event_export": {
                "enabled": True,
                "output_path": "/tmp/does-not-matter.jsonl",
                "min_severity": "warning",
            }
        }
        exporter = build_event_exporter(config)
        self.assertIsInstance(exporter, EventExporter)


if __name__ == "__main__":
    unittest.main()

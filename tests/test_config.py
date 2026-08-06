import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from loki_killswitch.config import DEFAULT_CONFIG, init_config, load_config


class ConfigTest(unittest.TestCase):
    def test_missing_file_returns_default_config(self):
        config = load_config("/tmp/this-path-should-not-exist-loki-killswitch.json")
        self.assertEqual(config, DEFAULT_CONFIG)

    def test_existing_file_is_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"vpn": {"interface": "tun0", "allowed_exceptions": []}}))
            config = load_config(path)
            self.assertEqual(config["vpn"]["interface"], "tun0")


class InitConfigTest(unittest.TestCase):
    def test_creates_file_with_expected_keys_from_example(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "nested" / "config.json"
            path, created = init_config(target)
            self.assertTrue(created)
            self.assertEqual(path, target)
            config = json.loads(target.read_text())
            for key in ("scan_interval_sec", "log_path", "pid_file", "vpn", "notification"):
                self.assertIn(key, config)

    def test_does_not_overwrite_existing_file_without_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "config.json"
            target.write_text(json.dumps({"vpn": {"interface": "custom0", "allowed_exceptions": []}}))
            path, created = init_config(target)
            self.assertFalse(created)
            config = json.loads(target.read_text())
            self.assertEqual(config["vpn"]["interface"], "custom0")

    def test_force_overwrites_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "config.json"
            target.write_text(json.dumps({"vpn": {"interface": "custom0", "allowed_exceptions": []}}))
            path, created = init_config(target, force=True)
            self.assertTrue(created)
            config = json.loads(target.read_text())
            self.assertEqual(config["vpn"]["interface"], "wg0")

    def test_falls_back_to_default_config_when_example_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "config.json"
            with patch("loki_killswitch.config._EXAMPLE_CONFIG_PATH", Path(tmp) / "no-such-example.json"):
                path, created = init_config(target)
            self.assertTrue(created)
            config = json.loads(target.read_text())
            self.assertEqual(config, DEFAULT_CONFIG)


if __name__ == "__main__":
    unittest.main()

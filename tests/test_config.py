import json
import tempfile
import unittest
from pathlib import Path

from loki_killswitch.config import DEFAULT_CONFIG, load_config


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


if __name__ == "__main__":
    unittest.main()

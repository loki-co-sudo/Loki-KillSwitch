import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from loki_killswitch.config import DEFAULT_CONFIG, init_config, load_config, resolve_vpn_settings
from loki_killswitch.vpn_monitor import FailoverPolicy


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


class ResolveVpnSettingsTest(unittest.TestCase):
    def test_legacy_singular_interface_resolves_to_single_item_list(self):
        config = {"vpn": {"interface": "wg0", "allowed_exceptions": []}}
        interfaces, policy, required = resolve_vpn_settings(config)
        self.assertEqual(interfaces, ["wg0"])
        self.assertEqual(policy, FailoverPolicy.ANY_UP)
        self.assertIsNone(required)

    def test_resolves_the_actual_deployed_config_shape(self):
        # このマシンに実際にデプロイされている/etc/loki-killswitch/config.jsonと
        # 同じ形(単数形interfaceのみ、interfacesキー無し)。docs/HANDOFF.md参照。
        # このテストが壊れたら、実機の設定ファイルを壊す変更をしている可能性が高い。
        deployed_shape = {
            "scan_interval_sec": 1,
            "log_path": "/var/log/loki-killswitch.log",
            "pid_file": "/run/loki-killswitch.pid",
            "vpn": {"interface": "wg0", "allowed_exceptions": []},
            "notification": {"enabled": True},
        }
        interfaces, policy, required = resolve_vpn_settings(deployed_shape)
        self.assertEqual(interfaces, ["wg0"])
        self.assertEqual(policy, FailoverPolicy.ANY_UP)
        self.assertIsNone(required)

    def test_missing_vpn_section_falls_back_to_default_interface(self):
        interfaces, _policy, _required = resolve_vpn_settings({})
        self.assertEqual(interfaces, ["wg0"])

    def test_new_style_interfaces_list_with_any_up_policy(self):
        config = {"vpn": {"interfaces": ["wg0", "tun0"], "policy": "any_up"}}
        interfaces, policy, required = resolve_vpn_settings(config)
        self.assertEqual(interfaces, ["wg0", "tun0"])
        self.assertEqual(policy, FailoverPolicy.ANY_UP)
        self.assertIsNone(required)

    def test_required_policy_without_explicit_required_interface_uses_first(self):
        config = {"vpn": {"interfaces": ["wg0", "tun0"], "policy": "required"}}
        _interfaces, policy, required = resolve_vpn_settings(config)
        self.assertEqual(policy, FailoverPolicy.REQUIRED)
        self.assertEqual(required, "wg0")

    def test_required_policy_with_explicit_required_interface(self):
        config = {
            "vpn": {
                "interfaces": ["wg0", "tun0"],
                "policy": "required",
                "required_interface": "tun0",
            }
        }
        _interfaces, _policy, required = resolve_vpn_settings(config)
        self.assertEqual(required, "tun0")


if __name__ == "__main__":
    unittest.main()

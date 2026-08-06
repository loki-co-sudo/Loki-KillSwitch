import unittest
from unittest.mock import patch

from loki_killswitch.notify import DesktopNotifier


def _no_graphical_session(*args, **kwargs):
    class _Result:
        returncode = 0
        stdout = ""
        stderr = b""

    return _Result()


class DesktopNotifierTest(unittest.TestCase):
    def test_disabled_notifier_never_calls_subprocess(self):
        notifier = DesktopNotifier(enabled=False)
        with patch("loki_killswitch.notify.subprocess.run") as mock_run:
            notifier.notify("title", "message")
        mock_run.assert_not_called()

    def test_enabled_notifier_falls_back_to_direct_notify_send_without_session(self):
        notifier = DesktopNotifier(enabled=True)
        with patch("loki_killswitch.notify.subprocess.run", side_effect=_no_graphical_session) as mock_run:
            notifier.notify("title", "message", urgency="critical")
        # 最初の呼び出しはloginctl list-sessions、セッションが見つからないので
        # 直接notify-sendへフォールバックする。
        called_cmds = [call.args[0] for call in mock_run.call_args_list]
        self.assertTrue(any(cmd[0] == "notify-send" for cmd in called_cmds))

    def test_notify_never_raises_even_if_subprocess_fails(self):
        notifier = DesktopNotifier(enabled=True)
        with patch("loki_killswitch.notify.subprocess.run", side_effect=OSError("boom")):
            notifier.notify("title", "message")  # 例外を投げないことを確認するだけ


if __name__ == "__main__":
    unittest.main()

"""システムトレイの常駐アイコン(GUI)。docs/ROADMAP.md ユーザー要望により追加。

GTK3 + AyatanaAppIndicator3を使う(Kali/Xfceに標準搭載、pipの追加依存なし)。
デスクトップユーザー権限で動くため、rootが必要な操作(disarm・restore-firewall)は
`pkexec`経由でCLI本体を呼び出す(polkitの認証ダイアログを経由する標準的な作法)。

状態の読み取りは`loki_killswitch.daemon.get_status()`と完全に同じ関数を使う
(CLIの`status`コマンドと同じ情報源。専用のIPCソケットは作らない。docs/HANDOFF.md参照)。

`gi`(PyGObject)はテスト環境に入っていないことがあるため、モジュールの純粋関数
(`status_to_display`)はgi非依存にし、`main()`の内部でだけ`import gi`する
(gi無しの環境でも`status_to_display`等をユニットテストできるようにするため)。
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

from .config import DEFAULT_CONFIG_PATH, load_config
from .daemon import get_status

# アイコン名(hicolorテーマに登録するSVGのbasename、拡張子無し)。
ICON_SAFE = "loki-killswitch-safe"
ICON_ARMED = "loki-killswitch-armed"
ICON_DANGER = "loki-killswitch-danger"

POLL_INTERVAL_SEC = 2

# editable install(`pip install -e`)のソースツリーから見て1階層上(リポジトリルート)に
# icons/があれば開発中はそちらを優先する(scripts/install.shでインストールされる
# /usr/share/icons/hicolor/scalable/apps/を待たずに動作確認できるようにするため)。
# 見つからない場合はNoneを返し、システムのhicolorテーマ(インストール済み)に任せる。
_DEV_ICON_DIR = Path(__file__).resolve().parent.parent / "icons"


def resolve_icon_theme_path() -> Optional[Path]:
    return _DEV_ICON_DIR if _DEV_ICON_DIR.is_dir() else None


def status_to_display(info: dict) -> tuple[str, str, bool]:
    """状態dict(get_status()の戻り値)から、(アイコン名, 表示ラベル, 危険状態か)を返す。

    guiライブラリに一切依存しない純粋関数なので、GTK無しの環境でもテストできる。
    優先順位:
      1. 監視デーモンが動いていない → 最も危険(何も守られていない)
      2. VPN切断中なのに武装もされていない → 最も危険(このツールが防ぐべき漏洩そのもの)
      3. 武装中(VPN切断を検知して遮断中、またはVPN復旧直後で解除待ちの一瞬) → 保護動作中
      4. それ以外(VPN接続中で武装もされていない) → 正常
    """
    if not info.get("daemon_running"):
        return ICON_DANGER, "監視デーモンが動いていません(保護されていません)", True

    armed = bool(info.get("armed"))
    connected = bool(info.get("vpn_connected"))

    if not connected and not armed:
        return ICON_DANGER, "危険: VPNが切断されているのに通信が遮断されていません", True

    if armed:
        if connected:
            label = "VPN復旧を確認中です(まもなく解除されます)"
        else:
            label = "VPN切断を検知し、VPN以外の通信を遮断しています"
        return ICON_ARMED, label, False

    return ICON_SAFE, "保護中です(VPN接続中)", False


def find_cli_path() -> Optional[str]:
    """`loki-killswitch`本体の絶対パスを解決する。

    pkexecはPATHを見ないため、絶対パスを渡す必要がある。見つからない場合は
    呼び出し側で操作メニューを無効化する(押しても何も起きないボタンを出さないため)。
    """
    return shutil.which("loki-killswitch")


def run_privileged_command(command: str, cli_path: Optional[str] = None) -> tuple[bool, str]:
    """`pkexec`経由でCLI本体のサブコマンドをroot権限で実行する。

    Returns:
        (成功したか, ユーザーへ表示するメッセージ)。
        ユーザーが認証をキャンセルした場合(pkexecの終了コード126/127)は
        エラー扱いにせず、メッセージを空文字列にする(エラーダイアログを出さない)。
    """
    resolved = cli_path if cli_path is not None else find_cli_path()
    if resolved is None:
        return False, "loki-killswitch本体が見つかりません(インストール状態を確認してください)。"

    try:
        result = subprocess.run(
            ["pkexec", resolved, command], check=False, timeout=30, capture_output=True, text=True
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return False, f"実行に失敗しました: {exc}"

    if result.returncode == 0:
        return True, "成功しました。"
    if result.returncode in (126, 127):
        # ユーザーが認証をキャンセルしたか、認証自体に失敗した(pkexecの一般的な挙動)。
        # 実際のエラーではないため、呼び出し側はダイアログを出さない。
        return False, ""
    stderr = result.stderr.strip()
    return False, stderr or f"コマンドが失敗しました(exit={result.returncode})。"


class TrayApp:
    """GTK3 + AyatanaAppIndicator3を使った常駐トレイアプリ本体。

    `Gtk`/`GLib`/`AppIndicator3`モジュールをコンストラクタで受け取る(依存注入)。
    こうすることで、gi無しのテスト環境でも(モックを渡せば)このクラス自体の
    ロジックをテストできる余地を残す。実際の起動経路は`main()`を参照。
    """

    def __init__(self, gtk: Any, glib: Any, app_indicator: Any, config_path: str = DEFAULT_CONFIG_PATH) -> None:
        self._gtk = gtk
        self._glib = glib
        self._config_path = config_path
        self._config = load_config(config_path)
        self._cli_path = find_cli_path()
        self._danger_notified = False

        self._indicator = app_indicator.Indicator.new(
            "loki-killswitch",
            ICON_SAFE,
            app_indicator.IndicatorCategory.SYSTEM_SERVICES,
        )
        icon_theme_path = resolve_icon_theme_path()
        if icon_theme_path is not None:
            self._indicator.set_icon_theme_path(str(icon_theme_path))
        self._indicator.set_status(app_indicator.IndicatorStatus.ACTIVE)

        self._status_item = gtk.MenuItem(label="状態を確認しています…")
        self._status_item.set_sensitive(False)

        self._detail_item = gtk.MenuItem(label="詳しい状態を見る")
        self._detail_item.connect("activate", self._on_show_detail)

        self._disarm_item = gtk.MenuItem(label="強制解除(通信を再開する)")
        self._disarm_item.connect("activate", lambda _w: self._run_action("disarm"))

        self._restore_item = gtk.MenuItem(label="ファイアウォール復旧")
        self._restore_item.connect("activate", lambda _w: self._run_action("restore-firewall"))

        quit_item = gtk.MenuItem(label="終了(トレイ表示のみ終了。監視は止まりません)")
        quit_item.connect("activate", lambda _w: gtk.main_quit())

        if self._cli_path is None:
            self._disarm_item.set_sensitive(False)
            self._restore_item.set_sensitive(False)

        menu = gtk.Menu()
        for item in (self._status_item, self._detail_item, self._disarm_item, self._restore_item):
            menu.append(item)
        menu.append(gtk.SeparatorMenuItem())
        menu.append(quit_item)
        menu.show_all()

        self._indicator.set_menu(menu)

        self._refresh()
        glib.timeout_add_seconds(POLL_INTERVAL_SEC, self._on_poll)

    def run(self) -> None:
        self._gtk.main()

    def _on_poll(self) -> bool:
        self._refresh()
        return True  # Trueを返し続ける限りGLibがこのコールバックを呼び続ける

    def _refresh(self) -> None:
        info = get_status(self._config)
        icon_name, label, is_danger = status_to_display(info)
        self._indicator.set_icon_full(icon_name, label)
        self._status_item.set_label(label)

        if is_danger and not self._danger_notified:
            self._notify_danger(label)
            self._danger_notified = True
        elif not is_danger:
            self._danger_notified = False

    def _notify_danger(self, label: str) -> None:
        # デーモンはVPN状態の「変化」でしか通知しない(loki_killswitch/notify.py)ため、
        # 外部からのdisarm等でこの危険状態に「入った」場合はデーモン側からは通知されない。
        # トレイのポーリングが気付いた時点で一度だけ(ラッチで抑制)通知する。
        try:
            subprocess.run(
                ["notify-send", "-u", "critical", "-a", "Loki KillSwitch", "⚠ Loki KillSwitch 警告", label],
                check=False, timeout=5, capture_output=True,
            )
        except OSError:
            pass

    def _on_show_detail(self, _widget: Any) -> None:
        info = get_status(self._config)
        _icon_name, label, _is_danger = status_to_display(info)
        connected_label = "接続中" if info["vpn_connected"] else "未接続"
        armed_label = "武装中(遮断中)" if info["armed"] else "解除済み"
        daemon_label = "実行中" if info["daemon_running"] else "停止中"
        interfaces = info.get("interfaces", {})
        if len(interfaces) > 1:
            iface_lines = "\n".join(f"  {name}: {state}" for name, state in sorted(interfaces.items()))
            iface_summary = f"VPNインターフェース(複数):\n{iface_lines}"
        else:
            iface_summary = f"VPNインターフェース: {info['iface']} (状態: {info['vpn_state']})"
        detail = (
            f"{label}\n\n"
            f"{iface_summary}\n"
            f"総合判定: {connected_label}\n"
            f"キルスイッチ: {armed_label}\n"
            f"監視デーモン: {daemon_label}"
        )
        dialog = self._gtk.MessageDialog(
            transient_for=None,
            flags=0,
            message_type=self._gtk.MessageType.INFO,
            buttons=self._gtk.ButtonsType.OK,
            text="Loki KillSwitch の状態",
        )
        dialog.format_secondary_text(detail)
        dialog.run()
        dialog.destroy()

    def _run_action(self, command: str) -> None:
        ok, message = run_privileged_command(command, cli_path=self._cli_path)
        # ユーザーがキャンセルした場合(message=="")はダイアログを出さず静かに戻る。
        if message:
            dialog = self._gtk.MessageDialog(
                transient_for=None,
                flags=0,
                message_type=self._gtk.MessageType.INFO if ok else self._gtk.MessageType.ERROR,
                buttons=self._gtk.ButtonsType.OK,
                text="成功しました" if ok else "失敗しました",
            )
            dialog.format_secondary_text(message)
            dialog.run()
            dialog.destroy()
        # 操作直後は次のポーリング(最大2秒後)を待たず、即座に表示を更新する
        # (押した直後にアイコンが古い状態のままだと「効かなかった」ように見えるため)。
        self._refresh()


def main() -> int:
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import Gtk, GLib
    from gi.repository import AyatanaAppIndicator3 as AppIndicator3

    app = TrayApp(Gtk, GLib, AppIndicator3)
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

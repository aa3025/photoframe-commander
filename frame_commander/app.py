"""GTK 4 Application entrypoint, global shortcuts, and CSS styling for FrameCommander."""

from __future__ import annotations

import os
import sys
from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, APP_NAME
from .adb_client import adb_client
from .main_window import MainWindow

APP_CSS = """
.top-menubar {
    border-bottom: 1px solid alpha(@borders, 0.7);
}
.top-toolbar {
    padding: 2px 0;
}
.status-dot {
    font-size: 14px;
}
.dot-green { color: #26a269; }
.dot-orange { color: #e5a50a; }
.dot-red { color: #c01c28; }
.device-status-label {
    font-weight: 600;
    font-size: 12.5px;
}
.pane-header-active {
    background-color: @theme_selected_bg_color;
    color: @theme_selected_fg_color;
}
.pane-header-active label {
    color: @theme_selected_fg_color;
}
.pane-header-inactive {
    background-color: alpha(@theme_fg_color, 0.07);
    color: alpha(@theme_fg_color, 0.65);
}
.pane-title {
    font-weight: 700;
    font-size: 12px;
    letter-spacing: 0.3px;
}
.quick-btn {
    padding: 2px 8px;
    min-height: 22px;
    font-size: 11.5px;
    font-weight: 500;
}
.quick-btn-dim {
    opacity: 0.68;
}
.compact-btn {
    padding: 2px 8px;
    min-height: 26px;
    min-width: 28px;
}
.path-entry {
    font-family: monospace;
    font-size: 12px;
    min-height: 26px;
}
.file-table listview > row:nth-child(even) {
    background-color: alpha(@theme_fg_color, 0.03);
}
.pane-active .file-table listview > row:selected {
    background-color: @theme_selected_bg_color;
    color: @theme_selected_fg_color;
}
.pane-active .file-table listview > row:selected label {
    color: @theme_selected_fg_color;
}
.pane-inactive .file-table listview > row:selected {
    background-color: alpha(@theme_fg_color, 0.14);
    color: @theme_fg_color;
}
.pane-inactive .file-table listview > row:selected label {
    color: @theme_fg_color;
}
.row-parent {
    font-weight: 600;
}
.row-folder {
    font-weight: 500;
}
.icon-parent { color: alpha(@theme_fg_color, 0.65); }
.icon-folder { color: #1c71d8; }
.icon-image  { color: #26a269; }
.icon-video  { color: #813d9c; }
.icon-file   { color: alpha(@theme_fg_color, 0.60); }
.pane-active .file-table listview > row:selected .icon-parent,
.pane-active .file-table listview > row:selected .icon-folder,
.pane-active .file-table listview > row:selected .icon-image,
.pane-active .file-table listview > row:selected .icon-video,
.pane-active .file-table listview > row:selected .icon-file {
    color: @theme_selected_fg_color;
}
.mono-cell {
    font-family: monospace;
    font-size: 11.5px;
    opacity: 0.80;
}
.pane-active .file-table listview > row:selected .mono-cell {
    opacity: 1.0;
}
.pane-status-bar {
    background-color: alpha(@theme_fg_color, 0.05);
    border-top: 1px solid alpha(@borders, 0.7);
}
.pane-status-label {
    font-size: 11px;
    opacity: 0.78;
}
.preview-header-title {
    font-weight: 600;
    font-size: 12px;
}
.preview-close-btn {
    padding: 0 6px;
    min-height: 22px;
    min-width: 22px;
}
.preview-image-box {
    background-color: @theme_base_color;
    border: 1px solid alpha(@borders, 0.85);
    border-radius: 6px;
}
.preview-file-title {
    font-weight: 600;
    font-size: 13px;
}
.preview-meta {
    font-family: monospace;
    font-size: 11px;
    opacity: 0.82;
}
.progress-strip {
    padding: 2px 0;
}
.fkey-btn {
    font-weight: 500;
    font-size: 12px;
    min-height: 30px;
}
.dialog-heading {
    font-weight: 700;
    font-size: 14.5px;
}
"""


class FrameCommanderApp(Gtk.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        GLib.set_application_name(APP_NAME)
        GLib.set_prgname("frame-commander")
        self._window: Optional[MainWindow] = None

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        self._install_css()
        self._register_local_icons()
        self._register_actions()

    def do_activate(self) -> None:
        if self._window is None:
            self._window = MainWindow(self)
            self._window.set_icon_name("frame-commander")
        self._window.present()

    def do_shutdown(self) -> None:
        if self._window is not None:
            self._window.stop_polling()
        adb_client.shutdown_adb_server()
        Gtk.Application.do_shutdown(self)

    def _install_css(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_string(APP_CSS)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def _register_local_icons(self) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            return
        theme = Gtk.IconTheme.get_for_display(display)
        pkg_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for candidate in (
            os.path.join(pkg_root, "icons"),
            os.path.expanduser("~/.local/share/icons"),
        ):
            if os.path.isdir(candidate):
                theme.add_search_path(candidate)

    def _register_actions(self) -> None:
        specs = [
            ("quit", ["<Primary>q"], lambda: self.quit()),
            ("about", [], lambda: self._window and self._window.show_about_dialog()),
            ("refresh", ["<Primary>r"], lambda: self._window and self._window.refresh_all()),
            ("connect_wifi", ["<Primary>k"], lambda: self._window and self._window.connect_wifi_action()),
            ("enable_persistent_wifi", [], lambda: self._window and self._window.enable_persistent_wifi_action()),
            ("disconnect_wifi", [], lambda: self._window and self._window.disconnect_wifi_action()),
            ("sync_gallery", ["<Primary>s"], lambda: self._window and self._window.sync_gallery_action()),
            ("sleep_screen", [], lambda: self._window and self._window.sleep_screen_action()),
            ("wake_screen", [], lambda: self._window and self._window.wake_screen_action()),
            ("power", [], lambda: self._window and self._window.power_menu_action()),
            ("toggle_preview", ["<Primary>p"], lambda: self._window and self._window.toggle_preview_action()),
            ("set_ffmpeg", [], lambda: self._window and self._window.choose_ffmpeg_path_action()),
            ("set_adb", [], lambda: self._window and self._window.choose_adb_path_action()),
            ("copy", [], lambda: self._window and self._window.copy_action()),
            ("move", [], lambda: self._window and self._window.move_action()),
            ("new_folder", ["<Primary>n"], lambda: self._window and self._window.new_folder_action()),
            ("rename", [], lambda: self._window and self._window.rename_action()),
            ("delete", ["<Primary>BackSpace"], lambda: self._window and self._window.delete_action()),
        ]
        for name, accels, handler in specs:
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", lambda _a, _p, fn=handler: fn())
            self.add_action(act)
            if accels:
                self.set_accels_for_action(f"app.{name}", accels)


def main(argv: Optional[list[str]] = None) -> int:
    app = FrameCommanderApp()
    return app.run(argv if argv is not None else sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())

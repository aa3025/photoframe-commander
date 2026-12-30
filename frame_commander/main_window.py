"""Main application window for FrameCommander (GTK 4)."""

from __future__ import annotations

import os
import shutil
import threading
import time
from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import APP_NAME, __version__
from .adb_client import adb_client
from .file_pane import FilePane
from .models import DeviceInfo, FileEntry, Formatters, PaneSide, StorageKind
from .preview_panel import PreviewPanel
from .video_transcoder import TranscodeCancelledError, video_transcoder


class MainWindow(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application) -> None:
        super().__init__(application=app, title="FrameCommander — PF1001 Photo Frame File Manager")
        self.set_default_size(1280, 760)
        self.set_size_request(860, 520)

        home = os.path.expanduser("~")
        pictures = os.path.join(home, "Pictures")
        initial_local = pictures if os.path.isdir(pictures) else home

        self._local_pane = FilePane(side=PaneSide.LOCAL, initial_path=initial_local)
        self._frame_pane = FilePane(side=PaneSide.FRAME, initial_path="/sdcard/Pictures")
        self._preview_panel = PreviewPanel(on_close=lambda: self.set_preview_visible(False))

        self._local_pane.delegate = self
        self._frame_pane.delegate = self

        self._active_side: PaneSide = PaneSide.LOCAL
        self._connected_device: Optional[DeviceInfo] = None
        self._is_preview_visible: bool = False
        self._is_transferring: bool = False
        self._cancel_requested: bool = False
        self._pulse_source_id: Optional[int] = None
        self._poll_source_id: Optional[int] = None
        self._initial_split_done: bool = False

        self._build_ui()
        self._update_active_pane_state()
        self._local_pane.reload()
        self._poll_device(initial_load=True)

        self._poll_source_id = GLib.timeout_add_seconds(4, self._on_poll_timer)
        self.connect("close-request", self._on_close_request)
        self.connect("map", self._on_window_mapped)

    def stop_polling(self) -> None:
        if self._poll_source_id is not None:
            GLib.source_remove(self._poll_source_id)
            self._poll_source_id = None

    def _on_close_request(self, _win: Gtk.Window) -> bool:
        self.stop_polling()
        self._stop_progress_pulse()
        video_transcoder.cancel_active_transcode()
        return False

    def _on_window_mapped(self, _win: Gtk.Window) -> None:
        if not self._initial_split_done:
            self._initial_split_done = True
            GLib.idle_add(self._set_initial_pane_split)

    def _set_initial_pane_split(self) -> bool:
        w = self._panes_paned.get_width()
        if w > 200:
            self._panes_paned.set_position(w // 2)
        else:
            self._panes_paned.set_position(640)
        self._local_pane.focus_table()
        return False

    # MARK: - UI Construction

    def _build_ui(self) -> None:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        # 1. Classic top menu bar
        menu_bar = Gtk.PopoverMenuBar.new_from_model(self._build_menu_model())
        menu_bar.add_css_class("top-menubar")
        root.append(menu_bar)

        # 2. Top toolbar
        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        toolbar.add_css_class("top-toolbar")
        toolbar.set_margin_top(4)
        toolbar.set_margin_bottom(4)
        toolbar.set_margin_start(10)
        toolbar.set_margin_end(10)

        self._device_dot = Gtk.Label(label="●")
        self._device_dot.add_css_class("status-dot")
        self._device_dot.add_css_class("dot-orange")

        self._device_status_label = Gtk.Label(label="Checking USB photo frame…")
        self._device_status_label.set_xalign(0.0)
        self._device_status_label.set_hexpand(True)
        self._device_status_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self._device_status_label.add_css_class("device-status-label")

        self._resize_check = Gtk.CheckButton(label="Resize photos (1280×800)")
        self._resize_check.set_tooltip_text(
            "When copying Linux → Frame, center-crops to 16:10 (landscape) or 10:16 (portrait), "
            "scales to exact 1280×800 or 800×1280, and converts all non-.jpg "
            "formats (HEIC, JPEG, PNG, WebP, TIFF, etc.) to .jpg at 95% quality."
        )

        self._sharpen_check = Gtk.CheckButton(label="Sharpen")
        self._sharpen_check.set_tooltip_text(
            "When copying Linux → Frame, applies subtle luminance sharpening to photos "
            "(works with or without Resize photos)."
        )

        self._transcode_check = Gtk.CheckButton(label="Transcode videos (H.264)")
        self._transcode_check.set_tooltip_text(
            "When copying Linux → Frame, transcodes videos via ffmpeg to PF1001-compatible "
            "H.264/AAC MP4 (max 1280×800) with live progress."
        )
        self._transcode_check.connect("toggled", self._on_transcode_toggled)

        self._hidden_check = Gtk.CheckButton(label="Hidden")
        self._hidden_check.connect("toggled", self._on_hidden_toggled)

        self._preview_btn = Gtk.Button(label="Preview (F3)")
        self._preview_btn.connect("clicked", lambda _b: self.toggle_preview_action())

        self._wifi_btn = Gtk.Button(label="Wi-Fi…")
        self._wifi_btn.set_tooltip_text(
            "Connect to the photo frame over Wi-Fi ADB (port 5555) or auto-scan your local network."
        )
        self._wifi_btn.connect("clicked", lambda _b: self.connect_wifi_action())

        self._sync_btn = Gtk.Button(label="Sync Gallery")
        self._sync_btn.set_tooltip_text(
            "Prune deleted photos/thumbnails from AiMor's database and reload the frame slideshow."
        )
        self._sync_btn.connect("clicked", lambda _b: self.sync_gallery_action())

        self._power_btn = Gtk.Button()
        power_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        power_content.append(Gtk.Image.new_from_icon_name("system-shutdown-symbolic"))
        power_content.append(Gtk.Label(label="Power…"))
        self._power_btn.set_child(power_content)
        self._power_btn.set_tooltip_text("Sleep/wake the display, reboot, or gracefully power off the connected photo frame.")
        self._power_btn.connect("clicked", lambda _b: self.power_menu_action())

        self._refresh_btn = Gtk.Button(label="Refresh (Ctrl+R)")
        self._refresh_btn.connect("clicked", lambda _b: self.refresh_all())

        for w in (
            self._device_dot,
            self._device_status_label,
            self._resize_check,
            self._sharpen_check,
            self._transcode_check,
            self._hidden_check,
            self._preview_btn,
            self._wifi_btn,
            self._sync_btn,
            self._power_btn,
            self._refresh_btn,
        ):
            toolbar.append(w)

        root.append(toolbar)
        root.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        # 3. Split Views (Left Local | Right Frame) + Collapsible Preview
        self._panes_paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self._panes_paned.set_start_child(self._local_pane)
        self._panes_paned.set_end_child(self._frame_pane)
        self._panes_paned.set_resize_start_child(True)
        self._panes_paned.set_resize_end_child(True)
        self._panes_paned.set_shrink_start_child(False)
        self._panes_paned.set_shrink_end_child(False)
        self._panes_paned.set_vexpand(True)
        self._panes_paned.set_hexpand(True)

        self._main_paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self._main_paned.set_start_child(self._panes_paned)
        self._main_paned.set_end_child(self._preview_panel)
        self._main_paned.set_resize_start_child(True)
        self._main_paned.set_resize_end_child(False)
        self._main_paned.set_shrink_start_child(False)
        self._main_paned.set_shrink_end_child(False)
        self._main_paned.set_vexpand(True)
        self._main_paned.set_hexpand(True)
        self._preview_panel.set_visible(False)

        root.append(self._main_paned)

        # 4. Transfer Progress Bar (hidden when idle)
        self._progress_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._progress_box.add_css_class("progress-strip")
        self._progress_box.set_margin_start(10)
        self._progress_box.set_margin_end(10)
        self._progress_box.set_margin_top(4)
        self._progress_box.set_margin_bottom(4)
        self._progress_box.set_visible(False)

        self._progress_label = Gtk.Label(label="")
        self._progress_label.set_xalign(0.0)
        self._progress_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self._progress_label.set_size_request(260, -1)

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_hexpand(True)
        self._progress_bar.set_valign(Gtk.Align.CENTER)

        self._cancel_btn = Gtk.Button(label="Cancel")
        self._cancel_btn.connect("clicked", self._on_cancel_clicked)

        self._progress_box.append(self._progress_label)
        self._progress_box.append(self._progress_bar)
        self._progress_box.append(self._cancel_btn)
        root.append(self._progress_box)

        root.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        # 5. Bottom Total Commander Function-Key Bar
        f_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        f_bar.set_homogeneous(True)
        f_bar.add_css_class("function-bar")
        f_bar.set_margin_top(6)
        f_bar.set_margin_bottom(6)
        f_bar.set_margin_start(8)
        f_bar.set_margin_end(8)

        self._f2_btn = Gtk.Button(label="F2 Rename")
        self._f3_btn = Gtk.Button(label="F3 Preview")
        self._f5_btn = Gtk.Button(label="F5 Copy → Frame")
        self._f6_btn = Gtk.Button(label="F6 Move → Frame")
        self._f7_btn = Gtk.Button(label="F7 New Folder")
        self._f8_btn = Gtk.Button(label="F8 Delete")

        for btn, f_key in (
            (self._f2_btn, 2),
            (self._f3_btn, 3),
            (self._f5_btn, 5),
            (self._f6_btn, 6),
            (self._f7_btn, 7),
            (self._f8_btn, 8),
        ):
            btn.add_css_class("fkey-btn")
            btn.connect("clicked", lambda _b, k=f_key: self._handle_function_key(k))
            f_bar.append(btn)

        root.append(f_bar)
        self.set_child(root)

    def _build_menu_model(self) -> Gio.Menu:
        menubar = Gio.Menu.new()

        # File menu
        file_menu = Gio.Menu.new()
        file_menu.append("About FrameCommander", "app.about")
        file_menu.append("Quit", "app.quit")
        menubar.append_submenu("File", file_menu)

        # Commands menu
        cmd_menu = Gio.Menu.new()
        sec1 = Gio.Menu.new()
        sec1.append("Refresh Both Panes", "app.refresh")
        sec1.append("Connect via Wi-Fi…", "app.connect_wifi")
        sec1.append("Enable Persistent Wi-Fi ADB (USB)", "app.enable_persistent_wifi")
        sec1.append("Disconnect Wi-Fi ADB", "app.disconnect_wifi")
        sec1.append("Sync Frame Gallery", "app.sync_gallery")
        sec1.append("Sleep Frame Screen", "app.sleep_screen")
        sec1.append("Wake Frame Screen", "app.wake_screen")
        sec1.append("Power / Sleep Control…", "app.power")
        sec1.append("Toggle Photo Preview", "app.toggle_preview")
        sec1.append("Set FFmpeg Executable…", "app.set_ffmpeg")
        sec1.append("Set ADB Executable…", "app.set_adb")
        cmd_menu.append_section(None, sec1)

        sec2 = Gio.Menu.new()
        sec2.append("Copy Selected (F5)", "app.copy")
        sec2.append("Move Selected (F6)", "app.move")
        sec2.append("New Folder… (F7)", "app.new_folder")
        sec2.append("Rename… (F2)", "app.rename")
        sec2.append("Delete… (F8)", "app.delete")
        cmd_menu.append_section(None, sec2)

        menubar.append_submenu("Commands", cmd_menu)
        return menubar

    # MARK: - Active Pane Helpers

    @property
    def _active_pane(self) -> FilePane:
        return self._local_pane if self._active_side is PaneSide.LOCAL else self._frame_pane

    @property
    def _inactive_pane(self) -> FilePane:
        return self._frame_pane if self._active_side is PaneSide.LOCAL else self._local_pane

    def _update_active_pane_state(self) -> None:
        self._local_pane.set_active(self._active_side is PaneSide.LOCAL)
        self._frame_pane.set_active(self._active_side is PaneSide.FRAME)
        arrow = "→ Frame" if self._active_side is PaneSide.LOCAL else "← Linux"
        self._f5_btn.set_label(f"F5 Copy {arrow}")
        self._f6_btn.set_label(f"F6 Move {arrow}")

    def _set_dot_color(self, color_cls: str) -> None:
        for cls in ("dot-green", "dot-orange", "dot-red"):
            self._device_dot.remove_css_class(cls)
        self._device_dot.add_css_class(color_cls)

    def _set_controls_enabled(self, enabled: bool) -> None:
        for btn in (
            self._f2_btn,
            self._f3_btn,
            self._f5_btn,
            self._f6_btn,
            self._f7_btn,
            self._f8_btn,
            self._wifi_btn,
            self._sync_btn,
            self._power_btn,
            self._refresh_btn,
        ):
            btn.set_sensitive(enabled)

    def _start_progress_pulse(self) -> None:
        if self._pulse_source_id is None:
            self._pulse_source_id = GLib.timeout_add(90, self._on_pulse_tick)

    def _stop_progress_pulse(self) -> None:
        if self._pulse_source_id is not None:
            GLib.source_remove(self._pulse_source_id)
            self._pulse_source_id = None

    def _on_pulse_tick(self) -> bool:
        self._progress_bar.pulse()
        return True

    def _begin_indeterminate_task(self, message: str, cancellable: bool = False) -> None:
        self._is_transferring = True
        self._progress_box.set_visible(True)
        self._progress_label.set_text(message)
        self._cancel_btn.set_visible(cancellable)
        self._start_progress_pulse()
        self._set_controls_enabled(False)

    def _end_progress_task(self) -> None:
        self._stop_progress_pulse()
        self._progress_bar.set_fraction(0.0)
        self._progress_box.set_visible(False)
        self._cancel_btn.set_visible(True)
        self._is_transferring = False
        self._set_controls_enabled(True)

    # MARK: - Device Detection

    def _on_poll_timer(self) -> bool:
        self._poll_device(initial_load=False)
        return True

    def _poll_device(self, initial_load: bool) -> None:
        if self._is_transferring:
            return

        def _worker() -> None:
            try:
                device = adb_client.detect_device()
                storages = (
                    adb_client.list_storages(serial=device.serial, use_sm=initial_load)
                    if device
                    else []
                )
                GLib.idle_add(self._apply_device_poll, device, storages, None, initial_load)
            except Exception as exc:
                GLib.idle_add(self._apply_device_poll, None, [], str(exc), initial_load)

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_device_poll(
        self,
        device: Optional[DeviceInfo],
        storages: list,
        error: Optional[str],
        initial_load: bool,
    ) -> bool:
        if error:
            self._set_dot_color("dot-red")
            self._device_status_label.set_text(error)
            if initial_load:
                self._frame_pane.reload()
            return False

        prev_serial = self._connected_device.serial if self._connected_device else None
        self._connected_device = device
        self._frame_pane.device_serial = device.serial if device else None

        if device:
            self._set_dot_color("dot-green")
            is_wifi = ":" in device.serial
            transport = "Wi-Fi" if is_wifi else "USB"
            if is_wifi:
                ip_part = device.serial.split(":", 1)[0]
                if ip_part:
                    adb_client.last_wifi_host = ip_part
            ver_str = f" Android {device.android_version}" if device.android_version else ""
            has_sd = any(
                s.kind in (StorageKind.EXTERNAL_SD, StorageKind.USB_DRIVE) and s.is_available
                for s in storages
            )
            sd_badge = " • SD" if has_sd else ""
            sleep_badge = " • Sleeping" if device.is_asleep else ""
            self._device_status_label.set_text(
                f"{device.model}{ver_str} ({transport}: {device.serial}){sd_badge}{sleep_badge}"
            )
            self._frame_pane.update_frame_storages(storages)
            if prev_serial != device.serial or initial_load:
                self._frame_pane.reload()
        else:
            self._set_dot_color("dot-red")
            self._device_status_label.set_text("Disconnected — plug USB or click Wi-Fi…")
            if prev_serial is not None or initial_load:
                self._frame_pane.reload()
        return False

    # MARK: - Toolbar & Menu Actions

    def refresh_all(self) -> None:
        self._local_pane.reload()
        self._poll_device(initial_load=True)

    def switch_pane_action(self) -> None:
        self._active_side = self._active_side.opposite
        self._update_active_pane_state()
        self._active_pane.focus_table()

    def toggle_preview_action(self) -> None:
        self.set_preview_visible(not self._is_preview_visible)

    def set_preview_visible(self, visible: bool) -> None:
        self._is_preview_visible = visible
        self._preview_panel.set_visible(visible)
        if visible:
            total_w = self._main_paned.get_width()
            if total_w > 540:
                self._main_paned.set_position(total_w - 320)
            entry = self._active_pane.primary_selected_entry()
            if entry:
                self._preview_panel.preview(
                    entry,
                    self._active_side,
                    self._connected_device.serial if self._connected_device else None,
                )
            else:
                self._preview_panel.show_empty()

    def _on_hidden_toggled(self, check: Gtk.CheckButton) -> None:
        show = check.get_active()
        self._local_pane.show_hidden_files = show
        self._frame_pane.show_hidden_files = show
        self._local_pane.reload()
        self._frame_pane.reload()

    def _on_transcode_toggled(self, check: Gtk.CheckButton) -> None:
        if check.get_active():
            if not video_transcoder.find_ffmpeg_path():
                self._prompt_missing_ffmpeg(
                    on_picked=lambda path: None,
                    on_cancel=lambda: check.set_active(False),
                )

    def choose_ffmpeg_path_action(self) -> None:
        self._open_executable_dialog(
            title="Select ffmpeg Executable",
            initial_dir="/usr/bin",
            on_picked=self._on_ffmpeg_chosen,
        )

    def _on_ffmpeg_chosen(self, path: str) -> None:
        video_transcoder.saved_ffmpeg_path = path
        self._show_message("FFmpeg Configured", f"Using ffmpeg at:\n{path}")

    def choose_adb_path_action(self) -> None:
        self._open_executable_dialog(
            title="Select adb Executable",
            initial_dir="/usr/bin",
            on_picked=self._on_adb_chosen,
        )

    def _on_adb_chosen(self, path: str) -> None:
        adb_client.saved_adb_path = path
        self._show_message("ADB Configured", f"Using adb at:\n{path}")
        self._poll_device(initial_load=True)

    def _prompt_missing_ffmpeg(
        self,
        on_picked: Callable[[str], None],
        on_cancel: Optional[Callable[[], None]] = None,
    ) -> None:
        def _choice(idx: int) -> None:
            if idx == 0:
                self._open_executable_dialog(
                    title="Select ffmpeg Executable",
                    initial_dir="/usr/bin",
                    on_picked=lambda p: (
                        setattr(video_transcoder, "saved_ffmpeg_path", p),
                        on_picked(p),
                    ),
                    on_cancel=on_cancel,
                )
            elif on_cancel:
                on_cancel()

        self._show_choice_dialog(
            title="ffmpeg Not Found",
            body=(
                "Could not find ffmpeg in /usr/bin, /usr/local/bin, or PATH.\n\n"
                "Please locate your ffmpeg executable to enable video transcoding."
            ),
            buttons=["Locate ffmpeg…", "Cancel"],
            on_response=_choice,
        )

    def _open_executable_dialog(
        self,
        title: str,
        initial_dir: str,
        on_picked: Callable[[str], None],
        on_cancel: Optional[Callable[[], None]] = None,
    ) -> None:
        dlg = Gtk.FileDialog.new()
        dlg.set_title(title)
        if os.path.isdir(initial_dir):
            dlg.set_initial_folder(Gio.File.new_for_path(initial_dir))

        def _done(source: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
            try:
                gfile = source.open_finish(res)
            except GLib.Error:
                if on_cancel:
                    on_cancel()
                return
            path = gfile.get_path() if gfile else None
            if not path:
                if on_cancel:
                    on_cancel()
                return
            if not (os.path.isfile(path) and os.access(path, os.X_OK)):
                self._show_error(f"The selected file is not executable:\n{path}")
                if on_cancel:
                    on_cancel()
                return
            on_picked(path)

        dlg.open(self, None, _done)

    # MARK: - Wi-Fi ADB Dialogs & Actions

    def connect_wifi_action(self) -> None:
        if self._is_transferring:
            return

        dlg = Gtk.Window(title="Connect to Photo Frame via Wi-Fi", transient_for=self, modal=True)
        dlg.set_resizable(False)
        dlg.set_default_size(460, -1)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(18)
        box.set_margin_bottom(16)
        box.set_margin_start(18)
        box.set_margin_end(18)

        heading = Gtk.Label(label="Connect to Photo Frame via Wi-Fi")
        heading.set_xalign(0.0)
        heading.add_css_class("dialog-heading")
        box.append(heading)

        info = Gtk.Label(
            label=(
                "Enter the frame's IP address (port 5555 is added automatically), "
                "or click Auto-Find to scan your local Wi-Fi subnets.\n\n"
                "First-time setup: Connect the frame via USB once and click "
                "\"Enable Persistent Wi-Fi (USB)\" to keep port 5555 enabled permanently "
                "across reboots (so you can power it from a wall charger)."
            )
        )
        info.set_xalign(0.0)
        info.set_wrap(True)
        info.set_max_width_chars(56)
        box.append(info)

        entry = Gtk.Entry()
        entry.set_placeholder_text("e.g. 10.42.0.155")
        if adb_client.last_wifi_host:
            entry.set_text(adb_client.last_wifi_host)
        box.append(entry)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_row.set_halign(Gtk.Align.END)
        btn_row.set_margin_top(6)

        cancel_btn = Gtk.Button(label="Cancel")
        persist_btn = Gtk.Button(label="Enable Persistent Wi-Fi (USB)")
        autofind_btn = Gtk.Button(label="Auto-Find on Wi-Fi")
        connect_btn = Gtk.Button(label="Connect")
        connect_btn.add_css_class("suggested-action")

        def _do_connect(*_args) -> None:
            host = entry.get_text().strip()
            dlg.close()
            if host:
                self._connect_wifi_host(host)

        cancel_btn.connect("clicked", lambda *_: dlg.close())
        persist_btn.connect("clicked", lambda *_: (dlg.close(), self.enable_persistent_wifi_action()))
        autofind_btn.connect("clicked", lambda *_: (dlg.close(), self._auto_find_wifi_frame()))
        connect_btn.connect("clicked", _do_connect)
        entry.connect("activate", _do_connect)

        btn_row.append(cancel_btn)
        btn_row.append(persist_btn)
        btn_row.append(autofind_btn)
        btn_row.append(connect_btn)
        box.append(btn_row)

        self._bind_escape_close(dlg)
        dlg.set_child(box)
        dlg.present()
        entry.grab_focus()

    def enable_persistent_wifi_action(self) -> None:
        if self._is_transferring:
            return
        self._begin_indeterminate_task("Enabling persistent Wi-Fi ADB (port 5555) over USB…")

        def _worker() -> None:
            try:
                _ip, details = adb_client.enable_persistent_wifi_adb()
                GLib.idle_add(self._on_persistent_wifi_done, details, None)
            except Exception as exc:
                GLib.idle_add(self._on_persistent_wifi_done, None, str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_persistent_wifi_done(self, details: Optional[str], error: Optional[str]) -> bool:
        self._end_progress_task()
        if error:
            self._show_error(error)
        else:
            self._poll_device(initial_load=True)
            self._show_message("Persistent Wi-Fi ADB Enabled", details or "Enabled successfully.")
        return False

    def disconnect_wifi_action(self) -> None:
        if self._is_transferring:
            return

        def _worker() -> None:
            adb_client.disconnect_wifi()
            GLib.idle_add(lambda: (self._poll_device(initial_load=True), False)[1])

        threading.Thread(target=_worker, daemon=True).start()

    def _connect_wifi_host(self, host: str) -> None:
        self._begin_indeterminate_task(f"Connecting to {host} over Wi-Fi…")

        def _worker() -> None:
            try:
                adb_client.connect_wifi(host)
                GLib.idle_add(self._on_wifi_connect_done, None)
            except Exception as exc:
                GLib.idle_add(self._on_wifi_connect_done, str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_wifi_connect_done(self, error: Optional[str]) -> bool:
        self._end_progress_task()
        if error:
            self._show_error(error)
        else:
            self._poll_device(initial_load=True)
        return False

    def _auto_find_wifi_frame(self) -> None:
        subnets = adb_client.local_private_subnets()
        subnet_desc = ", ".join(f"{s}.x" for s in subnets) if subnets else "local network"
        self._begin_indeterminate_task(f"Scanning {subnet_desc} for ADB port 5555…")

        def _worker() -> None:
            hosts = adb_client.scan_for_wifi_frames(port=5555)
            if not hosts:
                GLib.idle_add(
                    self._on_wifi_connect_done,
                    f"No photo frame found listening on port 5555 across {subnet_desc}.\n\n"
                    "Make sure the frame is powered on and connected to the same Wi-Fi network.",
                )
                return

            last_err: Optional[str] = None
            for ip in hosts:
                try:
                    adb_client.connect_wifi(ip)
                    GLib.idle_add(self._on_wifi_connect_done, None)
                    return
                except Exception as exc:
                    last_err = str(exc)

            GLib.idle_add(
                self._on_wifi_connect_done,
                last_err or f"Found {', '.join(hosts)} but ADB connection failed.",
            )

        threading.Thread(target=_worker, daemon=True).start()

    # MARK: - Gallery Sync & Power Control

    def sync_gallery_action(self) -> None:
        if self._is_transferring:
            return
        if not self._connected_device:
            self._show_error("No photo frame connected.")
            return
        serial = self._connected_device.serial
        self._begin_indeterminate_task("Syncing AiMor gallery & reloading frame slideshow…")

        def _worker() -> None:
            adb_client.sync_aimor_gallery(serial)
            GLib.idle_add(self._on_sync_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_sync_done(self) -> bool:
        self._end_progress_task()
        self._frame_pane.reload()
        return False

    def sleep_screen_action(self) -> None:
        if self._is_transferring:
            return
        device = self._connected_device
        if not device:
            self._show_error("No photo frame connected.")
            return
        self._execute_screen_power(device.serial, sleep=True)

    def wake_screen_action(self) -> None:
        if self._is_transferring:
            return
        device = self._connected_device
        if not device:
            self._show_error("No photo frame connected.")
            return
        self._execute_screen_power(device.serial, sleep=False)

    def _execute_screen_power(self, serial: str, sleep: bool) -> None:
        self._begin_indeterminate_task(
            "Putting frame screen to sleep…" if sleep else "Waking frame screen…"
        )

        def _worker() -> None:
            try:
                if sleep:
                    adb_client.sleep_screen(serial)
                else:
                    adb_client.wake_screen(serial)
                GLib.idle_add(self._on_screen_power_done, None)
            except Exception as exc:
                GLib.idle_add(self._on_screen_power_done, str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_screen_power_done(self, error: Optional[str]) -> bool:
        self._end_progress_task()
        if error:
            self._show_error(error)
        else:
            self._poll_device(initial_load=False)
        return False

    def power_menu_action(self) -> None:
        if self._is_transferring:
            return
        device = self._connected_device
        if not device:
            self._show_error("No photo frame connected.")
            return

        screen_btn = "Wake Screen" if device.is_asleep else "Sleep Screen"
        state_desc = "currently asleep (Wi-Fi active)" if device.is_asleep else "currently awake"

        def _choice(idx: int) -> None:
            if idx == 0:
                self._execute_screen_power(device.serial, sleep=not device.is_asleep)
            elif idx == 1:
                self._execute_power_command(device.serial, reboot=True)
            elif idx == 2:
                self._execute_power_command(device.serial, reboot=False)

        self._show_choice_dialog(
            title=f"Power Control — {device.model}",
            body=(
                f"Frame ({device.serial}) is {state_desc}.\n\n"
                "Sleep turns the display off while keeping Wi-Fi active so you can wake it remotely later."
            ),
            buttons=[screen_btn, "Reboot", "Power Off", "Cancel"],
            destructive_index=2,
            on_response=_choice,
        )

    def _execute_power_command(self, serial: str, reboot: bool) -> None:
        self._begin_indeterminate_task("Rebooting photo frame…" if reboot else "Powering off photo frame…")

        def _worker() -> None:
            try:
                if reboot:
                    adb_client.reboot(serial)
                else:
                    adb_client.power_off(serial)
                if ":" in serial:
                    adb_client.disconnect_wifi()
                GLib.idle_add(self._on_power_done, reboot, None)
            except Exception as exc:
                GLib.idle_add(self._on_power_done, reboot, str(exc))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_power_done(self, reboot: bool, error: Optional[str]) -> bool:
        self._end_progress_task()
        if error:
            self._show_error(error)
        else:
            self._connected_device = None
            self._frame_pane.device_serial = None
            self._set_dot_color("dot-orange")
            self._device_status_label.set_text("Frame rebooting…" if reboot else "Frame powered off")
            self._frame_pane.reload()
        return False

    # MARK: - Commander Operations (F2, F3, F5, F6, F7, F8)

    def copy_action(self) -> None:
        self._perform_transfer(move=False)

    def move_action(self) -> None:
        self._perform_transfer(move=True)

    def new_folder_action(self) -> None:
        self._perform_new_folder()

    def rename_action(self) -> None:
        self._perform_rename()

    def delete_action(self) -> None:
        self._perform_delete()

    def _handle_function_key(self, f_key: int) -> None:
        if f_key == 2:
            self._perform_rename()
        elif f_key == 3:
            if not self._is_preview_visible:
                self.set_preview_visible(True)
            else:
                entry = self._active_pane.primary_selected_entry()
                if entry:
                    self._preview_panel.preview(
                        entry,
                        self._active_side,
                        self._connected_device.serial if self._connected_device else None,
                    )
        elif f_key == 5:
            self._perform_transfer(move=False)
        elif f_key == 6:
            self._perform_transfer(move=True)
        elif f_key == 7:
            self._perform_new_folder()
        elif f_key == 8:
            self._perform_delete()

    def _on_cancel_clicked(self, _btn: Gtk.Button) -> None:
        self._cancel_requested = True
        video_transcoder.cancel_active_transcode()
        self._progress_label.set_text("Cancelling…")

    def _perform_transfer(self, move: bool) -> None:
        if self._is_transferring:
            return
        items = self._active_pane.selected_entries(excluding_parent=True)
        if not items:
            self.get_display().beep()
            return
        if not self._connected_device:
            self._show_error("No photo frame connected over USB or Wi-Fi.")
            return

        serial = self._connected_device.serial
        source_side = self._active_side
        dest_path = self._inactive_pane.current_path
        resize = source_side is PaneSide.LOCAL and self._resize_check.get_active()
        sharpen = source_side is PaneSide.LOCAL and self._sharpen_check.get_active()
        transcode = source_side is PaneSide.LOCAL and self._transcode_check.get_active()

        def _continue_with_ffmpeg(ffmpeg_path: Optional[str]) -> None:
            verb = "Move" if move else "Copy"
            dest_label = f"Frame: {dest_path}" if source_side is PaneSide.LOCAL else f"Linux: {dest_path}"
            notes: list[str] = []
            if resize and sharpen:
                notes.append("• Photos will be center-cropped, resized to 1280×800 (or 800×1280), sharpened, and saved as .jpg (95%).")
            elif resize:
                notes.append("• Photos will be center-cropped, resized to 1280×800 (or 800×1280), and saved as .jpg (95%).")
            elif sharpen:
                notes.append("• Photos will be sharpened and saved as .jpg (95%).")
            if transcode:
                notes.append("• Videos will be transcoded with ffmpeg to H.264/AAC MP4 (max 1280×800).")
            note_text = ("\n\n" + "\n".join(notes)) if notes else ""

            def _confirmed(idx: int) -> None:
                if idx == 0:
                    self._execute_transfer(
                        items=items,
                        source_side=source_side,
                        dest_path=dest_path,
                        serial=serial,
                        move=move,
                        resize=resize,
                        sharpen=sharpen,
                        transcode=transcode,
                        ffmpeg_path=ffmpeg_path,
                    )

            self._show_choice_dialog(
                title=f"{verb} {len(items)} item(s)?",
                body=f"Destination: {dest_label}{note_text}",
                buttons=[verb, "Cancel"],
                on_response=_confirmed,
            )

        if transcode and any(it.is_video or it.is_directory for it in items):
            found = video_transcoder.find_ffmpeg_path()
            if found:
                _continue_with_ffmpeg(found)
            else:
                self._prompt_missing_ffmpeg(on_picked=_continue_with_ffmpeg)
        else:
            _continue_with_ffmpeg(video_transcoder.find_ffmpeg_path())

    def _execute_transfer(
        self,
        items: list[FileEntry],
        source_side: PaneSide,
        dest_path: str,
        serial: str,
        move: bool,
        resize: bool,
        sharpen: bool = False,
        transcode: bool = False,
        ffmpeg_path: Optional[str] = None,
    ) -> None:
        self._is_transferring = True
        self._cancel_requested = False
        self._progress_box.set_visible(True)
        self._cancel_btn.set_visible(True)
        self._stop_progress_pulse()
        self._progress_bar.set_fraction(0.0)
        self._progress_label.set_text("Starting…")
        self._set_controls_enabled(False)

        def _worker() -> None:
            errors: list[str] = []
            pushed_any_video = False
            verb = "Moving" if move else "Copying"

            total_files = len(items)
            if source_side is PaneSide.LOCAL:
                GLib.idle_add(
                    self._update_transfer_progress,
                    f"Counting files in {len(items)} item(s)…",
                    None,
                )
                total_files = adb_client.count_local_files([it.path for it in items])

            denom = float(max(1, total_files))
            completed_files = 0

            def _on_file_event(
                phase: str,
                file_name: str,
                action: Optional[str],
                sub_frac: Optional[float],
            ) -> None:
                nonlocal completed_files
                if phase == "preparing":
                    current = min(completed_files + 1, max(1, total_files))
                    pct_text = f" — {int(round(sub_frac * 100))}%" if sub_frac is not None else ""
                    frac = (completed_files + (sub_frac or 0.0) * 0.75) / denom
                    GLib.idle_add(
                        self._update_transfer_progress,
                        f"{action or 'Processing'} ({current}/{total_files}): {file_name}{pct_text}",
                        frac,
                    )
                elif phase == "uploading":
                    current = min(completed_files + 1, max(1, total_files))
                    frac = (completed_files + 0.5) / denom
                    GLib.idle_add(
                        self._update_transfer_progress,
                        f"{verb} ({current}/{total_files}): {file_name}",
                        frac,
                    )
                elif phase == "finished":
                    completed_files += 1
                    done = completed_files
                    frac = done / denom
                    GLib.idle_add(
                        self._update_transfer_progress,
                        f"{verb} ({done}/{total_files}): {file_name}",
                        frac,
                    )

            for idx, item in enumerate(items):
                if self._cancel_requested:
                    break
                if item.is_video or item.is_directory:
                    pushed_any_video = True

                if source_side is not PaneSide.LOCAL or total_files == 0:
                    GLib.idle_add(
                        self._update_transfer_progress,
                        f"{verb} ({idx + 1}/{len(items)}): {item.name}",
                        idx / float(max(1, len(items))),
                    )

                try:
                    if source_side is PaneSide.LOCAL:
                        adb_client.push(
                            serial=serial,
                            local_path=item.path,
                            remote_dir=dest_path,
                            resize_images=resize,
                            sharpen_images=sharpen,
                            transcode_videos=transcode,
                            ffmpeg_path=ffmpeg_path,
                            is_cancelled=lambda: self._cancel_requested,
                            on_file_event=_on_file_event,
                        )
                        if move:
                            self._trash_or_remove_local(item.path)
                    else:
                        adb_client.pull(serial=serial, remote_path=item.path, local_dir=dest_path)
                        if move:
                            adb_client.delete(serial=serial, remote_path=item.path)
                except TranscodeCancelledError:
                    break
                except Exception as exc:
                    errors.append(f"{item.name}: {exc}")

            if source_side is PaneSide.LOCAL or move:
                GLib.idle_add(self._update_transfer_progress, "Syncing frame gallery…", None)
                time.sleep(2.0 if pushed_any_video else 0.8)
                adb_client.sync_aimor_gallery(serial)

            GLib.idle_add(self._on_transfer_finished, errors)

        threading.Thread(target=_worker, daemon=True).start()

    def _update_transfer_progress(self, text: str, fraction: Optional[float]) -> bool:
        self._progress_label.set_text(text)
        if fraction is None:
            self._start_progress_pulse()
        else:
            self._stop_progress_pulse()
            self._progress_bar.set_fraction(max(0.0, min(1.0, fraction)))
        return False

    def _on_transfer_finished(self, errors: list[str]) -> bool:
        self._end_progress_task()
        self._local_pane.reload()
        self._frame_pane.reload()
        if errors:
            self._show_error("Some items failed:\n\n" + "\n".join(errors[:8]))
        return False

    def _perform_new_folder(self) -> None:
        if self._is_transferring:
            return
        side = self._active_side
        if side is PaneSide.FRAME and not self._connected_device:
            self._show_error("No photo frame connected.")
            return

        current_path = self._active_pane.current_path
        side_label = "Linux" if side is PaneSide.LOCAL else "Frame"

        def _on_submit(name: str) -> None:
            name = name.strip()
            if not name or "/" in name:
                self._show_error("Invalid folder name.")
                return
            target_path = Formatters.join_posix(current_path, name)
            if side is PaneSide.LOCAL:
                try:
                    os.makedirs(target_path, exist_ok=True)
                    self._local_pane.reload(select_item_named=name)
                except OSError as exc:
                    self._show_error(str(exc))
            elif self._connected_device:
                serial = self._connected_device.serial

                def _worker() -> None:
                    try:
                        adb_client.mkdir(serial, target_path)
                        GLib.idle_add(lambda: (self._frame_pane.reload(select_item_named=name), False)[1])
                    except Exception as exc:
                        GLib.idle_add(lambda e=str(exc): (self._show_error(e), False)[1])

                threading.Thread(target=_worker, daemon=True).start()

        self._show_input_dialog(
            title="New Folder",
            body=f"Create folder in {side_label}: {current_path}",
            placeholder="Folder name",
            initial_value="",
            ok_label="Create",
            on_submit=_on_submit,
        )

    def _perform_rename(self) -> None:
        if self._is_transferring:
            return
        sel = self._active_pane.selected_entries(excluding_parent=True)
        if len(sel) != 1:
            self.get_display().beep()
            return
        item = sel[0]
        side = self._active_side
        if side is PaneSide.FRAME and not self._connected_device:
            self._show_error("No photo frame connected.")
            return

        current_path = self._active_pane.current_path

        def _on_submit(new_name: str) -> None:
            new_name = new_name.strip()
            if not new_name or "/" in new_name or new_name == item.name:
                return
            new_path = Formatters.join_posix(current_path, new_name)
            if side is PaneSide.LOCAL:
                try:
                    os.rename(item.path, new_path)
                    self._local_pane.reload(select_item_named=new_name)
                except OSError as exc:
                    self._show_error(str(exc))
            elif self._connected_device:
                serial = self._connected_device.serial

                def _worker() -> None:
                    try:
                        adb_client.rename(serial, item.path, new_path)
                        adb_client.sync_aimor_gallery(serial)
                        GLib.idle_add(lambda: (self._frame_pane.reload(select_item_named=new_name), False)[1])
                    except Exception as exc:
                        GLib.idle_add(lambda e=str(exc): (self._show_error(e), False)[1])

                threading.Thread(target=_worker, daemon=True).start()

        self._show_input_dialog(
            title="Rename",
            body=f'Enter a new name for "{item.name}":',
            placeholder="New name",
            initial_value=item.name,
            ok_label="Rename",
            on_submit=_on_submit,
        )

    def _perform_delete(self) -> None:
        if self._is_transferring:
            return
        items = self._active_pane.selected_entries(excluding_parent=True)
        if not items:
            self.get_display().beep()
            return
        side = self._active_side
        if side is PaneSide.FRAME and not self._connected_device:
            self._show_error("No photo frame connected.")
            return

        preview_list = "\n".join(it.name for it in items[:5])
        if len(items) > 5:
            preview_list += f"\n…and {len(items) - 5} more"

        if side is PaneSide.LOCAL:
            title = f"Move {len(items)} local item(s) to Trash?"
            body = preview_list
            ok_label = "Move to Trash"
        else:
            title = f"Permanently delete {len(items)} item(s) from Photo Frame?"
            body = f"This cannot be undone:\n{preview_list}"
            ok_label = "Delete"

        def _confirmed(idx: int) -> None:
            if idx != 0:
                return
            self._is_transferring = True
            self._progress_box.set_visible(True)
            self._cancel_btn.set_visible(False)
            self._stop_progress_pulse()
            self._progress_bar.set_fraction(0.0)
            self._set_controls_enabled(False)

            serial = self._connected_device.serial if self._connected_device else None
            pane = self._active_pane

            def _worker() -> None:
                errors: list[str] = []
                total = float(max(1, len(items)))
                for i, item in enumerate(items):
                    GLib.idle_add(
                        self._update_transfer_progress,
                        f"Deleting ({i + 1}/{len(items)}): {item.name}",
                        i / total,
                    )
                    try:
                        if side is PaneSide.LOCAL:
                            self._trash_or_remove_local(item.path)
                        elif serial:
                            adb_client.delete(serial, item.path)
                    except Exception as exc:
                        errors.append(f"{item.name}: {exc}")

                if side is PaneSide.FRAME and serial:
                    GLib.idle_add(self._update_transfer_progress, "Syncing frame gallery…", None)
                    adb_client.sync_aimor_gallery(serial)

                GLib.idle_add(self._on_delete_done, pane, errors)

            threading.Thread(target=_worker, daemon=True).start()

        self._show_choice_dialog(
            title=title,
            body=body,
            buttons=[ok_label, "Cancel"],
            destructive_index=0,
            on_response=_confirmed,
        )

    def _on_delete_done(self, pane: FilePane, errors: list[str]) -> bool:
        self._end_progress_task()
        pane.reload()
        if errors:
            self._show_error("Delete errors:\n" + "\n".join(errors))
        return False

    # MARK: - About Dialog

    def show_about_dialog(self) -> None:
        about = Gtk.AboutDialog(
            transient_for=self,
            modal=True,
            program_name=APP_NAME,
            version=__version__,
            comments=(
                "Dual-pane Total Commander-style file manager for Android-based digital photo frames "
                "(PF1001 / AEEZO Allwinner A33 running AiMor over USB or Wi-Fi ADB)."
            ),
            logo_icon_name="frame-commander",
        )
        about.present()

    # MARK: - FilePaneDelegate

    def file_pane_did_activate(self, pane: FilePane) -> None:
        if self._active_side is not pane.side:
            self._active_side = pane.side
            self._update_active_pane_state()

    def file_pane_did_request_switch_pane(self, _pane: FilePane) -> None:
        self.switch_pane_action()

    def file_pane_did_select_entry(self, pane: FilePane, entry: Optional[FileEntry]) -> None:
        if not self._is_preview_visible or pane.side is not self._active_side:
            return
        if entry:
            self._preview_panel.preview(
                entry,
                pane.side,
                self._connected_device.serial if self._connected_device else None,
            )
        else:
            self._preview_panel.show_empty()

    def file_pane_did_request_preview(self, pane: FilePane, entry: FileEntry) -> None:
        self._active_side = pane.side
        self._update_active_pane_state()
        if not self._is_preview_visible:
            self.set_preview_visible(True)
        self._preview_panel.preview(
            entry,
            pane.side,
            self._connected_device.serial if self._connected_device else None,
        )

    def file_pane_did_request_action(self, pane: FilePane, f_key: int) -> None:
        self._active_side = pane.side
        self._update_active_pane_state()
        self._handle_function_key(f_key)

    def file_pane_did_receive_file_drop(self, _pane: FilePane, paths: list[str]) -> None:
        if self._is_transferring or not self._connected_device:
            return
        serial = self._connected_device.serial
        entries: list[FileEntry] = []
        for p in paths:
            is_dir = os.path.isdir(p)
            try:
                size = 0 if is_dir else os.path.getsize(p)
            except OSError:
                size = 0
            entries.append(
                FileEntry(
                    name=os.path.basename(p.rstrip("/")),
                    path=p,
                    is_directory=is_dir,
                    size=size,
                    modified_timestamp=None,
                )
            )

        resize = self._resize_check.get_active()
        sharpen = self._sharpen_check.get_active()
        transcode = self._transcode_check.get_active()

        def _go(ffmpeg_path: Optional[str]) -> None:
            self._execute_transfer(
                items=entries,
                source_side=PaneSide.LOCAL,
                dest_path=self._frame_pane.current_path,
                serial=serial,
                move=False,
                resize=resize,
                sharpen=sharpen,
                transcode=transcode,
                ffmpeg_path=ffmpeg_path,
            )

        if transcode and any(e.is_video or e.is_directory for e in entries):
            found = video_transcoder.find_ffmpeg_path()
            if found:
                _go(found)
            else:
                self._prompt_missing_ffmpeg(on_picked=_go)
        else:
            _go(video_transcoder.find_ffmpeg_path())

    def file_pane_did_request_rescan_storages(self, _pane: FilePane) -> None:
        self._poll_device(initial_load=True)

    # MARK: - Reusable Modal Dialogs

    @staticmethod
    def _trash_or_remove_local(path: str) -> None:
        try:
            Gio.File.new_for_path(path).trash(None)
        except GLib.Error as err:
            if err.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_SUPPORTED):
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path)
                else:
                    os.unlink(path)
            else:
                raise

    @staticmethod
    def _bind_escape_close(win: Gtk.Window) -> None:
        ctrl = Gtk.EventControllerKey.new()
        ctrl.connect("key-pressed", lambda _c, kv, _kc, _st: (win.close(), True)[1] if kv == Gdk.KEY_Escape else False)
        win.add_controller(ctrl)

    def _show_error(self, message: str) -> None:
        self._show_message("FrameCommander", message)

    def _show_message(self, title: str, body: str) -> None:
        self._show_choice_dialog(title=title, body=body, buttons=["OK"], on_response=lambda _i: None)

    def _show_choice_dialog(
        self,
        title: str,
        body: str,
        buttons: list[str],
        on_response: Callable[[int], None],
        destructive_index: Optional[int] = None,
    ) -> None:
        dlg = Gtk.Window(title=title, transient_for=self, modal=True)
        dlg.set_resizable(False)
        dlg.set_default_size(400, -1)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(18)
        box.set_margin_bottom(16)
        box.set_margin_start(18)
        box.set_margin_end(18)

        heading = Gtk.Label(label=title)
        heading.set_xalign(0.0)
        heading.set_wrap(True)
        heading.add_css_class("dialog-heading")
        box.append(heading)

        if body:
            lbl = Gtk.Label(label=body)
            lbl.set_xalign(0.0)
            lbl.set_wrap(True)
            lbl.set_max_width_chars(56)
            box.append(lbl)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_row.set_halign(Gtk.Align.END)
        btn_row.set_margin_top(6)

        # Show secondary buttons left, primary button (index 0) on the right
        ordered_indices = list(reversed(range(len(buttons))))
        default_btn: Optional[Gtk.Button] = None
        for idx in ordered_indices:
            btn = Gtk.Button(label=buttons[idx])
            if idx == destructive_index:
                btn.add_css_class("destructive-action")
            elif idx == 0:
                btn.add_css_class("suggested-action")
            if idx == 0:
                default_btn = btn
            btn.connect("clicked", lambda _b, i=idx: (dlg.close(), on_response(i)))
            btn_row.append(btn)

        box.append(btn_row)
        self._bind_escape_close(dlg)
        dlg.set_child(box)
        dlg.present()
        if default_btn:
            default_btn.grab_focus()

    def _show_input_dialog(
        self,
        title: str,
        body: str,
        placeholder: str,
        initial_value: str,
        ok_label: str,
        on_submit: Callable[[str], None],
    ) -> None:
        dlg = Gtk.Window(title=title, transient_for=self, modal=True)
        dlg.set_resizable(False)
        dlg.set_default_size(400, -1)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(18)
        box.set_margin_bottom(16)
        box.set_margin_start(18)
        box.set_margin_end(18)

        heading = Gtk.Label(label=title)
        heading.set_xalign(0.0)
        heading.add_css_class("dialog-heading")
        box.append(heading)

        lbl = Gtk.Label(label=body)
        lbl.set_xalign(0.0)
        lbl.set_wrap(True)
        lbl.set_max_width_chars(54)
        box.append(lbl)

        entry = Gtk.Entry()
        entry.set_placeholder_text(placeholder)
        entry.set_text(initial_value)
        box.append(entry)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_row.set_halign(Gtk.Align.END)
        btn_row.set_margin_top(4)

        cancel_btn = Gtk.Button(label="Cancel")
        ok_btn = Gtk.Button(label=ok_label)
        ok_btn.add_css_class("suggested-action")

        def _submit(*_args) -> None:
            val = entry.get_text()
            dlg.close()
            on_submit(val)

        cancel_btn.connect("clicked", lambda *_: dlg.close())
        ok_btn.connect("clicked", _submit)
        entry.connect("activate", _submit)

        btn_row.append(cancel_btn)
        btn_row.append(ok_btn)
        box.append(btn_row)

        self._bind_escape_close(dlg)
        dlg.set_child(box)
        dlg.present()
        entry.grab_focus()
        if initial_value:
            entry.select_region(0, len(initial_value))

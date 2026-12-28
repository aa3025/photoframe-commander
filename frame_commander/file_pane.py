"""Dual-pane file browser widget (Local Linux filesystem or ADB Photo Frame)."""

from __future__ import annotations

import os
import re
import subprocess
import threading
from typing import Callable, Optional, Protocol

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, Gio, GLib, GObject, Graphene, Gtk, Pango  # noqa: E402

from .adb_client import adb_client
from .models import FileEntry, Formatters, FrameStorage, PaneSide, SortColumn, StorageKind


def _natural_sort_key(text: str) -> list:
    parts = re.split(r"(\d+)", text.casefold())
    return [int(p) if p.isdigit() else p for p in parts]


class FileRowItem(GObject.Object):
    """GObject wrapper around FileEntry for Gio.ListStore / Gtk.ColumnView."""

    def __init__(self, entry: FileEntry) -> None:
        super().__init__()
        self.entry = entry


class FilePaneDelegate(Protocol):
    def file_pane_did_activate(self, pane: "FilePane") -> None: ...
    def file_pane_did_request_switch_pane(self, pane: "FilePane") -> None: ...
    def file_pane_did_select_entry(self, pane: "FilePane", entry: Optional[FileEntry]) -> None: ...
    def file_pane_did_request_preview(self, pane: "FilePane", entry: FileEntry) -> None: ...
    def file_pane_did_request_action(self, pane: "FilePane", f_key: int) -> None: ...
    def file_pane_did_receive_file_drop(self, pane: "FilePane", paths: list[str]) -> None: ...
    def file_pane_did_request_rescan_storages(self, pane: "FilePane") -> None: ...


class FilePane(Gtk.Box):
    def __init__(self, side: PaneSide, initial_path: str) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.side = side
        self.delegate: Optional[FilePaneDelegate] = None

        self.current_path: str = initial_path
        self.entries: list[FileEntry] = []
        self.is_active_pane: bool = False
        self.show_hidden_files: bool = False
        self.device_serial: Optional[str] = None

        self._sort_column: SortColumn = SortColumn.NAME
        self._sort_ascending: bool = True
        self._disk_usage_text: str = ""
        self._load_generation: int = 0
        self._frame_storages: list[FrameStorage] = []
        self._primary_index: int = -1
        self._suppress_sort_signal: bool = False

        self.set_size_request(300, -1)
        self._build_ui()
        self._rebuild_quick_bar()

    def _build_ui(self) -> None:
        # 1. Header bar (Total Commander active/inactive banner)
        self._header_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._header_bar.set_size_request(-1, 28)
        self._header_bar.add_css_class("pane-header-inactive")

        header_click = Gtk.GestureClick.new()
        header_click.connect("pressed", lambda *_: self._notify_activate())
        self._header_bar.add_controller(header_click)

        title_text = "LINUX (LOCAL)" if self.side is PaneSide.LOCAL else "PHOTO FRAME (ADB)"
        self._title_label = Gtk.Label(label=title_text)
        self._title_label.set_xalign(0.0)
        self._title_label.set_hexpand(True)
        self._title_label.set_margin_start(10)
        self._title_label.add_css_class("pane-title")

        self._spinner = Gtk.Spinner()
        self._spinner.set_margin_end(8)
        self._spinner.set_visible(False)

        self._header_bar.append(self._title_label)
        self._header_bar.append(self._spinner)
        self.append(self._header_bar)

        # 2. Quick-jump storage bar
        quick_scroll = Gtk.ScrolledWindow()
        quick_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        quick_scroll.set_min_content_height(32)
        quick_scroll.set_propagate_natural_height(True)

        self._quick_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self._quick_box.set_margin_top(4)
        self._quick_box.set_margin_bottom(2)
        self._quick_box.set_margin_start(6)
        self._quick_box.set_margin_end(6)
        quick_scroll.set_child(self._quick_box)
        self.append(quick_scroll)

        # 3. Path navigation row
        nav_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        nav_row.set_margin_top(2)
        nav_row.set_margin_bottom(4)
        nav_row.set_margin_start(6)
        nav_row.set_margin_end(6)

        self._up_btn = Gtk.Button(label="↑")
        self._up_btn.add_css_class("compact-btn")
        self._up_btn.set_tooltip_text("Parent directory (Backspace)")
        self._up_btn.connect("clicked", lambda _b: self.go_up())

        self._path_entry = Gtk.Entry()
        self._path_entry.set_hexpand(True)
        self._path_entry.set_text(self.current_path)
        self._path_entry.add_css_class("path-entry")
        self._path_entry.connect("activate", self._on_path_entered)

        self._refresh_btn = Gtk.Button(label="↻")
        self._refresh_btn.add_css_class("compact-btn")
        self._refresh_btn.set_tooltip_text("Refresh pane")
        self._refresh_btn.connect("clicked", self._on_refresh_clicked)

        nav_row.append(self._up_btn)
        nav_row.append(self._path_entry)
        nav_row.append(self._refresh_btn)
        self.append(nav_row)

        # 4. File Table (Gtk.ColumnView inside Gtk.Overlay + Gtk.ScrolledWindow)
        self._store = Gio.ListStore.new(FileRowItem)
        self._selection = Gtk.MultiSelection.new(self._store)
        self._selection.connect("selection-changed", self._on_selection_changed)

        self._column_view = Gtk.ColumnView.new(self._selection)
        self._column_view.set_single_click_activate(False)
        self._column_view.set_show_column_separators(False)
        self._column_view.set_show_row_separators(False)
        self._column_view.add_css_class("file-table")
        self._column_view.connect("activate", self._on_row_activated)

        self._name_col = self._make_name_column()
        self._size_col = self._make_text_column("Size", "size", fixed_width=95, align_right=True)
        self._date_col = self._make_text_column("Modified", "date", fixed_width=138, align_right=False)

        self._column_view.append_column(self._name_col)
        self._column_view.append_column(self._size_col)
        self._column_view.append_column(self._date_col)

        # Sort column header clicks
        self._column_view.get_sorter().connect("changed", self._on_sorter_changed)

        # Keyboard shortcuts (capture phase so Tab/Space/F-keys/Backspace always work)
        key_ctrl = Gtk.EventControllerKey.new()
        key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_ctrl.connect("key-pressed", self._on_table_key_pressed)
        self._column_view.add_controller(key_ctrl)

        # Focus / click activates pane
        focus_ctrl = Gtk.EventControllerFocus.new()
        focus_ctrl.connect("enter", lambda *_: self._notify_activate())
        self._column_view.add_controller(focus_ctrl)

        click_ctrl = Gtk.GestureClick.new()
        click_ctrl.set_button(1)
        click_ctrl.connect("pressed", lambda *_: self._notify_activate())
        self._column_view.add_controller(click_ctrl)

        # Drag & Drop from Linux File Manager onto Frame pane
        if self.side is PaneSide.FRAME:
            drop_target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
            drop_target.connect("drop", self._on_file_drop)
            self._column_view.add_controller(drop_target)

        # Right-click context menu popover
        self._context_popover = self._build_context_menu()
        self._context_popover.set_parent(self._column_view)

        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        scroll.set_hexpand(True)
        scroll.set_has_frame(True)
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_margin_start(6)
        scroll.set_margin_end(6)
        scroll.set_child(self._column_view)

        self._empty_label = Gtk.Label(label="")
        self._empty_label.set_justify(Gtk.Justification.CENTER)
        self._empty_label.set_wrap(True)
        self._empty_label.add_css_class("dim-label")
        self._empty_label.set_halign(Gtk.Align.CENTER)
        self._empty_label.set_valign(Gtk.Align.CENTER)
        self._empty_label.set_margin_start(24)
        self._empty_label.set_margin_end(24)
        self._empty_label.set_visible(False)

        table_overlay = Gtk.Overlay()
        table_overlay.set_vexpand(True)
        table_overlay.set_child(scroll)
        table_overlay.add_overlay(self._empty_label)
        self.append(table_overlay)

        # 5. Status strip
        status_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        status_bar.add_css_class("pane-status-bar")
        status_bar.set_size_request(-1, 24)

        self._status_label = Gtk.Label(label="")
        self._status_label.set_xalign(0.0)
        self._status_label.set_ellipsize(Pango.EllipsizeMode.END)
        self._status_label.set_margin_start(8)
        self._status_label.set_margin_end(8)
        self._status_label.add_css_class("pane-status-label")
        status_bar.append(self._status_label)
        self.append(status_bar)

        self._update_header_appearance()

    def _make_name_column(self) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._on_name_setup)
        factory.connect("bind", self._on_name_bind)

        col = Gtk.ColumnViewColumn.new("Name", factory)
        col.set_expand(True)
        col.set_resizable(True)
        col.set_sorter(Gtk.CustomSorter.new(lambda _a, _b, _u: 0))
        return col

    def _make_text_column(
        self, title: str, col_key: str, fixed_width: int, align_right: bool
    ) -> Gtk.ColumnViewColumn:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._on_text_setup, align_right)
        factory.connect("bind", self._on_text_bind, col_key)

        col = Gtk.ColumnViewColumn.new(title, factory)
        col.set_fixed_width(fixed_width)
        col.set_resizable(True)
        col.set_sorter(Gtk.CustomSorter.new(lambda _a, _b, _u: 0))
        return col

    def _attach_row_right_click(self, widget: Gtk.Widget, list_item: Gtk.ListItem) -> None:
        gesture = Gtk.GestureClick.new()
        gesture.set_button(3)
        gesture.connect("pressed", self._on_cell_right_click, widget, list_item)
        widget.add_controller(gesture)

    def _on_cell_right_click(
        self,
        gesture: Gtk.GestureClick,
        _n_press: int,
        x: float,
        y: float,
        widget: Gtk.Widget,
        list_item: Gtk.ListItem,
    ) -> None:
        self._notify_activate()
        pos = list_item.get_position()
        if pos != Gtk.INVALID_LIST_POSITION:
            if not self._selection.is_selected(pos):
                self._selection.select_item(pos, True)
            self._primary_index = pos

        ok, pt = widget.compute_point(self._column_view, Graphene.Point().init(x, y))
        rect = Gdk.Rectangle()
        if ok:
            rect.x = int(pt.x)
            rect.y = int(pt.y)
        else:
            rect.x = int(x)
            rect.y = int(y)
        rect.width = 1
        rect.height = 1
        self._context_popover.set_pointing_to(rect)
        self._context_popover.popup()
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def _on_name_setup(self, _factory: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.set_margin_top(1)
        box.set_margin_bottom(1)
        icon = Gtk.Image()
        icon.set_pixel_size(16)
        label = Gtk.Label()
        label.set_xalign(0.0)
        label.set_hexpand(True)
        label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        box.append(icon)
        box.append(label)
        self._attach_row_right_click(box, list_item)
        list_item.set_child(box)

    def _on_name_bind(self, _factory: Gtk.SignalListItemFactory, list_item: Gtk.ListItem) -> None:
        item: FileRowItem = list_item.get_item()
        entry = item.entry
        box: Gtk.Box = list_item.get_child()
        icon: Gtk.Image = box.get_first_child()
        label: Gtk.Label = icon.get_next_sibling()

        label.set_text(entry.name)
        for cls in ("icon-parent", "icon-folder", "icon-image", "icon-video", "icon-file"):
            icon.remove_css_class(cls)
        for cls in ("row-parent", "row-folder"):
            label.remove_css_class(cls)

        if entry.is_parent_link:
            icon.set_from_icon_name("go-previous-symbolic")
            icon.add_css_class("icon-parent")
            label.add_css_class("row-parent")
        elif entry.is_directory:
            icon.set_from_icon_name("folder-symbolic")
            icon.add_css_class("icon-folder")
            label.add_css_class("row-folder")
        elif entry.is_image:
            icon.set_from_icon_name("image-x-generic-symbolic")
            icon.add_css_class("icon-image")
        elif entry.is_video:
            icon.set_from_icon_name("video-x-generic-symbolic")
            icon.add_css_class("icon-video")
        else:
            icon.set_from_icon_name("text-x-generic-symbolic")
            icon.add_css_class("icon-file")

    def _on_text_setup(
        self, _factory: Gtk.SignalListItemFactory, list_item: Gtk.ListItem, align_right: bool
    ) -> None:
        label = Gtk.Label()
        label.set_xalign(1.0 if align_right else 0.0)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.add_css_class("mono-cell")
        label.set_margin_top(1)
        label.set_margin_bottom(1)
        label.set_margin_end(4)
        self._attach_row_right_click(label, list_item)
        list_item.set_child(label)

    def _on_text_bind(
        self, _factory: Gtk.SignalListItemFactory, list_item: Gtk.ListItem, col_key: str
    ) -> None:
        item: FileRowItem = list_item.get_item()
        entry = item.entry
        label: Gtk.Label = list_item.get_child()
        if col_key == "size":
            label.set_text("<DIR>" if entry.is_directory else Formatters.format_size(entry.size))
        else:
            label.set_text("" if entry.is_parent_link else Formatters.format_date(entry.modified_timestamp))

    def _build_context_menu(self) -> Gtk.PopoverMenu:
        action_group = Gio.SimpleActionGroup.new()

        def _add_action(name: str, cb: Callable[[], None]) -> None:
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", lambda *_: cb())
            action_group.add_action(act)

        _add_action("preview", self._ctx_preview)
        _add_action("copy", lambda: self._notify_action(5))
        _add_action("move", lambda: self._notify_action(6))
        _add_action("rename", lambda: self._notify_action(2))
        _add_action("new_folder", lambda: self._notify_action(7))
        _add_action("delete", lambda: self._notify_action(8))
        if self.side is PaneSide.LOCAL:
            _add_action("reveal", self._ctx_reveal_in_file_manager)

        self.insert_action_group("pane", action_group)

        menu = Gio.Menu.new()
        s1 = Gio.Menu.new()
        s1.append("Preview (F3 / Space)", "pane.preview")
        menu.append_section(None, s1)

        s2 = Gio.Menu.new()
        if self.side is PaneSide.LOCAL:
            s2.append("Copy to Photo Frame (F5)", "pane.copy")
            s2.append("Move to Photo Frame (F6)", "pane.move")
        else:
            s2.append("Copy to Linux (F5)", "pane.copy")
            s2.append("Move to Linux (F6)", "pane.move")
        menu.append_section(None, s2)

        s3 = Gio.Menu.new()
        s3.append("Rename… (F2)", "pane.rename")
        s3.append("New Folder… (F7)", "pane.new_folder")
        s3.append("Delete… (F8)", "pane.delete")
        menu.append_section(None, s3)

        if self.side is PaneSide.LOCAL:
            s4 = Gio.Menu.new()
            s4.append("Reveal in File Manager", "pane.reveal")
            menu.append_section(None, s4)

        popover = Gtk.PopoverMenu.new_from_model(menu)
        popover.set_has_arrow(False)
        return popover

    # MARK: - Activation & Header

    def _notify_activate(self) -> None:
        if self.delegate:
            self.delegate.file_pane_did_activate(self)

    def _notify_action(self, f_key: int) -> None:
        if self.delegate:
            self.delegate.file_pane_did_request_action(self, f_key)

    def set_active(self, active: bool) -> None:
        self.is_active_pane = active
        self._update_header_appearance()

    def _update_header_appearance(self) -> None:
        if self.is_active_pane:
            self.remove_css_class("pane-inactive")
            self.add_css_class("pane-active")
            self._header_bar.remove_css_class("pane-header-inactive")
            self._header_bar.add_css_class("pane-header-active")
        else:
            self.remove_css_class("pane-active")
            self.add_css_class("pane-inactive")
            self._header_bar.remove_css_class("pane-header-active")
            self._header_bar.add_css_class("pane-header-inactive")

    def focus_table(self) -> None:
        self._column_view.grab_focus()
        if self._selection.get_selection().is_empty() and len(self.entries) > 0:
            self._selection.select_item(0, True)
            self._primary_index = 0

    # MARK: - Quick Jump Bar

    def update_frame_storages(self, storages: list[FrameStorage]) -> None:
        if self.side is not PaneSide.FRAME:
            return
        if storages != self._frame_storages:
            self._frame_storages = list(storages)
            self._rebuild_quick_bar()

    def _rebuild_quick_bar(self) -> None:
        child = self._quick_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._quick_box.remove(child)
            child = nxt

        if self.side is PaneSide.LOCAL:
            home = os.path.expanduser("~")
            user = os.environ.get("USER") or os.path.basename(home)
            media_candidates = [
                f"/run/media/{user}",
                f"/media/{user}",
                "/media",
                "/mnt",
            ]
            media_path = next((p for p in media_candidates if os.path.isdir(p)), "/mnt")

            items = [
                ("Home", home),
                ("Pictures", os.path.join(home, "Pictures")),
                ("Desktop", os.path.join(home, "Desktop")),
                ("Downloads", os.path.join(home, "Downloads")),
                ("Media", media_path),
            ]
            for label, path in items:
                btn = Gtk.Button(label=label)
                btn.add_css_class("quick-btn")
                btn.set_tooltip_text(path)
                btn.connect("clicked", self._on_quick_jump_clicked, path)
                self._quick_box.append(btn)
        else:
            storages = self._frame_storages or [
                FrameStorage("pictures", "Pictures", "/sdcard/Pictures", StorageKind.INTERNAL_PICTURES, True),
                FrameStorage("aimor", "Wi-Fi Photos", "/sdcard/aimor/image", StorageKind.WIFI_PHOTOS, True),
                FrameStorage("internal", "Internal (/sdcard)", "/sdcard", StorageKind.INTERNAL_ROOT, True),
                FrameStorage("sd-none", "SD Card (not inserted)", "/storage", StorageKind.EXTERNAL_SD, False),
            ]
            for storage in storages:
                btn = Gtk.Button(label=storage.label)
                btn.add_css_class("quick-btn")
                if not storage.is_available:
                    btn.add_css_class("quick-btn-dim")
                    btn.set_tooltip_text("No external SD card detected. Insert an SD card and click to rescan.")
                    btn.connect("clicked", self._on_rescan_storages_clicked)
                else:
                    btn.set_tooltip_text(storage.path)
                    btn.connect("clicked", self._on_quick_jump_clicked, storage.path)
                self._quick_box.append(btn)

    def _on_quick_jump_clicked(self, _btn: Gtk.Button, path: str) -> None:
        self._notify_activate()
        self.navigate(path)

    def _on_rescan_storages_clicked(self, _btn: Gtk.Button) -> None:
        self._notify_activate()
        if self.delegate:
            self.delegate.file_pane_did_request_rescan_storages(self)

    # MARK: - Navigation & Loading

    def navigate(self, path: str, select_item_named: Optional[str] = None) -> None:
        self.current_path = path if path else "/"
        self._path_entry.set_text(self.current_path)
        self.reload(select_item_named=select_item_named)

    def reload(self, select_item_named: Optional[str] = None) -> None:
        self._load_generation += 1
        gen = self._load_generation
        target_path = self.current_path
        hidden = self.show_hidden_files

        if self.side is PaneSide.LOCAL:
            self._set_spinning(True)

            def _worker() -> None:
                try:
                    items = self._load_local_directory(target_path, hidden)
                    usage = self._local_disk_usage(target_path)
                    GLib.idle_add(self._on_loaded, gen, items, usage, None, select_item_named)
                except Exception as exc:
                    GLib.idle_add(self._on_loaded, gen, [], "", str(exc), None)

            threading.Thread(target=_worker, daemon=True).start()
        else:
            serial = self.device_serial
            if not serial:
                self._set_spinning(False)
                self.entries = []
                self._store.remove_all()
                self._disk_usage_text = ""
                self._empty_label.set_text(
                    "Photo frame not connected.\nPlug in PF1001 via USB or click Wi-Fi… to connect wirelessly."
                )
                self._empty_label.set_visible(True)
                self._update_status_bar()
                return

            self._set_spinning(True)

            def _worker_frame() -> None:
                try:
                    items = adb_client.list_directory(serial=serial, path=target_path, show_hidden=hidden)
                    usage_info = adb_client.disk_usage(serial=serial, path=target_path)
                    usage_str = f"Free: {usage_info.free} / {usage_info.total}" if usage_info else ""
                    GLib.idle_add(self._on_loaded, gen, items, usage_str, None, select_item_named)
                except Exception as exc:
                    GLib.idle_add(self._on_loaded, gen, [], "", str(exc), None)

            threading.Thread(target=_worker_frame, daemon=True).start()

    def _set_spinning(self, active: bool) -> None:
        self._spinner.set_visible(active)
        if active:
            self._spinner.start()
        else:
            self._spinner.stop()

    def _on_loaded(
        self,
        gen: int,
        items: list[FileEntry],
        usage: str,
        error: Optional[str],
        select_item_named: Optional[str],
    ) -> bool:
        if self._load_generation != gen:
            return False
        self._set_spinning(False)
        if error:
            self._disk_usage_text = ""
            self._apply_entries([], select_item_named=None)
            self._empty_label.set_text(error)
            self._empty_label.set_visible(True)
        else:
            self._disk_usage_text = usage
            self._apply_entries(items, select_item_named=select_item_named)
            self._empty_label.set_visible(len(items) == 0)
            if not items:
                self._empty_label.set_text("Folder is empty")
        return False

    @staticmethod
    def _load_local_directory(path: str, show_hidden: bool) -> list[FileEntry]:
        result: list[FileEntry] = []
        with os.scandir(path) as it:
            for de in it:
                name = de.name
                if not show_hidden and name.startswith("."):
                    continue
                try:
                    st = de.stat(follow_symlinks=True)
                    is_dir = os.path.isdir(de.path)
                    size = 0 if is_dir else st.st_size
                    mtime: Optional[float] = st.st_mtime
                except OSError:
                    is_dir = False
                    size = 0
                    mtime = None
                result.append(
                    FileEntry(
                        name=name,
                        path=de.path,
                        is_directory=is_dir,
                        size=size,
                        modified_timestamp=mtime,
                    )
                )
        return result

    @staticmethod
    def _local_disk_usage(path: str) -> str:
        try:
            st = os.statvfs(path)
            avail = st.f_bavail * st.f_frsize
            total = st.f_blocks * st.f_frsize
            return f"Free: {Formatters.format_size(avail)} / {Formatters.format_size(total)}"
        except OSError:
            return ""

    def _apply_entries(self, raw: list[FileEntry], select_item_named: Optional[str]) -> None:
        dirs = [e for e in raw if e.is_directory]
        files = [e for e in raw if not e.is_directory]

        def _sort_list(lst: list[FileEntry]) -> list[FileEntry]:
            if self._sort_column is SortColumn.NAME:
                return sorted(lst, key=lambda e: _natural_sort_key(e.name), reverse=not self._sort_ascending)
            elif self._sort_column is SortColumn.SIZE:
                return sorted(
                    lst,
                    key=lambda e: (e.size, _natural_sort_key(e.name)),
                    reverse=not self._sort_ascending,
                )
            else:
                return sorted(
                    lst,
                    key=lambda e: (e.modified_timestamp or 0.0, _natural_sort_key(e.name)),
                    reverse=not self._sort_ascending,
                )

        ordered = _sort_list(dirs) + _sort_list(files)
        if self.current_path != "/":
            parent = Formatters.parent_posix(self.current_path)
            ordered.insert(
                0,
                FileEntry(
                    name="..",
                    path=parent,
                    is_directory=True,
                    size=0,
                    modified_timestamp=None,
                    is_parent_link=True,
                ),
            )

        self.entries = ordered
        self._store.splice(0, self._store.get_n_items(), [FileRowItem(e) for e in ordered])

        target_idx = -1
        if select_item_named:
            for idx, entry in enumerate(ordered):
                if entry.name == select_item_named:
                    target_idx = idx
                    break
        if target_idx < 0 and ordered:
            target_idx = 0

        if target_idx >= 0:
            self._selection.select_item(target_idx, True)
            self._primary_index = target_idx
            GLib.idle_add(self._scroll_to_index, target_idx)
        else:
            self._primary_index = -1

        self._update_status_bar()

    def _scroll_to_index(self, idx: int) -> bool:
        if 0 <= idx < self._store.get_n_items():
            try:
                self._column_view.scroll_to(idx, None, Gtk.ListScrollFlags.NONE, None)
            except Exception:
                pass
        return False

    # MARK: - Selection Helpers

    def _selected_indices(self) -> list[int]:
        bitset = self._selection.get_selection()
        indices: list[int] = []
        ok, it, val = Gtk.BitsetIter.init_first(bitset)
        while ok:
            indices.append(val)
            ok, val = it.next()
        return indices

    def selected_entries(self, excluding_parent: bool = True) -> list[FileEntry]:
        result: list[FileEntry] = []
        for idx in self._selected_indices():
            if 0 <= idx < len(self.entries):
                entry = self.entries[idx]
                if excluding_parent and entry.is_parent_link:
                    continue
                result.append(entry)
        return result

    def primary_selected_entry(self) -> Optional[FileEntry]:
        indices = self._selected_indices()
        if not indices:
            return None
        if self._primary_index in indices and 0 <= self._primary_index < len(self.entries):
            return self.entries[self._primary_index]
        first = indices[0]
        if 0 <= first < len(self.entries):
            return self.entries[first]
        return None

    def _update_status_bar(self) -> None:
        real = [e for e in self.entries if not e.is_parent_link]
        file_count = sum(1 for e in real if not e.is_directory)
        dir_count = sum(1 for e in real if e.is_directory)
        total_size = sum(e.size for e in real if not e.is_directory)

        sel = self.selected_entries(excluding_parent=True)
        text = f"{file_count} files, {dir_count} folders ({Formatters.format_size(total_size)})"
        if sel:
            sel_size = sum(e.size for e in sel if not e.is_directory)
            text += f" • {len(sel)} selected ({Formatters.format_size(sel_size)})"
        if self._disk_usage_text:
            text += f"  |  {self._disk_usage_text}"
        self._status_label.set_text(text)

    # MARK: - User Actions & Signals

    def go_up(self) -> None:
        self._notify_activate()
        if self.current_path == "/":
            return
        old_name = os.path.basename(self.current_path.rstrip("/"))
        parent = Formatters.parent_posix(self.current_path)
        self.navigate(parent, select_item_named=old_name)

    def _on_refresh_clicked(self, _btn: Gtk.Button) -> None:
        self._notify_activate()
        self.reload()

    def _on_path_entered(self, _entry: Gtk.Entry) -> None:
        self._notify_activate()
        entered = self._path_entry.get_text().strip()
        if entered:
            target = os.path.expanduser(entered) if self.side is PaneSide.LOCAL else entered
            self.navigate(target)
            self.focus_table()

    def _activate_selected_item(self) -> None:
        entry = self.primary_selected_entry()
        if not entry:
            return
        if entry.is_parent_link:
            self.go_up()
        elif entry.is_directory:
            self.navigate(entry.path)
        elif self.delegate:
            self.delegate.file_pane_did_request_preview(self, entry)

    def _on_row_activated(self, _view: Gtk.ColumnView, position: int) -> None:
        self._notify_activate()
        if 0 <= position < len(self.entries):
            self._primary_index = position
            entry = self.entries[position]
            if entry.is_parent_link:
                self.go_up()
            elif entry.is_directory:
                self.navigate(entry.path)
            elif self.delegate:
                self.delegate.file_pane_did_request_preview(self, entry)

    def _on_selection_changed(self, _model: Gtk.MultiSelection, position: int, n_items: int) -> None:
        indices = self._selected_indices()
        if len(indices) == 1:
            self._primary_index = indices[0]
        elif position in indices:
            self._primary_index = position
        elif indices:
            self._primary_index = indices[-1]
        else:
            self._primary_index = -1

        self._update_status_bar()
        if self.delegate:
            self.delegate.file_pane_did_select_entry(self, self.primary_selected_entry())

    def _on_sorter_changed(self, sorter: Gtk.ColumnViewSorter, _change: Gtk.SorterChange) -> None:
        if self._suppress_sort_signal:
            return
        primary_col = sorter.get_primary_sort_column()
        order = sorter.get_primary_sort_order()
        if primary_col is self._size_col:
            self._sort_column = SortColumn.SIZE
        elif primary_col is self._date_col:
            self._sort_column = SortColumn.DATE
        else:
            self._sort_column = SortColumn.NAME
        self._sort_ascending = order == Gtk.SortType.ASCENDING

        current_sel = self.primary_selected_entry()
        raw = [e for e in self.entries if not e.is_parent_link]
        self._apply_entries(raw, select_item_named=current_sel.name if current_sel else None)

    def _on_table_key_pressed(
        self,
        _ctrl: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        alt = bool(state & Gdk.ModifierType.ALT_MASK)

        if keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            if self.delegate:
                self.delegate.file_pane_did_request_switch_pane(self)
            return True

        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._activate_selected_item()
            return True

        if keyval == Gdk.KEY_BackSpace:
            if ctrl:
                self._notify_action(8)
            else:
                self.go_up()
            return True

        if keyval == Gdk.KEY_Up and (alt or ctrl):
            self.go_up()
            return True

        if keyval in (Gdk.KEY_Delete, Gdk.KEY_KP_Delete):
            self._notify_action(8)
            return True

        if keyval == Gdk.KEY_space:
            entry = self.primary_selected_entry()
            if entry and self.delegate:
                self.delegate.file_pane_did_request_preview(self, entry)
            return True

        f_map = {
            Gdk.KEY_F2: 2,
            Gdk.KEY_F3: 3,
            Gdk.KEY_F5: 5,
            Gdk.KEY_F6: 6,
            Gdk.KEY_F7: 7,
            Gdk.KEY_F8: 8,
        }
        if keyval in f_map:
            self._notify_action(f_map[keyval])
            return True

        return False

    def _on_file_drop(self, _target: Gtk.DropTarget, value, _x: float, _y: float) -> bool:
        if self.side is not PaneSide.FRAME or not self.device_serial:
            return False
        if not isinstance(value, Gdk.FileList):
            return False
        paths = [f.get_path() for f in value.get_files() if f.get_path()]
        if not paths:
            return False
        if self.delegate:
            self.delegate.file_pane_did_receive_file_drop(self, paths)
        return True

    def _ctx_preview(self) -> None:
        entry = self.primary_selected_entry()
        if entry and self.delegate:
            self.delegate.file_pane_did_request_preview(self, entry)

    def _ctx_reveal_in_file_manager(self) -> None:
        if self.side is not PaneSide.LOCAL:
            return
        sel = self.selected_entries(excluding_parent=True)
        if sel:
            uri = Gio.File.new_for_path(sel[0].path).get_uri()
            try:
                res = subprocess.run(
                    [
                        "gdbus", "call", "--session",
                        "--dest", "org.freedesktop.FileManager1",
                        "--object-path", "/org/freedesktop/FileManager1",
                        "--method", "org.freedesktop.FileManager1.ShowItems",
                        f"['{uri}']", "",
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3,
                )
                if res.returncode == 0:
                    return
            except Exception:
                pass
        try:
            dir_uri = Gio.File.new_for_path(self.current_path).get_uri()
            Gio.AppInfo.launch_default_for_uri(dir_uri, None)
        except Exception:
            try:
                subprocess.Popen(
                    ["xdg-open", self.current_path],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass

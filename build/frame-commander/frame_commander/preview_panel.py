"""Collapsible Quick Preview panel for local & photo frame images/videos."""

from __future__ import annotations

import os
import subprocess
import threading
import uuid
from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402

from .adb_client import adb_client
from .image_resizer import load_preview_pixbuf
from .models import FileEntry, Formatters, PaneSide
from .video_transcoder import video_transcoder


class PreviewPanel(Gtk.Box):
    def __init__(self, on_close: Optional[Callable[[], None]] = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_size_request(280, -1)
        self.add_css_class("preview-panel")

        self._on_close = on_close
        self._current_preview_path: Optional[str] = None
        self._request_token: str = ""

        # Header bar
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        header.add_css_class("pane-header-inactive")
        header.set_size_request(-1, 28)

        header_label = Gtk.Label(label="Quick Preview")
        header_label.set_xalign(0.0)
        header_label.set_hexpand(True)
        header_label.add_css_class("preview-header-title")
        header_label.set_margin_start(10)

        close_btn = Gtk.Button(label="✕")
        close_btn.add_css_class("flat")
        close_btn.add_css_class("preview-close-btn")
        close_btn.set_tooltip_text("Close Preview")
        close_btn.connect("clicked", self._on_close_clicked)

        header.append(header_label)
        header.append(close_btn)
        self.append(header)

        # Body scroll container so long metadata never clips
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        body.set_margin_top(10)
        body.set_margin_bottom(12)
        body.set_margin_start(10)
        body.set_margin_end(10)
        body.set_vexpand(True)

        # Framed media overlay
        overlay = Gtk.Overlay()
        overlay.add_css_class("preview-image-box")
        overlay.set_size_request(-1, 240)
        overlay.set_vexpand(True)

        self._picture = Gtk.Picture()
        self._picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._picture.set_can_shrink(True)
        self._picture.set_margin_top(8)
        self._picture.set_margin_bottom(8)
        self._picture.set_margin_start(8)
        self._picture.set_margin_end(8)
        overlay.set_child(self._picture)

        self._icon_image = Gtk.Image()
        self._icon_image.set_pixel_size(72)
        self._icon_image.set_halign(Gtk.Align.CENTER)
        self._icon_image.set_valign(Gtk.Align.CENTER)
        self._icon_image.set_visible(False)
        overlay.add_overlay(self._icon_image)

        self._spinner = Gtk.Spinner()
        self._spinner.set_halign(Gtk.Align.CENTER)
        self._spinner.set_valign(Gtk.Align.CENTER)
        self._spinner.set_size_request(32, 32)
        self._spinner.set_visible(False)
        overlay.add_overlay(self._spinner)

        self._placeholder = Gtk.Label(label="Select a photo to preview\n(Space or F3)")
        self._placeholder.set_justify(Gtk.Justification.CENTER)
        self._placeholder.set_wrap(True)
        self._placeholder.add_css_class("dim-label")
        self._placeholder.set_halign(Gtk.Align.CENTER)
        self._placeholder.set_valign(Gtk.Align.CENTER)
        self._placeholder.set_margin_start(12)
        self._placeholder.set_margin_end(12)
        overlay.add_overlay(self._placeholder)

        body.append(overlay)

        # Title
        self._title_label = Gtk.Label(label="")
        self._title_label.set_xalign(0.0)
        self._title_label.set_wrap(True)
        self._title_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self._title_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self._title_label.set_lines(2)
        self._title_label.add_css_class("preview-file-title")
        body.append(self._title_label)

        # Metadata
        self._meta_label = Gtk.Label(label="")
        self._meta_label.set_xalign(0.0)
        self._meta_label.set_wrap(True)
        self._meta_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self._meta_label.set_selectable(True)
        self._meta_label.add_css_class("preview-meta")
        body.append(self._meta_label)

        # Open external button
        self._open_btn = Gtk.Button(label="Open in Default App")
        self._open_btn.set_halign(Gtk.Align.START)
        self._open_btn.set_sensitive(False)
        self._open_btn.connect("clicked", self._on_open_external)
        body.append(self._open_btn)

        self.append(body)

    def _on_close_clicked(self, _btn: Gtk.Button) -> None:
        if self._on_close:
            self._on_close()

    def _on_open_external(self, _btn: Gtk.Button) -> None:
        if not self._current_preview_path:
            return
        try:
            uri = Gio.File.new_for_path(self._current_preview_path).get_uri()
            Gio.AppInfo.launch_default_for_uri(uri, None)
        except Exception:
            try:
                subprocess.Popen(
                    ["xdg-open", self._current_preview_path],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass

    def _set_loading(self, loading: bool, message: str = "") -> None:
        self._spinner.set_visible(loading)
        if loading:
            self._spinner.start()
        else:
            self._spinner.stop()
        if message:
            self._placeholder.set_text(message)
            self._placeholder.set_visible(True)

    def show_empty(self, message: str = "Select a photo to preview\n(Space or F3)") -> None:
        self._request_token = uuid.uuid4().hex
        self._current_preview_path = None
        self._set_loading(False)
        self._picture.set_paintable(None)
        self._icon_image.set_visible(False)
        self._placeholder.set_text(message)
        self._placeholder.set_visible(True)
        self._title_label.set_text("")
        self._meta_label.set_text("")
        self._open_btn.set_sensitive(False)

    def preview(self, entry: FileEntry, side: PaneSide, device_serial: Optional[str]) -> None:
        token = uuid.uuid4().hex
        self._request_token = token

        if entry.is_parent_link or entry.is_directory:
            self.show_empty("Parent folder" if entry.is_parent_link else f"Folder: {entry.name}")
            self._title_label.set_text(entry.name)
            self._meta_label.set_text(f"Path: {entry.path}")
            return

        self._title_label.set_text(entry.name)
        base_meta = [
            f"Side: {'Linux' if side is PaneSide.LOCAL else 'Photo Frame'}",
            f"Size: {Formatters.format_size(entry.size)}",
            f"Date: {Formatters.format_date(entry.modified_timestamp)}",
            f"Path: {entry.path}",
        ]

        if entry.is_video:
            if side is PaneSide.LOCAL:
                self._load_video_preview(entry.path, base_meta, token)
            else:
                self._current_preview_path = None
                self._set_loading(False)
                self._picture.set_paintable(None)
                self._icon_image.set_from_icon_name("video-x-generic")
                self._icon_image.set_visible(True)
                self._placeholder.set_visible(False)
                self._meta_label.set_text(
                    "\n".join(base_meta + ["Note: Video stored on frame (copy to Linux to play locally)"])
                )
                self._open_btn.set_sensitive(False)
            return

        if not entry.is_image:
            self._current_preview_path = entry.path if side is PaneSide.LOCAL else None
            self._set_loading(False)
            self._picture.set_paintable(None)
            self._icon_image.set_from_icon_name("text-x-generic")
            self._icon_image.set_visible(True)
            self._placeholder.set_visible(False)
            self._meta_label.set_text("\n".join(base_meta))
            self._open_btn.set_sensitive(self._current_preview_path is not None)
            return

        if side is PaneSide.LOCAL:
            self._load_image(entry.path, base_meta, token)
        else:
            if not device_serial:
                self.show_empty("Photo frame disconnected")
                return
            self._picture.set_paintable(None)
            self._icon_image.set_visible(False)
            self._set_loading(True, "Loading from frame…")
            self._meta_label.set_text("\n".join(base_meta))
            self._open_btn.set_sensitive(False)

            def _fetch() -> None:
                try:
                    cached = adb_client.fetch_preview_file(serial=device_serial, entry=entry)
                    GLib.idle_add(self._on_frame_preview_fetched, cached, base_meta, token, None)
                except Exception as exc:
                    GLib.idle_add(self._on_frame_preview_fetched, None, base_meta, token, str(exc))

            threading.Thread(target=_fetch, daemon=True).start()

    def _on_frame_preview_fetched(
        self,
        cached_path: Optional[str],
        base_meta: list[str],
        token: str,
        error: Optional[str],
    ) -> bool:
        if self._request_token != token:
            return False
        if error or not cached_path:
            self._set_loading(False)
            self._placeholder.set_text(f"Preview failed:\n{error or 'Unknown error'}")
            self._placeholder.set_visible(True)
            return False
        self._load_image(cached_path, base_meta, token)
        return False

    def _load_image(self, path: str, base_meta: list[str], token: str) -> None:
        self._picture.set_paintable(None)
        self._icon_image.set_visible(False)
        self._set_loading(True, "Decoding image…")
        self._open_btn.set_sensitive(False)

        def _worker() -> None:
            ffmpeg = video_transcoder.find_ffmpeg_path()
            pb, dims = load_preview_pixbuf(path, max_size=960, ffmpeg_path=ffmpeg)
            GLib.idle_add(self._apply_image_result, path, pb, dims, base_meta, token)

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_image_result(
        self,
        path: str,
        pixbuf: Optional[GdkPixbuf.Pixbuf],
        dims: Optional[tuple[int, int]],
        base_meta: list[str],
        token: str,
    ) -> bool:
        if self._request_token != token:
            return False
        self._set_loading(False)
        if pixbuf is not None:
            self._current_preview_path = path
            texture = Gdk.Texture.new_for_pixbuf(pixbuf)
            self._picture.set_paintable(texture)
            self._icon_image.set_visible(False)
            self._placeholder.set_visible(False)
            lines = list(base_meta)
            if dims:
                ratio = dims[0] / max(1, dims[1])
                lines.insert(1, f"Dimensions: {dims[0]} × {dims[1]} ({ratio:.2f}:1)")
            self._meta_label.set_text("\n".join(lines))
            self._open_btn.set_sensitive(True)
        else:
            self._current_preview_path = None
            self._picture.set_paintable(None)
            self._placeholder.set_text("Unable to decode image")
            self._placeholder.set_visible(True)
            self._open_btn.set_sensitive(False)
        return False

    def _load_video_preview(self, path: str, base_meta: list[str], token: str) -> None:
        self._picture.set_paintable(None)
        self._icon_image.set_visible(False)
        self._set_loading(True, "Inspecting video…")
        self._open_btn.set_sensitive(False)

        def _worker() -> None:
            info = video_transcoder.probe_video_info(path)
            pb: Optional[GdkPixbuf.Pixbuf] = None
            if info.thumbnail_png:
                try:
                    loader = GdkPixbuf.PixbufLoader.new_with_type("png")
                    loader.write(info.thumbnail_png)
                    loader.close()
                    pb = loader.get_pixbuf()
                except Exception:
                    pb = None
            GLib.idle_add(self._apply_video_result, path, info, pb, base_meta, token)

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_video_result(
        self,
        path: str,
        info,
        pixbuf: Optional[GdkPixbuf.Pixbuf],
        base_meta: list[str],
        token: str,
    ) -> bool:
        if self._request_token != token:
            return False
        self._set_loading(False)
        self._current_preview_path = path
        self._placeholder.set_visible(False)

        if pixbuf is not None:
            self._picture.set_paintable(Gdk.Texture.new_for_pixbuf(pixbuf))
            self._icon_image.set_visible(False)
        else:
            self._picture.set_paintable(None)
            self._icon_image.set_from_icon_name("video-x-generic")
            self._icon_image.set_visible(True)

        lines = list(base_meta)
        if info.duration_sec and info.duration_sec > 0:
            mins = int(info.duration_sec) // 60
            secs = int(info.duration_sec) % 60
            lines.insert(1, f"Duration: {mins}:{secs:02d}")
        if info.width and info.height:
            lines.insert(1, f"Resolution: {info.width} × {info.height} ({info.codec_name})")
        else:
            lines.insert(1, f"Codec: {info.codec_name}")
        if info.unsupported_warning:
            lines.append("")
            lines.append(info.unsupported_warning)

        self._meta_label.set_text("\n".join(lines))
        self._open_btn.set_sensitive(True)
        return False

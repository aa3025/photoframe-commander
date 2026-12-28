"""Image resizing, format conversion, and preview decoding for Linux."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import uuid
from typing import Optional, Tuple

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf  # noqa: E402

from .models import IMAGE_EXTENSIONS

MAX_WIDTH = 1280
MAX_HEIGHT = 800

# Formats that often need conversion to frame-native JPEG
CONVERSION_EXTENSIONS = frozenset({"heic", "heif", "tif", "tiff", "webp"})


def _supported_pixbuf_extensions() -> set[str]:
    exts: set[str] = set()
    for fmt in GdkPixbuf.Pixbuf.get_formats():
        for ext in fmt.get_extensions():
            exts.add(ext.lower())
    return exts


_PIXBUF_EXTS = _supported_pixbuf_extensions()


def _find_ffmpeg(ffmpeg_path: Optional[str] = None) -> Optional[str]:
    if ffmpeg_path and os.access(ffmpeg_path, os.X_OK):
        return ffmpeg_path
    return shutil.which("ffmpeg")


def _find_ffprobe(ffmpeg_path: Optional[str] = None) -> Optional[str]:
    if ffmpeg_path:
        sibling = os.path.join(os.path.dirname(ffmpeg_path), "ffprobe")
        if os.access(sibling, os.X_OK):
            return sibling
    return shutil.which("ffprobe")


def _probe_image_dims_ffprobe(path: str, ffmpeg_path: Optional[str] = None) -> Optional[Tuple[int, int]]:
    ffprobe = _find_ffprobe(ffmpeg_path)
    if not ffprobe:
        return None
    try:
        res = subprocess.run(
            [
                ffprobe,
                "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height:stream_side_data=rotation",
                "-of", "json",
                path,
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode != 0:
            return None
        data = json.loads(res.stdout or "{}")
        streams = data.get("streams") or []
        if not streams:
            return None
        st = streams[0]
        w = int(st.get("width") or 0)
        h = int(st.get("height") or 0)
        if w <= 0 or h <= 0:
            return None
        rot = 0
        for sd in st.get("side_data_list") or []:
            if "rotation" in sd:
                try:
                    rot = int(sd["rotation"])
                except (TypeError, ValueError):
                    pass
        if abs(rot) % 180 == 90:
            return (h, w)
        return (w, h)
    except Exception:
        return None


def image_dimensions(path: str, ffmpeg_path: Optional[str] = None) -> Optional[Tuple[int, int]]:
    """Returns effective (width, height) accounting for EXIF orientation."""
    ext = os.path.splitext(path)[1].lstrip(".").lower()
    if ext in _PIXBUF_EXTS:
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file(path)
            pb = pb.apply_embedded_orientation()
            return (pb.get_width(), pb.get_height())
        except Exception:
            pass
    return _probe_image_dims_ffprobe(path, ffmpeg_path=ffmpeg_path)


def load_preview_pixbuf(
    path: str,
    max_size: int = 960,
    ffmpeg_path: Optional[str] = None,
) -> Tuple[Optional[GdkPixbuf.Pixbuf], Optional[Tuple[int, int]]]:
    """Loads a display-ready GdkPixbuf (oriented & bounded) plus original (w, h).

    Uses GdkPixbuf natively for JPEG/PNG/GIF/TIFF and falls back to ffmpeg for
    HEIC/HEIF/WebP/BMP so all frame-relevant formats preview seamlessly on Linux.
    """
    ext = os.path.splitext(path)[1].lstrip(".").lower()
    if ext in _PIXBUF_EXTS:
        try:
            full = GdkPixbuf.Pixbuf.new_from_file(path)
            oriented = full.apply_embedded_orientation()
            orig_w, orig_h = oriented.get_width(), oriented.get_height()
            if orig_w > max_size or orig_h > max_size:
                scale = min(max_size / orig_w, max_size / orig_h)
                new_w = max(1, int(round(orig_w * scale)))
                new_h = max(1, int(round(orig_h * scale)))
                scaled = oriented.scale_simple(new_w, new_h, GdkPixbuf.InterpType.BILINEAR)
                return (scaled, (orig_w, orig_h))
            return (oriented, (orig_w, orig_h))
        except Exception:
            pass

    # Fallback via ffmpeg (handles HEIC/HEIF/WebP/BMP etc.)
    ffmpeg = _find_ffmpeg(ffmpeg_path)
    if not ffmpeg:
        return (None, None)

    orig_dims = _probe_image_dims_ffprobe(path, ffmpeg_path=ffmpeg)
    try:
        res = subprocess.run(
            [
                ffmpeg,
                "-nostdin",
                "-hide_banner",
                "-loglevel", "error",
                "-i", path,
                "-frames:v", "1",
                "-vf", f"scale='min({max_size},iw)':'min({max_size},ih)':force_original_aspect_ratio=decrease",
                "-f", "image2pipe",
                "-vcodec", "png",
                "pipe:1",
            ],
            capture_output=True,
            timeout=20,
        )
        if res.returncode == 0 and res.stdout:
            loader = GdkPixbuf.PixbufLoader.new_with_type("png")
            loader.write(res.stdout)
            loader.close()
            pb = loader.get_pixbuf()
            if pb is not None:
                if orig_dims is None:
                    orig_dims = (pb.get_width(), pb.get_height())
                return (pb, orig_dims)
    except Exception:
        pass

    return (None, orig_dims)


def prepare_for_frame_if_needed(
    source_path: str,
    ffmpeg_path: Optional[str] = None,
) -> Optional[Tuple[str, str]]:
    """Resizes an image to fit within 1280x800 (preserving aspect ratio, never upscaling,
    applying EXIF orientation) and writes a high-quality JPEG to a temporary file.

    Returns `(temp_file_path, destination_file_name)` or `None` if the original should be pushed as-is.
    """
    filename = os.path.basename(source_path)
    base_name, dot_ext = os.path.splitext(filename)
    ext = dot_ext.lstrip(".").lower()
    if ext not in IMAGE_EXTENSIONS:
        return None

    needs_format_conversion = ext in CONVERSION_EXTENSIONS

    temp_dir = os.path.join(tempfile.gettempdir(), "FrameCommanderResize")
    os.makedirs(temp_dir, exist_ok=True)

    dest_name = filename if ext in ("jpg", "jpeg") else f"{base_name}.jpg"
    temp_path = os.path.join(temp_dir, f"{uuid.uuid4().hex}_{dest_name}")

    # Path 1: Native GdkPixbuf (fast, EXIF-aware)
    if ext in _PIXBUF_EXTS:
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file(source_path)
            pb = pb.apply_embedded_orientation()
            eff_w, eff_h = pb.get_width(), pb.get_height()
            needs_resize = eff_w > MAX_WIDTH or eff_h > MAX_HEIGHT
            if not (needs_resize or needs_format_conversion):
                return None

            if needs_resize:
                scale = min(1.0, MAX_WIDTH / eff_w, MAX_HEIGHT / eff_h)
                new_w = max(1, int(round(eff_w * scale)))
                new_h = max(1, int(round(eff_h * scale)))
                pb = pb.scale_simple(new_w, new_h, GdkPixbuf.InterpType.BILINEAR)

            pb.savev(temp_path, "jpeg", ["quality"], ["88"])
            if os.path.isfile(temp_path):
                return (temp_path, dest_name)
        except Exception:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass

    # Path 2: Fallback via ffmpeg (HEIC, HEIF, WebP, BMP, etc.)
    ffmpeg = _find_ffmpeg(ffmpeg_path)
    if not ffmpeg:
        return None

    dims = _probe_image_dims_ffprobe(source_path, ffmpeg_path=ffmpeg)
    needs_resize = bool(dims and (dims[0] > MAX_WIDTH or dims[1] > MAX_HEIGHT))
    if not (needs_resize or needs_format_conversion):
        return None

    try:
        res = subprocess.run(
            [
                ffmpeg,
                "-nostdin",
                "-y",
                "-hide_banner",
                "-loglevel", "error",
                "-i", source_path,
                "-frames:v", "1",
                "-vf", f"scale='min({MAX_WIDTH},iw)':'min({MAX_HEIGHT},ih)':force_original_aspect_ratio=decrease",
                "-q:v", "3",
                temp_path,
            ],
            capture_output=True,
            timeout=30,
        )
        if res.returncode == 0 and os.path.isfile(temp_path):
            return (temp_path, dest_name)
    except Exception:
        pass

    if os.path.exists(temp_path):
        try:
            os.remove(temp_path)
        except OSError:
            pass
    return None

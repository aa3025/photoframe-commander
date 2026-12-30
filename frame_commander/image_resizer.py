"""Image resizing, center-cropping, sharpening, format conversion, and preview decoding for Linux."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import uuid
from typing import Optional, Tuple

try:
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf  # noqa: E402
except Exception:  # pragma: no cover - allows headless unit testing without PyGObject
    GdkPixbuf = None  # type: ignore[assignment]

from .models import IMAGE_EXTENSIONS

NATIVE_LONG_SIDE = 1280
NATIVE_SHORT_SIDE = 800
MAX_WIDTH = NATIVE_LONG_SIDE
MAX_HEIGHT = NATIVE_SHORT_SIDE
JPEG_QUALITY = 95


def _supported_pixbuf_extensions() -> set[str]:
    if GdkPixbuf is None:
        return set()
    exts: set[str] = set()
    for fmt in GdkPixbuf.Pixbuf.get_formats():
        for ext in fmt.get_extensions():
            exts.add(ext.lower())
    return exts


_PIXBUF_EXTS = _supported_pixbuf_extensions()


def compute_center_crop_and_target(src_w: int, src_h: int) -> Tuple[int, int, int, int, int, int]:
    """Computes symmetric center-crop rectangle (x, y, w, h) and native target (target_w, target_h).

    Landscape (src_w >= src_h) -> 16:10 crop -> 1280x800
    Portrait  (src_h > src_w)  -> 10:16 crop -> 800x1280
    """
    is_landscape = src_w >= src_h
    target_w = NATIVE_LONG_SIDE if is_landscape else NATIVE_SHORT_SIDE
    target_h = NATIVE_SHORT_SIDE if is_landscape else NATIVE_LONG_SIDE
    target_ratio = target_w / target_h
    src_ratio = src_w / src_h

    if src_ratio > target_ratio:
        crop_h = float(src_h)
        crop_w = crop_h * target_ratio
        crop_x = (src_w - crop_w) / 2.0
        crop_y = 0.0
    else:
        crop_w = float(src_w)
        crop_h = crop_w / target_ratio
        crop_x = 0.0
        crop_y = (src_h - crop_h) / 2.0

    rx = max(0, min(src_w - 1, int(round(crop_x))))
    ry = max(0, min(src_h - 1, int(round(crop_y))))
    rw = max(1, min(src_w - rx, int(round(crop_w))))
    rh = max(1, min(src_h - ry, int(round(crop_h))))
    return (rx, ry, rw, rh, target_w, target_h)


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
    if GdkPixbuf is not None and ext in _PIXBUF_EXTS:
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file(path)
            pb = pb.apply_embedded_orientation()
            return (pb.get_width(), pb.get_height())
        except Exception:
            pass
    try:
        from PIL import Image, ImageOps

        with Image.open(path) as im:
            transposed = ImageOps.exif_transpose(im)
            return transposed.size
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
    if GdkPixbuf is None:
        return (None, image_dimensions(path, ffmpeg_path=ffmpeg_path))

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


def _is_native_size(w: int, h: int) -> bool:
    return (w == NATIVE_LONG_SIDE and h == NATIVE_SHORT_SIDE) or (
        w == NATIVE_SHORT_SIDE and h == NATIVE_LONG_SIDE
    )


def prepare_for_frame_if_needed(
    source_path: str,
    ffmpeg_path: Optional[str] = None,
    resize: bool = True,
    sharpen: bool = False,
) -> Optional[Tuple[str, str]]:
    """Optionally center-crops an image symmetrically to 16:10 (landscape) or 10:16 (portrait)
    and scales (down or up) to exact 1280x800 or 800x1280, optionally applies subtle luminance
    sharpening, and saves as 95% .jpg.

    Returns `(temp_file_path, destination_file_name)` or `None` if no processing is needed.
    """
    if not resize and not sharpen:
        return None

    filename = os.path.basename(source_path)
    base_name, dot_ext = os.path.splitext(filename)
    raw_ext = dot_ext.lstrip(".")
    ext = raw_ext.lower()
    if ext not in IMAGE_EXTENSIONS:
        return None

    needs_format_conversion = raw_ext != "jpg"
    dest_name = f"{base_name}.jpg"

    temp_dir = os.path.join(tempfile.gettempdir(), "FrameCommanderResize")
    os.makedirs(temp_dir, exist_ok=True)
    temp_path = os.path.join(temp_dir, f"{uuid.uuid4().hex}_{dest_name}")

    # Path 1: Pillow (EXIF-aware, Lanczos scaling, optional UnsharpMask sharpening, exact 95% JPEG)
    try:
        from PIL import Image, ImageFilter, ImageOps

        try:
            import pillow_heif  # type: ignore[import-not-found]

            pillow_heif.register_heif_opener()
        except Exception:
            pass

        with Image.open(source_path) as raw_im:
            exif = raw_im.getexif()
            orientation = int(exif.get(274, 1)) if exif else 1
            im = ImageOps.exif_transpose(raw_im)
            src_w, src_h = im.size
            if src_w > 0 and src_h > 0:
                if (
                    not sharpen
                    and _is_native_size(src_w, src_h)
                    and orientation == 1
                    and not needs_format_conversion
                ):
                    return None
                out = im
                if resize:
                    rx, ry, rw, rh, target_w, target_h = compute_center_crop_and_target(src_w, src_h)
                    cropped = out.crop((rx, ry, rx + rw, ry + rh))
                    out = cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)
                if out.mode != "RGB":
                    out = out.convert("RGB")
                if sharpen:
                    out = out.filter(ImageFilter.UnsharpMask(radius=1.2, percent=60, threshold=2))
                out.save(temp_path, format="JPEG", quality=JPEG_QUALITY, optimize=True)
                if os.path.isfile(temp_path):
                    return (temp_path, dest_name)
    except Exception:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass

    # Path 2: ffmpeg (handles HEIC/HEIF/WebP/PNG/JPEG etc. with Lanczos + optional luminance unsharp)
    ffmpeg = _find_ffmpeg(ffmpeg_path)
    if ffmpeg:
        dims = image_dimensions(source_path, ffmpeg_path=ffmpeg)
        if dims and dims[0] > 0 and dims[1] > 0:
            src_w, src_h = dims
            if not sharpen and _is_native_size(src_w, src_h) and not needs_format_conversion:
                return None
            vf_parts: list[str] = []
            if resize:
                rx, ry, rw, rh, target_w, target_h = compute_center_crop_and_target(src_w, src_h)
                vf_parts.append(f"crop={rw}:{rh}:{rx}:{ry}")
                vf_parts.append(f"scale={target_w}:{target_h}:flags=lanczos")
            if sharpen:
                vf_parts.append("unsharp=3:3:0.35:3:3:0.0")
            vf = ",".join(vf_parts)
            try:
                cmd = [
                    ffmpeg,
                    "-nostdin",
                    "-y",
                    "-hide_banner",
                    "-loglevel", "error",
                    "-i", source_path,
                    "-frames:v", "1",
                ]
                if vf:
                    cmd += ["-vf", vf]
                cmd += ["-q:v", "2", temp_path]
                res = subprocess.run(
                    cmd,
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

    # Path 3: Native GdkPixbuf fallback (zero extra deps)
    if GdkPixbuf is not None and ext in _PIXBUF_EXTS:
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file(source_path)
            orig_orient = pb.get_option("orientation") or "1"
            pb = pb.apply_embedded_orientation()
            src_w, src_h = pb.get_width(), pb.get_height()
            if src_w > 0 and src_h > 0:
                if (
                    not sharpen
                    and _is_native_size(src_w, src_h)
                    and orig_orient == "1"
                    and not needs_format_conversion
                ):
                    return None
                out_pb = pb
                if resize:
                    rx, ry, rw, rh, target_w, target_h = compute_center_crop_and_target(src_w, src_h)
                    cropped = pb.new_subpixbuf(rx, ry, rw, rh)
                    out_pb = cropped.scale_simple(target_w, target_h, GdkPixbuf.InterpType.HYPER)
                out_pb.savev(temp_path, "jpeg", ["quality"], [str(JPEG_QUALITY)])
                if os.path.isfile(temp_path):
                    return (temp_path, dest_name)
        except Exception:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass

    return None

"""Video inspection (ffprobe/ffmpeg) and PF1001 H.264/AAC MP4 transcoding."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import uuid
from typing import Callable, Optional, Tuple

from .config import config


class VideoTranscodeError(Exception):
    pass


class FFmpegNotFoundError(VideoTranscodeError):
    def __init__(self) -> None:
        super().__init__("ffmpeg executable not found.")


class TranscodeCancelledError(VideoTranscodeError):
    def __init__(self) -> None:
        super().__init__("Video transcoding cancelled.")


@dataclass(frozen=True)
class VideoInfo:
    duration_sec: Optional[float]
    width: Optional[int]
    height: Optional[int]
    codec_name: str
    unsupported_warning: Optional[str]
    thumbnail_png: Optional[bytes]


class VideoTranscoder:
    _SAVED_PATH_KEY = "ffmpeg_path"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active_process: Optional[subprocess.Popen] = None

    @property
    def saved_ffmpeg_path(self) -> Optional[str]:
        return config.get_str(self._SAVED_PATH_KEY)

    @saved_ffmpeg_path.setter
    def saved_ffmpeg_path(self, value: Optional[str]) -> None:
        config.set_str(self._SAVED_PATH_KEY, value)

    def find_ffmpeg_path(self) -> Optional[str]:
        saved = self.saved_ffmpeg_path
        if saved and os.path.isfile(saved) and os.access(saved, os.X_OK):
            return saved

        which = shutil.which("ffmpeg")
        if which:
            return which

        candidates = [
            "/usr/bin/ffmpeg",
            "/usr/local/bin/ffmpeg",
            os.path.expanduser("~/.local/bin/ffmpeg"),
            "/snap/bin/ffmpeg",
        ]
        for path in candidates:
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
        return None

    def find_ffprobe_path(self, ffmpeg_path: Optional[str] = None) -> Optional[str]:
        if ffmpeg_path:
            sibling = os.path.join(os.path.dirname(ffmpeg_path), "ffprobe")
            if os.path.isfile(sibling) and os.access(sibling, os.X_OK):
                return sibling
        return shutil.which("ffprobe")

    def cancel_active_transcode(self) -> None:
        with self._lock:
            proc = self._active_process
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def probe_duration_seconds(self, source_path: str, ffmpeg_path: str) -> Optional[float]:
        ffprobe_path = self.find_ffprobe_path(ffmpeg_path)
        if ffprobe_path:
            try:
                res = subprocess.run(
                    [
                        ffprobe_path,
                        "-v", "error",
                        "-show_entries", "format=duration",
                        "-of", "default=noprint_wrappers=1:nokey=1",
                        source_path,
                    ],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                val = (res.stdout or "").strip()
                secs = float(val)
                if secs > 0:
                    return secs
            except Exception:
                pass

        # Fallback: parse "Duration: HH:MM:SS.xx" from `ffmpeg -i`
        try:
            res = subprocess.run(
                [ffmpeg_path, "-nostdin", "-hide_banner", "-i", source_path],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=15,
            )
            m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", res.stderr or "")
            if m:
                h, mins, s = float(m.group(1)), float(m.group(2)), float(m.group(3))
                total = h * 3600.0 + mins * 60.0 + s
                if total > 0:
                    return total
        except Exception:
            pass
        return None

    def probe_video_info(self, source_path: str) -> VideoInfo:
        """Inspects video codec/dimensions/duration and grabs a preview PNG thumbnail."""
        ffmpeg = self.find_ffmpeg_path()
        ffprobe = self.find_ffprobe_path(ffmpeg)

        duration_sec: Optional[float] = None
        width: Optional[int] = None
        height: Optional[int] = None
        codec_name = "Unknown"
        unsupported_warning: Optional[str] = None

        if ffprobe:
            try:
                res = subprocess.run(
                    [
                        ffprobe,
                        "-v", "error",
                        "-select_streams", "v:0",
                        "-show_entries",
                        "stream=codec_name,codec_tag_string,width,height,duration:format=duration:stream_side_data=rotation",
                        "-of", "json",
                        source_path,
                    ],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if res.returncode == 0:
                    data = json.loads(res.stdout or "{}")
                    fmt_dur = (data.get("format") or {}).get("duration")
                    if fmt_dur:
                        try:
                            d = float(fmt_dur)
                            if d > 0:
                                duration_sec = d
                        except ValueError:
                            pass

                    streams = data.get("streams") or []
                    if streams:
                        st = streams[0]
                        if duration_sec is None and st.get("duration"):
                            try:
                                d = float(st["duration"])
                                if d > 0:
                                    duration_sec = d
                            except ValueError:
                                pass

                        w = int(st.get("width") or 0)
                        h = int(st.get("height") or 0)
                        rot = 0
                        for sd in st.get("side_data_list") or []:
                            if "rotation" in sd:
                                try:
                                    rot = int(sd["rotation"])
                                except (TypeError, ValueError):
                                    pass
                        if w > 0 and h > 0:
                            if abs(rot) % 180 == 90:
                                width, height = h, w
                            else:
                                width, height = w, h

                        cname = str(st.get("codec_name") or "").strip()
                        ctag = str(st.get("codec_tag_string") or "").strip()
                        if cname and ctag and ctag not in ("[0][0][0][0]", "0x0000"):
                            codec_name = f"{cname} / {ctag}"
                        elif cname:
                            codec_name = cname
                        elif ctag:
                            codec_name = ctag

                        lower = codec_name.lower()
                        if any(tok in lower for tok in ("vp09", "vp9", "av01", "av1", "hvc", "hev", "hevc")):
                            unsupported_warning = (
                                f"⚠️ Codec '{codec_name}' is NOT supported by PF1001 (needs H.264 / avc1)."
                            )
            except Exception:
                pass

        # Grab thumbnail PNG via ffmpeg
        thumb_png: Optional[bytes] = None
        if ffmpeg:
            seek_sec = min(1.0, max(0.0, (duration_sec or 0.0) * 0.1))
            try:
                res = subprocess.run(
                    [
                        ffmpeg,
                        "-nostdin",
                        "-hide_banner",
                        "-loglevel", "error",
                        "-ss", f"{seek_sec:.2f}",
                        "-i", source_path,
                        "-frames:v", "1",
                        "-vf", "scale='min(640,iw)':'min(640,ih)':force_original_aspect_ratio=decrease",
                        "-f", "image2pipe",
                        "-vcodec", "png",
                        "pipe:1",
                    ],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=15,
                )
                if res.returncode == 0 and res.stdout:
                    thumb_png = res.stdout
            except Exception:
                pass

        return VideoInfo(
            duration_sec=duration_sec,
            width=width,
            height=height,
            codec_name=codec_name,
            unsupported_warning=unsupported_warning,
            thumbnail_png=thumb_png,
        )

    def transcode_for_frame(
        self,
        source_path: str,
        ffmpeg_path: str,
        is_cancelled: Callable[[], bool],
        on_progress: Callable[[float], None],
    ) -> Tuple[str, str]:
        """Transcodes any video into PF1001-compatible H.264 (Main@3.1, yuv420p, max 1280x800) + AAC MP4."""
        if not (os.path.isfile(ffmpeg_path) and os.access(ffmpeg_path, os.X_OK)):
            raise FFmpegNotFoundError()

        total_duration = self.probe_duration_seconds(source_path, ffmpeg_path)

        temp_dir = os.path.join(tempfile.gettempdir(), "FrameCommanderTranscode")
        os.makedirs(temp_dir, exist_ok=True)

        base_name = os.path.splitext(os.path.basename(source_path))[0]
        dest_name = f"{base_name}.mp4"
        temp_path = os.path.join(temp_dir, f"{uuid.uuid4().hex}_{dest_name}")

        cmd = [
            ffmpeg_path,
            "-nostdin",
            "-y",
            "-hide_banner",
            "-loglevel", "error",
            "-i", source_path,
            "-vf", "scale='min(1280,iw)':'min(800,ih)':force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "-c:v", "libx264",
            "-profile:v", "main",
            "-level", "3.1",
            "-pix_fmt", "yuv420p",
            "-preset", "fast",
            "-crf", "23",
            "-c:a", "aac",
            "-b:a", "128k",
            "-ac", "2",
            "-movflags", "+faststart",
            "-progress", "pipe:1",
            "-nostats",
            temp_path,
        ]

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            bufsize=1,
        )

        stderr_chunks: list[str] = []

        def _drain_stderr() -> None:
            assert proc.stderr is not None
            stderr_chunks.append(proc.stderr.read())

        err_thread = threading.Thread(target=_drain_stderr, daemon=True)
        err_thread.start()

        with self._lock:
            self._active_process = proc

        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                    val_str = line.split("=", 1)[1]
                    try:
                        micros = float(val_str)
                        if micros >= 0 and total_duration and total_duration > 0:
                            secs = micros / 1_000_000.0
                            pct = min(0.99, max(0.0, secs / total_duration))
                            on_progress(pct)
                    except ValueError:
                        pass
                elif line == "progress=end":
                    on_progress(1.0)

                if is_cancelled():
                    proc.terminate()
                    break

            proc.wait()
            err_thread.join(timeout=5.0)
        finally:
            with self._lock:
                if self._active_process is proc:
                    self._active_process = None

        if is_cancelled():
            self._cleanup(temp_path)
            raise TranscodeCancelledError()

        if proc.returncode != 0:
            self._cleanup(temp_path)
            err_text = "".join(stderr_chunks).strip() or f"exit code {proc.returncode}"
            raise VideoTranscodeError(f"Video transcoding failed: {err_text}")

        on_progress(1.0)
        return (temp_path, dest_name)

    @staticmethod
    def _cleanup(path: str) -> None:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


video_transcoder = VideoTranscoder()

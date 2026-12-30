"""ADB client for communicating with PF1001 / Android digital photo frames over USB & Wi-Fi."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
import errno
import hashlib
import os
import re
import select
import shutil
import socket
import subprocess
import tempfile
import time
from typing import Callable, Optional, Tuple
from urllib.parse import quote

from .config import config
from .image_resizer import prepare_for_frame_if_needed
from .models import (
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    DeviceInfo,
    DiskUsageInfo,
    FileEntry,
    Formatters,
    FrameStorage,
    StorageKind,
)
from .video_transcoder import FFmpegNotFoundError, TranscodeCancelledError, video_transcoder


class ADBError(Exception):
    pass


class ADBNotFoundError(ADBError):
    def __init__(self) -> None:
        super().__init__(
            "Could not find `adb`. Please install android-tools / android-platform-tools "
            "(e.g. `sudo dnf install android-tools` or `sudo apt install adb`), "
            "or select it via Commands → Set ADB Executable…"
        )


@dataclass(frozen=True)
class CommandResult:
    status: int
    stdout: str
    stderr: str


class ADBClient:
    _LAST_WIFI_HOST_KEY = "last_wifi_host"
    _SAVED_ADB_PATH_KEY = "adb_path"

    def __init__(self) -> None:
        self.preview_cache_dir = os.path.join(tempfile.gettempdir(), "FrameCommanderPreviewCache")
        os.makedirs(self.preview_cache_dir, exist_ok=True)

    @property
    def last_wifi_host(self) -> Optional[str]:
        return config.get_str(self._LAST_WIFI_HOST_KEY)

    @last_wifi_host.setter
    def last_wifi_host(self, value: Optional[str]) -> None:
        config.set_str(self._LAST_WIFI_HOST_KEY, value)

    @property
    def saved_adb_path(self) -> Optional[str]:
        return config.get_str(self._SAVED_ADB_PATH_KEY)

    @saved_adb_path.setter
    def saved_adb_path(self, value: Optional[str]) -> None:
        config.set_str(self._SAVED_ADB_PATH_KEY, value)

    def find_adb_path(self) -> Optional[str]:
        saved = self.saved_adb_path
        if saved and os.path.isfile(saved) and os.access(saved, os.X_OK):
            return saved

        which = shutil.which("adb")
        if which:
            return which

        candidates = [
            "/usr/bin/adb",
            "/usr/local/bin/adb",
            os.path.expanduser("~/.local/bin/adb"),
            os.path.expanduser("~/.local/share/platform-tools/adb"),
            os.path.expanduser("~/Android/Sdk/platform-tools/adb"),
            "/opt/android-sdk/platform-tools/adb",
            "/snap/bin/adb",
        ]
        for path in candidates:
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
        return None

    def run_adb(self, arguments: list[str], serial: Optional[str] = None, timeout: Optional[float] = None) -> CommandResult:
        adb_path = self.find_adb_path()
        if not adb_path:
            raise ADBNotFoundError()

        cmd = [adb_path]
        if serial:
            cmd += ["-s", serial]
        cmd += arguments

        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
        return CommandResult(status=proc.returncode, stdout=proc.stdout or "", stderr=proc.stderr or "")

    def detect_device(self) -> Optional[DeviceInfo]:
        res = self.run_adb(["devices", "-l"], timeout=10)
        lines = res.stdout.replace("\r", "").split("\n")

        candidates: list[Tuple[str, str, str]] = []
        for line in lines:
            trimmed = line.strip()
            if not trimmed or trimmed.startswith("List of devices") or trimmed.startswith("*"):
                continue
            parts = trimmed.split()
            if len(parts) < 2:
                continue
            serial, state = parts[0], parts[1]
            if state == "offline" and ":" in serial:
                # Prune stale offline Wi-Fi connections automatically
                try:
                    self.run_adb(["disconnect", serial], timeout=4)
                except Exception:
                    pass
                continue
            if state != "device":
                continue

            model = "Android Frame"
            product = ""
            for token in parts[2:]:
                if token.startswith("model:"):
                    model = token[len("model:"):]
                elif token.startswith("product:"):
                    product = token[len("product:"):]
            candidates.append((serial, model, product))

        for serial, model, product in candidates:
            try:
                ver_res = self.run_adb(
                    [
                        "shell",
                        'printf "VER=%s\\n" "$(getprop ro.build.version.release)"; '
                        "dumpsys power 2>/dev/null | grep mWakefulness=",
                    ],
                    serial=serial,
                    timeout=3,
                )
                if ver_res.status == 0:
                    version = ""
                    is_asleep = False
                    for ln in ver_res.stdout.replace("\r", "").splitlines():
                        s = ln.strip()
                        if s.startswith("VER="):
                            version = s[4:].strip()
                        elif "mWakefulness=" in s:
                            state_val = s.split("mWakefulness=", 1)[1].strip()
                            is_asleep = state_val != "Awake"
                    return DeviceInfo(
                        serial=serial,
                        model=model,
                        android_version=version,
                        product=product,
                        is_asleep=is_asleep,
                    )
            except subprocess.TimeoutExpired:
                # Stale/zombie Wi-Fi ADB session (e.g. frame rebooted and got a new DHCP IP)
                if ":" in serial:
                    try:
                        self.run_adb(["disconnect", serial], timeout=4)
                    except Exception:
                        pass
                continue
            except Exception:
                continue

        return None

    def connect_wifi(self, host: str) -> str:
        trimmed = host.strip()
        if not trimmed:
            raise ADBError("Please enter an IP address.")
        target = trimmed if ":" in trimmed else f"{trimmed}:5555"
        res = self.run_adb(["connect", target], timeout=12)
        out = (res.stdout + " " + res.stderr).replace("\r", "").strip()
        low = out.lower()
        if res.status != 0 or "failed" in low or "cannot" in low or "refused" in low:
            raise ADBError(out or f"Failed to connect to {target}.")
        ip_only = target.split(":", 1)[0]
        self.last_wifi_host = ip_only
        return out

    def disconnect_wifi(self) -> None:
        try:
            self.run_adb(["disconnect"], timeout=8)
        except Exception:
            pass

    def shutdown_adb_server(self) -> None:
        try:
            self.run_adb(["disconnect"], timeout=5)
        except Exception:
            pass
        try:
            self.run_adb(["kill-server"], timeout=5)
        except Exception:
            pass

    @staticmethod
    def _is_expected_disconnect_error(stderr: str) -> bool:
        low = stderr.lower()
        return any(
            tok in low
            for tok in ("closed", "offline", "broken pipe", "reset by peer", "not found")
        )

    def sleep_screen(self, serial: str) -> None:
        """Turns off the frame's display/backlight while keeping Wi-Fi ADB awake."""
        res = self.run_adb(["shell", "input keyevent 223"], serial=serial, timeout=8)
        if res.status != 0 and res.stderr.strip():
            raise ADBError(res.stderr.strip())

    def wake_screen(self, serial: str) -> None:
        """Wakes the frame's display/backlight back up."""
        res = self.run_adb(["shell", "input keyevent 224"], serial=serial, timeout=8)
        if res.status != 0 and res.stderr.strip():
            raise ADBError(res.stderr.strip())

    def power_off(self, serial: str) -> None:
        try:
            res = self.run_adb(["shell", "svc power shutdown || reboot -p"], serial=serial, timeout=5)
        except subprocess.TimeoutExpired:
            # Expected over Wi-Fi ADB: the frame drops the network mid-shutdown without closing TCP.
            return
        if res.status != 0 and res.stderr.strip() and not self._is_expected_disconnect_error(res.stderr):
            raise ADBError(res.stderr.strip())

    def reboot(self, serial: str) -> None:
        try:
            res = self.run_adb(["shell", "svc power reboot || reboot"], serial=serial, timeout=5)
        except subprocess.TimeoutExpired:
            # Expected over Wi-Fi ADB: the frame drops the network mid-reboot without closing TCP.
            return
        if res.status != 0 and res.stderr.strip() and not self._is_expected_disconnect_error(res.stderr):
            raise ADBError(res.stderr.strip())

    def detect_usb_device(self) -> Optional[DeviceInfo]:
        res = self.run_adb(["devices", "-l"], timeout=10)
        lines = res.stdout.replace("\r", "").split("\n")

        for line in lines:
            trimmed = line.strip()
            if not trimmed or trimmed.startswith("List of devices") or trimmed.startswith("*"):
                continue
            parts = trimmed.split()
            if len(parts) < 2 or parts[1] != "device":
                continue
            serial = parts[0]
            if ":" in serial:
                continue  # skip TCP/Wi-Fi devices

            model = "Android Frame"
            product = ""
            for token in parts[2:]:
                if token.startswith("model:"):
                    model = token[len("model:"):]
                elif token.startswith("product:"):
                    product = token[len("product:"):]
            return DeviceInfo(serial=serial, model=model, android_version="", product=product)
        return None

    def enable_persistent_wifi_adb(self) -> Tuple[Optional[str], str]:
        """Configures persistent Wi-Fi ADB on port 5555 via a one-time USB connection."""
        usb_dev = self.detect_usb_device()
        if not usb_dev:
            raise ADBError(
                "No photo frame detected over USB.\n\n"
                "To enable persistent Wi-Fi ADB:\n"
                "1. Connect the frame to your Linux PC with a USB data cable.\n"
                "2. Wait until the frame boots and connects to Wi-Fi.\n"
                "3. Open Wi-Fi… (Ctrl+K) and click \"Enable Persistent Wi-Fi (USB)\" once.\n"
                "4. Power off cleanly, unplug USB, and power the frame from a wall charger — "
                "port 5555 will stay enabled across reboots."
            )

        prop_res = self.run_adb(["shell", "setprop persist.adb.tcp.port 5555"], serial=usb_dev.serial, timeout=10)
        if prop_res.status != 0:
            raise ADBError(f"Failed to set persist.adb.tcp.port: {prop_res.stderr}")

        verify_res = self.run_adb(["shell", "getprop persist.adb.tcp.port"], serial=usb_dev.serial, timeout=10)
        verified_port = verify_res.stdout.replace("\r", "").strip()
        if verified_port != "5555":
            raise ADBError(
                f"Could not verify persist.adb.tcp.port=5555 (got '{verified_port}'). Root adbd is required."
            )

        tcp_res = self.run_adb(["tcpip", "5555"], serial=usb_dev.serial, timeout=10)
        if tcp_res.status != 0:
            raise ADBError(tcp_res.stderr.strip() or tcp_res.stdout.strip() or "adb tcpip 5555 failed.")

        time.sleep(1.5)

        detected_ip: Optional[str] = None
        try:
            ip_res = self.run_adb(["shell", "ip addr show wlan0 2>/dev/null"], serial=usb_dev.serial, timeout=8)
            for line in ip_res.stdout.splitlines():
                trimmed = line.strip()
                if trimmed.startswith("inet "):
                    parts = trimmed.split()
                    if len(parts) >= 2:
                        detected_ip = parts[1].split("/", 1)[0]
                        break
        except Exception:
            pass

        if detected_ip:
            try:
                self.connect_wifi(detected_ip)
            except Exception:
                pass
            return (
                detected_ip,
                f"Persistent Wi-Fi ADB (port 5555) is now enabled on {usb_dev.model}!\n\n"
                f"Current Wi-Fi IP: {detected_ip}:5555\n\n"
                "You can now power off the frame cleanly, unplug USB, and plug it into its wall charger. "
                "Port 5555 will stay enabled across reboots — use Wi-Fi… → Auto-Find if DHCP assigns a new IP.",
            )
        return (
            None,
            f"Persistent Wi-Fi ADB (port 5555) is now enabled on {usb_dev.model}!\n\n"
            "The frame isn't connected to Wi-Fi yet. Once it joins your Wi-Fi network, "
            "use Wi-Fi… → Auto-Find on Wi-Fi to connect wirelessly.",
        )

    def local_private_subnets(self) -> list[str]:
        """Returns local private IPv4 /24 prefixes (e.g. ['10.42.0', '192.168.1']) from active interfaces."""
        ips: list[str] = []
        ip_bin = shutil.which("ip") or "/usr/sbin/ip"
        if os.path.isfile(ip_bin) and os.access(ip_bin, os.X_OK):
            try:
                res = subprocess.run(
                    [ip_bin, "-4", "-o", "addr", "show", "up"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if res.returncode == 0:
                    for line in res.stdout.splitlines():
                        # Format: "2: enp0s3    inet 192.168.1.42/24 brd ..."
                        parts = line.split()
                        if len(parts) >= 4 and parts[1] != "lo" and parts[2] == "inet":
                            ips.append(parts[3].split("/", 1)[0])
            except Exception:
                pass

        if not ips:
            try:
                res = subprocess.run(
                    ["hostname", "-I"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if res.returncode == 0:
                    ips.extend(res.stdout.split())
            except Exception:
                pass

        subnets: list[str] = []
        seen: set[str] = set()
        for ip in ips:
            parts = ip.split(".")
            if len(parts) != 4:
                continue
            try:
                octets = [int(p) for p in parts]
            except ValueError:
                continue
            is_private = (
                octets[0] == 10
                or (octets[0] == 192 and octets[1] == 168)
                or (octets[0] == 172 and 16 <= octets[1] <= 31)
            )
            if not is_private:
                continue
            prefix = f"{octets[0]}.{octets[1]}.{octets[2]}"
            if prefix not in seen:
                seen.add(prefix)
                subnets.append(prefix)
        return subnets

    @staticmethod
    def _probe_tcp(ip: str, port: int, timeout_ms: int = 350) -> bool:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setblocking(False)
            err = sock.connect_ex((ip, port))
            if err == 0:
                return True
            if err not in (errno.EINPROGRESS, errno.EWOULDBLOCK):
                return False
            _, writable, _ = select.select([], [sock], [], timeout_ms / 1000.0)
            if not writable:
                return False
            so_err = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            return so_err == 0
        except OSError:
            return False
        finally:
            try:
                sock.close()
            except OSError:
                pass

    def scan_for_wifi_frames(self, port: int = 5555) -> list[str]:
        """Scans local private /24 subnets in parallel for an open ADB TCP port."""
        candidates: list[str] = []
        seen: set[str] = set()

        last = self.last_wifi_host
        if last:
            candidates.append(last)
            seen.add(last)

        for prefix in self.local_private_subnets():
            for host in range(1, 255):
                ip = f"{prefix}.{host}"
                if ip not in seen:
                    seen.add(ip)
                    candidates.append(ip)

        if not candidates:
            return []

        open_hosts: list[str] = []
        with ThreadPoolExecutor(max_workers=64) as pool:
            futures = {pool.submit(self._probe_tcp, ip, port, 350): ip for ip in candidates}
            for fut in as_completed(futures):
                ip = futures[fut]
                try:
                    if fut.result():
                        open_hosts.append(ip)
                except Exception:
                    pass

        # Preserve priority order (last_wifi_host first if present)
        order = {ip: idx for idx, ip in enumerate(candidates)}
        open_hosts.sort(key=lambda ip: order.get(ip, 999999))
        return open_hosts

    def list_storages(self, serial: str, use_sm: bool = True) -> list[FrameStorage]:
        storages: list[FrameStorage] = [
            FrameStorage("pictures", "Pictures", "/sdcard/Pictures", StorageKind.INTERNAL_PICTURES, True),
            FrameStorage("aimor", "Wi-Fi Photos", "/sdcard/aimor/image", StorageKind.WIFI_PHOTOS, True),
            FrameStorage("internal", "Internal (/sdcard)", "/sdcard", StorageKind.INTERNAL_ROOT, True),
        ]

        sm_line = "sm list-volumes public 2>/dev/null" if use_sm else ""
        script = (
            f"{sm_line}\n"
            'echo "---STORAGE---"\n'
            "for d in /storage/* /mnt/media_rw/* /mnt/extsd /mnt/usbhost*; do\n"
            '  [ -d "$d" ] || continue\n'
            '  b="${d##*/}"\n'
            '  case "$b" in emulated|self|usbotg|.) continue ;; esac\n'
            '  if [ -r "$d" ]; then echo "$d"; fi\n'
            "done\n"
        )

        found_external: list[Tuple[str, str, StorageKind]] = []
        seen_uuids: set[str] = set()

        try:
            res = self.run_adb(["shell", script], serial=serial, timeout=12)
            if res.status == 0:
                output = res.stdout.replace("\r", "")
                sections = output.split("---STORAGE---")
                if sections:
                    for line in sections[0].splitlines():
                        parts = line.split()
                        if len(parts) >= 3 and parts[1] == "mounted":
                            vol_id = parts[0]
                            vol_uuid = parts[2]
                            if vol_uuid != "null" and vol_uuid not in seen_uuids:
                                seen_uuids.add(vol_uuid)
                                is_usb = "8," in vol_id
                                path = f"/storage/{vol_uuid}"
                                label = f"USB ({vol_uuid})" if is_usb else f"SD Card ({vol_uuid})"
                                found_external.append(
                                    (label, path, StorageKind.USB_DRIVE if is_usb else StorageKind.EXTERNAL_SD)
                                )
                if len(sections) > 1:
                    for raw_line in sections[1].splitlines():
                        path = raw_line.strip()
                        if not path:
                            continue
                        base = os.path.basename(path)
                        if base in seen_uuids:
                            continue
                        seen_uuids.add(base)
                        is_usb = "usb" in base.lower()
                        label = f"USB ({base})" if is_usb else f"SD Card ({base})"
                        found_external.append(
                            (label, path, StorageKind.USB_DRIVE if is_usb else StorageKind.EXTERNAL_SD)
                        )
        except Exception:
            pass

        if not found_external:
            storages.append(
                FrameStorage("sd-none", "SD Card (not inserted)", "/storage", StorageKind.EXTERNAL_SD, False)
            )
        else:
            for label, path, kind in found_external:
                storages.append(FrameStorage(f"ext-{path}", label, path, kind, True))

        return storages

    def disk_usage(self, serial: str, path: str) -> Optional[DiskUsageInfo]:
        q_path = Formatters.shell_quote(path)
        try:
            res = self.run_adb(["shell", f"df {q_path} 2>/dev/null"], serial=serial, timeout=8)
            if res.status != 0:
                return None
        except Exception:
            return None

        lines = [
            ln.strip()
            for ln in res.stdout.replace("\r", "").splitlines()
            if ln.strip() and not ln.strip().startswith("Filesystem")
        ]
        if not lines:
            return None
        parts = lines[-1].split()
        if len(parts) >= 4:
            return DiskUsageInfo(total=parts[1], free=parts[3])
        return None

    def list_directory(self, serial: str, path: str, show_hidden: bool) -> list[FileEntry]:
        clean_path = path if path else "/"
        q_path = Formatters.shell_quote(clean_path)
        glob_expr = '"$DIR"/* "$DIR"/.*' if show_hidden else '"$DIR"/*'
        script = (
            f"DIR={q_path}\n"
            '[ -d "$DIR" ] || { echo "__NOT_A_DIR__"; exit 1; }\n'
            f"for f in {glob_expr}; do\n"
            '  [ -e "$f" ] || [ -L "$f" ] || continue\n'
            '  b="${f##*/}"\n'
            '  [ "$b" = "." ] || [ "$b" = ".." ] && continue\n'
            '  if [ -d "$f" ]; then t="D"; else t="F"; fi\n'
            '  stat -L -c "${t}|%s|%Y|%n" "$f" 2>/dev/null || stat -c "${t}|%s|%Y|%n" "$f" 2>/dev/null\n'
            "done\n"
        )

        res = self.run_adb(["shell", script], serial=serial, timeout=20)
        out = res.stdout.replace("\r", "")
        if "__NOT_A_DIR__" in out:
            raise ADBError(f"Directory not found on frame: {clean_path}")

        entries: list[FileEntry] = []
        for line in out.splitlines():
            if not line:
                continue
            parts = line.split("|", 3)
            if len(parts) != 4:
                continue
            is_dir = parts[0] == "D"
            try:
                size = int(parts[1])
            except ValueError:
                size = 0
            try:
                mtime: Optional[float] = float(parts[2])
            except ValueError:
                mtime = None
            full_path = parts[3].replace("//", "/")
            name = os.path.basename(full_path)
            if not name or name in (".", ".."):
                continue
            entries.append(
                FileEntry(
                    name=name,
                    path=full_path,
                    is_directory=is_dir,
                    size=size,
                    modified_timestamp=mtime,
                )
            )
        return entries

    def count_local_files(self, paths: list[str]) -> int:
        """Recursively counts all files under `paths`, matching `push(...)` traversal."""
        total = 0
        for p in paths:
            if not os.path.exists(p):
                continue
            if os.path.isdir(p):
                try:
                    children = [os.path.join(p, name) for name in os.listdir(p)]
                except OSError:
                    continue
                total += self.count_local_files(children)
            else:
                total += 1
        return total

    def push(
        self,
        serial: str,
        local_path: str,
        remote_dir: str,
        resize_images: bool,
        sharpen_images: bool = False,
        transcode_videos: bool = False,
        ffmpeg_path: Optional[str] = None,
        is_cancelled: Callable[[], bool] = lambda: False,
        on_phase_progress: Optional[Callable[[str, Optional[float]], None]] = None,
        on_file_event: Optional[Callable[[str, str, Optional[str], Optional[float]], None]] = None,
    ) -> None:
        if is_cancelled():
            raise TranscodeCancelledError()

        if not os.path.exists(local_path):
            raise ADBError(f"Local file not found: {local_path}")

        if os.path.isdir(local_path):
            dest_subdir = Formatters.join_posix(remote_dir, os.path.basename(local_path))
            self.mkdir(serial=serial, remote_path=dest_subdir)
            for child_name in sorted(os.listdir(local_path)):
                if is_cancelled():
                    raise TranscodeCancelledError()
                child_path = os.path.join(local_path, child_name)
                self.push(
                    serial=serial,
                    local_path=child_path,
                    remote_dir=dest_subdir,
                    resize_images=resize_images,
                    sharpen_images=sharpen_images,
                    transcode_videos=transcode_videos,
                    ffmpeg_path=ffmpeg_path,
                    is_cancelled=is_cancelled,
                    on_phase_progress=on_phase_progress,
                    on_file_event=on_file_event,
                )
            return

        temp_to_cleanup: Optional[str] = None
        filename = os.path.basename(local_path)
        ext = os.path.splitext(filename)[1].lstrip(".").lower()

        if transcode_videos and ext in VIDEO_EXTENSIONS:
            ffmpeg = ffmpeg_path or video_transcoder.find_ffmpeg_path()
            if not ffmpeg:
                raise FFmpegNotFoundError()
            if on_phase_progress:
                on_phase_progress(f"Transcoding {filename}… 0%", 0.0)
            if on_file_event:
                on_file_event("preparing", filename, "Transcoding", 0.0)

            def _progress(frac: float) -> None:
                if on_phase_progress:
                    pct = int(round(frac * 100))
                    on_phase_progress(f"Transcoding {filename}… {pct}%", frac)
                if on_file_event:
                    on_file_event("preparing", filename, "Transcoding", frac)

            temp_path, dest_name = video_transcoder.transcode_for_frame(
                source_path=local_path,
                ffmpeg_path=ffmpeg,
                is_cancelled=is_cancelled,
                on_progress=_progress,
            )
            source_path = temp_path
            temp_to_cleanup = temp_path
            if on_phase_progress:
                on_phase_progress(f"Uploading {dest_name} to frame…", None)
        elif (resize_images or sharpen_images) and ext in IMAGE_EXTENSIONS:
            if resize_images:
                prep_action = "Resizing & sharpening" if sharpen_images else "Resizing"
            else:
                prep_action = "Sharpening"
            if on_file_event:
                on_file_event("preparing", filename, prep_action, None)
            prepared = prepare_for_frame_if_needed(
                local_path,
                ffmpeg_path=ffmpeg_path,
                resize=resize_images,
                sharpen=sharpen_images,
            )
            if prepared:
                source_path, dest_name = prepared
                temp_to_cleanup = source_path
            else:
                source_path = local_path
                dest_name = filename
        else:
            source_path = local_path
            dest_name = filename

        try:
            if is_cancelled():
                raise TranscodeCancelledError()

            if on_file_event:
                on_file_event("uploading", dest_name, None, None)

            remote_target = Formatters.join_posix(remote_dir, dest_name)
            res = self.run_adb(["push", source_path, remote_target], serial=serial)
            if res.status != 0:
                raise ADBError(res.stderr.strip() or res.stdout.strip() or "adb push failed.")

            self.trigger_media_scan(serial=serial, remote_path=remote_target)
            if on_file_event:
                on_file_event("finished", dest_name, None, None)
        finally:
            if temp_to_cleanup and os.path.exists(temp_to_cleanup):
                try:
                    os.remove(temp_to_cleanup)
                except OSError:
                    pass

    def pull(self, serial: str, remote_path: str, local_dir: str) -> None:
        name = os.path.basename(remote_path.rstrip("/"))
        dest_path = os.path.join(local_dir, name)
        res = self.run_adb(["pull", remote_path, dest_path], serial=serial)
        if res.status != 0:
            raise ADBError(res.stderr.strip() or res.stdout.strip() or "adb pull failed.")

    def mkdir(self, serial: str, remote_path: str) -> None:
        q = Formatters.shell_quote(remote_path)
        res = self.run_adb(["shell", f"mkdir -p {q}"], serial=serial, timeout=10)
        if res.status != 0:
            raise ADBError(res.stderr.strip() or res.stdout.strip() or "mkdir failed.")

    def delete(self, serial: str, remote_path: str) -> None:
        trimmed = remote_path.strip("/")
        if not trimmed or trimmed in ("sdcard", "storage", "system", "data"):
            raise ADBError(f"Refusing to delete protected path: {remote_path}")
        q = Formatters.shell_quote(remote_path)
        res = self.run_adb(["shell", f"rm -rf {q}"], serial=serial, timeout=30)
        if res.status != 0:
            raise ADBError(res.stderr.strip() or res.stdout.strip() or "delete failed.")

        canonical = self.canonical_emulated_path(remote_path)
        if canonical.startswith("/storage/emulated/0/aimor/image/"):
            file_name = os.path.basename(canonical)
            thumb_path = f"/storage/emulated/0/aimor/thumbnail/{file_name}.jpg"
            q_thumb = Formatters.shell_quote(thumb_path)
            try:
                self.run_adb(["shell", f"rm -f {q_thumb}"], serial=serial, timeout=10)
            except Exception:
                pass
            self.remove_from_media_store(serial=serial, canonical_path=thumb_path)

        self.remove_from_media_store(serial=serial, canonical_path=canonical)
        self.trigger_media_scan(serial=serial, remote_path=remote_path)

    def rename(self, serial: str, old_path: str, new_path: str) -> None:
        q_old = Formatters.shell_quote(old_path)
        q_new = Formatters.shell_quote(new_path)
        res = self.run_adb(["shell", f"mv {q_old} {q_new}"], serial=serial, timeout=15)
        if res.status != 0:
            raise ADBError(res.stderr.strip() or res.stdout.strip() or "rename failed.")
        self.remove_from_media_store(serial=serial, canonical_path=self.canonical_emulated_path(old_path))
        self.trigger_media_scan(serial=serial, remote_path=old_path)
        self.trigger_media_scan(serial=serial, remote_path=new_path)

    @staticmethod
    def canonical_emulated_path(path: str) -> str:
        if path == "/sdcard":
            return "/storage/emulated/0"
        if path.startswith("/sdcard/"):
            return "/storage/emulated/0/" + path[len("/sdcard/"):]
        return path

    def remove_from_media_store(self, serial: str, canonical_path: str) -> None:
        sql_safe = canonical_path.replace("'", "''")
        where_clause = f"_data='{sql_safe}' OR _data LIKE '{sql_safe}/%'"
        q_where = Formatters.shell_quote(where_clause)
        try:
            self.run_adb(
                ["shell", f"content delete --uri content://media/external/file --where {q_where} 2>/dev/null"],
                serial=serial,
                timeout=10,
            )
        except Exception:
            pass

    def sync_aimor_gallery(self, serial: str) -> None:
        """Keeps AiMor's internal SQLite DB (`db_aimor.db`), thumbnail cache, and live slideshow in sync."""
        cleanup_script = r"""
for t in /sdcard/aimor/thumbnail/*.jpg; do
  [ -f "$t" ] || continue
  base="${t##*/}"
  img="/sdcard/aimor/image/${base%.jpg}"
  if [ ! -f "$img" ]; then
    rm -f "$t"
  fi
done

content query --uri content://media/external/file --projection _data --where "_data LIKE '%/aimor/thumbnail/%'" 2>/dev/null | \
while IFS= read -r line; do
  case "$line" in
    Row:*)
      p="${line#*_data=}"
      p="${p%% *}"
      if [ -n "$p" ] && [ ! -f "$p" ]; then
        content delete --uri content://media/external/file --where "_data='$p'" >/dev/null 2>&1
      fi
      ;;
  esac
done
"""
        try:
            self.run_adb(["shell", cleanup_script], serial=serial, timeout=20)
        except Exception:
            pass

        # 2. Query MediaStore images & videos and build safe SQLite INSERTs
        media_insert_sql: list[str] = []
        now_ms = int(time.time() * 1000)
        now_str = datetime.now().strftime("%Y/%m/%d %H:%M")
        sql_now_str = now_str.replace("'", "''")

        # 2a. Register any images from MediaStore missing in MEDIA_BEAN (e.g. .jpeg files AiMor skips)
        try:
            img_res = self.run_adb(
                [
                    "shell",
                    "content query --uri content://media/external/images/media "
                    "--projection _id:_data:width:height 2>/dev/null",
                ],
                serial=serial,
                timeout=15,
            )
            if img_res.status == 0:
                img_pattern = re.compile(
                    r"_id=(?P<id>[^,]+),\s*_data=(?P<data>.+?),\s*width=(?P<w>[^,]+),\s*height=(?P<h>.+)$"
                )
                for line in img_res.stdout.replace("\r", "").splitlines():
                    if not line.startswith("Row:"):
                        continue
                    m = img_pattern.search(line)
                    if not m:
                        continue
                    img_path = m.group("data").strip()
                    if not img_path:
                        continue
                    if (
                        "/aimor/thumbnail/" in img_path
                        or "/.thumbnails/" in img_path
                        or "/Android/" in img_path
                    ):
                        continue
                    try:
                        img_id = int(m.group("id").strip())
                    except ValueError:
                        img_id = 0
                    try:
                        width = float(m.group("w").strip())
                    except ValueError:
                        width = 1280.0
                    try:
                        height = float(m.group("h").strip())
                    except ValueError:
                        height = 800.0

                    file_name = os.path.basename(img_path)
                    sql_path = img_path.replace("'", "''")
                    sql_name = file_name.replace("'", "''")

                    sql = (
                        "INSERT INTO MEDIA_BEAN (DEST_FILE_NAME, MEDIA_TYPE, IS_DISPLAY, TITLE, U_ID, "
                        "MEDIA_PATH, IS_AUTO_PLAY, DURATION, MUTE, SCALE_TYPE, MAX_SCALE, MIN_SCALE, "
                        "M_MULTIPLE, FOCUS_X, FOCUS_Y, TAKEN_PIC_TIME, UPLOAD_TIME, UPLOAD_TIME_LONG, "
                        "PHOTO_WIDTH, PHOTOHEIGHT, LIKED, GROUP_LABEL, MEDIA_STORE_ID) "
                        f"SELECT '{sql_name}', 0, 0, '{sql_name}', 0, '{sql_path}', 0, 0.0, 0, 1, "
                        f"1.0, 1.0, 1.0, 0.5, 0.5, '{now_ms}', '{sql_now_str}', {now_ms}, {width}, "
                        f"{height}, 0, '', {img_id} "
                        f"WHERE NOT EXISTS (SELECT 1 FROM MEDIA_BEAN WHERE MEDIA_PATH='{sql_path}');"
                    )
                    media_insert_sql.append(sql)
        except Exception:
            pass

        # 2b. Register any videos from MediaStore missing in MEDIA_BEAN
        try:
            vid_res = self.run_adb(
                [
                    "shell",
                    "content query --uri content://media/external/video/media "
                    "--projection _id:_data:duration:width:height 2>/dev/null",
                ],
                serial=serial,
                timeout=15,
            )
            if vid_res.status == 0:
                pattern = re.compile(
                    r"_id=(?P<id>[^,]+),\s*_data=(?P<data>.+?),\s*duration=(?P<dur>[^,]+),\s*width=(?P<w>[^,]+),\s*height=(?P<h>.+)$"
                )
                for line in vid_res.stdout.replace("\r", "").splitlines():
                    if not line.startswith("Row:"):
                        continue
                    m = pattern.search(line)
                    if not m:
                        continue
                    vid_path = m.group("data").strip()
                    if not vid_path:
                        continue
                    try:
                        vid_id = int(m.group("id").strip())
                    except ValueError:
                        vid_id = 0
                    try:
                        dur = float(m.group("dur").strip())
                    except ValueError:
                        dur = 0.0
                    try:
                        width = float(m.group("w").strip())
                    except ValueError:
                        width = 1280.0
                    try:
                        height = float(m.group("h").strip())
                    except ValueError:
                        height = 720.0

                    file_name = os.path.basename(vid_path)
                    sql_path = vid_path.replace("'", "''")
                    sql_name = file_name.replace("'", "''")

                    sql = (
                        "INSERT INTO MEDIA_BEAN (DEST_FILE_NAME, MEDIA_TYPE, IS_DISPLAY, TITLE, U_ID, "
                        "MEDIA_PATH, IS_AUTO_PLAY, DURATION, MUTE, SCALE_TYPE, MAX_SCALE, MIN_SCALE, "
                        "M_MULTIPLE, FOCUS_X, FOCUS_Y, TAKEN_PIC_TIME, UPLOAD_TIME, UPLOAD_TIME_LONG, "
                        "PHOTO_WIDTH, PHOTOHEIGHT, LIKED, GROUP_LABEL, MEDIA_STORE_ID) "
                        f"SELECT '{sql_name}', 1, 0, '{sql_name}', 0, '{sql_path}', 1, {dur}, 0, 1, "
                        f"1.0, 1.0, 1.0, 0.5, 0.5, '{now_ms}', '{sql_now_str}', {now_ms}, {width}, "
                        f"{height}, 0, '', {vid_id} "
                        f"WHERE NOT EXISTS (SELECT 1 FROM MEDIA_BEAN WHERE MEDIA_PATH='{sql_path}');"
                    )
                    media_insert_sql.append(sql)
        except Exception:
            pass

        insert_cmds = ""
        for sql in media_insert_sql:
            q_sql = Formatters.shell_quote(sql)
            insert_cmds += f'  /system/xbin/sqlite3 "$DB" {q_sql}\n'

        db_script = (
            'DB="/data/data/com.efercro.os.aimor/databases/db_aimor.db"\n'
            'if [ -f "$DB" ] && [ -x /system/xbin/sqlite3 ]; then\n'
            "  am force-stop com.efercro.os.aimor\n"
            "  sleep 1\n"
            '  /system/xbin/sqlite3 "$DB" "SELECT _id, MEDIA_PATH FROM MEDIA_BEAN;" | while IFS="|" read -r id path; do\n'
            '    if [ -n "$path" ] && [ ! -f "$path" ]; then\n'
            '      /system/xbin/sqlite3 "$DB" "DELETE FROM MEDIA_BEAN WHERE _id=$id;"\n'
            "    fi\n"
            "  done\n"
            f"{insert_cmds}"
            "  chown system:system /data/data/com.efercro.os.aimor/databases/db_aimor.db* 2>/dev/null || true\n"
            "  am start -n com.efercro.os.aimor/cn.nineox.robot.aimor.activity.MainActivity >/dev/null 2>&1\n"
            "fi\n"
        )
        try:
            self.run_adb(["shell", db_script], serial=serial, timeout=25)
        except Exception:
            pass

    def trigger_media_scan(self, serial: str, remote_path: str) -> None:
        canonical = self.canonical_emulated_path(remote_path)
        escaped = quote(canonical, safe="/:@!$&'()*+,;=-._~")
        q_uri = Formatters.shell_quote(f"file://{escaped}")
        try:
            self.run_adb(
                ["shell", f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d {q_uri}"],
                serial=serial,
                timeout=10,
            )
        except Exception:
            pass

    def fetch_preview_file(self, serial: str, entry: FileEntry) -> str:
        mtime_int = int(entry.modified_timestamp or 0)
        safe_hash = hashlib.sha256(entry.path.encode("utf-8")).hexdigest()[:16]
        ext = entry.file_extension or "bin"
        cached_path = os.path.join(self.preview_cache_dir, f"{safe_hash}_{entry.size}_{mtime_int}.{ext}")

        if os.path.isfile(cached_path):
            return cached_path

        res = self.run_adb(["pull", entry.path, cached_path], serial=serial, timeout=30)
        if res.status != 0:
            raise ADBError(res.stderr.strip() or res.stdout.strip() or "Failed to pull preview file.")
        return cached_path


adb_client = ADBClient()

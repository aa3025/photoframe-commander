"""Data models and formatting helpers for FrameCommander."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import os
from typing import Optional


class PaneSide(Enum):
    LOCAL = "local"
    FRAME = "frame"

    @property
    def opposite(self) -> "PaneSide":
        return PaneSide.FRAME if self is PaneSide.LOCAL else PaneSide.LOCAL


class SortColumn(Enum):
    NAME = "name"
    SIZE = "size"
    DATE = "date"


IMAGE_EXTENSIONS: frozenset[str] = frozenset({
    "jpg", "jpeg", "png", "gif", "bmp", "webp", "heic", "heif", "tif", "tiff"
})

VIDEO_EXTENSIONS: frozenset[str] = frozenset({
    "mp4", "m4v", "mov", "mkv", "avi", "3gp", "webm", "flv", "wmv"
})


@dataclass(frozen=True)
class FileEntry:
    name: str
    path: str
    is_directory: bool
    size: int
    modified_timestamp: Optional[float]
    is_parent_link: bool = False

    @property
    def file_extension(self) -> str:
        _, ext = os.path.splitext(self.name)
        return ext.lstrip(".").lower()

    @property
    def is_image(self) -> bool:
        if self.is_directory or self.is_parent_link:
            return False
        return self.file_extension in IMAGE_EXTENSIONS

    @property
    def is_video(self) -> bool:
        if self.is_directory or self.is_parent_link:
            return False
        return self.file_extension in VIDEO_EXTENSIONS


class StorageKind(Enum):
    INTERNAL_PICTURES = "internal_pictures"
    WIFI_PHOTOS = "wifi_photos"
    INTERNAL_ROOT = "internal_root"
    EXTERNAL_SD = "external_sd"
    USB_DRIVE = "usb_drive"


@dataclass(frozen=True)
class FrameStorage:
    id: str
    label: str
    path: str
    kind: StorageKind
    is_available: bool


@dataclass(frozen=True)
class DeviceInfo:
    serial: str
    model: str
    android_version: str
    product: str
    is_asleep: bool = False


@dataclass(frozen=True)
class DiskUsageInfo:
    total: str
    free: str


class Formatters:
    @staticmethod
    def format_size(num_bytes: int) -> str:
        if num_bytes < 1024:
            return f"{num_bytes} B"
        value = float(num_bytes)
        for unit in ("KB", "MB", "GB", "TB"):
            value /= 1000.0
            if value < 1000.0 or unit == "TB":
                if value >= 100:
                    return f"{value:.0f} {unit}"
                elif value >= 10:
                    num = f"{value:.1f}".rstrip("0").rstrip(".")
                    return f"{num} {unit}"
                else:
                    num = f"{value:.2f}".rstrip("0").rstrip(".")
                    return f"{num} {unit}"
        return f"{num_bytes} B"

    @staticmethod
    def format_date(timestamp: Optional[float]) -> str:
        if timestamp is None or timestamp <= 86400:
            return "—"
        try:
            return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
        except (OSError, OverflowError, ValueError):
            return "—"

    @staticmethod
    def shell_quote(value: str) -> str:
        return "'" + value.replace("'", "'\\''") + "'"

    @staticmethod
    def join_posix(base: str, name: str) -> str:
        if base == "/":
            return "/" + name
        trimmed = base[:-1] if base.endswith("/") else base
        return trimmed + "/" + name

    @staticmethod
    def parent_posix(path: str) -> str:
        if not path or path == "/":
            return "/"
        trimmed = path.rstrip("/")
        if not trimmed:
            return "/"
        parent = os.path.dirname(trimmed)
        return parent if parent else "/"

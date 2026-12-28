"""Persistent XDG JSON configuration store for FrameCommander."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional


def _config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        cfg_dir = Path(base) / "frame-commander"
    else:
        cfg_dir = Path.home() / ".config" / "frame-commander"
    return cfg_dir / "config.json"


class Config:
    def __init__(self) -> None:
        self._path = _config_path()
        self._data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        try:
            if self._path.is_file():
                with self._path.open("r", encoding="utf-8") as fh:
                    parsed = json.load(fh)
                    if isinstance(parsed, dict):
                        return parsed
        except Exception:
            pass
        return {}

    def _save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(self._data, fh, indent=2)
            tmp.replace(self._path)
        except Exception:
            pass

    def get_str(self, key: str) -> Optional[str]:
        val = self._data.get(key)
        if isinstance(val, str) and val:
            return val
        return None

    def set_str(self, key: str, value: Optional[str]) -> None:
        if value:
            self._data[key] = value
        else:
            self._data.pop(key, None)
        self._save()


config = Config()

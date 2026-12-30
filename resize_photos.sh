#!/usr/bin/env bash
set -euo pipefail

# Resize & center-crop all images in the current working directory for the PF1001 photo frame (Linux):
#   1. Center-crops symmetrically to 16:10 (landscape) or 10:16 (portrait)
#   2. Resizes (downscales or upscales) to exact 1280x800 or 800x1280
#   3. Applies subtle sharpening after resize
#   4. Converts all non-.jpg formats (HEIC, JPEG, PNG, WebP, TIFF, BMP, GIF) to .jpg at 95% quality
#   5. Backs up every modified original into ./originals/ (created if missing, never overwriting existing backups)

TARGET_DIR="${1:-$PWD}"

if [ ! -d "$TARGET_DIR" ]; then
  echo "Error: directory not found: $TARGET_DIR" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

PYTHONPATH="$SCRIPT_DIR${PYTHONPATH:+:$PYTHONPATH}" python3 - "$TARGET_DIR" <<'PY'
import os
import shutil
import sys
from pathlib import Path

from frame_commander.image_resizer import prepare_for_frame_if_needed, image_dimensions
from frame_commander.models import IMAGE_EXTENSIONS

dir_path = Path(sys.argv[1]).resolve()
originals_dir = dir_path / "originals"


def unique_dest(base_name: str, src: Path) -> Path:
    candidate = dir_path / f"{base_name}.jpg"
    if candidate.name.lower() == src.name.lower() or not candidate.exists():
        return candidate
    idx = 1
    while True:
        alt = dir_path / f"{base_name}_{idx}.jpg"
        if not alt.exists():
            return alt
        idx += 1


def backup_original(src: Path) -> None:
    originals_dir.mkdir(parents=True, exist_ok=True)
    backup = originals_dir / src.name
    if not backup.exists():
        shutil.copy2(src, backup)


processed = 0
skipped = 0
failed = 0

entries = sorted(dir_path.iterdir(), key=lambda p: p.name.lower())
for entry in entries:
    if entry.name.startswith(".") or not entry.is_file():
        continue
    ext = entry.suffix.lstrip(".").lower()
    if ext not in IMAGE_EXTENSIONS:
        continue

    orig_dims = image_dimensions(str(entry))
    try:
        result = prepare_for_frame_if_needed(str(entry))
    except Exception as exc:
        print(f"FAIL: {entry.name} ({exc})", file=sys.stderr)
        failed += 1
        continue

    if result is None:
        dim_str = f"{orig_dims[0]}x{orig_dims[1]}" if orig_dims else "native"
        print(f"SKIP: {entry.name} (already {dim_str} .jpg)")
        skipped += 1
        continue

    temp_path, _dest_name = result
    try:
        new_dims = image_dimensions(temp_path)
        backup_original(entry)
        dest_path = unique_dest(entry.stem, entry)
        entry.unlink()
        shutil.move(temp_path, dest_path)
        o_str = f"{orig_dims[0]}x{orig_dims[1]}" if orig_dims else "?"
        n_str = f"{new_dims[0]}x{new_dims[1]}" if new_dims else "?"
        print(f"OK: {entry.name} ({o_str}) -> {dest_path.name} ({n_str})")
        processed += 1
    except Exception as exc:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        print(f"FAIL: {entry.name} ({exc})", file=sys.stderr)
        failed += 1

print(f"Done: {processed} resized/converted, {skipped} skipped, {failed} failed.")
if processed > 0:
    print(f"Originals backed up in: {originals_dir}")
if failed > 0:
    sys.exit(1)
PY

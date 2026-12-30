# FrameCommander

A native macOS (see the [linux_x64 branch](https://github.com/aa3025/photoframe-commander/tree/linux_x64) for Linux source code) Total Commander-style dual-pane file manager for Android-based digital photo frames (built and tested for the [**PF1001 / AEEZO Allwinner A33 Android 6.0.1** frame](https://www.amazon.co.uk/dp/B0GGB7LWX8) running **AiMor** over USB or Wi-Fi ADB).

![FrameCommander GUI](frame-commander.png)

## Quick Start Guide

### 1. Set Up the Frame First
Before using FrameCommander, power on your photo frame and complete its initial setup following the **instructions shipped with the frame** — including connecting it to the **same Wi-Fi network** as your Mac.

### 2. Install Prerequisites on macOS
Install `adb` (`android-platform-tools`) on your Mac:
- **MacPorts:** `sudo port install android-platform-tools`
- **Homebrew:** `brew install android-platform-tools`

*(Optional — for transcoding videos to H.264 on copy)* Install `ffmpeg`:
- **MacPorts:** `sudo port install ffmpeg`
- **Homebrew:** `brew install ffmpeg`

### 3. Open FrameCommander & Connect via USB
1. Copy `build/FrameCommander.app` to `~/Applications` (or `/Applications`) and open it *(or build from source with `./build.sh`)*.
2. Plug the frame into your Mac using a **USB-C data cable** (make sure it is not a charge-only cable).
3. Wait a few seconds for the frame to boot — the status dot in the top-left turns green (`AEEZO Android 6.0.1 (USB: ...)`) and the right pane opens `/sdcard/Pictures`.

### 4. (Optional) Enable Persistent Wi-Fi Access
Because the PF1001 receives power through the same USB-C port, enabling persistent Wi-Fi ADB lets you move the frame back to its wall charger and manage it wirelessly from then on:
1. While connected via USB, click **Wi-Fi…** (`⌘K`) in the toolbar and choose **Enable Persistent Wi-Fi (USB)**.
2. Wait for the confirmation dialog (this sets `persist.adb.tcp.port=5555` so Wi-Fi ADB stays active across reboots).
3. Power off the frame cleanly — hold the power button on the back of the frame or click the **`⏻ Power…`** button in the top-right of FrameCommander and choose **Power Off**. *(Avoid simply yanking the USB cable while it is running, as that causes an unclean shutdown and triggers a recovery/restore step on the next boot.)*
4. Once powered off, unplug the frame from your Mac and plug it into its wall power adapter.
5. After it boots and rejoins Wi-Fi, click **Wi-Fi…** (`⌘K`) → **Auto-Find on Wi-Fi** (or type the frame's IP) to reconnect wirelessly.

> **Security note:** The PF1001's `adbd` runs without RSA authentication, so persistent Wi-Fi ADB leaves port `5555` open on your local LAN. Only enable it on a trusted home network. To revert to USB-only ADB later, run `adb shell setprop persist.adb.tcp.port -1` and reboot the frame.

### 5. Copy, Preview & Manage Photos and Videos
- **Left pane (Mac) / Right pane (Frame):** Click a pane or press `Tab` to switch the active side. Use the quick-jump buttons above the Frame pane to open **Pictures** (`/sdcard/Pictures`), **Wi-Fi Photos** (`/sdcard/aimor/image`), **Internal (`/sdcard`)**, or an inserted **SD Card**.
- **Resize & sharpen photos (optional):** Check **Resize photos (1280×800)** in the toolbar to center-crop to 16:10 (landscape) or 10:16 (portrait), scale to exact 1280×800 or 800×1280, and convert all non-`.jpg` formats (HEIC, JPEG, PNG, WebP, TIFF, etc.) to 95% `.jpg` while keeping EXIF orientation. Check **Sharpen** to optionally apply subtle luminance sharpening (works with or without resizing). *(A standalone batch CLI script `./resize_photos.sh` is also included with automatic `./originals/` backup.)*
- **Copy videos (optional):** Check **Transcode videos (H.264)** to automatically convert unsupported codecs (such as VP9, HEVC, AV1, MOV, MKV) via `ffmpeg` to PF1001-compatible H.264/AAC MP4 with a live progress bar. If `ffmpeg` isn't in standard paths, FrameCommander will prompt you to locate the binary.
- **Transfer & manage:** Press **`F5`** (or drag files from Finder onto the Frame pane) to copy, **`F3`/`Space`** to preview, **`F8`** to delete, and **`⏻ Power…`** to gracefully power off or reboot the frame. FrameCommander automatically syncs AiMor's database, thumbnails, and video entries after transfers and deletions.

---

## Features

- **Dual-Pane Layout:** Local Mac filesystem on the left, Photo Frame filesystem (via `adb`) on the right, with active-pane highlighting and dynamic copy/move direction indicators.
- **Quick-Jump Storage Bar:** Instant access to **Pictures** (`/sdcard/Pictures`), **Wi-Fi Photos** (`/sdcard/aimor/image`), **Internal Storage** (`/sdcard`), and auto-detected **External SD Card / USB Drives**.
- **Live Photo & Video Preview (`F3` / `Space`):** Collapsible preview panel for both local Mac files and frame photos, showing image dimensions/aspect ratio, or video thumbnail, duration, resolution, codec, and a warning if a local video uses a codec unsupported by the PF1001 (e.g. VP9/HEVC/AV1 instead of H.264).
- **Optional 1280×800 Photo Resize & Optional Sharpening:** Center-crops symmetrically to 16:10 / 10:16, scales (down or up) to exact 1280×800 / 800×1280, converts all non-`.jpg` image formats to 95% `.jpg` (with EXIF orientation baked in), and offers a separate **Sharpen** checkbox for optional subtle luminance sharpening.
- **USB & Persistent Wi-Fi ADB (with Auto-Find & Clean Exit):** One-click persistent Wi-Fi ADB setup over USB (`persist.adb.tcp.port=5555`), direct IP connect, parallel LAN subnet auto-discovery for port `5555`, auto-pruning of stale/offline Wi-Fi ADB sessions, and automatic `adb disconnect` + `kill-server` on quit.
- **Optional H.264 Video Transcoding (`ffmpeg`):** Converts videos to PF1001-compatible H.264 (Main@3.1, `yuv420p`, max 1280×800) + AAC MP4 (`+faststart`) with live percentage progress and Cancel support. Auto-detects `ffmpeg` (MacPorts, Homebrew, `PATH`) or lets you pick the executable (**Commands → Set FFmpeg Executable…**).
- **Sleep / Wake & Graceful Power Control (`⏻ Power…`):** Turn the display off while keeping Wi-Fi ADB active (`KEYCODE_SLEEP`), wake it back up remotely (`KEYCODE_WAKEUP`), or safely shut down (`svc power shutdown`) / reboot (`svc power reboot`) right from the toolbar or **Commands** menu (with a live `• Sleeping` indicator in the status bar).
- **Auto AiMor Gallery, Image & Video Sync + Drag-and-Drop:** Automatically cleans orphaned `/sdcard/aimor/thumbnail` files, prunes deleted rows from AiMor's `db_aimor.db` (`MEDIA_BEAN`), auto-registers missing MediaStore images (including `.jpeg`) and H.264 `.mp4` videos into `MEDIA_BEAN`, triggers Android's `MEDIA_SCANNER_SCAN_FILE`, and reloads the frame slideshow after copies/deletes/moves/renames (plus a manual **Sync Gallery** / `⌘S` button).

## Requirements

- macOS 12.0+ (Apple Silicon `arm64` or Intel `x86_64`)
- `adb` (`android-platform-tools`)
- `ffmpeg` *(optional, only required for on-the-fly H.264 video transcoding)*

## Build from Source

```bash
./build.sh
```
This compiles the Swift/AppKit sources, generates `AppIcon.icns`, packages `build/FrameCommander.app`, ad-hoc signs it, and installs a copy to `~/Applications/FrameCommander.app`.

## Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Tab` | Switch active pane |
| `Enter` / Double-click | Open folder or preview photo |
| `Backspace` / `⌘↑` | Go to parent folder (`..`) |
| `Space` / `F3` / `⌘P` | Toggle / update photo & video preview |
| `F5` | Copy selected files/folders to the other pane |
| `F6` | Move selected files/folders to the other pane |
| `F7` / `⌘N` | Create new folder |
| `F2` | Rename selected item |
| `F8` / `⌘⌫` | Delete selected items |
| `⌘R` | Refresh both panes & rescan frame storage |
| `⌘K` | Connect via Wi-Fi / Auto-Find / Persistent Wi-Fi setup |
| `⌘S` | Sync AiMor Gallery & reload frame slideshow |

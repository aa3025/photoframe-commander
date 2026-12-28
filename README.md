# FrameCommander

A native macOS Total Commander-style dual-pane file manager for Android-based digital photo frames (built and tested for the [**PF1001 / AEEZO Allwinner Android 6.0.1** frame](https://www.amazon.co.uk/dp/B0GGB7LWX8) running **AiMor** over USB ADB).

## Features

- **Dual-Pane Layout:** Local Mac filesystem on the left, Photo Frame filesystem (via `adb`) on the right, with active-pane highlighting and dynamic copy/move direction indicators.
- **Quick-Jump Storage Bar:** Instant access to:
  - **Pictures** (`/sdcard/Pictures`)
  - **Wi-Fi Photos (AiMor)** (`/sdcard/aimor/image`)
  - **Internal Storage** (`/sdcard`)
  - **External SD Card & USB Drives** (auto-detected via `sm list-volumes public` and `/storage/*` / `/mnt/media_rw/*`)
- **Live Photo & Video Preview (`F3` / `Space`):** Collapsible preview panel for both local Mac files and frame photos, showing image dimensions/aspect ratio, or video thumbnail, duration, resolution, codec, and a warning if a local video uses a codec unsupported by the PF1001 (e.g. VP9/HEVC/AV1 instead of H.264).
- **Optional 1280×800 Photo Resize:** Toggleable option to automatically downscale oversized photos and convert HEIC/TIFF/WebP to frame-native 1280×800 JPEG (preserving aspect ratio and EXIF orientation) when copying to the frame.
- **USB & Persistent Wi-Fi ADB (with Auto-Find):** Works over USB or wireless ADB (`IP:5555`). Click **Wi-Fi…** (`⌘K`) to:
  - **Enable Persistent Wi-Fi (USB):** One-time USB setup that sets `persist.adb.tcp.port=5555` and enables TCP port `5555` across reboots, so you can move the frame onto a wall charger and manage it completely wirelessly.
  - **Connect / Auto-Find on Wi-Fi:** Connect by IP or scan your local private LAN subnets for port `5555` automatically (handy if DHCP changes the frame's IP after a reboot).
- **Optional H.264 Video Transcoding (`ffmpeg`):** Toggleable **Transcode videos (H.264)** option in the toolbar that converts videos (including VP9/HEVC/AV1/MOV/MKV) to PF1001-compatible H.264 (Main@3.1, `yuv420p`, max 1280×800) + AAC MP4 with a live transcoding progress bar and Cancel support. Auto-detects `ffmpeg` (MacPorts `/opt/local/bin/ffmpeg`, Homebrew, `PATH`) and prompts you to locate the `ffmpeg` binary if not found (also configurable via **Commands → Set FFmpeg Executable…**).
- **Graceful Power Control (`⏻ Power…`):** Safely shut down (`svc power shutdown`) or reboot (`svc power reboot`) the connected photo frame right from the toolbar or **Commands** menu.
- **Auto AiMor Gallery & Video Sync + Drag-and-Drop:** Automatically cleans orphaned `/sdcard/aimor/thumbnail` files, prunes deleted rows from AiMor's `db_aimor.db` (`MEDIA_BEAN`), auto-registers H.264 `.mp4` videos from MediaStore into `MEDIA_BEAN` so they appear and play in AiMor Gallery, triggers Android's `MEDIA_SCANNER_SCAN_FILE`, and reloads the frame slideshow after copies/deletes/moves/renames (plus a manual **Sync Gallery** / `⌘S` button). Supports dragging files directly from Finder onto the Frame pane.

## Requirements

- macOS 12.0+ (Intel x86_64)
- `adb` (`android-platform-tools`, e.g. via MacPorts `sudo port install android-platform-tools` or Homebrew `brew install android-platform-tools`)
- Photo frame connected via USB with ADB enabled

## Usage

### Run Prebuilt App
The compiled app bundle is included at `build/FrameCommander.app`. Copy it to `~/Applications` or `/Applications` and open it.

### Build from Source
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
| `Space` / `F3` / `⌘P` | Toggle / update photo preview |
| `F5` | Copy selected files/folders to the other pane |
| `F6` | Move selected files/folders to the other pane |
| `F7` / `⌘N` | Create new folder |
| `F2` | Rename selected item |
| `F8` / `⌘⌫` | Delete selected items |
| `⌘R` | Refresh both panes & rescan frame storage |
| `⌘K` | Connect via Wi-Fi / Auto-Find frame on LAN |
| `⌘S` | Sync AiMor Gallery & reload frame slideshow |

#!/usr/bin/env python3
"""Generate FrameCommander hicolor PNG app icons using Cairo (Linux port of make_icon.swift)."""

from __future__ import annotations

import math
import os
import sys

import cairo

SIZES = (16, 32, 48, 64, 128, 256, 512)


def rounded_rect(ctx: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2.0, h / 2.0)
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2.0, 0.0)
    ctx.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2.0)
    ctx.arc(x + r, y + h - r, r, math.pi / 2.0, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 3.0 * math.pi / 2.0)
    ctx.close_path()


def render_icon(pixel_size: int, out_path: str) -> None:
    s = float(pixel_size)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, pixel_size, pixel_size)
    ctx = cairo.Context(surface)

    # Background rounded square with blue vertical gradient
    bx, by, bw, bh = s * 0.08, s * 0.08, s * 0.84, s * 0.84
    bg_grad = cairo.LinearGradient(0, by, 0, by + bh)
    bg_grad.add_color_stop_rgba(0.0, 0.14, 0.36, 0.78, 1.0)
    bg_grad.add_color_stop_rgba(1.0, 0.07, 0.17, 0.42, 1.0)
    rounded_rect(ctx, bx, by, bw, bh, s * 0.18)
    ctx.set_source(bg_grad)
    ctx.fill()

    # Two Total Commander panes (y is top-down in Cairo)
    pane_y = s * 0.22
    pane_h = s * 0.56
    pane_w = s * 0.31
    left_x = s * 0.16
    right_x = s * 0.53

    ctx.set_source_rgba(1.0, 1.0, 1.0, 0.92)
    rounded_rect(ctx, left_x, pane_y, pane_w, pane_h, s * 0.04)
    ctx.fill()
    rounded_rect(ctx, right_x, pane_y, pane_w, pane_h, s * 0.04)
    ctx.fill()

    # Left pane: file list lines
    ctx.set_source_rgba(0.20, 0.45, 0.85, 0.75)
    for i in range(5):
        ly = pane_y + s * 0.065 + i * s * 0.095
        rounded_rect(ctx, left_x + s * 0.045, ly, pane_w - s * 0.09, s * 0.045, s * 0.015)
        ctx.fill()

    # Right pane: landscape photo inside frame
    px = right_x + s * 0.035
    py = pane_y + s * 0.05
    pw = pane_w - s * 0.07
    ph = pane_h - s * 0.10

    ctx.save()
    rounded_rect(ctx, px, py, pw, ph, s * 0.02)
    ctx.clip()

    sky_grad = cairo.LinearGradient(0, py, 0, py + ph)
    sky_grad.add_color_stop_rgba(0.0, 0.35, 0.72, 0.98, 1.0)
    sky_grad.add_color_stop_rgba(1.0, 0.72, 0.89, 1.0, 1.0)
    ctx.set_source(sky_grad)
    ctx.rectangle(px, py, pw, ph)
    ctx.fill()

    # Sun
    sun_r = s * 0.04
    sun_cx = px + pw - sun_r * 1.8
    sun_cy = py + sun_r * 1.8
    ctx.set_source_rgba(1.0, 0.82, 0.25, 1.0)
    ctx.arc(sun_cx, sun_cy, sun_r, 0.0, 2.0 * math.pi)
    ctx.fill()

    # Mountains
    ctx.set_source_rgba(0.16, 0.58, 0.38, 1.0)
    ctx.move_to(px, py + ph)
    ctx.line_to(px + pw * 0.35, py + ph * 0.45)
    ctx.line_to(px + pw * 0.65, py + ph * 0.72)
    ctx.line_to(px + pw * 0.82, py + ph * 0.55)
    ctx.line_to(px + pw, py + ph)
    ctx.close_path()
    ctx.fill()
    ctx.restore()

    # Subtle outer border
    rounded_rect(ctx, bx, by, bw, bh, s * 0.18)
    ctx.set_source_rgba(1.0, 1.0, 1.0, 0.25)
    ctx.set_line_width(max(1.0, s * 0.015))
    ctx.stroke()

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    surface.write_to_png(out_path)


def main() -> int:
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} <output-hicolor-dir>", file=sys.stderr)
        return 1
    out_root = sys.argv[1]
    for sz in SIZES:
        target = os.path.join(out_root, f"{sz}x{sz}", "apps", "frame-commander.png")
        render_icon(sz, target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

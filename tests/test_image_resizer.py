import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from frame_commander import image_resizer
from frame_commander.image_resizer import compute_center_crop_and_target, prepare_for_frame_if_needed


class ImageResizerCropTests(unittest.TestCase):
    def test_landscape_wider_crops_left_and_right_symmetrically(self) -> None:
        # 1280x720 (16:9) -> 16:10 crop is 1152x720 centered at x=64
        self.assertEqual(compute_center_crop_and_target(1280, 720), (64, 0, 1152, 720, 1280, 800))

    def test_landscape_taller_crops_top_and_bottom_symmetrically(self) -> None:
        # 640x480 (4:3) -> 16:10 crop is 640x400 centered at y=40
        self.assertEqual(compute_center_crop_and_target(640, 480), (0, 40, 640, 400, 1280, 800))

    def test_portrait_wider_crops_left_and_right_symmetrically(self) -> None:
        # 3000x4000 (3:4) -> 10:16 crop is 2500x4000 centered at x=250
        self.assertEqual(compute_center_crop_and_target(3000, 4000), (250, 0, 2500, 4000, 800, 1280))

    def test_portrait_taller_crops_top_and_bottom_symmetrically(self) -> None:
        # 1080x1920 (9:16) -> 10:16 crop is 1080x1728 centered at y=96
        self.assertEqual(compute_center_crop_and_target(1080, 1920), (0, 96, 1080, 1728, 800, 1280))

    def test_native_sizes_have_zero_crop(self) -> None:
        self.assertEqual(compute_center_crop_and_target(1280, 800), (0, 0, 1280, 800, 1280, 800))
        self.assertEqual(compute_center_crop_and_target(800, 1280), (0, 0, 800, 1280, 800, 1280))

    def test_prepare_returns_none_when_neither_resize_nor_sharpen(self) -> None:
        self.assertIsNone(prepare_for_frame_if_needed("photo.jpg", resize=False, sharpen=False))

    def test_ffmpeg_filter_includes_unsharp_only_when_sharpen_enabled(self) -> None:
        captured_cmds: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            captured_cmds.append(list(cmd))
            Path(cmd[-1]).write_bytes(b"fake-jpg")

            class _Res:
                returncode = 0

            return _Res()

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "sample.png"
            src.write_bytes(b"not-a-real-png-so-pillow-falls-through")

            with (
                patch.object(image_resizer, "_find_ffmpeg", return_value="/usr/bin/ffmpeg"),
                patch.object(image_resizer, "image_dimensions", return_value=(2000, 1500)),
                patch.object(image_resizer.subprocess, "run", side_effect=fake_run),
            ):
                r1 = prepare_for_frame_if_needed(str(src), resize=True, sharpen=False)
                r2 = prepare_for_frame_if_needed(str(src), resize=True, sharpen=True)
                r3 = prepare_for_frame_if_needed(str(src), resize=False, sharpen=True)

            for r in (r1, r2, r3):
                self.assertIsNotNone(r)
                Path(r[0]).unlink(missing_ok=True)

        self.assertEqual(len(captured_cmds), 3)
        vf1 = captured_cmds[0][captured_cmds[0].index("-vf") + 1]
        vf2 = captured_cmds[1][captured_cmds[1].index("-vf") + 1]
        vf3 = captured_cmds[2][captured_cmds[2].index("-vf") + 1]

        self.assertIn("crop=", vf1)
        self.assertIn("scale=1280:800", vf1)
        self.assertNotIn("unsharp=", vf1)

        self.assertIn("crop=", vf2)
        self.assertIn("scale=1280:800", vf2)
        self.assertIn("unsharp=", vf2)

        self.assertNotIn("crop=", vf3)
        self.assertNotIn("scale=", vf3)
        self.assertEqual(vf3, "unsharp=3:3:0.35:3:3:0.0")


if __name__ == "__main__":
    unittest.main()

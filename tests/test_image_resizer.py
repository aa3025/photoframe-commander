import unittest

from frame_commander.image_resizer import compute_center_crop_and_target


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


if __name__ == "__main__":
    unittest.main()

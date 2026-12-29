import unittest

from frame_commander.models import FileEntry, Formatters, PaneSide


class ModelTests(unittest.TestCase):
    def test_file_kind_uses_case_insensitive_extension_and_excludes_directories(self) -> None:
        self.assertTrue(FileEntry("photo.HEIC", "/photo.HEIC", False, 10, None).is_image)
        self.assertTrue(FileEntry("clip.MKV", "/clip.MKV", False, 10, None).is_video)
        self.assertFalse(FileEntry("folder.jpg", "/folder.jpg", True, 0, None).is_image)
        self.assertFalse(FileEntry("folder.mp4", "/folder.mp4", True, 0, None).is_video)

    def test_path_helpers_handle_root_and_trailing_separator(self) -> None:
        self.assertEqual(Formatters.join_posix("/", "Pictures"), "/Pictures")
        self.assertEqual(Formatters.join_posix("/sdcard/", "Pictures"), "/sdcard/Pictures")
        self.assertEqual(Formatters.parent_posix("/sdcard/Pictures"), "/sdcard")
        self.assertEqual(Formatters.parent_posix("/"), "/")

    def test_pane_side_opposite_is_symmetric(self) -> None:
        self.assertIs(PaneSide.LOCAL.opposite, PaneSide.FRAME)
        self.assertIs(PaneSide.FRAME.opposite, PaneSide.LOCAL)


if __name__ == "__main__":
    unittest.main()

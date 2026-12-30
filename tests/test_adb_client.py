import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from frame_commander.adb_client import ADBClient, CommandResult


class ADBClientPushTests(unittest.TestCase):
    def test_push_directory_includes_hidden_files_and_nested_directories(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "album"
            hidden_dir = source / ".private"
            hidden_dir.mkdir(parents=True)
            (source / "visible.txt").write_text("visible", encoding="utf-8")
            (source / ".hidden.txt").write_text("hidden", encoding="utf-8")
            (hidden_dir / "nested.txt").write_text("nested", encoding="utf-8")

            client = ADBClient()
            pushed_sources: list[str] = []
            client.mkdir = Mock()
            client.run_adb = Mock(
                side_effect=lambda args, **_kwargs: (
                    pushed_sources.append(args[1]) or CommandResult(0, "", "")
                )
            )
            client.trigger_media_scan = Mock()

            client.push(
                serial="test-device",
                local_path=str(source),
                remote_dir="/sdcard/Pictures",
                resize_images=False,
            )

        self.assertEqual(
            {Path(path).relative_to(source).as_posix() for path in pushed_sources},
            {".hidden.txt", ".private/nested.txt", "visible.txt"},
        )
        self.assertEqual(client.mkdir.call_count, 2)

    def test_sync_aimor_gallery_registers_missing_images_and_skips_thumbnails(self) -> None:
        client = ADBClient()
        db_scripts: list[str] = []

        def fake_run_adb(args, **_kwargs):
            cmd = args[1] if len(args) > 1 else ""
            if "content://media/external/images/media" in cmd:
                return CommandResult(
                    0,
                    "Row: 0 _id=405, _data=/storage/emulated/0/Pictures/Durdle_door.jpeg, width=1067, height=800\n"
                    "Row: 1 _id=406, _data=/storage/emulated/0/aimor/thumbnail/skip.jpg, width=200, height=200\n"
                    "Row: 2 _id=407, _data=/storage/emulated/0/Android/data/cache.jpg, width=100, height=100\n",
                    "",
                )
            if "content://media/external/video/media" in cmd:
                return CommandResult(0, "", "")
            if "db_aimor.db" in cmd:
                db_scripts.append(cmd)
            return CommandResult(0, "", "")

        client.run_adb = Mock(side_effect=fake_run_adb)
        client.sync_aimor_gallery(serial="test-device")

        self.assertEqual(len(db_scripts), 1)
        self.assertIn("Durdle_door.jpeg", db_scripts[0])
        self.assertIn("0, 0.0, 0, 1, 1.0, 1.0, 1.0, 0.5, 0.5", db_scripts[0])
        self.assertIn("1067.0, 800.0, 0,", db_scripts[0])
        self.assertNotIn("skip.jpg", db_scripts[0])
        self.assertNotIn("cache.jpg", db_scripts[0])

    def test_shutdown_adb_server_disconnects_and_kills(self) -> None:
        client = ADBClient()
        calls: list[list[str]] = []
        client.run_adb = Mock(side_effect=lambda args, **_kwargs: calls.append(args) or CommandResult(0, "", ""))
        client.shutdown_adb_server()
        self.assertEqual(calls, [["disconnect"], ["kill-server"]])

    def test_push_directory_propagates_resize_and_sharpen_flags(self) -> None:
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "album"
            sub = source / "sub"
            sub.mkdir(parents=True)
            img = sub / "photo.png"
            img.write_bytes(b"fake")

            client = ADBClient()
            client.mkdir = Mock()
            client.run_adb = Mock(return_value=CommandResult(0, "", ""))
            client.trigger_media_scan = Mock()

            seen_calls: list[tuple[bool, bool]] = []

            def fake_prepare(_path, ffmpeg_path=None, resize=True, sharpen=False):
                seen_calls.append((resize, sharpen))
                return None

            with patch("frame_commander.adb_client.prepare_for_frame_if_needed", side_effect=fake_prepare):
                client.push(
                    serial="test-device",
                    local_path=str(source),
                    remote_dir="/sdcard/Pictures",
                    resize_images=True,
                    sharpen_images=True,
                )
                client.push(
                    serial="test-device",
                    local_path=str(source),
                    remote_dir="/sdcard/Pictures",
                    resize_images=False,
                    sharpen_images=True,
                )

        self.assertEqual(seen_calls, [(True, True), (False, True)])

    def test_count_local_files_and_per_file_events_across_subfolders(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            f1 = root / "folder1"
            f2 = root / "folder2" / "nested"
            f1.mkdir(parents=True)
            f2.mkdir(parents=True)
            (f1 / "a.jpg").write_bytes(b"1")
            (f1 / "b.jpg").write_bytes(b"2")
            (f2 / "c.jpg").write_bytes(b"3")

            client = ADBClient()
            self.assertEqual(client.count_local_files([str(f1), str(root / "folder2")]), 3)

            client.mkdir = Mock()
            client.run_adb = Mock(return_value=CommandResult(0, "", ""))
            client.trigger_media_scan = Mock()

            events: list[tuple[str, str]] = []
            for folder in (f1, root / "folder2"):
                client.push(
                    serial="test-device",
                    local_path=str(folder),
                    remote_dir="/sdcard/Pictures",
                    resize_images=False,
                    on_file_event=lambda phase, name, _act, _sub: events.append((phase, name)),
                )

        self.assertEqual(
            events,
            [
                ("uploading", "a.jpg"),
                ("finished", "a.jpg"),
                ("uploading", "b.jpg"),
                ("finished", "b.jpg"),
                ("uploading", "c.jpg"),
                ("finished", "c.jpg"),
            ],
        )


if __name__ == "__main__":
    unittest.main()

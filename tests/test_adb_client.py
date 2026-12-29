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


if __name__ == "__main__":
    unittest.main()

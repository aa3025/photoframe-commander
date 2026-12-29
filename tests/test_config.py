import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from frame_commander.config import Config


class ConfigTests(unittest.TestCase):
    def test_set_str_persists_and_removing_a_value_updates_disk(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": temp_dir}):
                config = Config()
                config.set_str("adb_path", "/usr/bin/adb")

                config_path = Path(temp_dir) / "frame-commander" / "config.json"
                self.assertEqual(json.loads(config_path.read_text()), {"adb_path": "/usr/bin/adb"})
                self.assertEqual(Config().get_str("adb_path"), "/usr/bin/adb")

                config.set_str("adb_path", None)
                self.assertEqual(json.loads(config_path.read_text()), {})
                self.assertIsNone(Config().get_str("adb_path"))

    def test_invalid_config_file_loads_as_empty(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_dir = Path(temp_dir) / "frame-commander"
            config_dir.mkdir()
            (config_dir / "config.json").write_text("{invalid", encoding="utf-8")

            with patch.dict(os.environ, {"XDG_CONFIG_HOME": temp_dir}):
                self.assertIsNone(Config().get_str("adb_path"))


if __name__ == "__main__":
    unittest.main()

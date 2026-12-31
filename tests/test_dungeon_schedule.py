import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from shared import (
  dungeon_options, load_dungeon_schedule,
  save_dungeon_schedule
)


CASTLE = "파괴된성채"
ISLAND = "격전의섬"

DUNGEON_DEFAULTS = {CASTLE: CASTLE + "60레벨", ISLAND: ISLAND + "60레벨"}


class DungeonFixture(unittest.TestCase):
  def setUp(self):
    patcher = patch("shared.DUNGEON_DEFAULTS", DUNGEON_DEFAULTS)
    patcher.start()
    self.addCleanup(patcher.stop)


def configs():
  return {
    CASTLE + "60레벨": {"subgroup": CASTLE, "display_name": "60레벨", "x": 15},
    CASTLE + "70레벨": {"subgroup": CASTLE, "display_name": "70레벨", "x": 20},
    ISLAND + "60레벨": {"subgroup": ISLAND, "display_name": "60레벨"},
    ISLAND + "78레벨": {"subgroup": ISLAND, "display_name": "78레벨"},
    "파괴된성채66레벨": {"subgroup": CASTLE, "display_name": "55레벨"},
    "크루마탑1층": {"subgroup": "크루마탑", "display_name": "1층"},
  }


class DungeonScheduleTest(DungeonFixture):
  def test_common_options_use_actual_command_and_display_name(self):
    second = configs()
    del second[ISLAND + "78레벨"]
    second[CASTLE + "70레벨"]["x"] = 99
    options = dungeon_options({"PC01": configs(), "PC02": second})
    self.assertEqual(options[CASTLE], {
      CASTLE + "60레벨": "60레벨", CASTLE + "70레벨": "70레벨",
      "파괴된성채66레벨": "55레벨"
    })
    self.assertEqual(options[ISLAND], {ISLAND + "60레벨": "60레벨"})
    self.assertEqual(dungeon_options({}), {CASTLE: {}, ISLAND: {}})

  def test_missing_or_corrupt_settings_default_to_60(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "dungeon_schedule.json"
      self.assertEqual(load_dungeon_schedule(path), DUNGEON_DEFAULTS)
      path.write_text("invalid", encoding="utf-8")
      with self.assertLogs(level="WARNING"):
        self.assertEqual(load_dungeon_schedule(path), DUNGEON_DEFAULTS)

  def test_settings_survive_restart(self):
    with tempfile.TemporaryDirectory() as tmp:
      path = Path(tmp) / "dungeon_schedule.json"
      selected = dict(DUNGEON_DEFAULTS, **{CASTLE: CASTLE + "70레벨"})
      save_dungeon_schedule(path, selected)
      self.assertEqual(load_dungeon_schedule(path), selected)
      self.assertEqual(list(Path(tmp).iterdir()), [path])


if __name__ == "__main__":
  unittest.main()

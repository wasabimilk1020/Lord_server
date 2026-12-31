import unittest
from pathlib import Path

import utils
from shared import ROUTINES


class DisplayNameTest(unittest.TestCase):
  def test_display_name_validation(self):
    with self.assertRaises(ValueError):
      utils.normalize_button_data({"던전": {"A": {"subgroup": "B", "display_name": 1}}})
    normalized = utils.normalize_button_data({"던전": {"A": {"subgroup": "B", "display_name": "  1층  "}}})
    self.assertEqual(normalized["던전"]["A"]["display_name"], "1층")


class ConfiguredDungeonsTest(unittest.TestCase):
  def test_lordnine_schedule_is_only_ratan(self):
    self.assertEqual(ROUTINES, ((("오전 라탄", "11"), ("저녁 라탄", "19")),))

  def test_lordnine_pc_configs_and_buttons(self):
    from shared import PC_COUNT, GAME_PORT, WEB_PORT
    self.assertEqual((GAME_PORT, WEB_PORT), (5010, 5012))
    root = Path(__file__).resolve().parents[1]
    expected = ["사냥", "어둠의숲", "타락한미궁", "수련의전당", "상아탑", "안타라스", "이벤트던전"]
    for i in range(1, PC_COUNT + 1):
      with self.subTest(pc=i):
        data = utils.load_button_json(root / "json_files/PC_buttons" / f"PC{i:02d}_btn.json")
        self.assertEqual(list(data["던전"]), expected)
        self.assertIn("모닝", data["루틴"])
        self.assertNotIn("모닝", data.get("묶음", {}))
        for config in data["던전"].values():
          for key in ("x", "y", "xRange", "yRange", "charging"):
            self.assertIs(type(config[key]), int)


if __name__ == "__main__":
  unittest.main()

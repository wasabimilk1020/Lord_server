import tempfile
import unittest

import utils
from server import WebSocketServer
from web_server import WebController


class SubgroupTest(unittest.TestCase):
  def test_conflicting_on_off_subgroups_rejected(self):
    with self.assertRaises(ValueError):
      utils.normalize_button_data({"세팅": {"힐ON": {"subgroup": "A"}, "힐OFF": {"subgroup": "B"}}})
    with self.assertRaises(ValueError):
      utils.normalize_button_data({"세팅": {"힐ON": {"subgroup": 123}}})

  def test_subgroup_and_display_name_preserve_command_identity(self):
    groups = {"던전": {
      "사냥": {"x": 1, "y": 2, "xRange": 3, "yRange": 4, "charging": 0},
      "실제명령": {"x": 21, "y": 2, "xRange": 3, "yRange": 4,
               "charging": 5, "subgroup": "일반 던전", "display_name": "표시명"},
    }}
    with tempfile.TemporaryDirectory() as tmp:
      ws = WebSocketServer(buttons_by_pc={"PC01": groups}, data_dir=tmp)
      self.addCleanup(ws.cleanup)
      view = WebController(ws)
      commands = view.snapshot()["pcs"][0]["groups"][0]["buttons"]
      self.assertEqual([c["name"] for c in commands], ["사냥", "실제명령"])
      self.assertEqual(commands[1], {"name": "실제명령", "label": "표시명", "subgroup": "일반 던전"})
      saved = view.validate_button_config(view.button_config("PC01")["groups"])
      self.assertEqual(saved, groups)

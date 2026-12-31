import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call

import utils
from server import WebSocketServer
from web_server import WebController


class RareConditionsTest(unittest.TestCase):
  def test_legacy_mask_and_invalid_values(self):
    data = {"세팅": {utils.RARE_ON: {"charging": 0}, utils.RARE_OFF: {"charging": 7}}}
    normalized = utils.normalize_button_data(data)
    self.assertEqual(normalized["세팅"][utils.RARE_ON]["charging"], 1)
    self.assertEqual(normalized["세팅"][utils.RARE_OFF]["charging"], 0)
    for value in (0, -1, 8, True, "1"):
      with self.subTest(value=value), self.assertRaises(ValueError):
        utils.rare_condition_mask(value)


  def test_server_dispatch_preserves_existing_payload_and_per_pc_values(self):
    config = dict(x=1, y=2, xRange=3, yRange=4)
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      groups = {pc: {"세팅": {utils.RARE_ON: dict(config, charging=mask),
                              utils.RARE_OFF: dict(config, charging=0)}}
                for pc, mask in (("PC01", 1), ("PC02", 2))}
      for pc, data in groups.items():
        utils.write_json(root / f"{pc}_btn.json", data)
      ws = WebSocketServer(buttons_by_pc=groups, data_dir=root)
      self.addCleanup(ws.cleanup)
      view = WebController(ws, button_dir=root)
      emit = ws.sio.emit = Mock()
      for pc in groups:
        ws.connect(pc, {"QUERY_STRING": f"computer_id={pc}"})
        ws.revAccount(pc, {"A": 1})
      emit.reset_mock()
      self.assertEqual(view.dispatch({"action": "rare", "pc": "PC01", "mask": 5}), {"PC01": "저장 완료"})
      emit.assert_not_called()
      self.assertEqual(view.dispatch({"action": "run", "pc": "PC01", "name": utils.RARE_ON, "all": True}),
                       {"PC01": "전송 완료", "PC02": "전송 완료"})
      self.assertEqual(emit.call_args_list, [
        call("button_schedule", {utils.RARE_ON: [1, 2, 3, 4, 5], "character_list": {"A": 1}}, to="PC01"),
        call("button_schedule", {utils.RARE_ON: [1, 2, 3, 4, 2], "character_list": {"A": 1}}, to="PC02"),
      ])
      ws.task_finished("PC01", utils.RARE_ON)
      emit.reset_mock()
      view.dispatch({"action": "run", "pc": "PC01", "name": utils.RARE_OFF})
      emit.assert_called_once_with("button_schedule", {
        utils.RARE_OFF: [1, 2, 3, 4, 0], "character_list": {"A": 1}
      }, to="PC01")

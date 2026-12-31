import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

import gevent
import utils
from server import WebSocketServer
from web_server import WebController


class BundleTest(unittest.TestCase):
  def setUp(self):
    temp = tempfile.TemporaryDirectory()
    self.addCleanup(temp.cleanup)
    self.path = Path(temp.name) / "buttons"
    self.path.mkdir()
    self.data = {
      "던전": {},
      "루틴": {
        "우편": {"x": 10, "y": 20, "xRange": 3, "yRange": 4, "charging": 0},
        "스킬북분해": {"x": 30, "y": 40, "xRange": 5, "yRange": 6, "charging": 0, "subgroup": "분해"},
        "아이템분해": {"x": 50, "y": 60, "xRange": 7, "yRange": 8, "charging": 0},
      },
      "세팅": {"CODE": {}, "힐ON": {}, "힐OFF": {}},
      "묶음": {"일괄 정리": {"commands": ["우편", "스킬북분해", "아이템분해"]}},
    }
    for pc in ("PC01", "PC02", "PC03"):
      utils.write_json(self.path / f"{pc}_btn.json", self.data)
    self.ws = WebSocketServer(buttons_by_pc={
      pc: utils.load_button_json(self.path / f"{pc}_btn.json")
      for pc in ("PC01", "PC02", "PC03")
    }, data_dir=temp.name)
    self.addCleanup(self.ws.cleanup)
    self.view = WebController(self.ws, button_dir=self.path)
    self.ws.set_alerts(False)
    self.sent = []
    self.emit = self.ws.sio.emit = Mock(side_effect=self.record_emit)
    for i in (1, 2):
      self.ws.connect(f"sid{i}", {"QUERY_STRING": f"computer_id=PC{i:02d}"})
      self.ws.revAccount(f"sid{i}", {"A": i * 10, "B": i * 10 + 1})
    self.ws.set_selection("PC01", ["A"])
    self.sent.clear()
    self.emit.reset_mock()

  def call(self, action, **args):
    return self.view.dispatch({"action": action, **args})

  def record_emit(self, event, data, to, callback=None):
    if event == "button_schedule":
      name = next(key for key in data if key != "character_list")
      self.sent.append((to, name, data["character_list"], data[name]))
    if callback:
      callback()

  def test_morning_kept_as_single_lordnine_command(self):
    old = {"x": 33, "y": 10, "xRange": 30, "yRange": 30, "charging": 4}
    for pc in ("PC01", "PC02"):
      config = dict(old, charging=4 if pc == "PC01" else 7)
      data = {
        **self.data,
        "루틴": {"모닝": config, **self.data["루틴"]},
        "묶음": {**self.data["묶음"], "아침 정리": {"commands": ["모닝", "우편"]}},
      }
      path = self.path / f"{pc}_btn.json"
      utils.write_json(path, data)
      normalized = utils.load_button_json(path)
      self.ws.set_buttons(pc, normalized)
      self.assertEqual(normalized, data)
      self.assertEqual(utils.load_json(path), data)
    self.ws.set_time()
    self.assertFalse(self.ws.scheduler.get_jobs("routine"))
    for pc in ("PC01", "PC02"):
      self.ws.send_command(pc, "모닝")
    self.assertEqual([(pc, name, data[4]) for pc, name, _, data in self.sent], [
      ("sid1", "모닝", 4), ("sid2", "모닝", 7),
    ])

  def test_run_sends_in_order_and_keeps_history_separate(self):
    self.assertEqual(self.call("run", pc="PC01", name="일괄 정리"), {"PC01": "전송 완료"})
    self.assertEqual(self.sent, [
      ("sid1", "우편", {"A": 10}, [10, 20, 3, 4, 0]),
      ("sid1", "스킬북분해", {"A": 10}, [30, 40, 5, 6, 0]),
      ("sid1", "아이템분해", {"A": 10}, [50, 60, 7, 8, 0]),
    ])
    self.assertNotIn("일괄 정리", self.ws.buttons_by_pc["PC01"])
    self.assertEqual(list(self.ws.running["PC01"]), ["우편", "스킬북분해", "아이템분해"])
    self.assertFalse(self.ws.send_command("PC01", "일괄 정리"))
    self.assertEqual(len(self.sent), 3)

    for name, result in (("우편", "ROUTINE_FAILED"), ("스킬북분해", "SUCCESS"), ("아이템분해", "SUCCESS")):
      self.ws.execution_result("sid1", {
        "button_name": name, "character_name": "A", "result": result, "message": "결과"
      })
      self.ws.task_finished("sid1", name)
    records = self.ws.history.records(date.today())
    self.assertEqual({(r[3], r[4]) for r in records}, {
      ("우편", "ROUTINE_FAILED"), ("스킬북분해", "SUCCESS"), ("아이템분해", "SUCCESS")
    })
    self.assertFalse(self.ws.running["PC01"])
    self.assertNotIn("일괄 정리", [r[3] for r in self.call("history", day=date.today().isoformat())["records"]])

  def test_queue_ack_not_execution_completion(self):
    order = []

    def delayed_ack(event, data, to, callback=None):
      name = next(key for key in data if key != "character_list")
      order.append(("send", name))
      def ack():
        order.append(("ack", name))
        callback()
      gevent.spawn_later(0.01, ack)

    self.emit.side_effect = delayed_ack
    self.assertEqual(self.call("run", pc="PC01", name="일괄 정리"), {"PC01": "전송 완료"})
    self.assertEqual(order, [
      ("send", "우편"), ("ack", "우편"),
      ("send", "스킬북분해"), ("ack", "스킬북분해"),
      ("send", "아이템분해"), ("ack", "아이템분해"),
    ])
    self.assertEqual(len(self.ws.running["PC01"]), 3)

  def test_missing_ack_stops_transmission_without_replay(self):
    self.emit.side_effect = lambda *args, **kwargs: None
    with patch("server.Event") as event:
      event.return_value.wait.return_value = False
      with self.assertLogs(level="WARNING"):
        self.assertFalse(self.ws.send_command("PC01", "일괄 정리"))
    self.emit.assert_called_once()
    self.assertEqual(list(self.ws.running["PC01"]), ["우편"])

  def test_all_pcs_use_their_own_bundle_config(self):
    updated = {**self.data, "묶음": {"일괄 정리": {"commands": ["아이템분해", "우편"]}}}
    self.ws.set_buttons("PC02", updated)
    self.assertEqual(self.call("run", pc="PC01", name="일괄 정리", all=True),
                     {"PC01": "전송 완료", "PC02": "전송 완료", "PC03": "미접속"})
    self.assertEqual([(sid, name) for sid, name, _, _ in self.sent], [
      ("sid1", "우편"), ("sid1", "스킬북분해"), ("sid1", "아이템분해"),
      ("sid2", "아이템분해"), ("sid2", "우편"),
    ])

  def test_invalid_configuration(self):
    for members in (["우편"], ["우편", "없는버튼"], ["우편", "일괄 정리"],
                    ["우편", "우편"], ["우편", "CODE"], ["힐ON", "힐OFF"], "우편"):
      with self.subTest(members=members), self.assertRaises(ValueError):
        utils.normalize_button_data({**self.data, "묶음": {"일괄 정리": {"commands": members}}})

  def test_no_selection_and_offline(self):
    self.ws.set_selection("PC01", [])
    self.assertEqual(self.call("run", pc="PC01", name="일괄 정리"), {"PC01": "캐릭터 미선택"})
    self.emit.assert_not_called()
    self.ws.disconnect("sid1")
    self.assertEqual(self.call("run", pc="PC01", name="일괄 정리"), {"PC01": "미접속"})
    self.emit.assert_not_called()

import tempfile
import unittest
from unittest.mock import Mock, call

from server import WebSocketServer
from web_server import WebController


class CommandDispatchTest(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    config = {"x": 10, "y": 20, "xRange": 3, "yRange": 4, "charging": 5}
    groups = {
      "루틴": {"우편": config, "아이템분해": config, "라탄": config},
      "세팅": {name: {} for name in ("재시작", "게임실행", "CODE", "로그삭제")},
    }
    self.server = WebSocketServer(buttons_by_pc={pc: groups for pc in ("PC01", "PC02")},
                                  data_dir=tmp.name)
    self.addCleanup(self.server.cleanup)
    self.view = WebController(self.server)
    self.emit = self.server.sio.emit = Mock()
    self.server.connect("sid1", {"QUERY_STRING": "computer_id=PC01"})
    self.server.revAccount("sid1", {"A": 101, "B": 102})
    self.server.set_selection("PC01", ["A"])
    self.emit.reset_mock()

  def call(self, action, **args):
    return self.view.dispatch({"action": action, **args})

  def run_command(self, name, **args):
    return self.call("run", pc="PC01", name=name, **args)

  def test_selection_and_task_finished(self):
    self.assertEqual(self.run_command("우편"), {"PC01": "전송 완료"})
    self.emit.assert_called_once_with(
      "button_schedule", {"우편": [10, 20, 3, 4, 5], "character_list": {"A": 101}}, to="sid1"
    )
    self.assertIn("우편", self.server.running["PC01"])
    self.server.task_finished("sid1", "우편")
    self.assertFalse(self.server.running["PC01"])
    self.call("select", pc="PC01", names=[])
    self.assertEqual(self.run_command("우편"), {"PC01": "캐릭터 미선택"})
    self.assertEqual(self.emit.call_count, 1)

  def test_special_buttons_and_account_request(self):
    self.call("select", pc="PC01", names=[])
    for name in ("게임실행", "CODE", "로그삭제"):
      self.assertEqual(self.run_command(name, confirmed=True), {"PC01": "전송 완료"})
    self.call("account", pc="PC01")
    self.assertEqual(self.emit.call_args_list, [
      call("game_start", {}, to="sid1"),
      call("update_code", {}, to="sid1"),
      call("delete_screenshots", {}, to="sid1"),
      call("reqAccount", "어카운트 정보 요청!", to="sid1"),
    ])
    self.assertFalse(self.server.running["PC01"])

  def test_reboot_confirmation(self):
    for name in ("재시작", "로그삭제"):
      with self.assertRaises(ValueError):
        self.run_command(name)
    self.emit.assert_not_called()
    self.assertEqual(self.run_command("재시작", confirmed=True), {"PC01": "전송 완료"})
    self.emit.assert_called_once_with("reboot_computer", {"days": "WED", "time": "07:00"}, to="sid1")

  def test_disconnected_or_stopping_does_not_broadcast(self):
    self.server.disconnect("sid1")
    self.assertNotIn("PC01", self.server.pcList)
    self.assertNotIn("sid1", self.server.sid_to_pc)
    self.assertNotIn("PC01", self.server.characters_by_pc)
    self.assertEqual(self.run_command("게임실행"), {"PC01": "미접속"})
    self.assertFalse(self.server.send_command("PC01", "status_check_button"))
    self.server.connect("sid2", {"QUERY_STRING": "computer_id=PC01"})
    self.emit.assert_called_once_with("reqAccount", "어카운트 정보 요청!", to="sid2")
    self.server.cleanup()
    self.assertFalse(self.server.request_account("PC01"))
    self.assertEqual(self.emit.call_count, 1)

  def test_reconnect_and_late_old_events(self):
    self.server.connect("new", {"QUERY_STRING": "computer_id=PC01"})
    self.assertEqual(self.run_command("우편"), {"PC01": "캐릭터 미선택"})
    self.assertEqual(self.emit.call_count, 1)
    self.server.revAccount("new", {"A": 103})
    self.server.revAccount("sid1", {"A": 101})
    self.emit.reset_mock()
    self.assertEqual(self.run_command("우편"), {"PC01": "전송 완료"})
    self.server.disconnect("sid1")
    self.server.task_finished("sid1", "우편")
    self.assertEqual(self.server.pcList, {"PC01": "new"})
    self.assertIn("우편", self.server.running["PC01"])
    self.emit.assert_called_once_with(
      "button_schedule", {"우편": [10, 20, 3, 4, 5], "character_list": {"A": 103}}, to="new"
    )

  def test_send_error_does_not_mark_running(self):
    self.emit.side_effect = OSError("send failed")
    with self.assertLogs(level="ERROR") as logs:
      self.assertEqual(self.run_command("우편"), {"PC01": "전송 실패"})
    self.assertIn("source=web", logs.output[0])
    self.assertFalse(self.server.running["PC01"])

  def test_scheduled_command_per_pc(self):
    self.server.connect("sid2", {"QUERY_STRING": "computer_id=PC02"})
    self.server.revAccount("sid2", {"C": 103})
    self.emit.reset_mock()
    self.call("schedule")
    job = self.server.scheduler.get_jobs("routine")[0]
    with self.assertLogs(level="INFO") as logs:
      job.run()
    self.assertTrue(any("source=schedule" in line for line in logs.output))
    self.assertEqual(self.emit.call_args_list, [
      call("button_schedule", {"라탄": [10, 20, 3, 4, 5], "character_list": {"A": 101}}, to="sid1"),
      call("button_schedule", {"라탄": [10, 20, 3, 4, 5], "character_list": {"C": 103}}, to="sid2"),
    ])

  def test_status_cycle_on_server(self):
    self.call("status", pc="PC01", enabled=True)
    scheduler = self.server.scheduler
    job, = scheduler.get_jobs("chkStatusSchedule_PC01")
    for i in range(3):
      job.run()
      if i == 1:
        self.assertEqual(scheduler.status["PC01"][1], "아이템분해")
    status = {"status_check_button": [1, 1, 1, 1, 1], "character_list": {}}
    item = {"아이템분해": [10, 20, 3, 4, 5], "character_list": {"A": 101}}
    self.assertEqual(self.emit.call_args_list, [
      call("button_schedule", status, to="sid1"),
      call("button_schedule", status, to="sid1"),
      call("button_schedule", item, to="sid1"),
    ])
    self.assertEqual(scheduler.status_counts["PC01"], 0)
    self.call("status", pc="PC01", enabled=False)
    self.assertFalse(scheduler.get_jobs("chkStatusSchedule_PC01"))
    self.assertNotIn("PC01", scheduler.status)

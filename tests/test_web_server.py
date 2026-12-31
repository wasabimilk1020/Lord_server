import datetime
import sqlite3
import tempfile
import queue
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import gevent
import socketio

import utils
from server import WebSocketServer
from web_server import StaticFrontend, WebServer


class WebServerTest(unittest.TestCase):
  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.root = Path(tmp.name)
    self.buttons = self.root / "buttons"
    self.buttons.mkdir()
    self.images = self.root / "images"
    self.images.mkdir()
    self.dist = self.root / "dist"
    self.dist.mkdir()
    (self.dist / "index.html").write_text("web", encoding="utf-8")
    config = dict(x=1, y=2, xRange=3, yRange=4, charging=1)
    groups = {
      pc: {"루틴": {"우편": dict(config, x=x), "혈맹": config},
           "세팅": {"희귀분해ON": config, "희귀분해OFF": dict(config, charging=0)},
           "묶음": {"모닝": {"commands": ["우편", "혈맹"]}},
           "던전": {f"격전의섬{level}레벨": dict(config, subgroup="격전의섬", display_name=f"{level}레벨")
                     for level in (60, 70)}}
      for pc, x in (("PC01", 10), ("PC02", 20))}
    for pc, group in groups.items():
      utils.write_json(self.buttons / (pc + "_btn.json"), group)
    self.ws = WebSocketServer(buttons_by_pc=groups, data_dir=self.root)
    self.addCleanup(self.ws.cleanup)
    self.emit = self.ws.sio.emit = Mock(side_effect=lambda *a, **kw: kw.get("callback", lambda: None)())
    for i in (1, 2):
      self.ws.connect(f"sid{i}", {"QUERY_STRING": f"computer_id=PC0{i}"})
      self.ws.revAccount(f"sid{i}", {f"A{i}": 100+i, f"B{i}": 200+i})
    self.ws.set_alerts(False)
    self.emit.reset_mock()
    self.web = WebServer(self.ws, port=0, dist=self.dist, token_path=self.root / "token")
    self.web.controller.button_dir = self.buttons
    self.web.controller.image_dir = self.images
    self.control = self.web.controller
    self.ws.web_observer = self.web.observe
    self.addCleanup(self.web.stop)

  def call(self, action, **args):
    return self.control.dispatch({"action": action, **args})

  def test_auth_and_sanitized_snapshot(self):
    self.assertFalse(self.web.connect("bad", {}, {"token": "wrong"}))
    self.assertFalse(self.web.request("bad", {"action": "run"})["ok"])
    self.assertTrue(self.web.connect("web", {}, {"token": self.web.key}))
    state = self.web.request("web", {"action": "snapshot"})["data"]
    self.assertEqual(state["pcs"][0]["characters"], ["A1", "B1"])
    self.assertNotIn("101", str(state))
    self.assertEqual(state["pcs"][0]["groups"][2]["buttons"][0]["members"], ["우편", "혈맹"])
    self.web.disconnect("web")
    self.assertFalse(self.web.request("web", {"action": "snapshot"})["ok"])

  def test_selected_commands_and_bundle(self):
    self.call("select", pc="PC01", names=["B1"])
    self.assertEqual(self.ws.selected_by_pc["PC01"], ("B1",))
    self.assertEqual(self.call("run", pc="PC01", name="우편", all=True),
                     {"PC01": "전송 완료", "PC02": "전송 완료"})
    self.emit.assert_any_call("button_schedule", {"우편": [10,2,3,4,1], "character_list": {"B1": 201}}, to="sid1")
    self.emit.assert_any_call("button_schedule", {"우편": [20,2,3,4,1], "character_list": {"A2": 102, "B2": 202}}, to="sid2")
    self.assertEqual(self.call("run", pc="PC01", name="모닝"), {"PC01": "실행 중"})
    self.ws.task_finished("sid1", "우편")
    self.assertEqual(self.call("run", pc="PC01", name="모닝"), {"PC01": "전송 완료"})
    self.assertEqual(list(self.ws.running["PC01"]), ["우편", "혈맹"])

  def test_running_snapshot_preserves_dispatch_order(self):
    dungeon = "격전의섬60레벨"
    status = "status_check_button"
    ws = self.ws
    self.assertEqual(self.call("run", pc="PC01", name=dungeon), {"PC01": "전송 완료"})
    self.assertTrue(ws.send_command("PC01", status, "status_check"))
    self.assertEqual(self.call("run", pc="PC01", name="우편"), {"PC01": "전송 완료"})
    self.assertTrue(ws.send_command("PC02", status, "status_check"))
    expected = [dungeon, status, "우편"]
    self.assertEqual(ws.snapshot()["running"]["PC01"], expected)
    self.assertEqual(self.call("snapshot")["pcs"][0]["running"], expected)
    self.assertEqual(self.call("snapshot")["pcs"][1]["running"], [status])

    self.assertEqual(self.call("run", pc="PC01", name=dungeon), {"PC01": "실행 중"})
    self.assertTrue(ws.send_command("PC01", status, "status_check"))
    self.assertEqual(self.call("snapshot")["pcs"][0]["running"], expected)
    ws.task_finished("sid1", dungeon)
    ws.task_finished("sid1", "존재하지 않는 루틴")
    self.assertEqual(self.call("snapshot")["pcs"][0]["running"], [status, "우편"])
    self.assertEqual(self.call("run", pc="PC01", name=dungeon), {"PC01": "전송 완료"})
    self.assertEqual(self.call("snapshot")["pcs"][0]["running"], [status, "우편", dungeon])
    ws.disconnect("sid1")
    self.assertEqual(self.call("snapshot")["pcs"][0]["running"], [])
    self.assertEqual(self.call("snapshot")["pcs"][1]["running"], [status])

  def test_shared_rare_and_status(self):
    self.ws.on_event = Mock()
    self.assertEqual(self.call("rare", pc="PC01", mask=5, all=True),
                     {"PC01": "저장 완료", "PC02": "저장 완료"})
    for pc in ("PC01", "PC02"):
      self.assertEqual(utils.load_button_json(self.buttons / (pc + "_btn.json"))["세팅"]["희귀분해ON"]["charging"], 5)
      self.ws.on_event.assert_any_call("rare_conditions", pc, 5)
    self.call("run", pc="PC01", name="희귀분해ON")
    self.assertEqual(self.emit.call_args.args[1]["희귀분해ON"][-1], 5)
    self.call("interval", pc="PC01", minutes=12, all=True)
    self.call("status", pc="PC01", enabled=True)
    self.call("alerts", enabled=True)
    snap = self.call("snapshot")
    self.assertTrue(snap["alerts"])
    self.assertEqual(snap["pcs"][0]["interval"], 12)
    self.assertIsNotNone(snap["pcs"][0]["status"])

  def test_history_reset_and_manual(self):
    self.ws.execution_result("sid1", dict(button_name="우편", character_name="A1", result="ROUTINE_FAILED", message="실패"))
    row, = self.call("history", day=datetime.date.today().isoformat())["records"]
    self.ws.logEvent("sid1", ["실패", "A1", 0])
    self.assertEqual(self.call("snapshot")["pcs"][0]["logs"]["A1"]["message"], "실패")
    self.ws.reset_errors("PC01")  # 서버에서 변경한 reset도 웹에 반영
    self.assertFalse(self.call("snapshot")["pcs"][0]["logs"])
    self.assertFalse(self.call("snapshot")["errors"])
    self.call("resolve", pc="PC01", id=row[0], stamp=row[6], manual=True)
    self.assertEqual(self.call("history", day=datetime.date.today().isoformat())["records"][0][4], "MANUAL")
    with self.assertRaises(ValueError):
      self.call("delete_history", confirmed=False)

  def test_report_latest_and_filtered_history(self):
    today = datetime.date.today().isoformat()
    for n, pc, name, routine, result in (
        (1, "PC01", "A1", "우편", "ROUTINE_FAILED"),
        (2, "PC01", "A1", "우편", "SUCCESS"),
        (3, "PC01", "B1", "우편", "MANUAL"),
        (4, "PC02", "A2", "혈맹", "SKIPPED"),
        (5, "PC01", "A1", "status_check_button", "ROUTINE_FAILED")):
      self.ws.history.add(pc, name, routine, result, "", f"{today} 10:00:0{n}")
    report = self.call("report", day=today)["records"]
    self.assertEqual([(r[1], r[2], r[3], r[4]) for r in report], [
      ("PC02", "A2", "혈맹", "SKIPPED"), ("PC01", "B1", "우편", "MANUAL"),
      ("PC01", "A1", "우편", "SUCCESS")])
    filtered = self.call("history", day=today, pc="PC01", name="A1", routine="우편")
    self.assertEqual([r[4] for r in filtered["records"]], ["SUCCESS", "ROUTINE_FAILED"])
    self.assertCountEqual(filtered["names"], ["A1", "B1"])
    with self.assertRaises(ValueError):
      self.call("history", day=today, pc="PC99")
    with self.assertRaises(ValueError):
      self.call("report", day="2000-01-01")

  def test_report_not_limited_by_detail_cap(self):
    today = datetime.date.today().isoformat()
    rows = [(n, "PC01", "A1", "우편", "SUCCESS", "", today+" 11:00:00")
            for n in range(10002, 1, -1)]
    rows.append((1, "PC02", "A2", "혈맹", "ROUTINE_FAILED", "", today+" 10:00:00"))
    with patch.object(self.ws.history, "records", return_value=rows):
      self.assertTrue(self.call("history", day=today)["truncated"])
      report = self.call("report", day=today)["records"]
      self.assertEqual([r[0] for r in report], [10002, 1])
      self.assertEqual(self.call("history", day=today, pc="PC02")["records"][0][0], 1)

  def test_server_errors_independent_of_snapshot(self):
    self.web.connect("web", {}, {"token": self.web.key})
    self.web.sio.emit = Mock()
    self.ws.on_event = Mock()
    with patch.object(self.ws.history, "record_result", side_effect=sqlite3.OperationalError("test")):
      self.ws.execution_result("sid1", dict(button_name="우편", character_name="A1", result="ROUTINE_FAILED"))
    self.ws.on_event.assert_any_call("history_error", "실행 이력 저장 실패 (로그 확인)")
    event, data = self.web.sio.emit.call_args.args
    self.assertEqual(event, "server_error")
    self.assertEqual(data["event"], "history_error")
    self.assertEqual(self.web.sio.emit.call_args.kwargs["to"], "web")
    self.assertEqual(self.call("snapshot")["serverErrors"], [data])
    for kind in ("diamond_error", "request_failed", "save_failed", "delete_failed"):
      self.ws.notify(kind, "테스트 오류")
      self.assertEqual(self.web.sio.emit.call_args.args[1]["event"], kind)
    for n in range(12):
      self.ws.notify("history_error", str(n))
    self.assertEqual(len(self.call("snapshot")["serverErrors"]), 10)

  def test_diamonds_schedule_image(self):
    self.ws.get_diamond("sid1", [123, "A1"])
    self.call("game_server", pc="PC01", name="A1", value="서버A")
    self.assertEqual(self.call("diamonds")[0][2:4], ("서버A", 123))
    for pc, groups in list(self.ws.groups_by_pc.items()):
      self.ws.set_buttons(pc, {**groups, "루틴": {**groups["루틴"], "라탄": groups["루틴"]["우편"]}})
    self.call("schedule")
    state = self.call("snapshot")
    self.assertEqual(state["dungeons"], {"selected": {}, "options": {}})
    self.assertEqual(state["routines"], ((("오전 라탄", "11"), ("저녁 라탄", "19")),))
    self.assertEqual(len(state["times"][0]), 2)
    self.assertEqual([job.at_time.hour for job in self.ws.scheduler.get_jobs("routine")], [11, 19])
    (self.images / "A1.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"test")
    self.assertEqual(self.call("images", pc="PC01")[0]["name"], "A1")
    self.assertTrue(self.call("image", pc="PC01", name="A1")["data"].startswith("data:image/png;base64,"))
    with self.assertRaises(ValueError):
      self.call("image", pc="PC02", name="A1")

  def test_button_config_save_updates_file_runtime_and_snapshot(self):
    self.ws.on_event = Mock()
    data = self.call("button_config", pc="PC01")
    routines = next(g for g in data["groups"] if g["name"] == "루틴")
    routines["rows"] = list(reversed(routines["rows"]))
    routines["rows"][1]["config"] = dict(routines["rows"][1]["config"], x=66)
    routines["rows"].append({"name": "새루틴", "config": {"x": 17, "subgroup": "새그룹", "display_name": "새 이름"}})
    result = self.call("save_button_config", pc="PC01", **data)
    self.assertEqual(result, {"PC01": "저장 완료"})
    self.emit.assert_not_called()
    loaded = utils.load_button_json(self.buttons / "PC01_btn.json")
    self.assertEqual(list(loaded["루틴"]), ["혈맹", "우편", "새루틴"])
    self.assertEqual(self.ws.buttons_by_pc["PC01"]["우편"]["x"], 66)
    self.assertEqual(self.ws.buttons_by_pc["PC02"]["우편"]["x"], 20)
    self.assertEqual(loaded, self.ws.groups_by_pc["PC01"])
    self.ws.on_event.assert_any_call("buttons_changed", "PC01", loaded)
    pc = self.call("snapshot")["pcs"][0]
    self.assertIn({"name": "새루틴", "label": "새 이름", "subgroup": "새그룹"}, pc["groups"][0]["buttons"])
    self.call("run", pc="PC01", name="우편")
    self.emit.assert_called_once_with("button_schedule", {"우편": [66, 2, 3, 4, 1],
      "character_list": {"A1": 101, "B1": 201}}, to="sid1")

  def test_config_copy_all_and_stale_version(self):
    data = self.call("button_config", pc="PC01")
    with self.assertRaisesRegex(ValueError, "덮어쓰기"):
      self.call("save_button_config", pc="PC01", all=True, **data)
    self.call("rare", pc="PC02", mask=5)
    with self.assertRaisesRegex(ValueError, "PC02"):
      self.call("save_button_config", pc="PC01", all=True, confirmed=True, **data)
    self.assertEqual(self.ws.buttons_by_pc["PC02"]["우편"]["x"], 20)
    data = self.call("button_config", pc="PC01")
    # Reorder a bundle and set its own command coordinates.
    bundles = next(g for g in data["groups"] if g["name"] == "묶음")
    bundles["rows"][0]["config"] = {"commands": ["혈맹", "우편"]}
    self.assertEqual(self.call("save_button_config", pc="PC01", all=True, confirmed=True, **data),
      {"PC01": "저장 완료", "PC02": "저장 완료"})
    for pc in ("PC01", "PC02"):
      self.assertEqual(self.ws.bundles_by_pc[pc]["모닝"], ("혈맹", "우편"))
      self.assertEqual(self.ws.buttons_by_pc[pc]["우편"]["x"], 10)
      self.assertEqual(utils.load_button_json(self.buttons / f"{pc}_btn.json"), self.ws.groups_by_pc[pc])

  def test_config_validation_and_no_partial_save_on_invalid_payload(self):
    import copy
    data = self.call("button_config", pc="PC01")
    original = (self.buttons / "PC01_btn.json").read_bytes()
    for bad_value in ("10", 1.5, True, None):
      invalid = copy.deepcopy(data)
      invalid["groups"][0]["rows"][0]["config"]["x"] = bad_value
      with self.assertRaisesRegex(ValueError, "정수"):
        self.call("save_button_config", pc="PC01", **invalid)
    invalid = copy.deepcopy(data)
    invalid["groups"][0]["rows"].append(invalid["groups"][0]["rows"][0])
    with self.assertRaisesRegex(ValueError, "중복"):
      self.call("save_button_config", pc="PC01", **invalid)
    invalid = copy.deepcopy(data)
    next(g for g in invalid["groups"] if g["name"] == "묶음")["rows"][0]["config"]["commands"] = ["우편", "없음"]
    with self.assertRaisesRegex(ValueError, "묶음"):
      self.call("save_button_config", pc="PC01", **invalid)
    invalid = copy.deepcopy(data)
    next(g for g in invalid["groups"] if g["name"] == "세팅")["rows"][0]["config"]["charging"] = 0
    with self.assertRaisesRegex(ValueError, "1~7"):
      self.call("save_button_config", pc="PC01", **invalid)
    self.assertEqual((self.buttons / "PC01_btn.json").read_bytes(), original)
    self.assertFalse(self.web.request("bad", {"action": "button_config", "pc": "PC01"})["ok"])

  def test_config_detects_external_disk_order_change(self):
    data = self.call("button_config", pc="PC01")
    path = self.buttons / "PC01_btn.json"
    external = utils.load_button_json(path)
    external["루틴"] = dict(reversed(list(external["루틴"].items())))
    utils.write_json(path, external)
    with self.assertRaisesRegex(ValueError, "변경"):
      self.call("save_button_config", pc="PC01", **data)
    self.assertEqual(list(utils.load_button_json(path)["루틴"]), ["혈맹", "우편"])

  def test_config_write_failure_keeps_failed_pc_runtime_and_file(self):
    data = self.call("button_config", pc="PC01")
    old = (self.buttons / "PC02_btn.json").read_bytes()
    replace = Path.replace
    def replace_one(path, target):
      if target.name == "PC02_btn.json":
        raise OSError("test save failure")
      return replace(path, target)
    with patch.object(Path, "replace", replace_one):
      result = self.call("save_button_config", pc="PC01", all=True, confirmed=True, **data)
    self.assertEqual(result, {"PC01": "저장 완료", "PC02": "저장 실패"})
    self.assertEqual((self.buttons / "PC02_btn.json").read_bytes(), old)
    self.assertEqual(self.ws.buttons_by_pc["PC02"]["우편"]["x"], 20)
    self.assertEqual(list(self.buttons.glob("*.tmp")), [])

  def test_static_only_build_files(self):
    (self.dist / "private.db").write_bytes(b"secret")
    app = StaticFrontend(self.dist)
    for path, expected in (("/", "200"), ("/private.db", "404"), ("/../token", "404"), ("/.git/config", "404")):
      response = Mock()
      app({"PATH_INFO": path, "REQUEST_METHOD": "GET"}, response)
      self.assertTrue(response.call_args.args[0].startswith(expected))

  def test_real_socketio_polling_and_events(self):
    # Actual HTTP transport with no game network, independent Socket.IO client.
    self.web.start()
    port = self.web.listener.server_port
    def exchange():
      client = socketio.Client(reconnection=False)
      try:
        client.connect(f"http://127.0.0.1:{port}", auth={"token": self.web.key}, transports=["polling"], wait_timeout=3)
        snap = client.call("request", {"action": "snapshot"}, timeout=3)
        selected = client.call("request", {"action": "select", "pc": "PC01", "names": ["B1"]}, timeout=3)
        return snap, selected
      finally:
        client.disconnect()
    snap, selected = gevent.get_hub().threadpool.spawn(exchange).get(timeout=10)
    self.assertTrue(snap["ok"])
    self.assertTrue(selected["ok"])
    self.assertEqual(self.ws.selected_by_pc["PC01"], ("B1",))



  def test_game_and_web_socketio_end_to_end_and_reconnect(self):
    data_dir = self.root / "real"
    data_dir.mkdir()
    groups = {"PC01": {"루틴": {"우편": dict(x=10, y=2, xRange=3, yRange=4, charging=1),
                               "라탄": dict(x=1, y=2, xRange=3, yRange=4, charging=0)}}}
    game_server = WebSocketServer("127.0.0.1", 0, buttons_by_pc=groups, data_dir=data_dir)
    self.addCleanup(game_server.cleanup)
    game_server.runServer()
    game_server.set_alerts(False)
    web = WebServer(game_server, port=0, dist=self.dist, token_path=data_dir / "token")
    self.addCleanup(web.stop)
    web.start()

    def exchange():
      game = socketio.Client(reconnection=False)
      client = socketio.Client(reconnection=False)
      received = queue.Queue()
      game.on("button_schedule", received.put)
      def request(action, **args):
        result = client.call("request", {"action": action, **args}, timeout=3)
        self.assertTrue(result["ok"], result)
        return result["data"]
      def connect_web():
        client.connect(f"http://127.0.0.1:{web.listener.server_port}",
                       auth={"token": web.key}, transports=["polling"], wait_timeout=3)
      try:
        game.connect(f"http://127.0.0.1:{game_server.server.server_port}?computer_id=PC01",
                     transports=["polling"], wait_timeout=3)
        game.call("revAccount", {"A": 101, "B": 102}, timeout=3)
        connect_web()
        pc = request("snapshot")["pcs"][0]
        self.assertTrue(pc["online"])
        self.assertEqual(pc["characters"], ["A", "B"])
        request("select", pc="PC01", names=["B"])
        request("schedule")
        request("status", pc="PC01", enabled=True)
        self.assertEqual(request("run", pc="PC01", name="우편"), {"PC01": "전송 완료"})
        self.assertEqual(received.get(timeout=3), {"우편": [10, 2, 3, 4, 1], "character_list": {"B": 102}})
        self.assertEqual(request("snapshot")["pcs"][0]["running"], ["우편"])
        game.call("logEvent", ["실패", "B", 0], timeout=3)
        game.call("execution_result", dict(button_name="우편", character_name="B",
                                          result="ROUTINE_FAILED", message="실패"), timeout=3)
        game.call("task_finished", "우편", timeout=3)
        state = request("snapshot")
        self.assertTrue(state["errors"])
        self.assertTrue(state["times"])
        self.assertEqual(state["pcs"][0]["logs"]["B"]["message"], "실패")
        self.assertEqual(state["pcs"][0]["running"], [])
        self.assertIsNotNone(state["pcs"][0]["status"])
        rows = request("history", day=datetime.date.today().isoformat())["records"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1:6], ["PC01", "B", "우편", "ROUTINE_FAILED", "실패"])
        client.disconnect()
        connect_web()
        after = request("snapshot")
        for key in ("times", "errors"):
          self.assertEqual(after[key], state[key])
        self.assertEqual(after["pcs"][0], state["pcs"][0])
        with self.assertRaises(queue.Empty):
          received.get(timeout=0.2)
        self.assertEqual(request("history", day=datetime.date.today().isoformat())["records"], rows)
      finally:
        client.disconnect()
        game.disconnect()

    gevent.get_hub().threadpool.spawn(exchange).get(timeout=15)

if __name__ == "__main__":
  unittest.main()

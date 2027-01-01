import base64
import datetime
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import gevent
import http_ece
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from push_notifications import PushNotifications, send_push
from server import WebSocketServer
from web_server import WebServer


def b64(data):
  return base64.urlsafe_b64encode(data).decode().rstrip("=")


def subscription(name="test"):
  key = ec.generate_private_key(ec.SECP256R1())
  raw = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
  return {"endpoint": "https://fcm.googleapis.com/fcm/send/" + name,
          "keys": {"p256dh": b64(raw), "auth": b64(b"0123456789abcdef")}}, key


class PushTest(unittest.TestCase):
  def setUp(self):
    self.temp = tempfile.TemporaryDirectory()
    self.addCleanup(self.temp.cleanup)
    self.root = Path(self.temp.name)
    self.push = PushNotifications(self.root)
    self.addCleanup(self.push.stop)
    self.a, self.receiver = subscription("a")
    self.b, _ = subscription("b")

  def drain(self, send, count):
    deadline = time.monotonic() + 3
    while send.call_count < count and time.monotonic() < deadline:
      gevent.sleep(0.01)
    gevent.sleep(0.03)
    self.assertEqual(send.call_count, count)

  def test_modes_persist_and_key_stable(self):
    status = self.push.status()
    self.assertEqual(status["mode"], "off")
    self.assertEqual(len(status["publicKey"]), 87)
    self.push.register(self.a, "normal")
    self.push.register(self.b, "silent")
    self.push.register(self.a, "silent")
    reopened = PushNotifications(self.root)
    self.addCleanup(reopened.stop)
    self.assertEqual(reopened.status(self.a["endpoint"]), {"mode": "silent", "publicKey": status["publicKey"]})
    self.assertEqual(reopened.status(self.b["endpoint"])["mode"], "silent")
    self.assertEqual(reopened.remove(self.a["endpoint"]), {"mode": "off"})
    third = PushNotifications(self.root)
    self.addCleanup(third.stop)
    self.assertEqual(third.status(self.a["endpoint"])["mode"], "off")
    self.assertEqual(third.status(self.b["endpoint"])["mode"], "silent")
    self.assertEqual(third.status()["publicKey"], status["publicKey"])

  def test_validation_blocks_arbitrary_urls_and_invalid_keys(self):
    for url in ("http://fcm.googleapis.com/test", "https://127.0.0.1/test",
                "https://fcm.googleapis.com.evil.test/send", "https://fcm.googleapis.com@evil.test/send",
                "https://evil.test@fcm.googleapis.com/send", "https://fcm.googleapis.com:1234/send",
                "https://fcm.googleapis.com/send#fragment", "https://fcm.googleapis.com/send\n"):
      with self.subTest(url=url), self.assertRaises(ValueError):
        self.push.register({**self.a, "endpoint": url}, "normal")
    for keys in ({"p256dh": "x", "auth": "abc"}, {**self.a["keys"], "auth": "AAAA"},
                 {**self.a["keys"], "p256dh": b64(b"\x04" + b"\x00"*64)}):
      with self.assertRaises(ValueError):
        self.push.register({**self.a, "keys": keys}, "normal")
    with self.assertRaises(ValueError):
      self.push.register(self.a, "off")
    self.assertFalse(self.push.subscriptions)

  def test_reopen_and_register_do_not_replay(self):
    self.push.register(self.a, "normal")
    with patch("push_notifications.send_push", return_value=201) as send:
      reopened = PushNotifications(self.root)
      self.addCleanup(reopened.stop)
      reopened.register(self.b, "silent")
      reopened.status(self.a["endpoint"])
      gevent.sleep(0.03)
      send.assert_not_called()

  def test_normal_silent_off_and_test_target(self):
    self.push.register(self.a, "normal")
    self.push.register(self.b, "silent")
    with patch("push_notifications.send_push", return_value=201) as send:
      self.push.notify("PC01", "A", "라탄", "실패")
      self.drain(send, 2)
      received = {call.args[0]["endpoint"]: call.args[2] for call in send.call_args_list}
      self.assertFalse(received[self.a["endpoint"]]["silent"])
      self.assertTrue(received[self.b["endpoint"]]["silent"])
      self.assertIn("PC01", received[self.a["endpoint"]]["title"])
      self.assertEqual(received[self.a["endpoint"]]["body"], "라탄 · 실패")
      self.push.remove(self.a["endpoint"])
      self.push.notify("PC01", "B", "라탄", "실패")
      self.drain(send, 3)
      self.assertEqual(send.call_args.args[0], self.b)
      self.push.test(self.b["endpoint"])
      self.assertEqual(send.call_count, 4)
      self.assertTrue(send.call_args.args[2]["silent"])
      self.assertIn("테스트", send.call_args.args[2]["title"])
      with self.assertRaises(ValueError):
        self.push.test(self.a["endpoint"])
      self.assertEqual(send.call_count, 4)

  def test_network_send_does_not_block_gevent_loop(self):
    import threading
    self.push.register(self.a, "normal")
    entered, release = threading.Event(), threading.Event()
    def slow_send(*args):
      entered.set()
      release.wait(2)
      return 201
    with patch("push_notifications.send_push", side_effect=slow_send):
      self.push.notify("PC01", "A", "라탄", "실패")
      try:
        deadline = time.monotonic() + 1
        while not entered.is_set() and time.monotonic() < deadline:
          gevent.sleep(0.01)
        self.assertTrue(entered.is_set())
        self.assertFalse(release.is_set())
        # 백그라운드 HTTP 응답을 기다리는 중에도 다른 그린렛은 실행된다.
        self.assertEqual(gevent.spawn(lambda: "running").get(timeout=0.2), "running")
      finally:
        release.set()

  def test_only_expired_subscriptions_removed(self):
    self.push.register(self.a, "normal")
    self.push.register(self.b, "silent")
    with patch("push_notifications.send_push", side_effect=[410, 503, 201]) as send:
      self.push.notify("PC01", "A", "라탄", "실패")
      self.drain(send, 2)
      self.assertEqual(self.push.status(self.a["endpoint"])["mode"], "off")
      self.assertEqual(self.push.status(self.b["endpoint"])["mode"], "silent")
      self.push.notify("PC01", "B", "라탄", "실패")
      self.drain(send, 3)
      reopened = PushNotifications(self.root)
      self.addCleanup(reopened.stop)
      self.assertEqual(reopened.status(self.a["endpoint"])["mode"], "off")

  def test_secret_file_not_replaced_on_failure(self):
    self.push.register(self.a, "normal")
    before = self.push.path.read_bytes()
    with patch.object(Path, "replace", side_effect=OSError("disk")):
      with self.assertRaises(ValueError):
        self.push.register(self.a, "silent")
    self.assertEqual(self.push.status(self.a["endpoint"])["mode"], "normal")
    self.assertEqual(self.push.path.read_bytes(), before)
    self.push.path.write_text("broken", encoding="utf-8")
    broken = PushNotifications(self.root)
    self.addCleanup(broken.stop)
    with self.assertRaises(ValueError):
      broken.status()
    self.assertEqual(self.push.path.read_text(), "broken")

  def test_actual_encrypted_web_push_request_without_network(self):
    self.push.register(self.a, "normal")
    payload = {"title": "LORDNINE 오류", "body": "테스트", "silent": False}
    response = requests.Response()
    response.status_code = 201
    response._content = b""
    with patch.object(requests.Session, "send", return_value=response) as http:
      self.assertEqual(send_push(self.a, self.push.private_key, payload), 201)
    prepared = http.call_args.args[0]
    self.assertEqual(prepared.url, self.a["endpoint"])
    self.assertFalse(http.call_args.kwargs["allow_redirects"])
    self.assertEqual(http.call_args.kwargs["timeout"], 5)
    self.assertEqual(prepared.headers["Content-Encoding"], "aes128gcm")
    self.assertIn("vapid", prepared.headers["Authorization"].lower())
    self.assertEqual(prepared.headers["TTL"], "300")
    decoded = http_ece.decrypt(prepared.body, private_key=self.receiver, auth_secret=b"0123456789abcdef", version="aes128gcm")
    self.assertEqual(json.loads(decoded), payload)


class ServerPushTest(unittest.TestCase):
  def setUp(self):
    self.temp = tempfile.TemporaryDirectory()
    self.addCleanup(self.temp.cleanup)
    self.root = Path(self.temp.name)
    self.ws = WebSocketServer(buttons_by_pc={"PC01": {}, "PC02": {}}, data_dir=self.root)
    self.addCleanup(self.ws.cleanup)
    self.ws.sid_to_pc.update(sid1="PC01", sid2="PC02")
    self.ws.set_alerts(False)
    self.sub, _ = subscription()
    self.web = WebServer(self.ws, token_path=self.root / "token")
    self.addCleanup(self.web.stop)

  def test_authentication_and_no_secret_in_snapshot(self):
    payload = {"action": "push_register", "subscription": self.sub, "mode": "silent"}
    self.assertFalse(self.web.request("bad", payload)["ok"])
    self.assertFalse(self.ws.push.subscriptions)
    self.assertTrue(self.web.connect("web", {}, {"token": self.web.key}))
    self.assertTrue(self.web.request("web", payload)["ok"])
    status = self.web.request("web", {"action": "push_status", "endpoint": self.sub["endpoint"]})["data"]
    self.assertEqual(status["mode"], "silent")
    self.assertEqual(set(status), {"mode", "publicKey"})
    snapshot = str(self.web.request("web", {"action": "snapshot"})["data"])
    self.assertNotIn(self.sub["endpoint"], snapshot)
    self.assertNotIn(self.ws.push.private_key, snapshot)
    self.assertEqual(self.web.request("web", {"action": "push_remove", "endpoint": self.sub["endpoint"]})["data"], {"mode": "off"})

  def test_new_errors_match_desktop_predicate_independent_of_toast_toggle(self):
    self.ws.push.register(self.sub, "normal")
    def event(button="라탄", name="A", result="ROUTINE_FAILED", sid="sid1"):
      self.ws.execution_result(sid, dict(button_name=button, character_name=name, result=result, message="실패"))
    with patch.object(self.ws.push, "notify") as push:
      event()
      push.assert_called_once_with("PC01", "A", "라탄", "실패")
      event()
      event(button="모닝")
      event(result="SKIPPED")
      self.assertEqual(push.call_count, 1)
      event(name="B")
      event(sid="sid2")
      self.assertEqual(push.call_count, 3)
      event(result="SUCCESS")
      event()
      self.assertEqual(push.call_count, 3)  # 다른 미해결 오류가 남아 있다.
      self.ws.reset_errors("PC01")
      event(button="status_check_button")
      self.assertEqual(push.call_count, 4)
      self.assertEqual(push.call_args.args[2], "Status Check")
      first = next(row for row in self.ws.history.open_errors() if row[1] == "PC01")
      self.ws.resolve_error("PC01", first[0], first[6], True)
      event(button="status_check_button")
      self.assertEqual(push.call_count, 5)
      self.ws.set_alerts(True)
      with patch("server.gevent.get_hub") as hub:
        event(name="C")
        hub.return_value.threadpool.spawn.assert_called_once()
      self.assertEqual(push.call_count, 6)
      self.assertEqual(len(self.ws.history.records(datetime.date.today())), 11)


if __name__ == "__main__":
  unittest.main()

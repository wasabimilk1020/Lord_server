import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import server
import web_server


class ServerLifecycleTest(unittest.TestCase):
  def setUp(self):
    self.temp = tempfile.TemporaryDirectory()
    self.addCleanup(self.temp.cleanup)
    self.root = Path(self.temp.name)
    self.ws = server.WebSocketServer("127.0.0.1", 0, buttons_by_pc={}, data_dir=self.root)
    self.addCleanup(self.ws.cleanup)
    self.web = None

  def test_port_in_use(self):
    with socket.socket() as occupied:
      occupied.bind(("127.0.0.1", 0))
      occupied.listen()
      self.ws.port = occupied.getsockname()[1]
      with self.assertRaises(OSError):
        self.ws.runServer()
      self.assertIsNone(self.ws.server)

  def test_start_failure_closes_listener(self):
    with patch.object(server.pywsgi.WSGIServer, "start", side_effect=OSError("start")):
      with self.assertRaises(OSError):
        self.ws.runServer()
    self.assertEqual(self.ws.server.socket.fileno(), -1)

  def test_default_web_starts_alongside_game_and_cleanup_releases_both(self):
    def interrupt(_):
      self.assertTrue(self.ws.server.started)
      self.assertTrue(self.web.listener.started)
      self.assertIsNotNone(self.ws.scheduler.worker)
      self.assertEqual(self.ws.scheduler.times, [])
      self.assertFalse(self.ws.scheduler.status)
      raise KeyboardInterrupt

    actual = web_server.WebServer
    def make_web(ws, **kwargs):
      self.web = actual(ws, token_path=self.root / "token", **kwargs)
      return self.web

    with patch.object(server, "WebSocketServer", return_value=self.ws), \
         patch.object(server, "load_buttons", return_value={}), \
         patch.object(web_server, "WebServer", side_effect=make_web), \
         patch.object(server, "gevent", wraps=server.gevent) as loop:
      loop.sleep.side_effect = interrupt
      self.assertEqual(server.main(web_port=0, web_dir=self.root), 0)
    self.assertFalse(self.ws.server.started)
    self.assertFalse(self.web.listener.started)
    self.assertIsNone(self.ws.scheduler.worker)
    self.assertIsNone(self.ws.web_observer)

  def test_web_port_collision_preserves_game_server_until_shutdown(self):
    actual = web_server.WebServer
    def make_web(ws, **kwargs):
      self.web = actual(ws, token_path=self.root / "token", **kwargs)
      return self.web
    def interrupt(_):
      self.assertTrue(self.ws.server.started)
      self.assertIsNotNone(self.ws.scheduler.worker)
      self.assertIsNone(self.ws.web_observer)
      raise KeyboardInterrupt

    with socket.socket() as occupied:
      occupied.bind(("127.0.0.1", 0))
      occupied.listen()
      with patch.object(server, "WebSocketServer", return_value=self.ws), \
           patch.object(server, "load_buttons", return_value={}), \
           patch.object(web_server, "WebServer", side_effect=make_web), \
           patch.object(server, "gevent", wraps=server.gevent) as loop, \
           self.assertLogs(level="ERROR"):
        loop.sleep.side_effect = interrupt
        self.assertEqual(server.main(web_port=occupied.getsockname()[1]), 0)
    self.assertFalse(self.ws.server.started)
    self.assertIsNone(self.ws.scheduler.worker)

  def test_server_stops_first(self):
    with patch.object(server, "WebSocketServer", return_value=self.ws), \
         patch.object(server, "load_buttons", return_value={}), \
         patch.object(server, "gevent", wraps=server.gevent) as loop, \
         self.assertLogs(level="ERROR"):
      loop.sleep.side_effect = lambda _: self.ws.server.stop()
      self.assertEqual(server.main(web=False), 1)
    self.assertTrue(self.ws.cleanup_done)
    self.assertIsNone(self.ws.scheduler.worker)

  def test_cleanup_continues_after_errors(self):
    self.ws.runServer()
    self.ws.pcList.update(PC01="sid1", PC02="sid2")
    with patch.object(self.ws.sio, "disconnect", side_effect=[OSError("PC01"), None]) as disconnect, \
         patch.object(self.ws.sio, "shutdown", create=True, side_effect=RuntimeError("shutdown")), \
         self.assertLogs(level="ERROR") as logs:
      self.ws.cleanup()
      self.ws.cleanup()
      self.assertEqual([call.args[0] for call in disconnect.call_args_list], ["sid1", "sid2"])
      self.assertEqual(len(logs.records), 2)
      self.assertFalse(self.ws.server.started)
      self.assertFalse(self.ws.connect("sid3", {"QUERY_STRING": "computer_id=PC03"}))
